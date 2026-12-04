"""图鉴卡渲染入口：物品、道具、敌人、词条、档案条目，以及四种目录。

版式都在 Afterglow 渲染层：条目卡是 `rendering.ency_entry`（style_audit C·21 的「FILES」外壳），目录卡是
`rendering.ency_catalog`（C·20）。这里只保留各处已经在用的入口名。缺图由 `challenge_common.load_art` 记进
素材缺失，从而不写成品缓存。
"""

from __future__ import annotations

from .models import (
    ArchiveEntryView,
    EncyclopediaCatalogView,
    EnemyView,
    ItemView,
    PropView,
    TermView,
)


async def _draw_entry(view) -> bytes:
    from ..rendering.ency_entry import draw_entry_card

    return await draw_entry_card(view)


async def draw_item_card(view: ItemView) -> bytes:
    return await _draw_entry(view)


async def draw_prop_card(view: PropView) -> bytes:
    return await _draw_entry(view)


async def draw_enemy_card(view: EnemyView) -> bytes:
    return await _draw_entry(view)


async def draw_term_card(view: TermView) -> bytes:
    return await _draw_entry(view)


async def draw_archive_entry_card(view: ArchiveEntryView) -> bytes:
    return await _draw_entry(view)


async def draw_catalog_cards(view: EncyclopediaCatalogView) -> tuple[bytes, ...]:
    """图鉴目录卡：一组太长时自动分页，用户不用自己翻页。"""
    from ..rendering.ency_catalog import draw_catalog_cards as draw

    return await draw(view)


__all__ = [
    "draw_archive_entry_card",
    "draw_catalog_cards",
    "draw_enemy_card",
    "draw_item_card",
    "draw_prop_card",
    "draw_term_card",
]
