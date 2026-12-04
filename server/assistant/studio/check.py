"""Проверка готового файла: открывается ли он библиотекой формата и есть ли в нём то, что заказано.

Это проверка структуры, а не внешнего вида: «проверено» здесь значит «файл читается, разделы, слайды, листы, формулы и
страницы на месте». Визуально файл смотрит пользователь (или предпросмотр LibreOffice, если он установлен)."""

import csv
from pathlib import Path
from typing import Any

from pptx.util import Emu


def check(path: Path, fmt: str, spec: dict[str, Any], built: dict[str, Any]) -> dict[str, Any]:
    problems: list[str] = list(built.get("warnings", []))
    count = 0
    try:
        if fmt == "docx":
            from docx import Document

            doc = Document(str(path))
            styles = [p.style.name for p in doc.paragraphs]
            found = [p.text for p, s in zip(doc.paragraphs, styles) if s.startswith("Heading")]
            missing = [h for h in built.get("headings", []) if h not in found]
            if missing:
                problems.append("Нет разделов: " + "; ".join(missing[:5]))
            if len(doc.tables) < built.get("tables", 0):
                problems.append("Не все таблицы на месте.")
            count = max(1, len(found))
        elif fmt == "pptx":
            from pptx import Presentation

            prs = Presentation(str(path))
            width, height = prs.slide_width, prs.slide_height
            count = len(prs.slides)
            if count != built.get("slides", count):
                problems.append(f"Слайдов {count}, а собрано {built.get('slides')}.")
            for number, slide in enumerate(prs.slides, 1):
                visible = 0
                for shape in slide.shapes:
                    if shape.left is None:
                        continue
                    if (shape.left < 0 or shape.top < 0 or shape.left + shape.width > width + Emu(9144)
                            or shape.top + shape.height > height + Emu(9144)):
                        problems.append(f"Слайд {number}: элемент выходит за край.")
                    if shape.has_text_frame and shape.text_frame.text.strip() or not shape.has_text_frame:
                        visible += 1
                if visible == 0:
                    problems.append(f"Слайд {number} пустой.")
        elif fmt == "xlsx":
            from openpyxl import load_workbook

            wb = load_workbook(str(path))
            names = [s["name"] for s in spec["sheets"]]
            if wb.sheetnames != names:
                problems.append("Листы не совпадают с заказанными.")
            formulas = sum(1 for ws in wb.worksheets for row in ws.iter_rows() for cell in row
                           if cell.data_type == "f")
            if formulas < built.get("formulas", 0):
                problems.append("Не все формулы записаны.")
            count = len(wb.sheetnames)
        elif fmt == "pdf":
            from pypdf import PdfReader

            reader = PdfReader(str(path))
            count = len(reader.pages)
            first = " ".join((reader.pages[0].extract_text() or "").split()) if count else ""
            words = [w for w in spec["title"].split() if len(w) > 3][:3]
            if count == 0:
                problems.append("В PDF нет страниц.")
            elif words and not any(w.lower() in first.lower() for w in words):
                problems.append("Текст первой страницы не распознаётся (возможна проблема со шрифтом).")
        elif fmt == "csv":
            with path.open(encoding="utf-8-sig", newline="") as handle:
                count = max(0, sum(1 for _ in csv.reader(handle, delimiter=";" if spec["language"] != "en"
                                                         else ",")) - 1)
        elif fmt in ("txt", "md"):
            body = path.read_text(encoding="utf-8")
            count = sum(1 for b in spec["blocks"] if b["type"] == "heading") or 1
            if spec["title"].lower() not in body.lower():
                problems.append("Нет заголовка.")
        elif fmt in ("png", "svg"):
            count = 1
            if path.stat().st_size < 200:
                problems.append("Изображение пустое.")
    except Exception as exc:  # файл не открылся — это и есть главный результат проверки
        return {"ok": False, "count": 0, "problems": [f"Файл не открывается: {exc}"]}
    fatal = [p for p in problems if "не открывается" in p or "пустой" in p or "нет страниц" in p.lower()]
    return {"ok": not fatal, "count": count, "problems": problems[:12]}
