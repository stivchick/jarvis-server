"""Графики и простые схемы картинкой (PNG, SVG) для документов, PDF и отдельных файлов.

В PPTX и XLSX графики строятся родными диаграммами Office (их можно править), а здесь — matplotlib без окна (Agg).
Числа — только переданные: пропуски остаются пропусками, ничего не достраивается."""

import io
import threading
from pathlib import Path
from typing import Any

from assistant.studio.themes import Theme, series_colors

_lock = threading.Lock()  # pyplot хранит общее состояние: рисуем по одному
FONTS = ["Segoe UI", "Arial", "DejaVu Sans"]


def _plt():
    import matplotlib

    matplotlib.use("Agg", force=True)
    import matplotlib.pyplot as plt

    plt.rcParams.update({"font.family": "sans-serif", "font.sans-serif": FONTS, "axes.unicode_minus": False,
                         "svg.fonttype": "path"})
    return plt


def _hex(value: str) -> str:
    return "#" + value.lstrip("#")


def _style_axes(ax: Any, t: Theme) -> None:
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    for side in ("left", "bottom"):
        ax.spines[side].set_color("#9CA3AF")
    ax.tick_params(colors="#374151", labelsize=9)
    ax.grid(axis="y", color="#E5E7EB", linewidth=0.8)
    ax.set_axisbelow(True)


def render_chart(chart: dict[str, Any], t: Theme, fmt: str = "png", width: float = 7.5,
                 height: float = 4.2) -> bytes:
    plt = _plt()
    with _lock:
        fig, ax = plt.subplots(figsize=(width, height), dpi=160)
        try:
            colors = [_hex(c) for c in series_colors(t, len(chart["series"]))]
            kind, cats = chart["type"], chart["categories"]
            if kind == "pie":
                values = [v or 0 for v in chart["series"][0]["values"]]
                pairs = [(c, v) for c, v in zip(cats, values) if v > 0]
                ax.pie([v for _, v in pairs], labels=[c for c, _ in pairs], autopct="%1.0f%%", startangle=90,
                       colors=[_hex(c) for c in series_colors(t, len(pairs))],
                       wedgeprops={"linewidth": 1, "edgecolor": "white"}, textprops={"fontsize": 9})
                ax.axis("equal")
            elif kind == "scatter":
                _style_axes(ax, t)
                for s, color in zip(chart["series"], colors):
                    points = [(x, y) for x, y in zip(s.get("x") or range(len(s["values"])), s["values"])
                              if x is not None and y is not None]
                    ax.scatter([p[0] for p in points], [p[1] for p in points], label=s["name"], color=color, s=28)
            else:
                _style_axes(ax, t)
                positions = list(range(len(cats)))
                count = len(chart["series"])
                for index, (s, color) in enumerate(zip(chart["series"], colors)):
                    values = [v if v is not None else float("nan") for v in s["values"]]
                    if kind in ("line", "area"):
                        ax.plot(positions, values, marker="o", markersize=4, linewidth=2, label=s["name"],
                                color=color)
                        if kind == "area":
                            ax.fill_between(positions, values, alpha=0.15, color=color)
                    else:
                        step = 0.8 / count
                        shifted = [p - 0.4 + step * (index + 0.5) for p in positions]
                        if kind == "bar":
                            ax.barh(shifted, values, height=step * 0.9, label=s["name"], color=color)
                        else:
                            ax.bar(shifted, values, width=step * 0.9, label=s["name"], color=color)
                if kind == "bar":
                    ax.set_yticks(positions, cats)
                    ax.invert_yaxis()
                    ax.grid(axis="x", color="#E5E7EB", linewidth=0.8)
                    ax.grid(axis="y", visible=False)
                else:
                    ax.set_xticks(positions, cats, rotation=30 if max((len(c) for c in cats), default=0) > 8 else 0,
                                  ha="right" if max((len(c) for c in cats), default=0) > 8 else "center")
            unit = f", {chart['unit']}" if chart.get("unit") else ""
            if kind != "pie":
                x_title, y_title = chart.get("x_title", ""), (chart.get("y_title") or "") + (unit if kind != "bar"
                                                                                            else "")
                if kind == "bar":
                    x_title = (x_title or chart.get("y_title") or "") + unit
                    y_title = chart.get("x_title", "")
                if x_title:
                    ax.set_xlabel(x_title, fontsize=10, color="#374151")
                if y_title:
                    ax.set_ylabel(y_title, fontsize=10, color="#374151")
                if len(chart["series"]) > 1:
                    ax.legend(frameon=False, fontsize=9)
            if chart.get("title"):
                ax.set_title(chart["title"], fontsize=12, color="#111827", loc="left", pad=10)
            if chart.get("source"):
                fig.text(0.01, 0.01, f"Источник: {chart['source']}", fontsize=7, color="#6B7280")
            fig.tight_layout(rect=(0, 0.03 if chart.get("source") else 0, 1, 1))
            out = io.BytesIO()
            fig.savefig(out, format=fmt, facecolor="white")
            return out.getvalue()
        finally:
            plt.close(fig)


def render_diagram(diagram: dict[str, Any], t: Theme, fmt: str = "png", width: float = 7.5) -> bytes:
    """Блок-схема (шаги со стрелками), цикл или хронология: прямоугольники и подписи."""
    plt = _plt()
    from matplotlib.patches import FancyArrowPatch, FancyBboxPatch

    steps = diagram["items"]
    n = len(steps)
    timeline = diagram["kind"] == "timeline"
    per_row = 6 if timeline else min(4, n)
    rows = 1 if timeline else (n + per_row - 1) // per_row
    height = 2.6 if timeline else 1.2 + 1.5 * rows
    with _lock:
        fig, ax = plt.subplots(figsize=(width, height), dpi=160)
        try:
            ax.set_xlim(0, 100)
            ax.set_ylim(0, 100)
            ax.axis("off")
            accent, accent2 = _hex(t.accent), _hex(t.accent2)
            if timeline:
                shown = steps[:per_row]
                ax.plot([4, 96], [55, 55], color="#9CA3AF", linewidth=2)
                gap = 92 / max(1, len(shown))
                for i, step in enumerate(shown):
                    x = 4 + gap * (i + 0.5)
                    ax.scatter([x], [55], s=120, color=accent if i % 2 == 0 else accent2, zorder=3)
                    ax.text(x, 70, step["date"] or str(i + 1), ha="center", va="bottom", fontsize=9,
                            color="#111827", fontweight="bold")
                    ax.text(x, 42, _wrap(step["title"], 16), ha="center", va="top", fontsize=8, color="#374151")
            else:
                cols = per_row
                box_w = 80 / cols
                row_h = 100 / rows
                centers = []
                for i, step in enumerate(steps):
                    r, c = divmod(i, cols)
                    x = 10 + c * (100 - 20) / cols + 2
                    y = 100 - row_h * (r + 0.5)
                    patch = FancyBboxPatch((x, y - row_h * 0.28), box_w - 6, row_h * 0.56,
                                           boxstyle="round,pad=0.4,rounding_size=2",
                                           facecolor=_hex(t.surface) if not t.dark else "#EEF2F7",
                                           edgecolor=accent, linewidth=1.5)
                    ax.add_patch(patch)
                    ax.text(x + (box_w - 6) / 2, y, _wrap(step["title"], 18), ha="center", va="center",
                            fontsize=8.5, color="#111827")
                    centers.append((x, x + box_w - 6, y))
                for (a, b) in zip(centers, centers[1:] + ([centers[0]] if diagram["kind"] == "cycle" else [])):
                    if abs(a[2] - b[2]) < 1:
                        start, end = (a[1], a[2]), (b[0], b[2])
                    else:
                        start, end = ((a[0] + a[1]) / 2, a[2] - row_h * 0.3), ((b[0] + b[1]) / 2, b[2] + row_h * 0.3)
                    ax.add_patch(FancyArrowPatch(start, end, arrowstyle="-|>", mutation_scale=12, color=accent2,
                                                 linewidth=1.4))
            if diagram.get("title"):
                ax.set_title(diagram["title"], fontsize=11, color="#111827", loc="left")
            fig.tight_layout()
            out = io.BytesIO()
            fig.savefig(out, format=fmt, facecolor="white")
            return out.getvalue()
        finally:
            plt.close(fig)


def _wrap(value: str, width: int) -> str:
    words, lines, line = value.split(), [], ""
    for word in words:
        if len(line) + len(word) + 1 > width and line:
            lines.append(line)
            line = word
        else:
            line = f"{line} {word}".strip()
    if line:
        lines.append(line)
    return "\n".join(lines[:4])


def save(data: bytes, path: Path) -> Path:
    path.write_bytes(data)
    return path
