"""武器图鉴列表（/ef 武器）on Afterglow, after the approved ``after_weapon_catalog_r4`` design.

The 干员图鉴's frame (``operator_catalog``): the dark head with the type and weapon counts and a ``WEAPONS``
watermark, a panel per weapon type — the name, a fading line, 「N 件 · 6★ a · 5★ b …」 and, when the current
minor version added some, 「1.7 新增 n」 in amber — over four columns of compact cards: the weapon on a soft grey
tile with a 3.5px rarity line, the name and max attack, the stars, and the three essence terms shortened the way
the game's essence screen names them (「智识」「攻击」, the skill's 「夜幕」 Bold). New weapons — matched by id, two
can share a name — take style B.
"""

from __future__ import annotations

import asyncio
import re
from collections import Counter
from functools import lru_cache
from time import perf_counter
from typing import Any

from afterglow_frame import PortableDocument
from afterglow_frame import builders as b
from loguru import logger

from ..catalog.models import (
    WeaponCatalogGroupView,
    WeaponCatalogItemView,
    WeaponCatalogView,
)
from ..providers.assets import item_icon_urls
from . import challenge_common as cc
from . import shell as ef
from . import stage_common as sc
from .operator_catalog import (
    GAP,
    PADDING,
    PANEL_PAD,
    PIXEL_RATIO,
    RARITY_COLORS,
    WIDTH,
    _new_tab,
    catalog_head,
    first,
    grid,
    new_card_style,
    stars,
)
from .stage_common import MEDIUM, text

COLUMNS = 4
CARD_GAP = 12
TILE = 84
STAR = 17
NEW_TEXT = "#b58200"
#: the essence screen's short names for long attribute terms
SHORT_TERMS = {"终结技充能效率": "终结技充能", "源石技艺强度": "源石技艺"}


# --- data -----------------------------------------------------------------------------------------------------------


def heading(view: WeaponCatalogView) -> str:
    return "武器图鉴" if view.title == "全部武器" else view.title


def short_term(raw: str, *, skill: bool = False) -> str:
    """「智识提升·大」 → 「智识」, 「源石技艺强度提升·中」 → 「源石技艺」, the skill 「夜幕·嘶鸣烈火」 → 「夜幕」."""
    value = str(raw or "").strip()
    if not value:
        return ""
    if skill and "·" in value:
        return value.split("·", 1)[0].strip()
    value = re.sub(r"提升[·・][大中小]$", "", value)
    value = re.sub(r"[·・][大中小]$", "", value)
    value = value.split("·", 1)[0].strip()
    return SHORT_TERMS.get(value, value)


def terms(item: WeaponCatalogItemView) -> list[tuple[str, bool]]:
    """The main, sub and skill essence terms (``True``: the skill's), shortened."""
    result = [(short_term(item.terms_main[0]), False)] if item.terms_main else []
    if item.terms_sub:
        result.append((short_term(item.terms_sub[0]), False))
    if item.terms_skill:
        result.append((short_term(item.terms_skill[0], skill=True), True))
    return [(term, skill) for term, skill in result if term]


def minor_version(view: WeaponCatalogView) -> str:
    """「1.7.2@12190603-5」 → 「1.7」."""
    match = re.match(r"(\d+)\.(\d+)", str(view.source_version or ""))
    return f"{match.group(1)}.{match.group(2)}" if match else ""


def group_counts(group: WeaponCatalogGroupView) -> str:
    rarities = Counter(item.rarity for item in group.items)
    return " · ".join(f"{rarity}★ {count}" for rarity, count in sorted(rarities.items(), reverse=True))


# --- art ------------------------------------------------------------------------------------------------------------


def weapon_urls(item: WeaponCatalogItemView) -> tuple[str, ...]:
    return item_icon_urls(item.weapon_id, item.icon_url)


def image_urls(view: WeaponCatalogView) -> list[str]:
    urls = [url for group in view.groups for item in group.items for url in weapon_urls(item)]
    return [url for url in dict.fromkeys(urls) if url]


@lru_cache(maxsize=256)
def _tile(content: bytes | None, rarity_color: str, new: bool) -> str:
    """``.wp-av``: 84, radius 10, #eff2f5 → #e4e9ee, a 1px rgba(23,27,31,.07) border, padded 4 4 6; the weapon
    contained with ``drop-shadow(0 4px 6px rgba(23,27,31,.20))``; a 3.5px rarity line along the bottom; with
    ``new`` the 「NEW」 tab."""
    from PIL import Image, ImageChops, ImageDraw, ImageFilter

    k = ef.PIXEL_RATIO  # drawn on the 2x grid, resampled to the card's PIXEL_RATIO
    side = TILE * k
    outer = cc._rounded_mask((side, side), 10 * k)
    inner = cc._rounded_mask((side, side), 10 * k, inset=k)
    result = Image.new("RGBA", (side, side), (23, 27, 31, 255))
    result.putalpha(outer.point(lambda value: round(value * 0.07)))
    face = Image.new("RGBA", (side, side), (0, 0, 0, 0))
    draw = ImageDraw.Draw(face)
    top, bottom = (0xEF, 0xF2, 0xF5), (0xE4, 0xE9, 0xEE)
    for y in range(side):
        mix = y / max(1, side - 1)
        draw.line([(0, y), (side, y)], fill=tuple(round(a + (c - a) * mix) for a, c in zip(top, bottom)) + (255,))
    if content is not None:
        width, height = (TILE - 2 - 8) * k, (TILE - 2 - 10) * k
        art = cc._contain(cc._open(content), width, height)
        x, y = 5 * k, 5 * k
        shadow = Image.new("L", (side, side), 0)
        shadow.paste(art.getchannel("A"), (x, y + 4 * k))
        shadow = shadow.filter(ImageFilter.GaussianBlur(3 * k)).point(lambda value: round(value * 0.20))
        dark = Image.new("RGBA", (side, side), (23, 27, 31, 0))
        dark.putalpha(shadow)
        face.alpha_composite(dark)
        face.alpha_composite(art, (x, y))
    colour = tuple(int(rarity_color.lstrip("#")[i:i + 2], 16) for i in (0, 2, 4))
    draw = ImageDraw.Draw(face)
    draw.rectangle((0, side - round(3.5 * k), side, side), fill=colour + (255,))
    if new:
        face.alpha_composite(_new_tab(k), (0, 0))
    face.putalpha(ImageChops.multiply(face.getchannel("A"), inner))
    result.alpha_composite(face)
    return cc._encode(ef.rescaled(result, PIXEL_RATIO))


def tile(item: WeaponCatalogItemView, art: cc.ChallengeArt):
    content = first(art, weapon_urls(item))
    color = RARITY_COLORS.get(item.rarity, "#8a9296")
    try:
        src = _tile(content, color, item.is_new)
    except cc._art_errors():
        logger.debug("[endfield-weapon-catalog] art skipped: {}", item.weapon_id, exc_info=True)
        src = _tile(None, color, item.is_new)
    return b.image(src, alt="", fit="fill", style={"width": TILE, "height": TILE, "shrink": 0})


# --- parts ----------------------------------------------------------------------------------------------------------


def term_tag(term: str, skill: bool):
    """``.wp-term``: 14/500 --text-2 on #e9edf1, padded 2 7 3, radius 6 (the skill's: Bold --text on #e4e8ec)."""
    return text(term, 14, weight=700 if skill else MEDIUM, color="text" if skill else "text2", line=1.15,
                wrap=False, padding=[2, 7, 3, 7], radius=6, background="#e4e8ec" if skill else "#e9edf1",
                shrink=0)


def card(item: WeaponCatalogItemView, art: cc.ChallengeArt):
    attack = f"ATK {item.max_atk}" if item.max_atk and str(item.max_atk) != "--" else ""
    body = ef.column(
        ef.row(text(item.name, 18, weight=700, line=1.15, max_lines=1, shrink=1, minWidth=0),
               ef.spacer(),
               text(attack, 14, weight=700, color="text2", wrap=False, shrink=0) if attack else None,
               gap=8, align="baseline"),
        stars(item.rarity, STAR),
        ef.row(*(term_tag(term, skill) for term, skill in terms(item)), gap=5),
        justify="between", padding=[1, 0], grow=1, shrink=1, minWidth=0)
    return ef.row(tile(item, art), body, gap=13, align="stretch", padding=[10, 14, 10, 10], radius=13,
                  **new_card_style(item.is_new))


def group_panel(group: WeaponCatalogGroupView, view: WeaponCatalogView, art: cc.ChallengeArt):
    added = sum(item.is_new for item in group.items)
    spans: list[Any] = [b.span(f"{len(group.items)} 件", font_weight=700, color="text2"), f" · {group_counts(group)}"]
    if added:
        version = minor_version(view)
        spans += [" · ", b.span(f"{version} 新增 {added}" if version else f"新增 {added}", font_weight=700,
                                color=NEW_TEXT)]
    style = ef._style({"fontSize": 15, "fontWeight": MEDIUM, "color": "text3", "lineHeight": ef.lh(15),
                       "wrap": False})
    count = b.text(spans=spans, style=ef.lifted(15, None, style))
    head = ef.row(text(group.name, 26, weight=700, wrap=False), sc.fade_line(), count, gap=13)
    return ef.panel(head, grid([card(item, art) for item in group.items], COLUMNS, CARD_GAP), padding=PANEL_PAD,
                    gap=16)


def weapon_catalog_document(view: WeaponCatalogView, art: cc.ChallengeArt | None = None) -> PortableDocument:
    art = art or cc.ChallengeArt()
    revision = str(view.source_version or "").split("|", 1)[0]
    head = catalog_head(heading(view), view.source_name,
                        [(str(len(view.groups)), "类型"), (str(view.total_count), "件武器")], "WEAPONS")
    blocks: list[Any] = [group_panel(group, view, art) for group in view.groups]
    blocks.append(sc.footer([f"数据来源 {view.source_name or 'AKEData'} · 发送 ", ("/ef 武器 <名称>", "code"),
                             " 查看武器详情"], revision, size=15))
    return ef.page(*(b.stack(block, style={"margin": [GAP - 16, 0, 0, 0], "gap": 0}) for block in blocks),
                   header=head, title=heading(view))


async def draw_weapon_catalog_card(view: WeaponCatalogView) -> bytes:
    started = perf_counter()
    art = await cc.load_art(image_urls(view))
    document = await asyncio.to_thread(weapon_catalog_document, view, art)
    image = await ef.render(document, width=WIDTH, padding=PADDING, pixel_ratio=PIXEL_RATIO,
                            label="weapon_catalog")
    logger.info(f"[endfield] draw kind=weapon_catalog total={perf_counter() - started:.3f}s")
    return image


__all__ = ["PADDING", "WIDTH", "draw_weapon_catalog_card", "image_urls", "short_term", "terms", "weapon_catalog_document"]
