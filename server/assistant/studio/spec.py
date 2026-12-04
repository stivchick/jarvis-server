"""Спецификация материала: что модель может описать и как это проверяется.

Модель присылает JSON-описание (заголовки, абзацы, таблицы, слайды, листы). Здесь оно приводится к известной форме:
неизвестные поля отбрасываются, тексты обрезаются, числа проверяются, формулы — по белому списку функций. Дальше
файлы собирает локальный код; ничего из спецификации не исполняется."""

import re
from typing import Any

from assistant.errors import ToolError
from assistant.studio.themes import THEMES

FORMATS = ("docx", "pdf", "pptx", "xlsx", "csv", "txt", "md")
KINDS = {"docx": "document", "pdf": "pdf", "pptx": "presentation", "xlsx": "spreadsheet", "csv": "spreadsheet",
         "txt": "text", "md": "text", "png": "image", "svg": "image"}
STYLES = tuple(THEMES)
BLOCK_TYPES = ("heading", "paragraph", "bullets", "numbered", "table", "chart", "diagram", "image", "quote", "note",
               "page_break")
LAYOUTS = ("title", "section", "bullets", "two_column", "cards", "timeline", "table", "chart", "diagram", "image",
           "quote", "summary", "sources", "closing")
CHART_TYPES = ("bar", "column", "line", "pie", "scatter", "area")
COLUMN_TYPES = ("text", "number", "integer", "money", "percent", "date")
RULES = ("negative_red", "positive_green", "color_scale", "data_bar", "over_value", "under_value")
FUNCS = ("SUM", "SUMIF", "SUMIFS", "SUMPRODUCT", "AVERAGE", "AVERAGEIF", "AVERAGEIFS", "MIN", "MAX", "MINIFS",
         "MAXIFS", "MEDIAN", "COUNT", "COUNTA", "COUNTIF", "COUNTIFS", "COUNTBLANK", "PRODUCT", "POWER", "SQRT", "ABS",
         "ROUND", "ROUNDUP", "ROUNDDOWN", "INT", "MOD", "CEILING", "FLOOR", "IF", "IFS", "IFERROR", "AND", "OR",
         "NOT", "TODAY", "NOW", "DATE", "YEAR", "MONTH", "DAY", "WEEKDAY", "EOMONTH", "EDATE", "NETWORKDAYS",
         "DATEDIF", "VLOOKUP", "HLOOKUP", "XLOOKUP", "INDEX", "MATCH", "RANK", "LARGE", "SMALL", "TEXT", "CONCAT",
         "CONCATENATE", "LEN", "LEFT", "RIGHT", "MID", "TRIM", "UPPER", "LOWER", "ROWS", "COLUMNS", "PMT", "FV", "PV",
         "RATE", "NPV", "STDEV", "VAR", "PERCENTILE", "TRUE", "FALSE")
TEMPLATES: dict[str, dict[str, Any]] = {
    "essay": {"title": "Реферат", "format": "docx", "style": "academic", "title_page": True, "toc": True,
              "hint": "Введение (актуальность, цель, задачи), 2–4 главы с подразделами, заключение, список "
                      "литературы"},
    "notes": {"title": "Учебный конспект", "format": "docx", "style": "academic", "title_page": False, "toc": True,
              "hint": "темы заголовками, определения, ключевые факты списками, таблицы сравнения, вопросы для "
                      "самопроверки"},
    "report": {"title": "Исследовательский отчёт", "format": "docx", "style": "business", "title_page": True,
               "toc": True, "hint": "резюме, цель, основные выводы, подробный анализ, таблицы, ограничения, "
                                    "рекомендации, источники"},
    "business": {"title": "Деловой документ", "format": "docx", "style": "business", "title_page": False,
                 "toc": False, "hint": "реквизиты и адресат, тема, обращение, суть, итог, подпись"},
    "presentation": {"title": "Презентация", "format": "pptx", "style": "light",
                     "hint": "титульный, план, разделы, разные композиции (карточки, таблица, график, хронология), "
                             "ключевые выводы, источники"},
    "budget": {"title": "Бюджет", "format": "xlsx", "style": "business",
               "hint": "категории, план, факт, разница формулой, итоги, условное форматирование отрицательных"},
    "comparison": {"title": "Сравнительная таблица", "format": "xlsx", "style": "business",
                   "hint": "объекты строками, характеристики столбцами, единицы измерения в заголовках, фильтр"},
    "schedule": {"title": "Расписание", "format": "xlsx", "style": "light",
                 "hint": "день, время, занятие, место, примечание; закреплённая шапка"},
    "project_plan": {"title": "План проекта", "format": "xlsx", "style": "business",
                     "hint": "задача, ответственный, начало, окончание, длительность формулой, статус"},
}
# Заготовки листов для шаблонов, если модель не дала своих: только шапка и формулы, без выдуманных чисел.
SCAFFOLDS: dict[str, dict[str, Any]] = {
    "budget": {"name": "Бюджет", "columns": [
        {"title": "Категория", "type": "text"}, {"title": "План", "type": "money"},
        {"title": "Факт", "type": "money"}, {"title": "Разница", "type": "money", "formula": "=B{row}-C{row}"},
        {"title": "Исполнение", "type": "percent", "formula": "=IF(B{row}=0,0,C{row}/B{row})"}],
        "rows": [["Жильё"], ["Продукты"], ["Транспорт"], ["Связь"], ["Прочее"]],
        "totals": {"label": "Итого", "columns": ["План", "Факт", "Разница"]},
        "conditional": [{"column": "Разница", "rule": "negative_red"}]},
    "schedule": {"name": "Расписание", "columns": [
        {"title": "День", "type": "text"}, {"title": "Время", "type": "text"}, {"title": "Занятие", "type": "text"},
        {"title": "Место", "type": "text"}, {"title": "Примечание", "type": "text"}],
        "rows": [["Понедельник"], ["Вторник"], ["Среда"], ["Четверг"], ["Пятница"]]},
    "project_plan": {"name": "План", "columns": [
        {"title": "Задача", "type": "text"}, {"title": "Ответственный", "type": "text"},
        {"title": "Начало", "type": "date"}, {"title": "Окончание", "type": "date"},
        {"title": "Дней", "type": "integer", "formula": "=IF(OR(C{row}=\"\",D{row}=\"\"),\"\",D{row}-C{row})"},
        {"title": "Статус", "type": "text"}], "rows": [[""]] * 5},
}
PAGE_SIZES = ("A4", "A5", "A3", "Letter", "Legal")

TEXT, LONG = 300, 6000
MAX_BLOCKS, MAX_SLIDES, MAX_SHEETS, MAX_ROWS, MAX_COLS = 400, 60, 12, 5000, 40
MAX_ITEMS, MAX_SERIES, MAX_POINTS, MAX_REFS = 40, 8, 200, 120
FORMULA = re.compile(r"^=")
FUNCTION_CALL = re.compile(r"([A-Za-z][A-Za-z0-9_.]*)\s*\(")
BAD_FORMULA = re.compile(r"[\[|]|\b(?:CALL|REGISTER|EXEC|WEBSERVICE|HYPERLINK|INDIRECT|FILTERXML|RTD|DDE)\b",
                         re.IGNORECASE)


def text(value: Any, limit: int = TEXT) -> str:
    """Строка без управляющих знаков (переводы строк в длинных текстах остаются)."""
    if value is None:
        return ""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        value = f"{value:g}" if isinstance(value, float) else str(value)
    raw = str(value)
    raw = "".join(c if c.isprintable() or c in "\n\t" else " " for c in raw)
    return raw.strip()[:limit]


def items(value: Any, limit: int = MAX_ITEMS, size: int = 600) -> list[str]:
    if isinstance(value, str):
        value = [line for line in value.split("\n") if line.strip()]
    if not isinstance(value, list):
        return []
    out = []
    for item in value[:limit]:
        if isinstance(item, dict):
            item = ": ".join(t for t in (text(item.get("title")), text(item.get("text"), size)) if t)
        value = text(item, size).lstrip("-•* ").strip()
        if value:
            out.append(value)
    return out


def number(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        raw = value.replace(" ", "").replace(" ", "").replace(",", ".").rstrip("%")
        try:
            return float(raw)
        except ValueError:
            return None
    return None


def formula(value: str) -> str:
    """Формула Excel из белого списка функций, без внешних книг, DDE и макросов. Иначе — отказ."""
    value = value.strip()[:500]
    if BAD_FORMULA.search(value):
        raise ToolError(f"Формула «{value[:60]}» не разрешена: внешние ссылки и макросы недоступны.")
    for name in FUNCTION_CALL.findall(value):
        if name.upper() not in FUNCS:
            raise ToolError(f"Функция {name} в формуле не поддерживается. Можно: SUM, AVERAGE, IF, ROUND и другие "
                            "обычные функции Excel.")
    return value


def table(raw: Any, max_rows: int = 200) -> dict[str, Any] | None:
    if not isinstance(raw, dict):
        return None
    columns = [text(c, 120) for c in (raw.get("columns") or [])][:MAX_COLS]
    rows = []
    for row in (raw.get("rows") or [])[:max_rows]:
        if isinstance(row, dict):
            row = [row.get(c, "") for c in columns]
        if not isinstance(row, list):
            continue
        rows.append([text(cell, 800) for cell in row[:MAX_COLS]])
    if not columns and rows:
        columns, rows = rows[0], rows[1:]
    if not columns:
        return None
    width = len(columns)
    rows = [(r + [""] * width)[:width] for r in rows]
    return {"columns": columns, "rows": rows, "caption": text(raw.get("caption"))}


def chart(raw: Any) -> dict[str, Any] | None:
    """График только из переданных чисел: нечисловые значения отбрасываются, ряд без чисел — ошибка."""
    if not isinstance(raw, dict):
        return None
    kind = raw.get("type") if raw.get("type") in CHART_TYPES else "column"
    categories = [text(c, 80) for c in (raw.get("categories") or [])][:MAX_POINTS]
    series = []
    for item in (raw.get("series") or [])[:MAX_SERIES]:
        if not isinstance(item, dict):
            continue
        values = [number(v) for v in (item.get("values") or [])][:MAX_POINTS]
        if not any(v is not None for v in values):
            continue
        entry = {"name": text(item.get("name"), 80) or f"Ряд {len(series) + 1}", "values": values}
        if kind == "scatter":
            entry["x"] = [number(v) for v in (item.get("x") or [])][:MAX_POINTS]
        series.append(entry)
    if not series:
        raise ToolError("У графика нет числовых данных: передай series с values (реальные числа, не придуманные).")
    if kind != "scatter":
        length = max(len(s["values"]) for s in series)
        if not categories:
            categories = [str(i + 1) for i in range(length)]
        categories = categories[:length] + [""] * (length - len(categories))
        for s in series:
            s["values"] = (s["values"] + [None] * len(categories))[:len(categories)]
    if kind == "pie":
        series = series[:1]
    return {"type": kind, "title": text(raw.get("title"), 150), "categories": categories, "series": series,
            "x_title": text(raw.get("x_title"), 80), "y_title": text(raw.get("y_title"), 80),
            "unit": text(raw.get("unit"), 30), "source": text(raw.get("source"), 200)}


def diagram(raw: Any) -> dict[str, Any] | None:
    if not isinstance(raw, dict):
        return None
    kind = raw.get("kind") if raw.get("kind") in ("flow", "timeline", "cycle") else "flow"
    steps = []
    for item in (raw.get("items") or raw.get("steps") or [])[:12]:
        if isinstance(item, str):
            item = {"title": item}
        if not isinstance(item, dict):
            continue
        title = text(item.get("title"), 80)
        if title:
            steps.append({"title": title, "text": text(item.get("text"), 200), "date": text(item.get("date"), 40)})
    if not steps:
        return None
    return {"kind": kind, "items": steps, "title": text(raw.get("title"), 150)}


def image(raw: Any) -> dict[str, Any] | None:
    if isinstance(raw, str):
        raw = {"path": raw}
    if not isinstance(raw, dict) or not (raw.get("path") or raw.get("image")):
        return None
    return {"path": text(raw.get("path"), 500), "image": text(raw.get("image"), 40),
            "caption": text(raw.get("caption"), 200), "source": text(raw.get("source"), 300)}


def block(raw: Any) -> dict[str, Any] | None:
    if isinstance(raw, str):
        raw = {"type": "paragraph", "text": raw}
    if not isinstance(raw, dict):
        return None
    kind = raw.get("type")
    if kind not in BLOCK_TYPES:
        kind = "paragraph" if raw.get("text") else None
    if kind == "heading":
        level = int(number(raw.get("level")) or 1)
        value = text(raw.get("text"))
        return {"type": kind, "text": value, "level": max(1, min(3, level))} if value else None
    if kind in ("paragraph", "quote", "note"):
        value = text(raw.get("text"), LONG)
        if not value:
            return None
        return {"type": kind, "text": value, "title": text(raw.get("title")), "author": text(raw.get("author"))}
    if kind in ("bullets", "numbered"):
        values = items(raw.get("items"))
        return {"type": kind, "items": values} if values else None
    if kind == "table":
        found = table(raw.get("table") or raw)
        return {"type": kind, **found} if found else None
    if kind == "chart":
        found = chart(raw.get("chart") or raw)
        return {"type": kind, "chart": found, "caption": text(raw.get("caption"))} if found else None
    if kind == "diagram":
        found = diagram(raw.get("diagram") or raw)
        return {"type": kind, "diagram": found, "caption": text(raw.get("caption"))} if found else None
    if kind == "image":
        found = image(raw.get("image") if isinstance(raw.get("image"), dict) else raw)
        return {"type": kind, **found} if found else None
    if kind == "page_break":
        return {"type": kind}
    return None


def slide(raw: Any) -> dict[str, Any] | None:
    if not isinstance(raw, dict):
        return None
    layout = raw.get("layout") if raw.get("layout") in LAYOUTS else ""
    out: dict[str, Any] = {"layout": layout, "title": text(raw.get("title"), 150),
                           "subtitle": text(raw.get("subtitle"), 250), "text": text(raw.get("text"), 1500),
                           "bullets": items(raw.get("bullets"), 12, 300), "notes": text(raw.get("notes"), 3000)}
    for side in ("left", "right"):
        part = raw.get(side)
        if isinstance(part, dict):
            out[side] = {"title": text(part.get("title"), 100), "bullets": items(part.get("bullets"), 8, 250),
                         "text": text(part.get("text"), 600)}
    cards = []
    for item in (raw.get("items") or raw.get("cards") or [])[:6]:
        if isinstance(item, str):
            item = {"title": item}
        if isinstance(item, dict) and (text(item.get("title")) or text(item.get("text"))):
            cards.append({"title": text(item.get("title"), 80), "text": text(item.get("text"), 300),
                          "value": text(item.get("value"), 30)})
    if cards:
        out["items"] = cards
    events = []
    for item in (raw.get("events") or [])[:8]:
        if isinstance(item, dict) and (text(item.get("title")) or text(item.get("text"))):
            events.append({"date": text(item.get("date"), 30), "title": text(item.get("title"), 80),
                           "text": text(item.get("text"), 200)})
    if events:
        out["events"] = events
    for key, check in (("table", table), ("chart", chart), ("diagram", diagram), ("image", image)):
        if raw.get(key):
            found = check(raw[key])
            if found:
                out[key] = found
    if raw.get("quote"):
        out["quote"] = text(raw.get("quote"), 600)
        out["author"] = text(raw.get("author"), 100)
    if not layout:
        out["layout"] = _guess_layout(out)
    if not (out["title"] or out["bullets"] or out["text"] or out.get("items") or out.get("table")
            or out.get("chart") or out.get("events") or out.get("diagram") or out.get("image") or out.get("quote")):
        return None
    return out


def _guess_layout(s: dict[str, Any]) -> str:
    for key, layout in (("chart", "chart"), ("table", "table"), ("events", "timeline"), ("diagram", "diagram"),
                        ("image", "image"), ("items", "cards"), ("quote", "quote")):
        if s.get(key):
            return layout
    if s.get("left") and s.get("right"):
        return "two_column"
    return "bullets"


def column(raw: Any) -> dict[str, Any]:
    if isinstance(raw, str):
        raw = {"title": raw}
    raw = raw if isinstance(raw, dict) else {}
    kind = raw.get("type") if raw.get("type") in COLUMN_TYPES else "text"
    out = {"title": text(raw.get("title"), 80) or "Столбец", "type": kind,
           "width": max(6, min(80, int(number(raw.get("width")) or 0))) if raw.get("width") else 0,
           "currency": text(raw.get("currency"), 5) or "₽"}
    if isinstance(raw.get("formula"), str) and raw["formula"].strip().startswith("="):
        out["formula"] = formula(raw["formula"])
    return out


def cell(value: Any) -> Any:
    if isinstance(value, bool) or value is None:
        return value
    if isinstance(value, (int, float)):
        return value
    value = text(value, 2000)
    if value.startswith("="):
        return formula(value)
    return value


def sheet(raw: Any, index: int) -> dict[str, Any] | None:
    if not isinstance(raw, dict):
        return None
    columns = [column(c) for c in (raw.get("columns") or [])][:MAX_COLS]
    rows = []
    for row in (raw.get("rows") or [])[:MAX_ROWS]:
        if isinstance(row, dict):
            row = [row.get(c["title"], "") for c in columns]
        if isinstance(row, list):
            rows.append([cell(v) for v in row[:MAX_COLS]])
    if not columns and rows:
        columns = [column(str(v)) for v in rows[0]]
        rows = rows[1:]
    if not columns:
        return None
    name = re.sub(r"[\[\]:*?/\\]", " ", text(raw.get("name"), 31)).strip() or f"Лист{index + 1}"
    out: dict[str, Any] = {"name": name, "title": text(raw.get("title"), 150), "columns": columns, "rows": rows,
                           "freeze": raw.get("freeze") is not False, "filter": raw.get("filter") is not False,
                           "notes": text(raw.get("notes"), 500)}
    totals = raw.get("totals")
    if isinstance(totals, dict):
        func = str(totals.get("func") or "SUM").upper()
        out["totals"] = {"label": text(totals.get("label"), 40) or "Итого",
                         "func": func if func in ("SUM", "AVERAGE", "MIN", "MAX", "COUNT") else "SUM",
                         "columns": [text(c, 80) for c in (totals.get("columns") or [])][:MAX_COLS]}
    rules = []
    for rule in (raw.get("conditional") or [])[:10]:
        if isinstance(rule, dict) and rule.get("rule") in RULES:
            rules.append({"column": text(rule.get("column"), 80), "rule": rule["rule"],
                          "value": number(rule.get("value")) or 0})
    out["conditional"] = rules
    graph = raw.get("chart")
    if isinstance(graph, dict):
        kind = graph.get("type") if graph.get("type") in CHART_TYPES else "column"
        out["chart"] = {"type": kind, "title": text(graph.get("title"), 150),
                        "categories_column": text(graph.get("categories_column"), 80),
                        "value_columns": [text(c, 80) for c in (graph.get("value_columns") or [])][:MAX_SERIES],
                        "x_title": text(graph.get("x_title"), 80), "y_title": text(graph.get("y_title"), 80)}
    return out


def reference(raw: Any) -> dict[str, Any] | None:
    if isinstance(raw, str):
        raw = {"title": raw}
    if not isinstance(raw, dict):
        return None
    title = text(raw.get("title"), 300)
    url = text(raw.get("url"), 500)
    if url and not url.startswith(("http://", "https://")):
        url = ""
    if not (title or url):
        return None
    n = number(raw.get("n"))
    return {"n": int(n) if n and 0 < n < 1000 else 0, "title": title or url, "url": url,
            "author": text(raw.get("author"), 200),
            "date": text(raw.get("date"), 40), "publisher": text(raw.get("publisher"), 200),
            "note": text(raw.get("note"), 200)}


def normalize(raw: Any, default_style: str = "") -> dict[str, Any]:
    """Проверенная спецификация. Ошибка — ToolError с понятной причиной (модель исправит и пришлёт снова)."""
    if not isinstance(raw, dict):
        raise ToolError("Нужна спецификация материала: объект с format и содержимым.")
    template = raw.get("template") if raw.get("template") in TEMPLATES else ""
    preset = TEMPLATES.get(template, {})
    fmt = str(raw.get("format") or preset.get("format") or "").lower().lstrip(".")
    if fmt not in FORMATS:
        raise ToolError(f"format — один из: {', '.join(FORMATS)}.")
    style = raw.get("style") if raw.get("style") in STYLES else (default_style or preset.get("style") or
                                                                 ("light" if fmt == "pptx" else "business"))
    page = raw.get("page") if isinstance(raw.get("page"), dict) else {}
    spec: dict[str, Any] = {
        "format": fmt, "template": template, "style": style,
        "title": text(raw.get("title"), 150) or preset.get("title") or "Материал",
        "subtitle": text(raw.get("subtitle"), 250), "author": text(raw.get("author"), 120),
        "date": text(raw.get("date"), 40), "language": "en" if raw.get("language") == "en" else "ru",
        "audience": text(raw.get("audience"), 150),
        "page": {"size": page.get("size") if page.get("size") in PAGE_SIZES else "A4",
                 "orientation": "landscape" if page.get("orientation") == "landscape" else "portrait",
                 "margins_mm": max(10, min(40, int(number(page.get("margins_mm")) or 20)))},
        "title_page": bool(raw.get("title_page", preset.get("title_page", False))),
        "toc": bool(raw.get("toc", preset.get("toc", False))),
        "header": text(raw.get("header"), 120), "footer": text(raw.get("footer"), 120),
        "page_numbers": raw.get("page_numbers") is not False,
    }
    spec["blocks"] = [b for b in (block(x) for x in (raw.get("blocks") or [])[:MAX_BLOCKS]) if b]
    spec["slides"] = [s for s in (slide(x) for x in (raw.get("slides") or [])[:MAX_SLIDES]) if s]
    spec["sheets"] = [s for s in (sheet(x, i) for i, x in enumerate((raw.get("sheets") or [])[:MAX_SHEETS])) if s]
    spec["references"] = [r for r in (reference(x) for x in (raw.get("references") or [])[:MAX_REFS]) if r]
    if fmt in ("xlsx", "csv") and not spec["sheets"]:
        if template in SCAFFOLDS:
            spec["sheets"] = [sheet(SCAFFOLDS[template], 0)]
        elif spec["blocks"]:
            tables = [b for b in spec["blocks"] if b["type"] == "table"]
            spec["sheets"] = [sheet({"name": f"Таблица {i + 1}", "columns": t["columns"], "rows": t["rows"]}, i)
                              for i, t in enumerate(tables)]
        if not spec["sheets"]:
            raise ToolError("Для таблицы нужен sheets: [{name, columns, rows}].")
    if fmt == "pptx" and not spec["slides"]:
        if spec["blocks"]:
            from assistant.studio.convert import blocks_to_slides

            spec["slides"] = blocks_to_slides(spec)
        if not spec["slides"]:
            raise ToolError("Для презентации нужен slides: [{layout, title, bullets, ...}].")
    if fmt in ("docx", "pdf", "txt", "md") and not spec["blocks"]:
        if spec["slides"]:
            from assistant.studio.convert import slides_to_blocks

            spec["blocks"] = slides_to_blocks(spec)
        if not spec["blocks"]:
            raise ToolError("Для документа нужен blocks: [{type: heading|paragraph|bullets|table|...}].")
    return spec


def count_label(fmt: str, count: int) -> str:
    word = {"pptx": ("слайд", "слайда", "слайдов"), "pdf": ("страница", "страницы", "страниц"),
            "xlsx": ("лист", "листа", "листов"), "csv": ("строка", "строки", "строк"),
            "docx": ("раздел", "раздела", "разделов")}.get(fmt, ("раздел", "раздела", "разделов"))
    n = abs(count) % 100
    form = word[2] if 11 <= n <= 19 else word[0] if n % 10 == 1 else word[1] if 2 <= n % 10 <= 4 else word[2]
    return f"{count} {form}"
