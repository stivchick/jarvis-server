"""PDF: создание через ReportLab (кириллица — шрифтами Windows или DejaVu из matplotlib) и простые операции над
существующими PDF через pypdf: объединение, разделение, извлечение и порядок страниц, текст, дописывание страниц.
Полного редактирования чужой вёрстки нет и не обещается."""

import io
import os
from datetime import date
from pathlib import Path
from typing import Any, Callable
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_JUSTIFY
from reportlab.lib.pagesizes import A3, A4, A5, LEGAL, LETTER, landscape
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (Image, KeepTogether, ListFlowable, ListItem, PageBreak, Paragraph, SimpleDocTemplate,
                                Spacer, Table, TableStyle)
from reportlab.platypus.tableofcontents import TableOfContents

from assistant.errors import ToolError
from assistant.studio import charts
from assistant.studio.convert import INLINE
from assistant.studio.themes import Theme

SIZES = {"A4": A4, "A5": A5, "A3": A3, "Letter": LETTER, "Legal": LEGAL}
Images = Callable[[dict[str, Any]], bytes | None]
MAX_PAGES_OUT = 2000
_fonts: dict[str, tuple[str, str, str]] = {}


def _font_files(serif: bool) -> list[tuple[str, str, str]]:
    windows = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
    import matplotlib

    dejavu = Path(matplotlib.__file__).parent / "mpl-data" / "fonts" / "ttf"
    sets = [(windows / "times.ttf", windows / "timesbd.ttf", windows / "timesi.ttf")] if serif else []
    sets += [(windows / "arial.ttf", windows / "arialbd.ttf", windows / "ariali.ttf"),
             (dejavu / "DejaVuSans.ttf", dejavu / "DejaVuSans-Bold.ttf", dejavu / "DejaVuSans-Oblique.ttf")]
    return [tuple(str(p) for p in group) for group in sets if all(p.is_file() for p in group)]


def fonts(serif: bool = False) -> tuple[str, str, str]:
    """Имена зарегистрированных шрифтов (обычный, жирный, курсив) с кириллицей."""
    key = "serif" if serif else "sans"
    if key in _fonts:
        return _fonts[key]
    for regular, bold, italic in _font_files(serif):
        base = Path(regular).stem
        names = (f"J-{base}", f"J-{base}-B", f"J-{base}-I")
        try:
            for name, path in zip(names, (regular, bold, italic)):
                if name not in pdfmetrics.getRegisteredFontNames():
                    pdfmetrics.registerFont(TTFont(name, path))
            pdfmetrics.registerFontFamily(names[0], normal=names[0], bold=names[1], italic=names[2],
                                          boldItalic=names[1])
        except Exception:
            continue
        _fonts[key] = names
        return names
    raise ToolError("Не найден шрифт с кириллицей для PDF (Arial или DejaVu).")


def _markup(value: str) -> str:
    out, position = [], 0
    for match in INLINE.finditer(value):
        out.append(escape(value[position:match.start()]))
        out.append(f"<b>{escape(match.group(1))}</b>")
        position = match.end()
    out.append(escape(value[position:]))
    return "".join(out).replace("\n", "<br/>")


class _Doc(SimpleDocTemplate):
    def afterFlowable(self, flowable: Any) -> None:  # заголовки — в содержание и закладки
        level = getattr(flowable, "_toc_level", None)
        if level is not None:
            text = flowable.getPlainText()
            key = f"h{id(flowable)}"
            self.canv.bookmarkPage(key)
            self.canv.addOutlineEntry(text, key, level=level, closed=level > 0)
            self.notify("TOCEntry", (level, text, self.page, key))


def build(spec: dict[str, Any], out: Path, t: Theme, images: Images) -> dict[str, Any]:
    regular, bold, italic = fonts(serif=spec["style"] == "academic")
    page = SIZES.get(spec["page"]["size"], A4)
    if spec["page"]["orientation"] == "landscape":
        page = landscape(page)
    margin = spec["page"]["margins_mm"] * mm
    accent = colors.HexColor("#" + (t.accent if not t.dark else "1F2937"))
    surface = colors.HexColor("#" + (t.surface if not t.dark else "F3F4F6"))
    size = max(10, t.doc_size - 1)
    body = ParagraphStyle("body", fontName=regular, fontSize=size, leading=size * 1.45, alignment=TA_JUSTIFY,
                          spaceAfter=size * 0.6)
    styles = {
        1: ParagraphStyle("h1", fontName=bold, fontSize=size + 7, leading=(size + 7) * 1.25, textColor=accent,
                          spaceBefore=14, spaceAfter=8),
        2: ParagraphStyle("h2", fontName=bold, fontSize=size + 3, leading=(size + 3) * 1.3, textColor=accent,
                          spaceBefore=10, spaceAfter=6),
        3: ParagraphStyle("h3", fontName=bold, fontSize=size + 1, leading=(size + 1) * 1.3,
                          textColor=colors.HexColor("#374151"), spaceBefore=8, spaceAfter=4),
    }
    caption = ParagraphStyle("caption", fontName=italic, fontSize=size - 2, leading=(size - 2) * 1.3,
                             alignment=TA_CENTER, textColor=colors.HexColor("#555555"), spaceAfter=10)
    cell = ParagraphStyle("cell", fontName=regular, fontSize=size - 2, leading=(size - 2) * 1.25)
    head = ParagraphStyle("head", parent=cell, fontName=bold, textColor=colors.white)
    width = page[0] - 2 * margin
    story: list[Any] = []
    warnings: list[str] = []

    def heading(text: str, level: int) -> None:
        paragraph = Paragraph(_markup(text), styles[level])
        paragraph._toc_level = level - 1
        story.append(paragraph)

    if spec["title_page"]:
        story += [Spacer(1, page[1] * 0.25),
                  Paragraph(_markup(spec["title"]), ParagraphStyle("title", fontName=bold, fontSize=28, leading=34,
                                                                   alignment=TA_CENTER, textColor=accent))]
        if spec["subtitle"]:
            story += [Spacer(1, 12), Paragraph(_markup(spec["subtitle"]),
                                               ParagraphStyle("sub", parent=body, fontSize=15, leading=20,
                                                              alignment=TA_CENTER))]
        story.append(Spacer(1, page[1] * 0.3))
        for line in (spec["author"], spec["date"] or date.today().strftime("%Y")):
            if line:
                story.append(Paragraph(_markup(line), ParagraphStyle("meta", parent=body, alignment=TA_CENTER)))
        story.append(PageBreak())
    else:
        story += [Paragraph(_markup(spec["title"]), ParagraphStyle("title", fontName=bold, fontSize=22, leading=28,
                                                                   textColor=accent, spaceAfter=6))]
        if spec["subtitle"]:
            story.append(Paragraph(_markup(spec["subtitle"]), ParagraphStyle("sub", parent=body, fontName=italic)))
        story.append(Spacer(1, 8))
    if spec["toc"]:
        toc = TableOfContents()
        toc.levelStyles = [ParagraphStyle("t1", fontName=regular, fontSize=size, leading=size * 1.5),
                           ParagraphStyle("t2", fontName=regular, fontSize=size - 1, leading=size * 1.4,
                                          leftIndent=14),
                           ParagraphStyle("t3", fontName=regular, fontSize=size - 1, leading=size * 1.4,
                                          leftIndent=28)]
        story += [Paragraph("Содержание" if spec["language"] != "en" else "Contents", styles[1]), toc, PageBreak()]
    figures = tables = 0

    def picture(data: bytes, text: str) -> None:
        nonlocal figures
        from PIL import Image as Pil

        with Pil.open(io.BytesIO(data)) as img:
            ratio = img.height / max(1, img.width)
        w = min(width, 170 * mm)
        h = w * ratio
        if h > page[1] * 0.55:
            h = page[1] * 0.55
            w = h / ratio
        figures += 1
        label = f"Рисунок {figures}" + (f" — {text}" if text else "")
        story.append(KeepTogether([Image(io.BytesIO(data), width=w, height=h), Spacer(1, 4),
                                   Paragraph(_markup(label), caption)]))

    for block in spec["blocks"]:
        kind = block["type"]
        if kind == "heading":
            heading(block["text"], block["level"])
        elif kind == "paragraph":
            story.append(Paragraph(_markup(block["text"]), body))
        elif kind in ("bullets", "numbered"):
            story.append(ListFlowable([ListItem(Paragraph(_markup(i), body), leftIndent=14) for i in block["items"]],
                                      bulletType="bullet" if kind == "bullets" else "1", start="•"
                                      if kind == "bullets" else None, leftIndent=14, bulletFontName=regular,
                                      bulletColor=accent))
        elif kind == "quote":
            story.append(Paragraph(f"<i>«{_markup(block['text'])}»</i>" + (f"<br/>— {escape(block['author'])}"
                                                                         if block.get("author") else ""),
                                   ParagraphStyle("quote", parent=body, leftIndent=24, rightIndent=24,
                                                  textColor=colors.HexColor("#374151"))))
        elif kind == "note":
            inner = Paragraph((f"<b>{escape(block['title'])}</b><br/>" if block.get("title") else "")
                              + _markup(block["text"]), body)
            box = Table([[inner]], colWidths=[width])
            box.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), surface),
                                     ("LINEBEFORE", (0, 0), (0, -1), 3, accent),
                                     ("LEFTPADDING", (0, 0), (-1, -1), 10), ("TOPPADDING", (0, 0), (-1, -1), 6),
                                     ("BOTTOMPADDING", (0, 0), (-1, -1), 6)]))
            story += [box, Spacer(1, 8)]
        elif kind == "table":
            tables += 1
            data = [[Paragraph(_markup(c), head) for c in block["columns"]]]
            data += [[Paragraph(_markup(v), cell) for v in row] for row in block["rows"]]
            lengths = [max([len(block["columns"][i])] + [len(r[i]) for r in block["rows"]])
                       for i in range(len(block["columns"]))]
            weights = [min(40, max(5, n)) for n in lengths]
            grid = Table(data, colWidths=[width * w / sum(weights) for w in weights], repeatRows=1)
            grid.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, 0), accent),
                                      ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, surface]),
                                      ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#D1D5DB")),
                                      ("VALIGN", (0, 0), (-1, -1), "TOP")]))
            story.append(grid)
            if block.get("caption"):
                story.append(Paragraph(_markup(f"Таблица {tables} — {block['caption']}"), caption))
            else:
                story.append(Spacer(1, 10))
        elif kind == "chart":
            picture(charts.render_chart(block["chart"], t), block.get("caption") or block["chart"].get("title", ""))
        elif kind == "diagram":
            picture(charts.render_diagram(block["diagram"], t),
                    block.get("caption") or block["diagram"].get("title", ""))
        elif kind == "image":
            data = images(block)
            if data is None:
                warnings.append(f"Изображение «{block.get('caption') or block.get('path')}» недоступно — пропущено.")
                continue
            picture(data, " ".join(x for x in (block.get("caption", ""), f"Источник: {block['source']}"
                                               if block.get("source") else "") if x))
        elif kind == "page_break":
            story.append(PageBreak())
    if spec["references"]:
        heading("Список источников" if spec["language"] != "en" else "References", 1)
        for number, ref in enumerate(spec["references"], 1):
            parts = [escape(p) for p in (ref["author"], ref["title"], ref["publisher"], ref["date"]) if p]
            line = f"[{ref.get('n') or number}] " + ". ".join(parts) + "."
            if ref["note"]:
                line += f" <i>{escape(ref['note'])}.</i>"
            if ref["url"]:
                url = escape(ref["url"])
                line += f' <link href="{url}" color="#{t.accent2 if not t.dark else "2563EB"}">{url}</link>'
            story.append(Paragraph(line, ParagraphStyle("ref", parent=body, alignment=0, leftIndent=18,
                                                        firstLineIndent=-18)))

    def decorate(canvas: Any, doc: Any) -> None:
        canvas.saveState()
        canvas.setFont(regular, 8.5)
        canvas.setFillColor(colors.HexColor("#6B7280"))
        if spec["header"]:
            canvas.drawRightString(page[0] - margin, page[1] - margin * 0.55, spec["header"])
        bottom = margin * 0.5
        footer = spec["footer"]
        if spec["page_numbers"] and not (spec["title_page"] and doc.page == 1):
            footer = (footer + "   ·   " if footer else "") + str(doc.page)
        if footer:
            canvas.drawCentredString(page[0] / 2, bottom, footer)
        canvas.restoreState()

    doc = _Doc(str(out), pagesize=page, leftMargin=margin, rightMargin=margin, topMargin=margin,
               bottomMargin=margin, title=spec["title"], author=spec["author"] or "Jarvis Studio",
               creator="Jarvis Studio")
    if spec["toc"]:
        doc.multiBuild(story, onFirstPage=decorate, onLaterPages=decorate)
    else:
        doc.build(story, onFirstPage=decorate, onLaterPages=decorate)
    return {"figures": figures, "tables": tables, "warnings": warnings}


# ---------- существующие PDF ----------

def pages(spec: str, total: int) -> list[int]:
    """«1-3,5,8-» → номера страниц с нуля. Пусто — все."""
    if not spec.strip():
        return list(range(total))
    out: list[int] = []
    for part in spec.replace(" ", "").split(","):
        if not part:
            continue
        if "-" in part:
            first, _, last = part.partition("-")
            a = int(first) if first else 1
            b = int(last) if last else total
        else:
            a = b = int(part)
        if a < 1 or b > total or a > b:
            raise ToolError(f"Страницы «{part}» нет: в документе {total}.")
        out.extend(range(a - 1, b))
    if len(out) > MAX_PAGES_OUT:
        raise ToolError("Слишком много страниц за раз.")
    return out


def merge(sources: list[Path], out: Path) -> int:
    from pypdf import PdfReader, PdfWriter

    writer = PdfWriter()
    for source in sources:
        reader = PdfReader(str(source))
        if reader.is_encrypted:
            raise ToolError(f"{source.name} защищён паролем.")
        for page in reader.pages:
            writer.add_page(page)
    with out.open("wb") as handle:
        writer.write(handle)
    return len(writer.pages)


def select(source: Path, out: Path, which: str) -> int:
    """Извлечь страницы или задать их порядок («3,1,2»)."""
    from pypdf import PdfReader, PdfWriter

    reader = PdfReader(str(source))
    if reader.is_encrypted:
        raise ToolError(f"{source.name} защищён паролем.")
    writer = PdfWriter()
    for index in pages(which, len(reader.pages)):
        writer.add_page(reader.pages[index])
    with out.open("wb") as handle:
        writer.write(handle)
    return len(writer.pages)


def split(source: Path, folder: Path, stem: str, every: int, name: Callable[[Path, str], Path]) -> list[Path]:
    from pypdf import PdfReader, PdfWriter

    reader = PdfReader(str(source))
    if reader.is_encrypted:
        raise ToolError(f"{source.name} защищён паролем.")
    total = len(reader.pages)
    every = max(1, every)
    if total / every > 200:
        raise ToolError("Слишком много частей: укажите больший размер части.")
    made = []
    for start in range(0, total, every):
        writer = PdfWriter()
        for index in range(start, min(total, start + every)):
            writer.add_page(reader.pages[index])
        target = name(folder, f"{stem} (стр. {start + 1}-{min(total, start + every)}).pdf")
        with target.open("wb") as handle:
            writer.write(handle)
        made.append(target)
    return made


def text(source: Path, which: str = "", limit: int = 20000) -> dict[str, Any]:
    from pypdf import PdfReader

    reader = PdfReader(str(source))
    if reader.is_encrypted:
        raise ToolError(f"{source.name} защищён паролем.")
    chunks = []
    for index in pages(which, len(reader.pages)):
        chunks.append(f"[стр. {index + 1}]\n" + (reader.pages[index].extract_text() or ""))
        if sum(len(c) for c in chunks) > limit:
            break
    return {"pages": len(reader.pages), "text": "\n".join(chunks)[:limit]}


def append(source: Path, extra: Path, out: Path) -> int:
    """Дописать страницы (созданные Studio) в конец копии PDF."""
    return merge([source, extra], out)
