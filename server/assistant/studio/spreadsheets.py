"""Excel (XLSX) через openpyxl и CSV.

Формулы пишутся как формулы (с подстановкой {row}), Excel пересчитывает их при открытии (fullCalcOnLoad). openpyxl —
не вычислитель: значений формул здесь никто не считает, и проверка этого не утверждает."""

import csv
import re
from datetime import date, datetime
from pathlib import Path
from typing import Any

from openpyxl import Workbook
from openpyxl.chart import AreaChart, BarChart, LineChart, PieChart, Reference, ScatterChart, Series
from openpyxl.formatting.rule import CellIsRule, ColorScaleRule, DataBarRule
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from assistant.studio.spec import number
from assistant.studio.themes import Theme, series_colors

CURRENCY = {"₽": '#,##0.00 "₽"', "RUB": '#,##0.00 "₽"', "$": '"$"#,##0.00', "USD": '"$"#,##0.00',
            "€": '#,##0.00 "€"', "EUR": '#,##0.00 "€"', "сом": '#,##0.00 "сом"', "KGS": '#,##0.00 "сом"',
            "₸": '#,##0.00 "₸"', "KZT": '#,##0.00 "₸"', "₩": '"₩"#,##0', "KRW": '"₩"#,##0'}
FORMATS = {"number": "#,##0.00", "integer": "#,##0", "percent": "0.0%", "date": "DD.MM.YYYY"}
DATE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})$|^(\d{2})\.(\d{2})\.(\d{4})$")
THIN = Side(style="thin", color="D1D5DB")


def _value(raw: Any, kind: str, row: int) -> Any:
    if isinstance(raw, str) and raw.startswith("="):
        return raw.replace("{row}", str(row))
    if kind in ("number", "integer", "money", "percent") and isinstance(raw, str) and raw.strip():
        value = number(raw)
        if value is not None:
            if kind == "percent" and raw.strip().endswith("%"):
                value /= 100
            return int(value) if kind == "integer" and value.is_integer() else value
    if kind == "date" and isinstance(raw, str):
        match = DATE.match(raw.strip())
        if match:
            y, m, d = (match.group(1), match.group(2), match.group(3)) if match.group(1) else \
                (match.group(6), match.group(5), match.group(4))
            try:
                return date(int(y), int(m), int(d))
            except ValueError:
                return raw
    return raw if raw != "" else None


def build(spec: dict[str, Any], out: Path, t: Theme) -> dict[str, Any]:
    wb = Workbook()
    wb.remove(wb.active)
    wb.properties.title, wb.properties.creator = spec["title"], spec["author"] or "Jarvis Studio"
    header_fill = PatternFill("solid", fgColor=t.accent if not t.dark else "1F2937")
    band = PatternFill("solid", fgColor=t.surface if not t.dark else "F3F4F6")
    formulas = 0
    info = []
    for sheet in spec["sheets"]:
        ws = wb.create_sheet(sheet["name"])
        columns = sheet["columns"]
        first = 1
        if sheet["title"]:
            ws.cell(row=1, column=1, value=sheet["title"]).font = Font(size=14, bold=True, color=t.accent
                                                                        if not t.dark else "111827")
            first = 3
        head = first
        for c, col in enumerate(columns, 1):
            cell = ws.cell(row=head, column=c, value=col["title"])
            cell.font = Font(bold=True, color="FFFFFF")
            cell.fill = header_fill
            cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
            cell.border = Border(bottom=THIN)
        start = head + 1
        for index, row in enumerate(sheet["rows"]):
            r = start + index
            for c, col in enumerate(columns, 1):
                raw = row[c - 1] if c - 1 < len(row) else ""
                if raw in ("", None) and col.get("formula"):  # формула столбца — в каждой строке данных
                    raw = col["formula"]
                value = _value(raw, col["type"], r)
                cell = ws.cell(row=r, column=c, value=value)
                if isinstance(value, str) and value.startswith("="):
                    formulas += 1
                if col["type"] == "money":
                    cell.number_format = CURRENCY.get(col["currency"], CURRENCY["₽"])
                elif col["type"] in FORMATS:
                    cell.number_format = FORMATS[col["type"]]
                if index % 2:
                    cell.fill = band
                cell.border = Border(bottom=THIN)
                if col["type"] == "text":
                    cell.alignment = Alignment(wrap_text=True, vertical="top")
        end = start + max(0, len(sheet["rows"]) - 1)
        totals = sheet.get("totals")
        if totals and sheet["rows"]:
            r = end + 1
            label = ws.cell(row=r, column=1, value=totals["label"])
            label.font = Font(bold=True)
            wanted = totals["columns"] or [c["title"] for c in columns if c["type"] in ("number", "integer",
                                                                                        "money")]
            for c, col in enumerate(columns, 1):
                if col["title"] in wanted and c > 1:
                    letter = get_column_letter(c)
                    cell = ws.cell(row=r, column=c, value=f"={totals['func']}({letter}{start}:{letter}{end})")
                    cell.font = Font(bold=True)
                    cell.number_format = (CURRENCY.get(col["currency"], CURRENCY["₽"]) if col["type"] == "money"
                                          else FORMATS.get(col["type"], "General"))
                    formulas += 1
                ws.cell(row=r, column=c).border = Border(top=Side(style="medium", color=t.accent))
        for c, col in enumerate(columns, 1):
            letter = get_column_letter(c)
            longest = max([len(str(col["title"]))] + [len(str(row[c - 1])) for row in sheet["rows"]
                                                       if c - 1 < len(row) and not str(row[c - 1]).startswith("=")])
            ws.column_dimensions[letter].width = col["width"] or max(10, min(50, longest + 3))
        last = get_column_letter(len(columns))
        if sheet["freeze"]:
            ws.freeze_panes = ws.cell(row=start, column=1)
        if sheet["filter"] and sheet["rows"]:
            ws.auto_filter.ref = f"A{head}:{last}{end}"
        for rule in sheet["conditional"]:
            index = next((i for i, c in enumerate(columns, 1) if c["title"] == rule["column"]), 0)
            if not index or not sheet["rows"]:
                continue
            area = f"{get_column_letter(index)}{start}:{get_column_letter(index)}{end}"
            kind = rule["rule"]
            if kind == "negative_red":
                ws.conditional_formatting.add(area, CellIsRule(operator="lessThan", formula=["0"],
                                                               font=Font(color="DC2626", bold=True)))
            elif kind == "positive_green":
                ws.conditional_formatting.add(area, CellIsRule(operator="greaterThan", formula=["0"],
                                                               font=Font(color="15803D")))
            elif kind == "color_scale":
                ws.conditional_formatting.add(area, ColorScaleRule(start_type="min", start_color="FEE2E2",
                                                                   mid_type="percentile", mid_value=50,
                                                                   mid_color="FEF9C3", end_type="max",
                                                                   end_color="DCFCE7"))
            elif kind == "data_bar":
                ws.conditional_formatting.add(area, DataBarRule(start_type="min", end_type="max",
                                                                color=t.accent))
            elif kind in ("over_value", "under_value"):
                ws.conditional_formatting.add(area, CellIsRule(
                    operator="greaterThan" if kind == "over_value" else "lessThan", formula=[str(rule["value"])],
                    fill=PatternFill("solid", fgColor="FEF3C7")))
        if sheet.get("chart") and sheet["rows"]:
            _chart(ws, sheet, columns, head, start, end, t)
        if sheet["notes"]:
            ws.cell(row=end + 3, column=1, value=sheet["notes"]).font = Font(italic=True, color="6B7280")
        info.append({"name": sheet["name"], "rows": len(sheet["rows"]), "columns": len(columns)})
    wb.calculation.fullCalcOnLoad = True  # Excel пересчитает формулы при открытии
    wb.save(str(out))
    return {"sheets": info, "formulas": formulas, "warnings": []}


def _chart(ws: Any, sheet: dict[str, Any], columns: list[dict[str, Any]], head: int, start: int, end: int,
           t: Theme) -> None:
    graph = sheet["chart"]
    titles = [c["title"] for c in columns]
    cat_index = titles.index(graph["categories_column"]) + 1 if graph["categories_column"] in titles else 1
    values = [titles.index(v) + 1 for v in graph["value_columns"] if v in titles] or \
        [i for i, c in enumerate(columns, 1) if c["type"] in ("number", "integer", "money", "percent") and
         i != cat_index][:3]
    if not values:
        return
    kind = graph["type"]
    chart = {"bar": BarChart, "column": BarChart, "line": LineChart, "pie": PieChart, "area": AreaChart,
             "scatter": ScatterChart}[kind]()
    if kind == "bar":
        chart.type = "bar"
    elif kind == "column":
        chart.type = "col"
    chart.title = graph["title"] or sheet["name"]
    categories = Reference(ws, min_col=cat_index, min_row=start, max_row=end)
    colors = series_colors(t, len(values))
    if kind == "scatter":
        for index, col in enumerate(values):
            data = Reference(ws, min_col=col, min_row=head, max_row=end)
            series = Series(data, Reference(ws, min_col=cat_index, min_row=start, max_row=end), title_from_data=True)
            series.marker.symbol = "circle"
            chart.series.append(series)
    else:
        for col in (values[:1] if kind == "pie" else values):
            chart.add_data(Reference(ws, min_col=col, min_row=head, max_row=end), titles_from_data=True)
        chart.set_categories(categories)
        if kind != "pie":
            for series, color in zip(chart.series, colors):
                series.graphicalProperties.solidFill = color
                series.graphicalProperties.line.solidFill = color
    if kind != "pie":
        chart.x_axis.title = graph["x_title"] or None
        chart.y_axis.title = graph["y_title"] or None
    chart.height, chart.width = 8, 16
    ws.add_chart(chart, f"{get_column_letter(len(columns) + 2)}{head}")


def build_csv(spec: dict[str, Any], out: Path) -> dict[str, Any]:
    """CSV — первый лист. Для русского — «;» и BOM (так Excel открывает по столбцам). Формулы в CSV не работают:
    пишется текст формулы с апострофом, и любые значения, начинающиеся с = + - @, — тоже (защита от внедрения)."""
    sheet = spec["sheets"][0]
    delimiter = ";" if spec["language"] != "en" else ","
    with out.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle, delimiter=delimiter)
        writer.writerow([c["title"] for c in sheet["columns"]])
        for row in sheet["rows"]:
            cells = []
            for value in row:
                value = "" if value is None else value
                if isinstance(value, (int, float)):
                    cells.append(f"{value:g}".replace(".", "," if delimiter == ";" else "."))
                else:
                    value = str(value)
                    cells.append("'" + value if value[:1] in ("=", "+", "-", "@") and number(value) is None
                                 else value)
            writer.writerow(cells)
    warnings = ["В CSV формулы и оформление не сохраняются: остальные листы — только в XLSX."] \
        if len(spec["sheets"]) > 1 or any(str(v).startswith("=") for r in sheet["rows"] for v in r) else []
    return {"rows": len(sheet["rows"]), "warnings": warnings}


def stamp() -> str:
    return datetime.now().strftime("%d.%m.%Y %H:%M")
