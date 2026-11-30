"""Endfield's card shell: the shared one (``otae_bot.infrastructure.rendering.card_shell``) with its base theme
(``card_theme.json``, which is Endfield's palette) and the 「ENDFIELD / 来源」 header kicker.

Every Endfield card imports this module as ``ef``; the shared builders are re-exported unchanged.
"""

from __future__ import annotations

from typing import Any, Literal

from afterglow_frame import PortableDocument

from otae_bot.infrastructure.rendering import card_shell
from otae_bot.infrastructure.rendering.card_shell import (
    BOLD_FONT,
    CHECK_SVG,
    GLYPH_DROP,
    GRID_SVG,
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
    row,
    section_title,
    spacer,
    stat_block,
    tag,
    text,
    vline,
    watermark_layer,
)

Source = Literal["SKLAND", "AKEDATA", "OFFICIAL"]

_theme: Any = None


def theme():
    """The Endfield ``BrandTheme``, loaded once."""
    global _theme
    if _theme is None:
        _theme = card_shell.load_card_theme()
    return _theme


async def render(document: PortableDocument, *, width: int = WIDTH, padding: int = 30, label: str) -> bytes:
    return await card_shell.render(document, theme=theme(), width=width, padding=padding,
                                   label=f"endfield {label}")


def header(title: str, *, source: Source, watermark: str, **options: Any):
    """§5 header with the 「ENDFIELD / {source}」 kicker (``card_shell.header``)."""
    return card_shell.header(title, kicker=f"ENDFIELD / {source}", watermark=watermark, **options)


__all__ = [
    "BOLD_FONT",
    "CHECK_SVG",
    "GLYPH_DROP",
    "GRID_SVG",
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
    "row",
    "section_title",
    "spacer",
    "stat_block",
    "tag",
    "text",
    "theme",
    "vline",
    "watermark_layer",
]
