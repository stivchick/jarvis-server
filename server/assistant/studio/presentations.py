"""PowerPoint (PPTX) через python-pptx: 16:9, разные композиции, родные (редактируемые) фигуры, таблицы и диаграммы.

Текст подбирается под рамку: кегль уменьшается до предела, не влезшее уходит на слайд «(продолжение)», а не за
границы. Все фигуры проверяются на выход за край слайда (check.py). Плоских картинок вместо слайдов нет."""

import io
import math
from pathlib import Path
from typing import Any, Callable

from pptx import Presentation
from pptx.chart.data import CategoryChartData, XyChartData
from pptx.dml.color import RGBColor
from pptx.enum.chart import XL_CHART_TYPE, XL_LEGEND_POSITION
from pptx.enum.shapes import MSO_CONNECTOR, MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, MSO_AUTO_SIZE, PP_ALIGN
from pptx.oxml.ns import qn
from pptx.util import Emu, Inches, Pt

from assistant.studio.convert import plain
from assistant.studio.themes import Theme, series_colors

W, H = 13.333, 7.5
M = 0.6
TITLE_TOP, TITLE_H = 0.4, 1.0
BODY_TOP, BODY_BOTTOM = 1.65, 6.85
CHAR = 0.53         # ширина знака в долях кегля (Segoe UI, кириллица — с запасом)
LINE = 1.22         # высота строки в долях кегля
GAP = 0.45          # отступ между абзацами в долях кегля
MAX_TABLE_ROWS = 8
Images = Callable[[dict[str, Any]], bytes | None]
CHARTS = {"column": XL_CHART_TYPE.COLUMN_CLUSTERED, "bar": XL_CHART_TYPE.BAR_CLUSTERED,
          "line": XL_CHART_TYPE.LINE_MARKERS, "pie": XL_CHART_TYPE.PIE, "area": XL_CHART_TYPE.AREA,
          "scatter": XL_CHART_TYPE.XY_SCATTER}


def _rgb(value: str) -> RGBColor:
    return RGBColor.from_string(value.upper())


def needed_height(items: list[str], width: float, size: float, indent: float = 0.0) -> float:
    """Высота текста в дюймах при кегле size (pt) в рамке шириной width (дюймы): оценка с запасом."""
    per_line = max(8, int((width - indent - 0.2) / (size * CHAR / 72)))
    lines = sum(max(1, math.ceil(len(item) / per_line)) for item in items)
    return lines * size * LINE / 72 + max(0, len(items) - 1) * size * GAP / 72 + 0.15


def fit(items: list[str], width: float, height: float, base: float, low: float,
        indent: float = 0.0) -> tuple[float, int]:
    """Кегль и число пунктов, которые помещаются. Сначала уменьшается кегль, потом — число пунктов."""
    size = base
    while size >= low:
        if needed_height(items, width, size, indent) <= height:
            return size, len(items)
        size -= 1
    count = len(items)
    while count > 1 and needed_height(items[:count], width, low, indent) > height:
        count -= 1
    return low, count


class Deck:
    def __init__(self, spec: dict[str, Any], t: Theme, images: Images) -> None:
        self.spec, self.t, self.images = spec, t, images
        self.prs = Presentation()
        self.prs.slide_width, self.prs.slide_height = Inches(W), Inches(H)
        self.warnings: list[str] = []
        self.number = 0
        self.sections = 0
        props = self.prs.core_properties
        props.title, props.author = spec["title"], spec["author"] or "Jarvis Studio"

    # ---------- основа ----------

    def _new(self, bg: str | None = None) -> Any:
        layout = self.prs.slide_layouts[6]  # пустой: всё рисуем сами, всё остаётся редактируемым
        slide = self.prs.slides.add_slide(layout)
        fill = slide.background.fill
        fill.solid()
        fill.fore_color.rgb = _rgb(bg or self.t.bg)
        self.number += 1
        return slide

    def _box(self, slide: Any, x: float, y: float, w: float, h: float) -> Any:
        box = slide.shapes.add_textbox(Inches(x), Inches(y), Inches(w), Inches(h))
        frame = box.text_frame
        frame.word_wrap = True
        frame.auto_size = MSO_AUTO_SIZE.NONE
        for side in ("margin_left", "margin_right"):
            setattr(frame, side, Inches(0.05))
        frame.margin_top = frame.margin_bottom = Inches(0.03)
        return box

    def text(self, slide: Any, value: str, x: float, y: float, w: float, h: float, size: float, color: str,
             bold: bool = False, align: Any = PP_ALIGN.LEFT, low: float = 12, font: str = "",
             anchor: Any = MSO_ANCHOR.TOP, italic: bool = False) -> Any:
        value = plain(value)
        size, count = fit([value], w, h, size, low)
        if count < 1 or needed_height([value], w, size) > h:  # даже мелко не влезает — обрезаем по словам
            limit = int((w / (size * CHAR / 72)) * (h / (size * LINE / 72)) * 0.9)
            value = value[:max(10, limit)].rsplit(" ", 1)[0] + "…"
            self.warnings.append(f"Слайд {self.number}: текст сокращён, чтобы не выйти за рамку.")
        box = self._box(slide, x, y, w, h)
        frame = box.text_frame
        frame.vertical_anchor = anchor
        paragraph = frame.paragraphs[0]
        paragraph.alignment = align
        run = paragraph.add_run()
        run.text = value
        run.font.size, run.font.bold, run.font.italic = Pt(size), bold, italic
        run.font.color.rgb = _rgb(color)
        run.font.name = font or (self.t.heading_font if bold else self.t.body_font)
        return box

    def bullets(self, slide: Any, items: list[str], x: float, y: float, w: float, h: float, base: float = 22,
                low: float = 14, color: str = "", marker: str = "•") -> list[str]:
        """Пункты списка. Возвращает то, что не поместилось (уйдёт на слайд «продолжение»)."""
        items = [plain(i) for i in items]
        if not items:
            return []
        size, count = fit(items, w, h, base, low, indent=0.35)
        shown, rest = items[:count], items[count:]
        box = self._box(slide, x, y, w, h)
        frame = box.text_frame
        for index, item in enumerate(shown):
            paragraph = frame.paragraphs[0] if index == 0 else frame.add_paragraph()
            paragraph.space_after = Pt(size * GAP)
            props = paragraph._p.get_or_add_pPr()
            props.set("marL", str(Inches(0.32)))
            props.set("indent", str(-Inches(0.28)))
            for tag in ("a:buNone", "a:buChar", "a:buAutoNum"):
                for node in props.findall(qn(tag)):
                    props.remove(node)
            color_node = props.makeelement(qn("a:buClr"), {})
            srgb = color_node.makeelement(qn("a:srgbClr"), {"val": self.t.accent})
            color_node.append(srgb)
            props.append(color_node)
            if marker == "1.":
                props.append(props.makeelement(qn("a:buAutoNum"), {"type": "arabicPeriod"}))
            else:
                props.append(props.makeelement(qn("a:buChar"), {"char": marker}))
            run = paragraph.add_run()
            run.text = item
            run.font.size = Pt(size)
            run.font.color.rgb = _rgb(color or self.t.text)
            run.font.name = self.t.body_font
        return rest

    def title(self, slide: Any, value: str, subtitle: str = "") -> None:
        self.text(slide, value, M, TITLE_TOP, W - 2 * M, TITLE_H if not subtitle else 0.8, 32, self.t.text,
                  bold=True, low=20, anchor=MSO_ANCHOR.BOTTOM)
        bar = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, Inches(M + 0.05), Inches(TITLE_TOP + TITLE_H + 0.08),
                                     Inches(1.1), Inches(0.06))
        self._fill(bar, self.t.accent)
        if subtitle:
            self.text(slide, subtitle, M, TITLE_TOP + 0.78, W - 2 * M, 0.3, 14, self.t.muted, low=11)

    def footer(self, slide: Any) -> None:
        if self.number == 1:
            return
        self.text(slide, self.spec["title"], M, H - 0.45, 8, 0.3, 10, self.t.muted, low=8)
        self.text(slide, str(self.number), W - M - 1.0, H - 0.45, 1.0, 0.3, 10, self.t.muted, low=8,
                  align=PP_ALIGN.RIGHT)

    def notes(self, slide: Any, value: str) -> None:
        if value:
            slide.notes_slide.notes_text_frame.text = value

    @staticmethod
    def _fill(shape: Any, color: str, line: str | None = None) -> None:
        shape.fill.solid()
        shape.fill.fore_color.rgb = _rgb(color)
        if line:
            shape.line.color.rgb = _rgb(line)
        else:
            shape.line.fill.background()
        shape.shadow.inherit = False

    # ---------- композиции ----------

    def slide_title(self, s: dict[str, Any]) -> None:
        slide = self._new()
        band = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, 0, 0, Inches(0.35), Inches(H))
        self._fill(band, self.t.accent)
        dot = slide.shapes.add_shape(MSO_SHAPE.OVAL, Inches(W - 3.4), Inches(0.5), Inches(2.6), Inches(2.6))
        self._fill(dot, self.t.surface)
        self.text(slide, s["title"] or self.spec["title"], 1.0, 2.0, W - 2.2, 1.9, 44, self.t.text, bold=True,
                  low=28, anchor=MSO_ANCHOR.BOTTOM)
        if s.get("subtitle") or self.spec.get("subtitle"):
            self.text(slide, s.get("subtitle") or self.spec["subtitle"], 1.0, 4.05, W - 2.2, 1.0, 20, self.t.muted,
                      low=14)
        line = " · ".join(x for x in (self.spec.get("author"), self.spec.get("date")) if x)
        if line:
            self.text(slide, line, 1.0, 5.9, W - 2.2, 0.45, 14, self.t.muted, low=11)
        self.notes(slide, s.get("notes", ""))

    def slide_section(self, s: dict[str, Any]) -> None:
        self.sections += 1
        slide = self._new(self.t.accent)
        self.text(slide, f"{self.sections:02d}", M + 0.2, 1.6, 3.0, 1.4, 72, "FFFFFF", bold=True, low=40)
        self.text(slide, s["title"], M + 0.2, 3.2, W - 2 * M - 0.4, 1.6, 40, "FFFFFF", bold=True, low=24)
        if s.get("subtitle"):
            self.text(slide, s["subtitle"], M + 0.2, 4.9, W - 2 * M - 0.4, 0.9, 18, "FFFFFF", low=13)
        self.notes(slide, s.get("notes", ""))

    def slide_bullets(self, s: dict[str, Any], marker: str = "•") -> None:
        items = list(s.get("bullets") or [])
        lead = s.get("text", "")
        first = True
        while first or items:
            slide = self._new()
            self.title(slide, s["title"] + ("" if first else " (продолжение)"), s.get("subtitle", "") if first else "")
            top = BODY_TOP
            if first and lead:
                height = min(1.6, needed_height([lead], W - 2 * M, 20) + 0.05) if items else BODY_BOTTOM - top
                self.text(slide, lead, M, top, W - 2 * M, height, 20, self.t.muted if items else self.t.text,
                          low=14)
                top += height + 0.15
            items = self.bullets(slide, items, M, top, W - 2 * M, BODY_BOTTOM - top)
            self.notes(slide, s.get("notes", ""))
            self.footer(slide)
            first = False

    def slide_two_column(self, s: dict[str, Any]) -> None:
        slide = self._new()
        self.title(slide, s["title"], s.get("subtitle", ""))
        width = (W - 2 * M - 0.4) / 2
        for index, side in enumerate(("left", "right")):
            part = s.get(side) or {}
            x = M + index * (width + 0.4)
            card = slide.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, Inches(x), Inches(BODY_TOP), Inches(width),
                                          Inches(BODY_BOTTOM - BODY_TOP))
            card.adjustments[0] = 0.05
            self._fill(card, self.t.surface)
            strip = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, Inches(x), Inches(BODY_TOP), Inches(width),
                                           Inches(0.08))
            self._fill(strip, self.t.accent if index == 0 else self.t.accent2)
            self.text(slide, part.get("title", ""), x + 0.25, BODY_TOP + 0.25, width - 0.5, 0.6, 22, self.t.text,
                      bold=True, low=16)
            body = part.get("bullets") or ([part["text"]] if part.get("text") else [])
            rest = self.bullets(slide, body, x + 0.25, BODY_TOP + 0.95, width - 0.5, BODY_BOTTOM - BODY_TOP - 1.15,
                                base=18, low=12)
            if rest:
                self.warnings.append(f"Слайд {self.number}: в колонке не поместилось пунктов: {len(rest)}.")
        self.notes(slide, s.get("notes", ""))
        self.footer(slide)

    def slide_cards(self, s: dict[str, Any]) -> None:
        cards = s.get("items") or [{"title": b, "text": "", "value": ""} for b in s.get("bullets", [])][:6]
        slide = self._new()
        self.title(slide, s["title"], s.get("subtitle", ""))
        per_row = 3 if len(cards) > 4 else min(len(cards), 4) if len(cards) != 4 else 2
        rows = math.ceil(len(cards) / per_row)
        gap = 0.3
        width = (W - 2 * M - gap * (per_row - 1)) / per_row
        height = min(3.4, (BODY_BOTTOM - BODY_TOP - gap * (rows - 1)) / rows)
        top0 = BODY_TOP + (BODY_BOTTOM - BODY_TOP - rows * height - gap * (rows - 1)) / 2
        for index, card in enumerate(cards):
            r, c = divmod(index, per_row)
            x, y = M + c * (width + gap), top0 + r * (height + gap)
            shape = slide.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, Inches(x), Inches(y), Inches(width),
                                           Inches(height))
            shape.adjustments[0] = 0.06
            self._fill(shape, self.t.surface)
            accent = self.t.accent if index % 2 == 0 else self.t.accent2
            mark = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, Inches(x + 0.25), Inches(y + 0.25), Inches(0.5),
                                          Inches(0.07))
            self._fill(mark, accent)
            top = y + 0.45
            if card.get("value"):
                self.text(slide, card["value"], x + 0.25, top, width - 0.5, 0.8, 32, accent, bold=True, low=18)
                top += 0.85
            self.text(slide, card["title"], x + 0.25, top, width - 0.5, 0.75, 20, self.t.text, bold=True, low=13)
            if card.get("text"):
                self.text(slide, card["text"], x + 0.25, top + 0.8, width - 0.5, y + height - top - 1.0, 15,
                          self.t.muted, low=11)
        self.notes(slide, s.get("notes", ""))
        self.footer(slide)

    def slide_timeline(self, s: dict[str, Any]) -> None:
        events = s.get("events") or [{"date": "", "title": i["title"], "text": i.get("text", "")}
                                     for i in (s.get("diagram") or {}).get("items", [])]
        for start in range(0, max(1, len(events)), 6):
            part = events[start:start + 6]
            slide = self._new()
            self.title(slide, s["title"] + (" (продолжение)" if start else ""), s.get("subtitle", ""))
            y = 3.55
            line = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, Inches(M), Inches(y), Inches(W - 2 * M),
                                          Inches(0.05))
            self._fill(line, self.t.muted)
            step = (W - 2 * M) / max(1, len(part))
            for index, event in enumerate(part):
                cx = M + step * (index + 0.5)
                dot = slide.shapes.add_shape(MSO_SHAPE.OVAL, Inches(cx - 0.17), Inches(y - 0.15), Inches(0.34),
                                             Inches(0.34))
                self._fill(dot, self.t.accent if index % 2 == 0 else self.t.accent2)
                self.text(slide, event.get("date", ""), cx - step / 2 + 0.05, y - 1.25, step - 0.1, 0.9, 20,
                          self.t.text, bold=True, align=PP_ALIGN.CENTER, low=12, anchor=MSO_ANCHOR.BOTTOM)
                self.text(slide, event.get("title", ""), cx - step / 2 + 0.05, y + 0.4, step - 0.1, 0.8, 16,
                          self.t.text, bold=True, align=PP_ALIGN.CENTER, low=11)
                if event.get("text"):
                    self.text(slide, event["text"], cx - step / 2 + 0.05, y + 1.25, step - 0.1,
                              BODY_BOTTOM - y - 1.3, 13, self.t.muted, align=PP_ALIGN.CENTER, low=10)
            self.notes(slide, s.get("notes", ""))
            self.footer(slide)

    def slide_table(self, s: dict[str, Any]) -> None:
        table = s["table"]
        columns, rows = table["columns"], table["rows"] or [[""] * len(table["columns"])]
        lengths = [max([len(columns[i])] + [len(r[i]) for r in rows]) for i in range(len(columns))]
        weights = [min(40, max(6, n)) for n in lengths]
        for start in range(0, len(rows), MAX_TABLE_ROWS):
            part = rows[start:start + MAX_TABLE_ROWS]
            slide = self._new()
            self.title(slide, s["title"] + (" (продолжение)" if start else ""), s.get("subtitle", ""))
            height = min(BODY_BOTTOM - BODY_TOP - 0.4, 0.55 * (len(part) + 1))
            shape = slide.shapes.add_table(len(part) + 1, len(columns), Inches(M), Inches(BODY_TOP),
                                           Inches(W - 2 * M), Inches(height))
            grid = shape.table
            total = sum(weights)
            for i, weight in enumerate(weights):
                grid.columns[i].width = Emu(int(Inches(W - 2 * M) * weight / total))
            size = 18 if len(columns) <= 4 and len(part) <= 5 else 16 if len(columns) <= 4 else                 14 if len(columns) <= 6 else 11
            for row in grid.rows:
                row.height = Emu(int(Inches(height) / (len(part) + 1)))
            for c, value in enumerate(columns):
                self._cell(grid.cell(0, c), value, size, "FFFFFF", self.t.accent, bold=True)
            for r, row in enumerate(part, 1):
                for c, value in enumerate(row):
                    fill = self.t.surface if r % 2 == 0 else self.t.bg
                    self._cell(grid.cell(r, c), value, size, self.t.text, fill)
            caption = table.get("caption")
            if caption:
                self.text(slide, caption, M, BODY_BOTTOM - 0.3, W - 2 * M, 0.35, 12, self.t.muted, low=9)
            self.notes(slide, s.get("notes", ""))
            self.footer(slide)

    def _cell(self, cell: Any, value: str, size: float, color: str, fill: str, bold: bool = False) -> None:
        cell.fill.solid()
        cell.fill.fore_color.rgb = _rgb(fill)
        frame = cell.text_frame
        frame.word_wrap = True
        frame.paragraphs[0].text = ""
        run = frame.paragraphs[0].add_run()
        run.text = plain(value)[:300]
        run.font.size, run.font.bold = Pt(size), bold
        run.font.color.rgb = _rgb(color)
        run.font.name = self.t.body_font
        cell.margin_left = cell.margin_right = Inches(0.08)

    def slide_chart(self, s: dict[str, Any]) -> None:
        chart = s["chart"]
        slide = self._new()
        self.title(slide, s["title"] or chart.get("title", ""), s.get("subtitle", ""))
        side = bool(s.get("bullets"))
        width = (W - 2 * M) * (0.62 if side else 1.0)
        height = BODY_BOTTOM - BODY_TOP - (0.4 if chart.get("source") else 0.05)
        kind = chart["type"]
        if kind == "scatter":
            data = XyChartData()
            for series in chart["series"]:
                points = data.add_series(series["name"])
                for x, y in zip(series.get("x") or range(1, len(series["values"]) + 1), series["values"]):
                    if x is not None and y is not None:
                        points.add_data_point(x, y)
        else:
            data = CategoryChartData()
            data.categories = chart["categories"]
            for series in chart["series"]:
                data.add_series(series["name"], series["values"])
        frame = slide.shapes.add_chart(CHARTS[kind], Inches(M), Inches(BODY_TOP), Inches(width), Inches(height),
                                       data)
        graph = frame.chart
        graph.font.size = Pt(12)
        graph.font.color.rgb = _rgb(self.t.text)
        graph.font.name = self.t.body_font
        graph.has_legend = len(chart["series"]) > 1 or kind == "pie"
        if graph.has_legend:
            graph.legend.position = XL_LEGEND_POSITION.BOTTOM
            graph.legend.include_in_layout = False
        colors = series_colors(self.t, max(len(chart["series"]), len(chart["categories"])))
        plot = graph.plots[0]
        if kind == "pie":
            plot.has_data_labels = True
            plot.data_labels.number_format = '0%'
            plot.data_labels.show_percentage = True
            plot.data_labels.show_value = False
            for index, point in enumerate(plot.series[0].points):
                point.format.fill.solid()
                point.format.fill.fore_color.rgb = _rgb(colors[index % len(colors)])
        else:
            for index, series in enumerate(plot.series):
                color = _rgb(colors[index])
                if kind in ("line", "scatter"):
                    series.format.line.color.rgb = color
                    series.marker.format.fill.solid()
                    series.marker.format.fill.fore_color.rgb = color
                else:
                    series.format.fill.solid()
                    series.format.fill.fore_color.rgb = color
            unit = f", {chart['unit']}" if chart.get("unit") else ""
            for axis, label in ((graph.category_axis, chart.get("x_title", "")),
                                (graph.value_axis, (chart.get("y_title") or "") + unit)):
                axis.tick_labels.font.color.rgb = _rgb(self.t.muted)
                if label.strip(", "):
                    axis.has_title = True
                    axis.axis_title.text_frame.text = label.strip(", ")
                    run = axis.axis_title.text_frame.paragraphs[0].runs[0]
                    run.font.size, run.font.color.rgb = Pt(12), _rgb(self.t.muted)
            graph.value_axis.major_gridlines.format.line.color.rgb = _rgb(self.t.surface)
        if chart.get("source"):
            self.text(slide, f"Источник: {chart['source']}", M, BODY_BOTTOM - 0.35, width, 0.35, 11, self.t.muted,
                      low=8)
        if side:
            x = M + width + 0.3
            self.bullets(slide, s["bullets"], x, BODY_TOP + 0.2, W - M - x, BODY_BOTTOM - BODY_TOP - 0.2, base=18,
                         low=12)
        self.notes(slide, s.get("notes", ""))
        self.footer(slide)

    def slide_diagram(self, s: dict[str, Any]) -> None:
        diagram = s.get("diagram") or {}
        if diagram.get("kind") == "timeline":
            self.slide_timeline(s)
            return
        steps = diagram.get("items", [])[:8]
        slide = self._new()
        self.title(slide, s["title"] or diagram.get("title", ""), s.get("subtitle", ""))
        per_row = 4 if len(steps) > 4 else len(steps)
        rows = math.ceil(len(steps) / max(1, per_row))
        gap_x, gap_y = 0.55, 0.6
        width = (W - 2 * M - gap_x * (per_row - 1)) / max(1, per_row)
        height = min(1.9, (BODY_BOTTOM - BODY_TOP - gap_y * (rows - 1)) / max(1, rows))
        top = BODY_TOP + (BODY_BOTTOM - BODY_TOP - rows * height - (rows - 1) * gap_y) / 2
        shapes = []
        for index, step in enumerate(steps):
            r, c = divmod(index, per_row)
            if r % 2:  # «змейка»: следующий ряд идёт обратно, переход между рядами — вертикальная стрелка
                c = per_row - 1 - c
            x, y = M + c * (width + gap_x), top + r * (height + gap_y)
            box = slide.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, Inches(x), Inches(y), Inches(width),
                                         Inches(height))
            box.adjustments[0] = 0.12
            self._fill(box, self.t.surface, self.t.accent if index % 2 == 0 else self.t.accent2)
            self.text(slide, step["title"], x + 0.12, y + 0.12, width - 0.24, 0.65 if step.get("text") else
                      height - 0.24, 17, self.t.text, bold=True, align=PP_ALIGN.CENTER, low=11,
                      anchor=MSO_ANCHOR.TOP if step.get("text") else MSO_ANCHOR.MIDDLE)
            if step.get("text"):
                self.text(slide, step["text"], x + 0.12, y + 0.78, width - 0.24, height - 0.9, 12, self.t.muted,
                          align=PP_ALIGN.CENTER, low=9)
            shapes.append(box)
        pairs = list(zip(shapes, shapes[1:]))
        if diagram.get("kind") == "cycle" and 2 < len(shapes) <= per_row:  # в несколько рядов замыкание путало бы
            pairs.append((shapes[-1], shapes[0]))
        for a, b in pairs:
            same_row = abs(a.top - b.top) < Inches(0.1)
            if same_row:
                middle = a.top + a.height // 2
                begin, end = (((a.left + a.width, middle), (b.left, middle)) if b.left > a.left
                              else ((a.left, middle), (b.left + b.width, middle)))
            else:
                begin = (a.left + a.width // 2, a.top + a.height if b.top > a.top else a.top)
                end = (b.left + b.width // 2, b.top if b.top > a.top else b.top + b.height)
            line = slide.shapes.add_connector(MSO_CONNECTOR.STRAIGHT, begin[0], begin[1], end[0], end[1])
            line.line.color.rgb = _rgb(self.t.accent2)
            line.line.width = Pt(2)
            tail = line.line._get_or_add_ln()
            tail.append(tail.makeelement(qn("a:tailEnd"), {"type": "triangle"}))
        self.notes(slide, s.get("notes", ""))
        self.footer(slide)

    def slide_image(self, s: dict[str, Any]) -> None:
        picture = s.get("image") or {}
        data = self.images(picture)
        if data is None:
            self.warnings.append(f"Изображение для слайда «{s['title']}» недоступно — слайд без него.")
            self.slide_bullets(s)
            return
        from PIL import Image

        with Image.open(io.BytesIO(data)) as img:
            ratio = img.height / max(1, img.width)
        slide = self._new()
        self.title(slide, s["title"], s.get("subtitle", ""))
        text_side = bool(s.get("bullets") or s.get("text"))
        box_w = (W - 2 * M) * (0.58 if text_side else 1.0)
        box_h = BODY_BOTTOM - BODY_TOP - 0.4
        width = min(box_w, box_h / max(ratio, 0.01))
        height = width * ratio
        x = M + (box_w - width) / 2
        slide.shapes.add_picture(io.BytesIO(data), Inches(x), Inches(BODY_TOP), Inches(width), Inches(height))
        caption = " · ".join(v for v in (picture.get("caption"), f"Источник: {picture['source']}"
                                         if picture.get("source") else "") if v)
        if caption:
            self.text(slide, caption, M, BODY_TOP + height + 0.05, box_w, 0.35, 11, self.t.muted, low=8)
        if text_side:
            x = M + box_w + 0.35
            if s.get("text"):
                self.text(slide, s["text"], x, BODY_TOP, W - M - x, 1.4, 18, self.t.text, low=12)
            self.bullets(slide, s.get("bullets", []), x, BODY_TOP + (1.5 if s.get("text") else 0), W - M - x,
                         BODY_BOTTOM - BODY_TOP - (1.5 if s.get("text") else 0), base=18, low=12)
        self.notes(slide, s.get("notes", ""))
        self.footer(slide)

    def slide_quote(self, s: dict[str, Any]) -> None:
        slide = self._new(self.t.surface if not self.t.dark else self.t.bg)
        self.text(slide, "«", M + 0.2, 0.9, 2, 1.6, 120, self.t.accent, bold=True, low=60)
        self.text(slide, s.get("quote") or s.get("text") or s["title"], M + 1.2, 2.0, W - 2 * M - 2.0, 3.2, 30,
                  self.t.text, italic=True, low=16, anchor=MSO_ANCHOR.MIDDLE)
        if s.get("author"):
            self.text(slide, f"— {s['author']}", M + 1.2, 5.4, W - 2 * M - 2.0, 0.6, 18, self.t.muted, low=12)
        self.notes(slide, s.get("notes", ""))
        self.footer(slide)

    def slide_summary(self, s: dict[str, Any]) -> None:
        items = (s.get("bullets") or [i["title"] + (f": {i['text']}" if i.get("text") else "")
                                      for i in s.get("items", [])])[:6]
        slide = self._new()
        self.title(slide, s["title"] or "Ключевые выводы", s.get("subtitle", ""))
        step = (BODY_BOTTOM - BODY_TOP) / max(1, len(items))
        for index, item in enumerate(items):
            y = BODY_TOP + index * step
            badge = slide.shapes.add_shape(MSO_SHAPE.OVAL, Inches(M), Inches(y + 0.05), Inches(0.55), Inches(0.55))
            self._fill(badge, self.t.accent if index % 2 == 0 else self.t.accent2)
            badge.text_frame.text = str(index + 1)
            run = badge.text_frame.paragraphs[0].runs[0]
            run.font.size, run.font.bold, run.font.color.rgb = Pt(16), True, _rgb("FFFFFF")
            badge.text_frame.paragraphs[0].alignment = PP_ALIGN.CENTER
            self.text(slide, item, M + 0.8, y, W - 2 * M - 0.8, step - 0.1, 20, self.t.text, low=12,
                      anchor=MSO_ANCHOR.MIDDLE if step < 1.2 else MSO_ANCHOR.TOP)
        self.notes(slide, s.get("notes", ""))
        self.footer(slide)

    def slide_sources(self, s: dict[str, Any]) -> None:
        items = list(s.get("bullets") or [])
        first = True
        while items or first:
            slide = self._new()
            self.title(slide, (s["title"] or "Источники") + ("" if first else " (продолжение)"))
            items = self.bullets(slide, items, M, BODY_TOP, W - 2 * M, BODY_BOTTOM - BODY_TOP, base=14, low=11,
                                 color=self.t.muted, marker="–")
            self.footer(slide)
            first = False

    def slide_closing(self, s: dict[str, Any]) -> None:
        slide = self._new(self.t.accent)
        self.text(slide, s["title"] or "Спасибо за внимание", M, 2.6, W - 2 * M, 1.4, 44, "FFFFFF", bold=True,
                  align=PP_ALIGN.CENTER, low=24, anchor=MSO_ANCHOR.MIDDLE)
        if s.get("subtitle") or s.get("text"):
            self.text(slide, s.get("subtitle") or s["text"], M, 4.1, W - 2 * M, 1.0, 20, "FFFFFF",
                      align=PP_ALIGN.CENTER, low=13)
        self.notes(slide, s.get("notes", ""))

    def build(self) -> None:
        slides = list(self.spec["slides"])
        if slides and slides[0]["layout"] != "title":
            slides.insert(0, {"layout": "title", "title": self.spec["title"], "subtitle": self.spec["subtitle"],
                              "bullets": [], "text": "", "notes": ""})
        refs = self.spec.get("references") or []
        if refs and not any(s["layout"] == "sources" for s in slides):
            from assistant.studio.convert import _ref

            slides.append({"layout": "sources", "title": "Источники", "bullets": [_ref(i, r) for i, r
                                                                                  in enumerate(refs, 1)]})
        for s in slides:
            layout = s["layout"]
            handler = getattr(self, f"slide_{layout}", None)
            if layout in ("chart",) and not s.get("chart") or layout == "table" and not s.get("table"):
                handler = self.slide_bullets
            if layout == "image" and not s.get("image"):
                handler = self.slide_bullets
            (handler or self.slide_bullets)(s)


def build(spec: dict[str, Any], out: Path, t: Theme, images: Images) -> dict[str, Any]:
    deck = Deck(spec, t, images)
    deck.build()
    deck.prs.save(str(out))
    return {"slides": deck.number, "warnings": deck.warnings}
