"""Перевод между видами материала без модели: документ → слайды (экспорт отчёта в презентацию) и слайды → документ.

Это механическое перераспределение того же содержания: новых фактов не появляется, длинные абзацы режутся на
короткие пункты по предложениям."""

import re
from typing import Any

SENTENCE = re.compile(r"(?<=[.!?…])\s+(?=[A-ZА-ЯЁ0-9«\"(\[])")
BULLETS_PER_SLIDE = 5
BULLET_CHARS = 170


def sentences(value: str) -> list[str]:
    parts = [p.strip() for p in SENTENCE.split(" ".join(value.split())) if p.strip()]
    out = []
    for part in parts:
        out.append(part if len(part) <= BULLET_CHARS else part[:BULLET_CHARS - 1].rsplit(" ", 1)[0] + "…")
    return out


def blocks_to_slides(spec: dict[str, Any]) -> list[dict[str, Any]]:
    slides: list[dict[str, Any]] = [{"layout": "title", "title": spec["title"], "subtitle": spec.get("subtitle", ""),
                                     "bullets": [], "text": "", "notes": ""}]
    current: dict[str, Any] | None = None

    def flush() -> None:
        nonlocal current
        if current and (current["bullets"] or current.get("table") or current.get("chart")
                        or current.get("diagram") or current.get("image") or current.get("quote")):
            slides.append(current)
        current = None

    def start(title: str) -> dict[str, Any]:
        nonlocal current
        flush()
        current = {"layout": "bullets", "title": title, "subtitle": "", "bullets": [], "text": "", "notes": ""}
        return current

    title = spec["title"]
    for b in spec["blocks"]:
        kind = b["type"]
        if kind == "heading":
            title = b["text"]
            if b["level"] == 1 and len([s for s in spec["blocks"] if s["type"] == "heading"]) > 4:
                flush()
                slides.append({"layout": "section", "title": title, "subtitle": "", "bullets": [], "text": "",
                               "notes": ""})
            start(title)
            continue
        if current is None:
            start(title)
        assert current is not None
        if kind in ("paragraph", "note"):
            current["notes"] = (current["notes"] + "\n" + b["text"]).strip()[:3000]
            for line in sentences(b["text"])[:3]:
                if len(current["bullets"]) >= BULLETS_PER_SLIDE:
                    start(title + " (продолжение)")
                current["bullets"].append(line)
        elif kind in ("bullets", "numbered"):
            for line in b["items"]:
                if len(current["bullets"]) >= BULLETS_PER_SLIDE:
                    start(title + " (продолжение)")
                current["bullets"].append(line[:BULLET_CHARS])
        elif kind in ("table", "chart", "diagram", "image", "quote"):
            flush()
            slide = {"layout": kind, "title": b.get("caption") or title, "subtitle": "", "bullets": [], "text": "",
                     "notes": ""}
            if kind == "table":
                slide["table"] = {"columns": b["columns"], "rows": b["rows"], "caption": b.get("caption", "")}
            elif kind == "image":
                slide["image"] = {k: b.get(k, "") for k in ("path", "image", "caption", "source")}
            elif kind == "quote":
                slide["quote"], slide["author"] = b["text"], b.get("author", "")
            else:
                slide[kind] = b[kind]
            slides.append(slide)
            start(title)
    flush()
    if spec.get("references"):
        slides.append({"layout": "sources", "title": "Источники", "subtitle": "", "text": "", "notes": "",
                       "bullets": [_ref(i, r) for i, r in enumerate(spec["references"], 1)]})
    return slides[:60]


def _ref(number: int, ref: dict[str, Any]) -> str:
    parts = [p for p in (ref.get("author"), ref.get("title"), ref.get("publisher"), ref.get("date")) if p]
    line = f"[{ref.get('n') or number}] " + ". ".join(parts)
    return line + (f". {ref['url']}" if ref.get("url") else "")


def slides_to_blocks(spec: dict[str, Any]) -> list[dict[str, Any]]:
    blocks: list[dict[str, Any]] = []
    for s in spec["slides"]:
        if s["layout"] == "title":
            continue
        if s["title"]:
            blocks.append({"type": "heading", "text": s["title"], "level": 2 if s["layout"] != "section" else 1})
        if s.get("subtitle"):
            blocks.append({"type": "paragraph", "text": s["subtitle"], "title": "", "author": ""})
        if s.get("text"):
            blocks.append({"type": "paragraph", "text": s["text"], "title": "", "author": ""})
        if s.get("bullets") and s["layout"] != "sources":
            blocks.append({"type": "bullets", "items": s["bullets"]})
        for side in ("left", "right"):
            part = s.get(side)
            if part:
                if part.get("title"):
                    blocks.append({"type": "heading", "text": part["title"], "level": 3})
                if part.get("bullets"):
                    blocks.append({"type": "bullets", "items": part["bullets"]})
        if s.get("items"):
            blocks.append({"type": "bullets", "items": [": ".join(x for x in (i["title"], i["text"]) if x)
                                                        for i in s["items"]]})
        if s.get("events"):
            blocks.append({"type": "table", "columns": ["Дата", "Событие", "Описание"],
                           "rows": [[e["date"], e["title"], e["text"]] for e in s["events"]], "caption": ""})
        if s.get("table"):
            blocks.append({"type": "table", **s["table"]})
        if s.get("chart"):
            blocks.append({"type": "chart", "chart": s["chart"], "caption": s["chart"].get("title", "")})
        if s.get("diagram"):
            blocks.append({"type": "diagram", "diagram": s["diagram"], "caption": s["diagram"].get("title", "")})
        if s.get("image"):
            blocks.append({"type": "image", **s["image"]})
        if s.get("quote"):
            blocks.append({"type": "quote", "text": s["quote"], "author": s.get("author", ""), "title": ""})
    return blocks


INLINE = re.compile(r"\*\*(.+?)\*\*")


def runs(value: str) -> list[tuple[str, bool]]:
    """Текст с **жирным** — части (текст, жирный). Другой разметки нет."""
    out: list[tuple[str, bool]] = []
    position = 0
    for match in INLINE.finditer(value):
        if match.start() > position:
            out.append((value[position:match.start()], False))
        out.append((match.group(1), True))
        position = match.end()
    if position < len(value):
        out.append((value[position:], False))
    return out or [("", False)]


def plain(value: str) -> str:
    return INLINE.sub(r"\1", value)
