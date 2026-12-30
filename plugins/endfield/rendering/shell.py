"""Endfield's card shell: the shared one (``otae_bot.hypergryph.card_shell``) with its base theme
(``card_theme.json``, which is Endfield's palette) and the 「ENDFIELD / 来源」 header kicker.

Every Endfield card imports this module as ``ef``; the shared builders are re-exported unchanged.
"""

from __future__ import annotations

from typing import Any, Literal

from afterglow_frame import PortableDocument

from otae_bot.hypergryph import card_shell
from otae_bot.hypergryph.card_shell import (
    BOLD_FONT,
    CHECK_SVG,
    GLYPH_DROP,
    GRID_SVG,
    LARGE_PIXEL_RATIO,
    NORMAL,
    PIXEL_RATIO,
    WATERMARK_OVERHANG,
    WATERMARK_TRACKING,
    WIDTH,
    TagKind,
    _half,
    _sides,
    _style,
    _watermark_png,
    baked_icon_src,
    bar,
    check_icon,
    column,
    device_px,
    empty_block,
    error_block,
    frame,
    head_tag,
    header_avatar,
    header_scale,
    hline,
    lh,
    lifted,
    line_height,
    list_panel,
    model_drop,
    normal_px,
    page,
    panel,
    profile,
    rescaled,
    row,
    section_title,
    spacer,
    stat_block,
    tag,
    text,
    vline,
    watermark_layer,
)

from ..account.i18n import community_source, server_label

Source = Literal["SKLAND", "SKPORT", "SKLAND / SKPORT", "AKEDATA", "OFFICIAL"]

def saved_at_text(value: str, server: str) -> str:
    """档案更新时间已按服务器换算，欧美服额外标明与北京时间不同的时区。"""
    if not value or value == "--":
        return "--"
    return f"{value} (UTC-5)" if server_label(server) == "欧美服" else value


def community_tag(*servers: str) -> Source:
    source = community_source(*servers)
    if source == "SKPORT":
        return "SKPORT"
    if source == "森空岛":
        return "SKLAND"
    return "SKLAND / SKPORT"

_theme: Any = None


def theme():
    """The Endfield ``BrandTheme``, loaded once."""
    global _theme
    if _theme is None:
        _theme = card_shell.load_card_theme()
    return _theme


async def render(document: PortableDocument, *, width: int = WIDTH, padding: int = 30,
                 pixel_ratio: float = PIXEL_RATIO, label: str) -> bytes:
    """``pixel_ratio``: ``LARGE_PIXEL_RATIO`` for a large card, whose images are baked at it too."""
    return await card_shell.render(document, theme=theme(), width=width, padding=padding, pixel_ratio=pixel_ratio,
                                   label=f"endfield {label}")


def header(title: str, *, source: Source, watermark: str, **options: Any):
    """§5 header with the 「ENDFIELD / {source}」 kicker (``card_shell.header``)."""
    return card_shell.header(title, kicker=f"ENDFIELD / {source}", watermark=watermark, **options)


__all__ = [
    "BOLD_FONT",
    "CHECK_SVG",
    "GLYPH_DROP",
    "GRID_SVG",
    "LARGE_PIXEL_RATIO",
    "NORMAL",
    "PIXEL_RATIO",
    "WATERMARK_OVERHANG",
    "WATERMARK_TRACKING",
    "WIDTH",
    "Source",
    "TagKind",
    "_half",
    "_sides",
    "_style",
    "_watermark_png",
    "baked_icon_src",
    "bar",
    "check_icon",
    "column",
    "community_source",
    "community_tag",
    "device_px",
    "empty_block",
    "error_block",
    "frame",
    "head_tag",
    "header",
    "header_avatar",
    "header_scale",
    "hline",
    "lh",
    "lifted",
    "line_height",
    "list_panel",
    "model_drop",
    "normal_px",
    "page",
    "panel",
    "profile",
    "render",
    "rescaled",
    "row",
    "saved_at_text",
    "section_title",
    "spacer",
    "stat_block",
    "tag",
    "text",
    "theme",
    "vline",
    "watermark_layer",
]
