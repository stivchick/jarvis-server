"""Word (DOCX) через python-docx: титульный лист, содержание, заголовки, списки, таблицы, рисунки, колонтитулы,
нумерация страниц, источники со ссылками. Редактирование чужого DOCX — только копией (edit_copy)."""

import io
from datetime import date
from pathlib import Path
from typing import Any, Callable

from docx import Document
from docx.enum.section import WD_ORIENT
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_BREAK
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Mm, Pt, RGBColor

from assistant.studio import charts
from assistant.studio.convert import runs
from assistant.studio.themes import Theme

PAGE_MM = {"A4": (210, 297), "A5": (148, 210), "A3": (297, 420), "Letter": (216, 279), "Legal": (216, 356)}
Images = Callable[[dict[str, Any]], bytes | None]


def _color(value: str) -> RGBColor:
    return RGBColor.from_string(value.upper())


def _field(paragraph: Any, instruction: str, placeholder: str = "") -> None:
    """Поле Word (PAGE, TOC): значение Word считает сам при открытии."""
    run = paragraph.add_run()
    begin = OxmlElement("w:fldChar")
    begin.set(qn("w:fldCharType"), "begin")
    text = OxmlElement("w:instrText")
    text.set(qn("xml:space"), "preserve")
    text.text = instruction
    separate = OxmlElement("w:fldChar")
    separate.set(qn("w:fldCharType"), "separate")
    run._r.append(begin)
    run._r.append(text)
    run._r.append(separate)
    if placeholder:
        paragraph.add_run(placeholder)
    end_run = paragraph.add_run()
    end = OxmlElement("w:fldChar")
    end.set(qn("w:fldCharType"), "end")
    end_run._r.append(end)


def _hyperlink(paragraph: Any, url: str, label: str, color: str) -> None:
    part = paragraph.part
    rel = part.relate_to(url, "http://schemas.openxmlformats.org/officeDocument/2006/relationships/hyperlink",
                         is_external=True)
    link = OxmlElement("w:hyperlink")
    link.set(qn("r:id"), rel)
    run = OxmlElement("w:r")
    props = OxmlElement("w:rPr")
    tint = OxmlElement("w:color")
    tint.set(qn("w:val"), color)
    under = OxmlElement("w:u")
    under.set(qn("w:val"), "single")
    props.append(tint)
    props.append(under)
    run.append(props)
    node = OxmlElement("w:t")
    node.text = label
    node.set(qn("xml:space"), "preserve")
    run.append(node)
    link.append(run)
    paragraph._p.append(link)


def _shade(cell: Any, fill: str) -> None:
    props = cell._tc.get_or_add_tcPr()
    shading = OxmlElement("w:shd")
    shading.set(qn("w:val"), "clear")
    shading.set(qn("w:color"), "auto")
    shading.set(qn("w:fill"), fill)
    props.append(shading)


def _styles(doc: Any, t: Theme) -> None:
    normal = doc.styles["Normal"]
    normal.font.name = t.body_font
    normal.font.size = Pt(t.doc_size)
    normal.element.rPr.rFonts.set(qn("w:eastAsia"), t.body_font)
    normal.paragraph_format.line_spacing = t.doc_spacing
    normal.paragraph_format.space_after = Pt(6)
    accent = t.accent if not t.dark else "1F2937"
    for level, size in ((1, t.doc_size + 7), (2, t.doc_size + 3), (3, t.doc_size + 1)):
        style = doc.styles[f"Heading {level}"]
        style.font.name = t.heading_font
        style.font.size = Pt(size)
        style.font.bold = True
        style.font.color.rgb = _color(accent if level < 3 else "374151")
        style.element.rPr.rFonts.set(qn("w:eastAsia"), t.heading_font)
        style.paragraph_format.space_before = Pt(14 if level == 1 else 10)
        style.paragraph_format.space_after = Pt(6)
        style.paragraph_format.keep_with_next = True
    caption = doc.styles["Caption"]
    caption.font.size = Pt(max(9, t.doc_size - 2))
    caption.font.italic = True
    caption.font.color.rgb = _color("555555")


def _paragraph(doc: Any, value: str, style: str | None = None) -> Any:
    paragraph = doc.add_paragraph(style=style)
    for part, bold in runs(value):
        run = paragraph.add_run(part)
        run.bold = bold or None
    return paragraph


def _table(doc: Any, block: dict[str, Any], t: Theme, number: int) -> None:
    columns, rows = block["columns"], block["rows"]
    table = doc.add_table(rows=1, cols=len(columns))
    table.style = "Table Grid"
    table.alignment = WD_TABLE_ALIGNMENT.CENTER
    for cell, title in zip(table.rows[0].cells, columns):
        cell.text = ""
        run = cell.paragraphs[0].add_run(title)
        run.bold = True
        run.font.color.rgb = _color("FFFFFF")
        _shade(cell, t.accent if not t.dark else "1F2937")
    for index, row in enumerate(rows):
        cells = table.add_row().cells
        for cell, value in zip(cells, row):
            cell.text = value
            if index % 2:
                _shade(cell, t.surface if not t.dark else "F3F4F6")
    size = Pt(max(8, t.doc_size - 2))
    for row in table.rows:
        for cell in row.cells:
            for paragraph in cell.paragraphs:
                paragraph.paragraph_format.line_spacing = 1.0
                paragraph.paragraph_format.space_after = Pt(2)
                for run in paragraph.runs:
                    run.font.size = size
    # Шапка повторяется на каждой странице длинной таблицы.
    header = table.rows[0]._tr.get_or_add_trPr()
    repeat = OxmlElement("w:tblHeader")
    repeat.set(qn("w:val"), "true")
    header.append(repeat)
    if block.get("caption"):
        doc.add_paragraph(f"Таблица {number} — {block['caption']}", style="Caption")


def _picture(doc: Any, data: bytes, width_mm: float, caption: str, number: int, source: str = "") -> None:
    from PIL import Image

    with Image.open(io.BytesIO(data)) as picture:
        ratio = picture.height / max(1, picture.width)
    width = min(width_mm, 160 / max(ratio, 0.01))  # высокие картинки не длиннее ~16 см
    doc.add_picture(io.BytesIO(data), width=Mm(width))
    doc.paragraphs[-1].alignment = WD_ALIGN_PARAGRAPH.CENTER
    label = f"Рисунок {number}" + (f" — {caption}" if caption else "") + (f". Источник: {source}" if source else "")
    doc.add_paragraph(label, style="Caption").alignment = WD_ALIGN_PARAGRAPH.CENTER


def build(spec: dict[str, Any], out: Path, t: Theme, images: Images) -> dict[str, Any]:
    """Собирает DOCX. Возвращает сведения для проверки: заголовки, таблицы, рисунки, предупреждения."""
    doc = Document()
    _styles(doc, t)
    page = spec["page"]
    width_mm, height_mm = PAGE_MM.get(page["size"], PAGE_MM["A4"])
    section = doc.sections[0]
    if page["orientation"] == "landscape":
        width_mm, height_mm = height_mm, width_mm
        section.orientation = WD_ORIENT.LANDSCAPE
    section.page_width, section.page_height = Mm(width_mm), Mm(height_mm)
    margin = page["margins_mm"]
    section.left_margin = Mm(margin + (10 if spec["style"] == "academic" else 0))  # поле под подшивку
    section.right_margin = section.top_margin = section.bottom_margin = Mm(margin)
    text_width = width_mm - margin * 2 - (10 if spec["style"] == "academic" else 0)
    props = doc.core_properties
    props.title, props.author = spec["title"], spec["author"] or "Jarvis Studio"
    if spec.get("language") == "en":
        props.language = "en-US"
    warnings: list[str] = []
    if spec["title_page"]:
        for _ in range(6):
            doc.add_paragraph()
        title = doc.add_paragraph()
        title.alignment = WD_ALIGN_PARAGRAPH.CENTER
        run = title.add_run(spec["title"])
        run.bold, run.font.size = True, Pt(26)
        run.font.color.rgb = _color(t.accent if not t.dark else "111827")
        if spec["subtitle"]:
            sub = doc.add_paragraph(spec["subtitle"])
            sub.alignment = WD_ALIGN_PARAGRAPH.CENTER
            sub.runs[0].font.size = Pt(15)
        for _ in range(10):
            doc.add_paragraph()
        for line in (spec["author"], spec["date"] or date.today().strftime("%Y")):
            if line:
                doc.add_paragraph(line).alignment = WD_ALIGN_PARAGRAPH.CENTER
        doc.add_paragraph().add_run().add_break(WD_BREAK.PAGE)
        section.different_first_page_header_footer = True
    elif spec["title"]:
        doc.add_heading(spec["title"], level=0).runs[0].font.color.rgb = _color(t.accent if not t.dark else "111827")
        if spec["subtitle"]:
            _paragraph(doc, spec["subtitle"]).runs[0].italic = True
    if spec["toc"]:
        doc.add_paragraph("Содержание" if spec["language"] != "en" else "Contents", style="Heading 1")
        _field(doc.add_paragraph(), 'TOC \\o "1-3" \\h \\z \\u',
               "Содержание обновится при открытии в Word (или F9).")
        doc.add_paragraph().add_run().add_break(WD_BREAK.PAGE)
        settings = doc.settings.element  # Word предложит обновить поля при открытии
        update = OxmlElement("w:updateFields")
        update.set(qn("w:val"), "true")
        settings.append(update)
    figures = tables = 0
    headings: list[str] = []
    for block in spec["blocks"]:
        kind = block["type"]
        if kind == "heading":
            doc.add_heading(block["text"], level=block["level"])
            headings.append(block["text"])
        elif kind == "paragraph":
            _paragraph(doc, block["text"]).alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
        elif kind == "bullets":
            for item in block["items"]:
                _paragraph(doc, item, "List Bullet")
        elif kind == "numbered":
            for item in block["items"]:
                _paragraph(doc, item, "List Number")
        elif kind == "quote":
            paragraph = _paragraph(doc, block["text"], "Quote")
            if block.get("author"):
                doc.add_paragraph(f"— {block['author']}").alignment = WD_ALIGN_PARAGRAPH.RIGHT
            del paragraph
        elif kind == "note":
            box = doc.add_table(rows=1, cols=1)
            cell = box.rows[0].cells[0]
            _shade(cell, t.surface if not t.dark else "F3F4F6")
            cell.text = ""
            if block.get("title"):
                cell.paragraphs[0].add_run(block["title"]).bold = True
                cell.add_paragraph(block["text"])
            else:
                cell.paragraphs[0].add_run(block["text"])
            doc.add_paragraph()
        elif kind == "table":
            tables += 1
            _table(doc, block, t, tables)
        elif kind in ("chart", "diagram"):
            figures += 1
            data = (charts.render_chart(block["chart"], t) if kind == "chart"
                    else charts.render_diagram(block["diagram"], t))
            caption = block.get("caption") or (block.get(kind) or {}).get("title", "")
            _picture(doc, data, min(165, text_width), caption, figures)
        elif kind == "image":
            data = images(block)
            if data is None:
                warnings.append(f"Изображение «{block.get('caption') or block.get('path')}» недоступно — пропущено.")
                continue
            figures += 1
            _picture(doc, data, min(150, text_width), block.get("caption", ""), figures, block.get("source", ""))
        elif kind == "page_break":
            doc.add_paragraph().add_run().add_break(WD_BREAK.PAGE)
    if spec["references"]:
        doc.add_heading("Список источников" if spec["language"] != "en" else "References", level=1)
        headings.append("Список источников")
        for number, ref in enumerate(spec["references"], 1):
            paragraph = doc.add_paragraph()
            paragraph.paragraph_format.left_indent = Mm(8)
            paragraph.paragraph_format.first_line_indent = Mm(-8)
            parts = [p for p in (ref["author"], ref["title"], ref["publisher"], ref["date"]) if p]
            paragraph.add_run(f"[{ref.get('n') or number}] " + ". ".join(parts) + ".")
            if ref["note"]:
                paragraph.add_run(f" {ref['note']}.").italic = True
            if ref["url"]:
                paragraph.add_run(" ")
                _hyperlink(paragraph, ref["url"], ref["url"], t.accent2 if not t.dark else "2563EB")
    # Колонтитулы и номера страниц.
    if spec["header"]:
        header = section.header.paragraphs[0]
        header.text = spec["header"]
        header.alignment = WD_ALIGN_PARAGRAPH.RIGHT
        header.runs[0].font.size = Pt(9)
        header.runs[0].font.color.rgb = _color("6B7280")
    footer = section.footer.paragraphs[0]
    footer.alignment = WD_ALIGN_PARAGRAPH.CENTER
    if spec["footer"]:
        footer.add_run(spec["footer"] + ("   ·   " if spec["page_numbers"] else "")).font.size = Pt(9)
    if spec["page_numbers"]:
        _field(footer, "PAGE", "1")
    doc.save(str(out))
    return {"headings": headings, "tables": tables, "figures": figures, "warnings": warnings}


def edit_copy(source: Path, out: Path, replacements: list[dict[str, str]], append: list[dict[str, Any]],
              t: Theme, images: Images) -> dict[str, Any]:
    """Правка существующего DOCX в копии: замена текста в абзацах и ячейках, дописывание блоков в конец.
    Замена внутри одного фрагмента сохраняет его оформление; разорванный на фрагменты текст заменяется целиком в
    абзаце с оформлением первого фрагмента. Сложная вёрстка (колонки, надписи) может не найтись."""
    doc = Document(str(source))
    replaced = 0

    def paragraphs():
        yield from doc.paragraphs
        for table in doc.tables:
            for row in table.rows:
                for cell in row.cells:
                    yield from cell.paragraphs
        for section in doc.sections:
            yield from section.header.paragraphs
            yield from section.footer.paragraphs

    for item in replacements:
        old, new = item.get("find", ""), item.get("replace", "")
        if not old:
            continue
        for paragraph in paragraphs():
            if old not in paragraph.text:
                continue
            done = False
            for run in paragraph.runs:
                if old in run.text:
                    run.text = run.text.replace(old, new)
                    replaced += 1
                    done = True
            if not done and paragraph.runs:
                full = paragraph.text.replace(old, new)
                paragraph.runs[0].text = full
                for run in paragraph.runs[1:]:
                    run.text = ""
                replaced += 1
    figures = 0
    for block in append:
        kind = block["type"]
        if kind == "heading":
            doc.add_heading(block["text"], level=block["level"])
        elif kind == "paragraph":
            _paragraph(doc, block["text"])
        elif kind in ("bullets", "numbered"):
            for line in block["items"]:
                _paragraph(doc, line, "List Bullet" if kind == "bullets" else "List Number")
        elif kind == "table":
            _table(doc, block, t, len(doc.tables) + 1)
        elif kind in ("chart", "diagram"):
            figures += 1
            data = (charts.render_chart(block["chart"], t) if kind == "chart"
                    else charts.render_diagram(block["diagram"], t))
            _picture(doc, data, 160, block.get("caption", ""), figures)
        elif kind == "image" and (data := images(block)) is not None:
            figures += 1
            _picture(doc, data, 150, block.get("caption", ""), figures, block.get("source", ""))
    doc.save(str(out))
    return {"replaced": replaced, "appended": len(append)}
