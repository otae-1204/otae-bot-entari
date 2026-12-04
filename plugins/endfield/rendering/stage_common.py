"""关卡卡（关卡目录、关卡详情）共用的 Afterglow 部件：定稿 /home/otae/style_audit/out/restyle_C/stage_catalog/ 与
stage_detail/。

两张关卡卡的定稿共用一层外观：小标 ``ENDFIELD / AKEDATA``、水印 STAGES（§8）、页面间距 20、24px 小节标题
（标题 + 淡出细线 + 右侧计数）、页脚「数据来源 AKEData · 发送 ``/ef 副本 …`` …」（指令用 ``<code>`` 加粗、
--text-2）与右侧「更新 2026-11-14 10:02」。这里放这些部件；目录版面在 ``stage_catalog.py``，详情版面在 ``stage_detail.py``。

定稿的 @font-face 把 500–600 映射到 HarmonyOS Sans SC Medium（不是 Regular），这两张卡的 500 字重照用 Medium。
注释里的 ``.xxx`` 是定稿的 CSS 类。
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from afterglow_frame import PortableDocument
from afterglow_frame import builders as b

from . import shell as ef

WATERMARK = "STAGES"
SOURCE = "AKEDATA"
PADDING = 30
#: ``.x-page{gap:20px}``; the shell's page has 16.
PAGE_GAP = 20
#: The designs' 500–600 weight: HarmonyOS Sans SC Medium.
MEDIUM = 500
#: ``.head-counts`` label: white 68 %.
HEAD_LABEL = "rgba(255,255,255,0.68)"


# --- text ---------------------------------------------------------------------------------------------------------


def raised(by: float, margin: Sequence[float] = (0, 0, 0, 0)) -> list[float]:
    """A margin that moves a box's glyphs up by ``by`` px (down when negative) and keeps the flow in place."""
    top, right, bottom, left = margin
    return [top - by, right, bottom + by, left]


def text(content: str, size: float, *, weight: int = 400, color: str = "text", line: float | None = None,
         lift: float = 0, **style: Any):
    """``ef.text`` (glyphs placed like the designs' Chromium) with a card-side extra ``lift`` (px, + raises)."""
    if lift:
        style["margin"] = raised(lift, ef._sides(style.get("margin")))
    return ef.text(content, size, weight=weight, color=color, line=line, **style)


def spans_text(parts: Sequence[str | tuple[str, str]], size: float, *, weight: int = MEDIUM, color: str = "text3",
               code_color: str = "text2", lift: float = 0, **style: Any):
    """One run of text with ``<code>`` parts: a ``(text, "code")`` part is Bold in ``code_color``."""
    spans = [part if isinstance(part, str) else b.span(part[0], font_weight=700, color=code_color)
             for part in parts]
    values = ef._style({"fontSize": size, "fontWeight": weight, "color": color, "lineHeight": ef.lh(size), **style})
    values = ef.lifted(size, None, values)
    if lift:
        values["margin"] = raised(lift, ef._sides(values.get("margin")))
    return b.text(spans=spans, style=values)


def fade_line():
    """``.sec-line``: 1px, --line fading out to the right, filling the row."""
    return b.stack(style={"grow": 1, "height": 1, "background": "transparent", "gap": 0},
                   background=[b.gradient_layer(["#e1e6ea", "rgba(225,230,234,0)"], angle=90)])


def section_head(title: str, count: str | None = None, *, title_size: float = 24, count_size: float = 16,
                 title_lift: float = 0, count_lift: float = 0):
    """``.sec-head``: the title (700, line normal), 14, a fading hairline, 14, an optional count (500, so Medium,
    --text-3)."""
    return ef.row(
        text(title, title_size, weight=700, wrap=False, lift=title_lift),
        fade_line(),
        text(count, count_size, weight=MEDIUM, color="text3", wrap=False, lift=count_lift) if count else None,
        gap=14,
    )


# --- header / footer ----------------------------------------------------------------------------------------------


def header(title: str, subtitle: str | None, *, width: int, side: Any = None):
    """§5 header: ``ENDFIELD / AKEDATA``, watermark STAGES, the right side centred on the left block."""
    return ef.header(title, source=SOURCE, watermark=WATERMARK, subtitle=subtitle or None, side=side, width=width,
                     align="center")


def head_count(value: str, label: str, *, muted: bool = False, value_lift: float = 0, label_lift: float = 0):
    """``.hc-col``: the figure 68/700 at line height 1 in the accent (white 55 % when ``muted``), 6 above the label
    17/500 white 68 %; right-aligned."""
    return ef.column(
        text(value, 68, weight=700, color="rgba(255,255,255,0.55)" if muted else "accent", line=1, wrap=False,
             lift=value_lift),
        text(label, 17, weight=MEDIUM, color=HEAD_LABEL, wrap=False, lift=label_lift),
        gap=6, align="end",
    )


def updated_text(updated_at: str) -> str:
    """「更新 2026-11-14 10:02」 from an ISO timestamp; empty without one."""
    value = str(updated_at or "").strip()
    if "T" in value:
        day, clock = value.split("T", 1)
        value = f"{day} {clock[:5]}"
    return f"更新 {value}" if value else ""


def footer(left: Sequence[str | tuple[str, str]], right: str, *, size: float = 15, lift: float = 0):
    """``.x-foot``: ``size``/500 --text-3 (the commands Bold --text-2), 6 in from the page's sides; ``page`` puts
    it 20 under the content."""
    return ef.row(spans_text(left, size, lift=lift), ef.spacer(),
                  text(right, size, weight=MEDIUM, color="text3", wrap=False, lift=lift) if right else None,
                  padding=[0, 6])


def page(*children: Any, header: Any, title: str) -> PortableDocument:
    """The shell page with the designs' 20px gap under the header and between the blocks (the footer last)."""
    return ef.page(*(b.stack(child, style={"margin": [PAGE_GAP - 16, 0, 0, 0], "gap": 0}) for child in children
                     if child is not None),
                   header=header, title=title)


async def render(document: PortableDocument, *, width: int, label: str,
                 pixel_ratio: float = ef.PIXEL_RATIO) -> bytes:
    return await ef.render(document, width=width, padding=PADDING, pixel_ratio=pixel_ratio, label=label)


__all__ = [
    "HEAD_LABEL",
    "MEDIUM",
    "PADDING",
    "PAGE_GAP",
    "SOURCE",
    "WATERMARK",
    "fade_line",
    "footer",
    "head_count",
    "header",
    "page",
    "raised",
    "render",
    "section_head",
    "spans_text",
    "text",
    "updated_text",
]
