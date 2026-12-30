"""Panel vocabulary for cards on the illustrated frame (``art_frame`` / ``art_card``), as Afterglow nodes.

The frame's colours are ``art_theme.json`` tokens (``accent``, ``accentSoft``, ``heading``, ``body``);
the sizes here are the ones the HTML cards used, so a migrated card keeps its look. Shared by
/status, /指令统计, /更新日志 and /help.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Sequence
from typing import Any, Literal

from afterglow_frame import builders as b

from otae_bot.infrastructure.rendering.afterglow import svg_uri
from otae_bot.infrastructure.rendering.art_frame import PIXEL_RATIO

MUTED = "#8a8a8a"
TINT = "#e3ecf8"
ACCENT = "#527fbe"
ACCENT_SOFT = "#a5bcde"
HEADING = "#434343"
BODY = "#5b5b5b"

Tone = Literal["ok", "warn", "bad", "idle"]
TONES: dict[str, tuple[str, str]] = {
    "ok": ("#4f9a6a", "#e1f1e6"),
    "warn": ("#c58a2c", "#f8ecd6"),
    "bad": ("#d0505f", "#f9e0e3"),
    "idle": (MUTED, "rgba(0,0,0,0.05)"),
}


def line_height(pixels: float, size: float) -> float:
    """A unitless line height that lands on ``pixels``: the renderer rounds each line box up, so
    ``round(25 / 18, 4)`` (25.0002 px) would draw 26 px lines. Truncate instead."""
    return _ratio(pixels, size)


def _ratio(pixels: float, size: float) -> float:
    return math.floor(pixels / size * 10000) / 10000


def text(content: str, size: float, *, weight: int = 500, color: str = BODY, line_height: float | None = None,
         max_lines: int | None = None, **style: Any):
    """A plain text run with the panel's metrics (``line_height`` in px, like the CSS)."""
    values: dict[str, Any] = {"fontSize": size, "fontWeight": weight, "color": color}
    values.update({key: value for key, value in style.items() if value is not None})
    if line_height is not None:
        values["lineHeight"] = _ratio(line_height, size)
    return b.text(content, max_lines=max_lines, style=values)


def _style(**values: Any) -> dict[str, Any]:
    return {key: value for key, value in values.items() if value is not None}


def row(*children: Any, gap: float = 0, align: str = "center", **style: Any):
    return b.stack(*children, direction="row", style=_style(gap=gap, align=align, **style))


def column(*children: Any, gap: float = 0, **style: Any):
    return b.stack(*children, style=_style(gap=gap, **style))


def two_columns(items: Sequence[Any], *, width: float, column_gap: float = 18, row_gap: float = 0):
    """Items in two equal columns, filled row by row like a CSS grid (whose single ``gap`` cannot do 2px × 18px)."""
    half = (width - column_gap) / 2
    return row(
        column(*items[0::2], gap=row_gap, width=half, shrink=0),
        column(*items[1::2], gap=row_gap, width=half, shrink=0),
        gap=column_gap,
        align="start",
    )


def spacer():
    return b.stack(style={"grow": 1})


def heading(title: str, note: str = "", *, size: float = 22, note_size: float = 14, bottom: float = 4):
    """A section title with an accent note after it (``<h2>title<em>note</em></h2>``)."""
    return b.text(
        spans=[
            b.span(title, font_size=size, font_weight=700, color=HEADING),
            note and b.span("  " + note, font_size=note_size, font_weight=500, color=ACCENT),
        ],
        style={"lineHeight": line_height(30, size), "margin": [0, 0, bottom, 0]},
    ) if note else text(title, size, weight=700, color=HEADING, line_height=30, margin=[0, 0, bottom, 0])


def badge(label: str, tone: Tone = "ok", *, size: float = 13):
    fg, bg = TONES[tone]
    return text(label, size, color=fg, line_height=19, background=bg, radius=8, padding=[0, 7], shrink=0)


def chip(label: str, *, color: str = HEADING, background: str = "rgba(255,255,255,0.7)", strikethrough: bool = False):
    return text(label, 14, color=color, line_height=22, background=background, radius=8, padding=[0, 8],
                strikethrough=strikethrough or None)


def chips(items: Iterable[Any], *, gap: float = 6, top: float = 4):
    return b.stack(*items, direction="row", wrap=True, style={"gap": gap, "margin": [top, 0, 0, 0]})


def empty(message: str):
    return text(message, 16, color=MUTED, line_height=26)


def track(ratio: float | None, *, color: str = ACCENT, height: float = 8, background: str = TINT):
    """A horizontal meter; ``None`` draws nothing in its place."""
    if ratio is None:
        return b.stack(style={"height": height, "grow": 1, "minWidth": 0})
    percent = max(0.0, min(1.0, ratio)) * 100
    return b.stack(
        b.stack(style={"width": f"{percent:.1f}%", "height": height, "radius": height / 2, "background": color}),
        style={"height": height, "grow": 1, "minWidth": 0, "radius": height / 2, "background": background},
    )


def stat_strip(cells: Iterable[tuple[str, str, str, str]]):
    """The row of headline figures at the top of a data card: label, value, unit, note per cell."""
    return row(
        *(
            column(
                text(label, 15, line_height=20),
                b.text(
                    spans=[
                        b.span(value, font_size=32, font_weight=700, color=ACCENT),
                        b.span(" " + unit, font_size=16, font_weight=500, color=BODY),
                    ],
                    max_lines=1,
                    style={"lineHeight": 1.25, "tabularNumbers": True},
                ),
                text(note, 14, color=MUTED, line_height=18, max_lines=1, margin=[4, 0, 0, 0]),
                grow=1,
                width=0,
                minWidth=0,
                padding=[0, 22],
                border={"left": {"width": 2, "color": TINT}} if index else None,
            )
            for index, (label, value, unit, note) in enumerate(cells)
        ),
        align="stretch",
        padding=[14, 0, 12, 0],
        radius=16,
        background="rgba(255,255,255,0.62)",
        margin=[0, 0, 22, 0],
    )


def bars_svg(values: Sequence[float], *, width: int, height: int, highlight: int | None = None,
             color: str = ACCENT_SOFT, highlight_color: str = ACCENT, gap: float = 3, baseline: str = ACCENT_SOFT) -> str:
    """Bottom-aligned bars with a base line, as a self-contained SVG (an ``Image`` src)."""
    count = max(1, len(values))
    peak = max(values) if values and max(values) > 0 else 1
    usable = width - 4
    bar = (usable - gap * (count - 1)) / count
    chart = height - 2
    rects = []
    for index, value in enumerate(values):
        h = max(2.0, value / peak * chart)
        x = 2 + index * (bar + gap)
        fill = highlight_color if index == highlight else color
        rects.append(
            f'<path d="M{x:.2f},{chart:.2f}V{chart - h + 3:.2f}q0,-3 3,-3h{bar - 6:.2f}q3,0 3,3V{chart:.2f}Z" fill="{fill}"/>'
            if bar > 6 else f'<rect x="{x:.2f}" y="{chart - h:.2f}" width="{bar:.2f}" height="{h:.2f}" fill="{fill}"/>'
        )
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">'
        + "".join(rects)
        + f'<rect x="0" y="{height - 2}" width="{width}" height="2" fill="{baseline}"/></svg>'
    )


def bars(values: Sequence[float], *, width: int, height: int, highlight: int | None = None, **options: Any):
    svg = bars_svg(values, width=width, height=height, highlight=highlight, **options)
    return b.image(svg_uri(svg, pixel_ratio=PIXEL_RATIO), alt="", style={"width": width, "height": height})


def note(content: str, *, error: bool = False, prefix: str = ""):
    """A quoted line with a bar on the left (``.st-note``)."""
    return b.text(
        spans=[prefix and b.span(prefix + "  ", color=HEADING), content],
        style={
            "fontSize": 16,
            "fontWeight": 500,
            "color": "#6b6b6b",
            "lineHeight": line_height(23, 16),
            "padding": [0, 0, 0, 10],
            "margin": [6, 0, 0, 0],
            "border": {"left": {"width": 3, "color": TONES["bad"][0] if error else ACCENT_SOFT}},
        },
    )


def foot(content: str):
    return text(content, 15, color=MUTED, line_height=22, textAlign="end", padding=[14, 0, 0, 0])


__all__ = [
    "ACCENT",
    "ACCENT_SOFT",
    "BODY",
    "HEADING",
    "MUTED",
    "TINT",
    "TONES",
    "badge",
    "bars",
    "bars_svg",
    "chip",
    "chips",
    "column",
    "empty",
    "foot",
    "heading",
    "line_height",
    "note",
    "row",
    "spacer",
    "stat_strip",
    "text",
    "track",
    "two_columns",
]
