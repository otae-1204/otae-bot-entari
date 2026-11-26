"""更新日志卡片：套用 help 同款外框与插画图库，复用 ``art_card`` 的随机插画渲染。

外框（横幅、虚化底、磨砂面板、立牌）、主题、图库、选图与渲染都在
``otae_bot/infrastructure/rendering/art_frame.py`` / ``art_card.py``，与 help 和其他同模板卡片
共用一份；这里只把面板内容（``presentation`` 的 Afterglow 节点）和页脚放进去。
"""

from __future__ import annotations

import random

from otae_bot.infrastructure.rendering import art_card, art_frame
from otae_bot.infrastructure.rendering import art_panel as p

from .presentation import ChangelogPage

CARD_WIDTH = art_card.CARD_WIDTH
CARD_MAX_HEIGHT = art_card.CARD_MAX_HEIGHT
DEVICE_SCALE_FACTOR = art_frame.PIXEL_RATIO
MIN_CARD_HEIGHT = art_card.DEFAULT_MIN_CARD_HEIGHT
FOOTNOTE = "每个版本改了什么，都在这里"


def to_card(page: ChangelogPage) -> art_card.ArtCard:
    return art_card.ArtCard(
        title=page.title,
        subtitle=page.subtitle,
        panel=p.column(
            page.body,
            p.spacer(),
            p.text(FOOTNOTE, 16, color=p.MUTED, line_height=22, textAlign="end", padding=[16, 0, 0, 0]),
            grow=1,
        ),
        min_card_height=MIN_CARD_HEIGHT,
        document_title=f"{page.title} · {page.section}",
    )


def page_document(page: ChangelogPage, art: art_frame.Artwork | None = None):
    """一张卡片的 Afterglow 文档。不给插画时用图库的默认插画。"""
    return art_card.card_document(to_card(page), art or art_frame.shared_gallery().default_artwork())


async def render_page(page: ChangelogPage, *, rng: random.Random | None = None) -> bytes:
    """渲染单张卡片为 PNG，插画与 help 一样随机。"""
    return await art_card.render_card(to_card(page), rng=rng)


__all__ = [
    "CARD_MAX_HEIGHT",
    "CARD_WIDTH",
    "DEVICE_SCALE_FACTOR",
    "MIN_CARD_HEIGHT",
    "page_document",
    "render_page",
    "to_card",
]
