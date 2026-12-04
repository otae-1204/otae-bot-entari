"""装备图鉴列表（/ef 装备 [套组]）on Afterglow, after the approved ``after_eq_overview_r1`` and
``after_eq_single_changxi`` designs.

Two levels, both 1600 wide in the catalogs' frame (``operator_catalog``):

- the overview (``/ef 装备``): the suits two to a row — the name, 「NEW +n」 when the current minor version added
  pieces, 「N 件 · 护甲 a · 护手 b · 配件 c」, the set effect in a pale box after its 「3件套」 tag, and a strip of
  58px piece thumbnails (all when they fit, else ten and 「+n」); the pieces without a set close the card in a
  six-column panel;
- the detail (a suit, or an attribute filter): a panel per suit with the counts, the set effect and five columns
  of piece cards — the piece, its name, slot and level, and its attributes as icon chips (with 主 / 副 when the
  filter judged them).

New pieces — and suits that have some — take style B.
"""

from __future__ import annotations

import asyncio
import re
from collections import Counter
from collections.abc import Sequence
from functools import lru_cache
from time import perf_counter
from typing import Any

from afterglow_frame import PortableDocument
from afterglow_frame import builders as b
from loguru import logger

from ..catalog.models import (
    EquipmentCatalogGroupView,
    EquipmentCatalogItemView,
    EquipmentCatalogView,
)
from ..providers.assets import item_icon_urls
from ..richtext import rich_tag_at, stray_rich_tag_len
from . import challenge_common as cc
from . import shell as ef
from . import stage_common as sc
from .equipment import attr_icons
from .operator_catalog import (
    GAP,
    NEW_LINE,
    PADDING,
    PIXEL_RATIO,
    RARITY_COLORS,
    WIDTH,
    _new_tab,
    catalog_head,
    first,
    grid,
    new_card_style,
)
from .stage_common import MEDIUM, text

INNER = WIDTH - 2 * PADDING                                           # 1536
SUIT_GAP = 16
SUIT_PAD = (18, 22, 20, 22)
THUMB = 58
THUMB_GAP = 7
#: thumbnails a suit card shows before 「+n」: as many as fit its width
THUMBS = int((((INNER - SUIT_GAP) / 2 - SUIT_PAD[1] - SUIT_PAD[3]) + THUMB_GAP) // (THUMB + THUMB_GAP))
LOOSE_COLUMNS = 6
PIECE_COLUMNS = 5
PIECE_TILE = 72
LOOSE_TILE = 52
SLOTS = ("护甲", "护手", "配件")
COPY = "#3d464f"
COPY_BLUE = "#2468c4"
NEW_TEXT = "#b58200"
ROLE_BADGES = {"main": "主", "sub": "副"}
ROLE_GROUNDS = {"main": "#dce6f2", "sub": "#eae5d8"}
RARITY_NAMES = {"gold": "金色装备", "purple": "紫色装备", "blue": "蓝色装备", "all": "全部稀有度"}
_NUMBER_RE = re.compile(r"[+-]?\d+(?:\.\d+)?%?")


# --- data -----------------------------------------------------------------------------------------------------------


def is_loose(group: EquipmentCatalogGroupView) -> bool:
    """The pieces that belong to no set (「独立装备套组」)."""
    return not group.suit_required_count and not group.suit_effect_description


def is_single(view: EquipmentCatalogView) -> bool:
    """One suit asked for by name: the header already names it."""
    return not view.attribute_filter and len(view.groups) == 1 and view.title == view.groups[0].name


def is_overview(view: EquipmentCatalogView) -> bool:
    """The default listing (every suit), not one suit or an attribute filter."""
    return not view.attribute_filter and not is_single(view)


def heading(view: EquipmentCatalogView) -> str:
    return "装备图鉴" if view.title == "全部装备套组" else view.title


def slot_counts(group: EquipmentCatalogGroupView) -> str:
    counts = Counter(item.slot_type for item in group.items)
    order = [slot for slot in SLOTS if counts.get(slot)] + [slot for slot in counts if slot not in SLOTS]
    return " · ".join(f"{slot} {counts[slot]}" for slot in order)


def added(group: EquipmentCatalogGroupView) -> int:
    return sum(item.is_new for item in group.items)


def minor_version(view: EquipmentCatalogView) -> str:
    match = re.match(r"(\d+)\.(\d+)", str(view.source_version or ""))
    return f"{match.group(1)}.{match.group(2)}" if match else ""


def effect_text(group: EquipmentCatalogGroupView) -> str:
    """The set effect without its leading 「3件套组效果：」 (the tag says it)."""
    return re.sub(r"^\s*\d+\s*件套组效果\s*[：:]\s*", "", group.suit_effect_description or "").strip()


def thumbnails(group: EquipmentCatalogGroupView) -> tuple[list[EquipmentCatalogItemView], int]:
    """The pieces a suit card shows — the new ones first — and how many more there are."""
    items = sorted(group.items, key=lambda item: not item.is_new)
    if len(items) <= THUMBS:
        return items, 0
    return items[:THUMBS - 1], len(items) - (THUMBS - 1)


def ordered_groups(view: EquipmentCatalogView) -> tuple[list[EquipmentCatalogGroupView], list[EquipmentCatalogGroupView]]:
    """The suits, and the set-less pieces' groups (shown last)."""
    return [group for group in view.groups if not is_loose(group)], [group for group in view.groups if is_loose(group)]


# --- art ------------------------------------------------------------------------------------------------------------


def piece_urls(item: EquipmentCatalogItemView) -> tuple[str, ...]:
    return item_icon_urls(item.equipment_id, item.icon_url)


def image_urls(view: EquipmentCatalogView) -> list[str]:
    urls = [url for group in view.groups for item in group.items for url in piece_urls(item)]
    return [url for url in dict.fromkeys(urls) if url]


@lru_cache(maxsize=512)
def _tile(content: bytes | None, side: int, padding: tuple[int, int, int, int], radius: int, line: float,
          rarity_color: str, new: str) -> str:
    """A piece tile: ``side`` square, ``radius``, #eff2f5 → #e4e9ee (``new``: white) with a 1px border
    (rgba(23,27,31,.07); ``new``: #ebd35e), padded ``padding``, the piece contained; a ``line`` px rarity line
    along the bottom; ``new`` = "tab" / "small" draws the 「NEW」 tab (11px / 10px)."""
    from PIL import Image, ImageChops, ImageDraw

    k = ef.PIXEL_RATIO  # drawn on the 2x grid, resampled to the card's PIXEL_RATIO
    pixels = side * k
    outer = cc._rounded_mask((pixels, pixels), radius * k)
    inner = cc._rounded_mask((pixels, pixels), radius * k, inset=k)
    border = (0xEB, 0xD3, 0x5E, 255) if new else (23, 27, 31, round(255 * 0.07))
    result = Image.new("RGBA", (pixels, pixels), border[:3] + (255,))
    result.putalpha(outer.point(lambda value: round(value * border[3] / 255)))
    face = Image.new("RGBA", (pixels, pixels), (255, 255, 255, 255))
    if not new:
        draw = ImageDraw.Draw(face)
        top, bottom = (0xEF, 0xF2, 0xF5), (0xE4, 0xE9, 0xEE)
        for y in range(pixels):
            mix = y / max(1, pixels - 1)
            draw.line([(0, y), (pixels, y)], fill=tuple(round(a + (c - a) * mix) for a, c in zip(top, bottom)) + (255,))
    if content is not None:
        pad_top, pad_right, pad_bottom, pad_left = padding
        width, height = (side - 2 - pad_left - pad_right) * k, (side - 2 - pad_top - pad_bottom) * k
        art = cc._contain(cc._open(content), width, height)
        face.alpha_composite(art, ((1 + pad_left) * k, (1 + pad_top) * k))
    colour = tuple(int(rarity_color.lstrip("#")[i:i + 2], 16) for i in (0, 2, 4))
    ImageDraw.Draw(face).rectangle((0, pixels - round(line * k), pixels, pixels), fill=colour + (255,))
    if new == "tab":
        face.alpha_composite(_new_tab(k), (0, 0))
    elif new == "small":
        face.alpha_composite(_new_tab(k, 10, (1, 5, 2, 4), 6, 0.02), (0, 0))
    face.putalpha(ImageChops.multiply(face.getchannel("A"), inner))
    result.alpha_composite(face)
    return cc._encode(ef.rescaled(result, PIXEL_RATIO))


def tile(item: EquipmentCatalogItemView, art: cc.ChallengeArt, side: int, padding: tuple[int, int, int, int],
         radius: int, line: float, new: str):
    content = first(art, piece_urls(item))
    color = RARITY_COLORS.get(item.rarity, "#8a9296")
    try:
        src = _tile(content, side, padding, radius, line, color, new if item.is_new else "")
    except cc._art_errors():
        logger.debug("[endfield-equipment-catalog] art skipped: {}", item.equipment_id, exc_info=True)
        src = _tile(None, side, padding, radius, line, color, new if item.is_new else "")
    return b.image(src, alt="", fit="fill", style={"width": side, "height": side, "shrink": 0})


# --- text -----------------------------------------------------------------------------------------------------------


def effect_spans(content: str) -> list[Any]:
    """``.suit-copy``: every tagged run and every number blue Bold (#2468c4), the rest plain."""
    result: list[Any] = []

    def plain(value: str) -> None:
        start = 0
        for match in _NUMBER_RE.finditer(value):
            if match.start() > start:
                result.append(value[start:match.start()])
            result.append(b.span(match.group(0), color=COPY_BLUE, font_weight=700))
            start = match.end()
        if start < len(value):
            result.append(value[start:])

    index, buffer = 0, ""
    while index < len(content):
        tag = rich_tag_at(content, index)
        if tag is not None:
            plain(buffer)
            buffer = ""
            _kind, _tag_id, inner, index = tag
            inner = re.sub(r"<[^>]+>", "", inner)
            if inner:
                result.append(b.span(inner, color=COPY_BLUE, font_weight=700))
            continue
        stray = stray_rich_tag_len(content, index)
        if stray:
            index += stray
            continue
        buffer += content[index]
        index += 1
    plain(buffer)
    return result or [""]


def suit_box(group: EquipmentCatalogGroupView, *, grow: bool, padding: Sequence[float], gap: float, line: float):
    """``.suit-box``: the 「N件套」 tag (#2f363d, white 14/700) then the effect 15/500 #3d464f, on #f0f4f8."""
    lines = [part.strip() for part in effect_text(group).split("\n") if part.strip()]
    if not lines:
        return None
    style = ef._style({"fontSize": 15, "fontWeight": MEDIUM, "color": COPY, "lineHeight": ef.lh(15, line)})
    copy = ef.column(*(b.text(spans=effect_spans(part), style=ef.lifted(15, line, style)) for part in lines),
                     gap=4, grow=1, shrink=1, minWidth=0)
    tag = text(f"{group.suit_required_count}件套" if group.suit_required_count else "套组效果", 14, weight=700,
               color="#ffffff", line=1, wrap=False, padding=[3, 8, 4, 8], radius=7, background="#2f363d", shrink=0,
               margin=[3, 0, 0, 0])
    return ef.row(tag, copy, gap=gap, align="start", padding=list(padding), radius=12, background="#f0f4f8",
                  grow=1 if grow else None)


def count_text(group: EquipmentCatalogGroupView, size: float, *, new_label: str = ""):
    """「N 件」 Bold --text-2, 「· 护甲 a · …」 --text-3 (and 「· 1.7 新增 n」 amber Bold)."""
    spans: list[Any] = [b.span(f"{len(group.items)} 件", font_weight=700, color="text2"),
                        f" · {slot_counts(group)}"]
    if new_label:
        spans += [" · ", b.span(new_label, font_weight=700, color=NEW_TEXT)]
    style = ef._style({"fontSize": size, "fontWeight": MEDIUM, "color": "text3", "lineHeight": ef.lh(size),
                       "wrap": False})
    return b.text(spans=spans, style=ef.lifted(size, None, style))


def new_pill(count: int):
    """``.suit-new-pill``: 「NEW +n」 14/800 on the accent, padded 2 8 3, radius 6."""
    return text(f"NEW +{count}", 14, weight=700, color="#22262a", line=1, wrap=False, padding=[2, 8, 3, 8],
                radius=6, background="accent", letterSpacing=14 * 0.02, shrink=0)


# --- overview -------------------------------------------------------------------------------------------------------


def more_tile(count: int):
    """``.ov-more``: 「+n」 15/700 --text-2 on --block, a 1px dashed #cbd3db border, radius 10."""
    return ef.column(text(f"+{count}", 15, weight=700, color="text2", wrap=False), width=THUMB, height=THUMB,
                     radius=10, background="block", align="center", justify="center", shrink=0,
                     border={"width": 1, "color": "#cbd3db", "stroke": "dashed"})


def suit_card(group: EquipmentCatalogGroupView, art: cc.ChallengeArt):
    new = added(group)
    head = ef.row(ef.row(text(group.name, 22, weight=700, wrap=False), new_pill(new) if new else None, gap=10),
                  ef.spacer(), count_text(group, 14), gap=12)
    shown, more = thumbnails(group)
    thumbs = ef.row(*(tile(item, art, THUMB, (4, 4, 5, 4), 10, 3, "small") for item in shown),
                    more_tile(more) if more else None, gap=THUMB_GAP)
    # ``.is-new-suit``: the panel's shadow with an inset 1.5px #ebd35e frame.
    shadow = f"inset 0 0 0 1.5px {NEW_LINE}, 0 8px 24px rgba(217,178,24,0.10)" if new else "panel"
    return b.stack(head, suit_box(group, grow=True, padding=(11, 14), gap=11, line=1.54), thumbs,
                   style={"background": "panel", "radius": 18, "shadow": shadow, "padding": list(SUIT_PAD),
                          "gap": 12, "grow": 1})


def loose_item(item: EquipmentCatalogItemView, art: cc.ChallengeArt):
    """``.sa-item``: the 52px piece, its name 15/700 over the slot 14/500 --text-3."""
    return ef.row(tile(item, art, LOOSE_TILE, (3, 3, 5, 3), 9, 3, "small"),
                  ef.column(text(item.name, 15, weight=700, max_lines=1, minWidth=0),
                            text(item.slot_type, 14, weight=MEDIUM, color="text3", wrap=False),
                            gap=2, grow=1, shrink=1, minWidth=0),
                  gap=10, padding=[7, 10, 7, 7], radius=11, **new_card_style(item.is_new))


def loose_panel(groups: Sequence[EquipmentCatalogGroupView], art: cc.ChallengeArt):
    items = [item for group in groups for item in group.items]
    if not items:
        return None
    merged = EquipmentCatalogGroupView(groups[0].name, items)
    new = added(merged)
    head = ef.row(text(merged.name, 22, weight=700, wrap=False),
                  text("无套装效果", 14, weight=MEDIUM, color="text3", wrap=False),
                  new_pill(new) if new else None, ef.spacer(), count_text(merged, 14), gap=10)
    order = {slot: index for index, slot in enumerate(SLOTS)}
    items = sorted(items, key=lambda item: (order.get(item.slot_type, 9), not item.is_new))
    return ef.panel(head, grid([loose_item(item, art) for item in items], LOOSE_COLUMNS, 10), padding=SUIT_PAD,
                    gap=12)


def overview_blocks(view: EquipmentCatalogView, art: cc.ChallengeArt) -> list[Any]:
    suits, loose = ordered_groups(view)
    rows = [grid([suit_card(group, art) for group in suits], 2, SUIT_GAP)] if suits else []
    return [*rows, loose_panel(loose, art)]


# --- detail ---------------------------------------------------------------------------------------------------------


def attribute_chip(attribute, new: bool, show_role: bool):
    """``.attr-chip``: a 26px chip on --block-2 (on a new card #eef1f4) with the 20px icon; with a role, 「主」 /
    「副」 white Bold on #3a4047 before it and the chip tinted (主 #dce6f2, 副 #eae5d8)."""
    icon = attr_icons(attribute.label, 20, alpha=0.62, pixel_ratio=PIXEL_RATIO)
    if icon is None:
        icon = text(attribute.label[:2], 14, weight=700, color="text2", wrap=False)
    role = ROLE_BADGES.get(attribute.role) if show_role else None
    ground = ROLE_GROUNDS.get(attribute.role) if role else ("#eef1f4" if new else "#e9edf1")
    if not role:
        return ef.row(icon, height=26, padding=[0, 3], radius=6, background=ground, justify="center", shrink=0,
                      minWidth=26)
    badge = ef.row(text(role, 14, weight=700, color="#ffffff", line=1, wrap=False), padding=[0, 5],
                   background="#3a4047", align="center", height=26)
    return b.card(ef.row(badge, icon, gap=4, padding=[0, 5, 0, 0], height=26),
                  style={"radius": 6, "background": ground, "padding": 0, "gap": 0, "shadow": "none", "shrink": 0})


def piece_card(item: EquipmentCatalogItemView, art: cc.ChallengeArt, show_role: bool):
    attributes = [attribute for attribute in item.attributes if attribute.label not in {"防御", "防御力"}]
    body = ef.column(
        text(item.name, 16, weight=700, line=1.22, max_lines=1, minWidth=0),
        ef.row(text(item.slot_type, 14, weight=MEDIUM, color="text2", wrap=False), ef.spacer(),
               text(f"Lv.{item.level}" if item.level else "", 14, weight=MEDIUM, color="text3", wrap=False), gap=6),
        ef.row(*(attribute_chip(attribute, item.is_new, show_role) for attribute in attributes), gap=5),
        justify="between", gap=5, grow=1, shrink=1, minWidth=0)
    return ef.row(tile(item, art, PIECE_TILE, (4, 4, 6, 4), 10, 3.5, "tab"), body, gap=12, align="stretch",
                  padding=[10, 12, 10, 10], radius=13, **new_card_style(item.is_new))


def detail_panel(group: EquipmentCatalogGroupView, view: EquipmentCatalogView, art: cc.ChallengeArt):
    new = added(group)
    version = minor_version(view)
    label = (f"{version} 新增 {new}" if version else f"新增 {new}") if new else ""
    if is_single(view):  # the header carries the suit's name; the panel starts with the counts
        head = ef.row(count_text(group, 15, new_label=label), sc.fade_line(), gap=13)
    else:
        head = ef.row(text(group.name, 24, weight=700, wrap=False),
                      text("无套装效果", 14, weight=MEDIUM, color="text3", wrap=False) if is_loose(group) else None,
                      sc.fade_line(), count_text(group, 15, new_label=label), gap=13)
    order = {slot: index for index, slot in enumerate(SLOTS)}
    items = sorted(group.items, key=lambda item: order.get(item.slot_type, 9))
    return ef.panel(head, suit_box(group, grow=False, padding=(11, 16), gap=12, line=1.56),
                    grid([piece_card(item, art, bool(view.attribute_filter)) for item in items], PIECE_COLUMNS, 11),
                    padding=(20, 26, 22, 26), gap=16)


def detail_blocks(view: EquipmentCatalogView, art: cc.ChallengeArt) -> list[Any]:
    suits, loose = ordered_groups(view)
    return [detail_panel(group, view, art) for group in (*suits, *loose)]


# --- document -------------------------------------------------------------------------------------------------------


def equipment_catalog_document(view: EquipmentCatalogView, art: cc.ChallengeArt | None = None) -> PortableDocument:
    art = art or cc.ChallengeArt()
    revision = str(view.source_version or "").split("|", 1)[0]
    suits = [group for group in view.groups if not is_loose(group)]
    kpis = [(str(view.total_count), "件装备")] if is_single(view) else \
        [(str(len(suits)), "套组"), (str(view.total_count), "件装备")]
    head = catalog_head(heading(view), view.source_name, kpis, "GEAR",
                        subtitle=RARITY_NAMES.get(view.rarity_filter, ""))
    overview = is_overview(view)
    blocks = overview_blocks(view, art) if overview else detail_blocks(view, art)
    command = ("/ef 装备 <套组名>", "code") if overview else ("/ef 装备 <名称>", "code")
    hint = " 查看单套全部装备与词条" if overview else " 查看装备详情"
    blocks.append(sc.footer([f"数据来源 {view.source_name or 'AKEData'} · 发送 ", command, hint], revision, size=15))
    return ef.page(*(b.stack(block, style={"margin": [GAP - 16, 0, 0, 0], "gap": 0}) for block in blocks
                     if block is not None),
                   header=head, title=heading(view))


async def draw_equipment_catalog_card(view: EquipmentCatalogView) -> bytes:
    started = perf_counter()
    art = await cc.load_art(image_urls(view))
    document = await asyncio.to_thread(equipment_catalog_document, view, art)
    image = await ef.render(document, width=WIDTH, padding=PADDING, pixel_ratio=PIXEL_RATIO,
                            label="equipment_catalog")
    logger.info(f"[endfield] draw kind=equipment_catalog total={perf_counter() - started:.3f}s")
    return image


__all__ = ["draw_equipment_catalog_card", "equipment_catalog_document", "image_urls", "is_overview", "thumbnails"]
