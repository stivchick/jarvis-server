"""Markdown и обычный текст из той же спецификации. Графики и схемы здесь — подписью и таблицей данных."""

from pathlib import Path
from typing import Any

from assistant.studio.convert import plain


def _cell(value: str) -> str:
    return plain(value).replace("|", "\\|").replace("\n", " ")


def render(spec: dict[str, Any], markdown: bool) -> str:
    lines: list[str] = []
    title = spec["title"]
    lines += [f"# {title}" if markdown else title.upper(), ""]
    if spec.get("subtitle"):
        lines += [f"_{spec['subtitle']}_" if markdown else spec["subtitle"], ""]
    for block in spec["blocks"]:
        kind = block["type"]
        if kind == "heading":
            text = block["text"]
            lines += ["#" * (block["level"] + 1) + " " + text if markdown else text, "" if markdown else "-" * len(text)]
            if not markdown:
                lines.append("")
        elif kind in ("paragraph", "note"):
            head = f"**{block['title']}** " if markdown and block.get("title") else \
                (block.get("title", "") + ": " if block.get("title") else "")
            lines += [head + (block["text"] if markdown else plain(block["text"])), ""]
        elif kind == "quote":
            lines += [("> " if markdown else "«") + block["text"] + ("" if markdown else "»")
                      + (f" — {block['author']}" if block.get("author") else ""), ""]
        elif kind in ("bullets", "numbered"):
            for number, item in enumerate(block["items"], 1):
                marker = f"{number}." if kind == "numbered" else "-"
                lines.append(f"{marker} {item if markdown else plain(item)}")
            lines.append("")
        elif kind == "table":
            lines += _table(block["columns"], block["rows"], markdown)
            if block.get("caption"):
                lines.append(f"_{block['caption']}_" if markdown else block["caption"])
            lines.append("")
        elif kind == "chart":
            chart = block["chart"]
            lines.append(f"**График: {chart['title'] or block.get('caption', '')}**" if markdown
                         else f"График: {chart['title'] or block.get('caption', '')}")
            columns = ["", *[s["name"] for s in chart["series"]]]
            rows = [[c, *[("" if s["values"][i] is None else f"{s['values'][i]:g}") for s in chart["series"]]]
                    for i, c in enumerate(chart["categories"])]
            lines += _table(columns, rows, markdown) + [""]
        elif kind == "diagram":
            lines += [" → ".join(i["title"] for i in block["diagram"]["items"]), ""]
        elif kind == "image":
            lines += [f"[Изображение: {block.get('caption') or block.get('path')}]", ""]
        elif kind == "page_break":
            lines += ["---" if markdown else "", ""]
    if spec["references"]:
        lines += ["## Источники" if markdown else "ИСТОЧНИКИ", ""]
        for number, ref in enumerate(spec["references"], 1):
            parts = [p for p in (ref["author"], ref["title"], ref["publisher"], ref["date"]) if p]
            line = f"[{ref.get('n') or number}] " + ". ".join(parts)
            if ref["note"]:
                line += f" ({ref['note']})"
            if ref["url"]:
                line += f" — {ref['url']}" if not markdown else f" — <{ref['url']}>"
            lines.append(line)
    return "\n".join(lines).strip() + "\n"


def _table(columns: list[str], rows: list[list[str]], markdown: bool) -> list[str]:
    if markdown:
        out = ["| " + " | ".join(_cell(c) for c in columns) + " |", "|" + "---|" * len(columns)]
        out += ["| " + " | ".join(_cell(v) for v in row) + " |" for row in rows]
        return out
    widths = [min(40, max([len(c)] + [len(r[i]) for r in rows])) for i, c in enumerate(columns)]
    line = lambda values: "  ".join(plain(v)[:w].ljust(w) for v, w in zip(values, widths))  # noqa: E731
    return [line(columns), "  ".join("-" * w for w in widths), *[line(r) for r in rows]]


def build(spec: dict[str, Any], out: Path, markdown: bool) -> dict[str, Any]:
    out.write_text(render(spec, markdown), encoding="utf-8")
    return {"warnings": []}
