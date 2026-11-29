"""图鉴条目卡（/ef 物品｜道具｜敌人｜词条 <名称>、随机图鉴、档案条目）as Afterglow documents: style_audit C·21
``after_{enemy,item,term,xiranite,battery}_r1``.

One 1280-wide 「FILES」 shell for every kind: the §5 header (the kind's accent line; a term takes its own colour)
with the entry's icon in a 96px frame on the right, a first panel with the figures bar, the description and the
flavour text, then one panel per section. Items add 生产配方 (machine, seconds per round, ingredients → product)
and 下游用途 (what this item goes into); enemies 等级成长 / 元素抗性 / 敌人能力; terms 效果数值 / 关联词条 /
关联来源; props 使用效果 / 施放参数; archive entries their place in the archive.
"""

from __future__ import annotations

import asyncio
from collections.abc import Mapping, Sequence
from functools import lru_cache
from time import perf_counter
from typing import Any

from afterglow_frame import PortableDocument
from afterglow_frame import builders as b
from loguru import logger

from otae_bot.infrastructure.rendering.afterglow import svg_uri

from ..encyclopedia.models import (
    TERM_SOURCE_ROLE_NAMES,
    TERM_SOURCE_ROLES,
    ArchiveEntryView,
    EnemyResistanceView,
    EnemyView,
    ItemView,
    PropView,
    RecipeItemView,
    TermView,
)
from ..richtext import (
    rich_tag_at,
    split_rich_lines,
    stray_rich_tag_len,
    strip_rich_tags,
)
from . import challenge_common as cc
from . import shell as ef
from . import stage_common as sc
from .operator import BLUE, NOTE, light_ground_color
from .stage_common import MEDIUM, text

WIDTH = 1280
WATERMARK = "FILES"
CONTENT = WIDTH - 2 * sc.PADDING                # 1220
PANEL_PAD = (24, 26)                             # .x-panel
INNER = CONTENT - 2 * PANEL_PAD[1]               # 1168
PANEL_GAP = 18

#: kind → (header line, 副标题)
KIND_ACCENTS = {
    "item": ("#f8d52e", "物品档案"),
    "prop": ("#21c6d0", "道具档案"),
    "enemy": ("#ff623d", "敌人档案"),
    "term": ("#8a56d6", "词条档案"),
    "archive_entry": ("#286cd6", "档案条目"),
}
RARITY_COLORS = {6: "#e07b1a", 5: "#d49b1a", 4: "#7b56b3", 3: "#3b7dd4", 2: "#4f9a52", 1: "#cfd6dc"}
RARITY_NONE = "#cfd6dc"
ROW_ALT = "#f9fafb"
RESIST_GROUND, WEAK_GROUND = "#fffbef", "#f0f9f2"
OUTPUT_GROUND, OUTPUT_LINE = "#fffbe6", "#e8dc96"
DECO_LINE = "#cfd6dc"
INDEX_GROUND = "#e4e9ee"
ICON_GROUND = (0x2B, 0x2F, 0x35, 255)
HEAD_GROUND = (0x36, 0x39, 0x3E, 255)
HEAD_LINE = (255, 255, 255, round(255 * 0.15))
SOURCE_COLORS = {"apply": "#c44a2d", "enhance": "#237f6f", "trigger": "#5a6570", "consume": "#a88725"}
ARROW = ('<svg xmlns="http://www.w3.org/2000/svg" width="24" height="14" viewBox="0 0 24 14" fill="none">'
         '<path d="M1 7H22M16.5 1.5L22 7L16.5 12.5" stroke="#8b959e" stroke-width="2" stroke-linecap="round" '
         'stroke-linejoin="round"/></svg>')
USES_SHOWN = 12


def lift(name: str) -> float:
    return 0


# --- text -----------------------------------------------------------------------------------------------------------


#: Archive text tags (RichTextStyleTable's nar.* / qu.key, on a light ground): ``nar.mark`` is the redaction
#: block (■■, drawn in its dark mark colour), ``nar.quote`` the italic hand-written quote (no italic face here: the
#: secondary text colour), ``nar.key`` / ``qu.key`` the amber names, ``strike`` the archives' ``<s>``.
ARCHIVE_LOOKS: dict[str, dict[str, Any]] = {
    "nar.mark": {"color": "#444444", "bold": False},
    "nar.quote": {"color": "text2", "bold": False},
    "nar.key": {"color": "#a67c00", "bold": True},
    "qu.key": {"color": "#a67c00", "bold": True},
    "strike": {"strike": True, "bold": False},
    "nar.center": {"bold": False}, "nar.left": {"bold": False}, "nar.right": {"bold": False},
}


#: The common tags when the view has no style for them, as the operator and stage cards draw them: ``ba.vup`` (the
#: figures: 回复量 / 增伤 / 持续秒数) blue Bold, ``ba.info`` the quiet note grey.
DEFAULT_LOOKS: dict[str, dict[str, Any]] = {
    "ba.vup": {"color": BLUE, "bold": True},
    "ba.info": {"color": NOTE, "bold": False},
}


def rich_spans(content: str, styles: Mapping[str, Any] | None = None,
               looks: Mapping[str, Mapping[str, Any]] | None = None) -> list[Any]:
    """``<@id>…</>`` / ``<#id>…</>`` as Bold runs (the tag's colour, darkened for the light ground, when the view
    has term styles); ``looks`` overrides a tag's colour / weight / strikethrough. Nested by depth, stray marks
    dropped."""
    styles = styles or {}
    looks = looks or {}
    runs: list[tuple[str, str | None, bool, bool]] = []

    def walk(value: str, color: str | None, bold: bool, strike: bool) -> None:
        index = 0
        while index < len(value):
            tag = rich_tag_at(value, index)
            if tag is not None:
                _kind, tag_id, inner, index = tag
                look = looks.get(tag_id)
                if look is not None:
                    walk(inner, look.get("color", color), bool(look.get("bold", bold)) or bold,
                         bool(look.get("strike")) or strike)
                    continue
                style = styles.get(tag_id)
                raw = str(getattr(style, "color", "") or "").strip()
                tag_color = light_ground_color(raw if raw.startswith("#") else f"#{raw}") if raw else None
                if tag_color is None and tag_id in DEFAULT_LOOKS:
                    default = DEFAULT_LOOKS[tag_id]
                    walk(inner, default["color"], default["bold"], strike)
                    continue
                walk(inner, tag_color or color, True, strike)
                continue
            stray = stray_rich_tag_len(value, index)
            if stray:
                index += stray
                continue
            if runs and runs[-1][1:] == (color, bold, strike):
                runs[-1] = (runs[-1][0] + value[index], color, bold, strike)
            else:
                runs.append((value[index], color, bold, strike))
            index += 1

    walk(content, None, False, False)
    return [value if (color, bold, strike) == (None, False, False)
            else b.span(value, color=color, font_weight=700 if bold else None, strikethrough=strike or None)
            for value, color, bold, strike in runs]


def rich_text(content: str, size: float, *, weight: int = MEDIUM, color: str = "text", line: float | None = None,
              styles: Mapping[str, Any] | None = None, looks: Mapping[str, Mapping[str, Any]] | None = None,
              lift: float = 0, **style: Any):
    spans = rich_spans(content, styles, looks)
    if all(isinstance(span, str) for span in spans):
        return text("".join(spans), size, weight=weight, color=color, line=line, lift=lift, **style)
    values = ef.lifted(size, line, ef._style({"fontSize": size, "fontWeight": weight, "color": color,
                                              "lineHeight": ef.lh(size, line), **style}))
    if lift:
        values["margin"] = sc.raised(lift, ef._sides(values.get("margin")))
    return b.text(spans=spans, style=values)


def lines_of(content: str) -> list[str]:
    """Source line breaks as separate texts (the renderer draws "\\n" as a space); tags reopened per line."""
    return [line.strip() for line in split_rich_lines(str(content or "").replace("\\n", "\n"))
            if strip_rich_tags(line).strip()]


def number(value: float | None) -> str:
    if value is None:
        return "--"
    return f"{value:,}" if isinstance(value, int) or float(value).is_integer() else f"{value:,.2f}"


# --- art ------------------------------------------------------------------------------------------------------------


def image_urls(view: Any) -> list[str]:
    urls = [getattr(view, "icon_url", "")]
    if isinstance(view, ItemView):
        urls += [stack.icon_url for recipe in view.recipes for stack in (*recipe.inputs, *recipe.outputs)]
        urls += [use.product.icon_url for use in view.uses[:USES_SHOWN]]
    if isinstance(view, ArchiveEntryView):
        urls += [block.image_url for block in view.content if block.kind == "image"]
    return [url for url in dict.fromkeys(urls) if url]


@lru_cache(maxsize=64)
def _head_icon(content: bytes, mode: str) -> str:
    """``.head-avatar``: 96 square, radius 16, #36393e, a 2px white 15 % border; ``cover`` fills the inside,
    ``contain`` sits 8 in; ``badge`` (term icons) is trimmed of its transparent margin and sits 22 in (glyph about 52px; the design's
    untrimmed 20 left the glyph at about 40px)."""
    from PIL import Image, ImageChops

    k = ef.PIXEL_RATIO
    side, line = 96 * k, 2 * k
    outer = cc._rounded_mask((side, side), 16 * k)
    inner = cc._rounded_mask((side, side), 16 * k, inset=line)
    result = Image.new("RGBA", (side, side), HEAD_GROUND)
    result.putalpha(outer)
    inside = Image.new("RGBA", (side, side), (0, 0, 0, 0))
    if mode == "cover":
        inside.alpha_composite(cc._cover(cc._open(content), side - 2 * line, side - 2 * line), (line, line))
    else:
        pad = (8 if mode == "contain" else 22) * k
        source = cc._open(content)
        if mode == "badge":  # term icons carry wide transparent margins: trim them so the glyph fills the frame
            box = source.getchannel("A").getbbox()
            source = source.crop(box) if box else source
        inside.alpha_composite(cc._contain(source, side - 2 * pad, side - 2 * pad), (pad, pad))
    inside.putalpha(ImageChops.multiply(inside.getchannel("A"), inner))
    result.alpha_composite(inside)
    ring = Image.new("RGBA", (side, side), HEAD_LINE[:3] + (0,))
    ring.putalpha(ImageChops.subtract(outer, inner).point(lambda value: round(value * HEAD_LINE[3] / 255)))
    result.alpha_composite(ring)
    return cc._encode(result)


@lru_cache(maxsize=256)
def _small_icon(content: bytes | None, size: int, radius: int, pad: int) -> str:
    """A dark rounded frame (#2b2f35) with the item contained ``pad`` in: ``.rcp-ico`` 34 / 8 / 2."""
    from PIL import Image

    k = ef.PIXEL_RATIO
    side = size * k
    result = Image.new("RGBA", (side, side), ICON_GROUND)
    result.putalpha(cc._rounded_mask((side, side), radius * k))
    if content is not None:
        inner = side - 2 * pad * k
        result.alpha_composite(cc._contain(cc._open(content), inner, inner), (pad * k, pad * k))
    return cc._encode(result)


def head_icon_src(art: cc.ChallengeArt, url: str, mode: str) -> str | None:
    content = art.get(url)
    if content is None:
        return None
    try:
        return _head_icon(content, mode)
    except cc._art_errors():
        logger.debug("[endfield-ency] header icon skipped: {}", url, exc_info=True)
        return None


def small_icon_src(art: cc.ChallengeArt, url: str, size: int = 34) -> str:
    content = art.get(url)
    try:
        return _small_icon(content, size, 8, 2)
    except cc._art_errors():
        logger.debug("[endfield-ency] icon skipped: {}", url, exc_info=True)
        return _small_icon(None, size, 8, 2)


# --- shell ----------------------------------------------------------------------------------------------------------


def header(title: str, subtitle: str, *, accent: str, art: cc.ChallengeArt, icon_url: str, mode: str):
    src = head_icon_src(art, icon_url, mode) if icon_url else None
    side = b.stack(b.image(src, alt="", fit="fill", style={"width": 96, "height": 96, "shrink": 0}),
                   style={"width": 96, "height": 96, "radius": 16, "shadow": "0 6px 16px rgba(0,0,0,0.32)",
                          "gap": 0, "shrink": 0}) if src else None
    return ef.header(title, source=sc.SOURCE, watermark=WATERMARK, subtitle=subtitle or None, side=side,
                     accent=accent, width=WIDTH, align="center")


def panel(*children: Any):
    return ef.panel(*children, padding=PANEL_PAD, gap=PANEL_GAP)


def section_head(title: str, count: str = ""):
    """``.sec-head``: 24/700, the fading hairline, the count 15/500 --text-3."""
    return sc.section_head(title, count or None, count_size=15, title_lift=lift("sec_title"),
                           count_lift=lift("sec_count"))


def _rule():
    return b.stack(style={"width": 1, "background": "line", "margin": [4, -1, 4, 0], "gap": 0, "shrink": 0})


def stat_bar(cells: Sequence[tuple[str, str]]):
    """``.stat-bar``: --block, radius 14, padded 14 / 0; equal cells padded 2 / 20, the label 14/500 --text-3
    6 above the value 20/700, a 1px --line between them."""
    cells = [(label, value) for label, value in cells if value]
    if not cells:
        return None
    items: list[Any] = []
    for index, (label, value) in enumerate(cells):
        if index:
            items.append(_rule())
        items.append(ef.column(text(label, 14, weight=MEDIUM, color="text3", wrap=False, lift=lift("stat_label")),
                               text(value, 20, weight=700, max_lines=1, lift=lift("stat_value")),
                               gap=6, padding=[2, 20], width=0, grow=1, minWidth=0))
    return ef.row(*items, align="stretch", padding=[14, 0], radius=14, background="block")


def prose(content: str, styles: Mapping[str, Any] | None = None):
    """``.prose``: 16/500 at 1.7, --text; tagged words Bold."""
    lines = lines_of(content)
    if not lines:
        return None
    return ef.column(*(rich_text(line, 16, line=1.7, styles=styles, lift=lift("prose")) for line in lines))


def deco_box(content: str):
    """``.deco-box``: --block, radius 12, padded 13 / 16, a 4px #cfd6dc left line; 15/500 at 1.68, --text-2."""
    lines = lines_of(content)
    if not lines:
        return None
    return ef.column(*(rich_text(line, 15, color="text2", line=1.68, lift=lift("deco")) for line in lines),
                     padding=[13, 16], radius=12, background="block",
                     border={"left": {"width": 4, "color": DECO_LINE}})


def pills(values: Sequence[str]):
    """``.pill-grid``: wrapping, 9 apart; ``.pill``: --block, radius 10, padded 8 / 15, 15/500."""
    return b.stack(*(text(value, 15, weight=MEDIUM, wrap=False, lift=lift("pill"),
                          padding=[8, 15], radius=10, background="block") for value in values),
                   direction="row", wrap=True, style={"gap": 9})


def muted(content: str):
    return text(content, 15, weight=MEDIUM, color="text3", lift=lift("muted"))


def footer(revision: str):
    return sc.footer(["数据来源 AKEData · 终末地图鉴档案"], str(revision or "").split("|", 1)[0], size=14,
                     lift=lift("footer"))


def document(view: Any, *, title: str, subtitle: str, accent: str, icon_mode: str, art: cc.ChallengeArt,
             panels: Sequence[Any]) -> PortableDocument:
    return sc.page(*panels, footer(getattr(view, "revision", "") or getattr(view, "version", "")),
                   header=header(title, subtitle, accent=accent, art=art, icon_url=getattr(view, "icon_url", ""),
                                 mode=icon_mode),
                   title=title)


def index_pill(index: int):
    """``.ab-idx``: at least 28 × 22, padded 0 / 6, radius 6, #e4e9ee; 14/700 --text-2, centred."""
    return b.stack(text(f"{index:02d}", 14, weight=700, color="text2", line=1, wrap=False, lift=lift("idx")),
                   style={"minWidth": 28, "height": 22, "padding": [0, 6], "radius": 6, "background": INDEX_GROUND,
                          "align": "center", "justify": "center", "gap": 0, "shrink": 0})


def numbered(lines: Sequence[tuple[str, str]], styles: Mapping[str, Any] | None = None):
    """``.ab-list``: cards 10 apart on --block, radius 12, padded 14 / 18. A named entry: the index and the name
    17/700, 6 above the text 15/500 at 1.62 --text-2; an unnamed one: the index 12 before the text in --text."""
    cards = []
    for index, (name, body) in enumerate(lines, start=1):
        if name:
            cards.append(ef.column(
                ef.row(index_pill(index), text(name, 17, weight=700, lift=lift("ab_name")), gap=10),
                *(rich_text(part, 15, color="text2", line=1.62, styles=styles, lift=lift("ab_text"))
                  for part in lines_of(body)),
                gap=6, padding=[14, 18], radius=12, background="block"))
        else:
            cards.append(ef.row(
                index_pill(index),
                ef.column(*(rich_text(part, 15, line=1.62, styles=styles, lift=lift("ab_text"))
                            for part in lines_of(body)), grow=1, minWidth=0),
                gap=12, align="start", padding=[14, 18], radius=12, background="block"))
    return ef.column(*cards, gap=10)


def grid(cells: Sequence[Any], columns: int, *, gap: float = 10):
    width = (INNER - gap * (columns - 1)) / columns
    rows = []
    for start in range(0, len(cells), columns):
        rows.append(ef.row(*(b.stack(cell, style={"width": width, "shrink": 0, "gap": 0})
                             for cell in cells[start:start + columns]), gap=gap, align="stretch"))
    return ef.column(*rows, gap=gap)


def table_row(cells: Sequence[Any], widths: Sequence[float | None], *, background: str | None = None,
              height: float | None = None):
    """``.v-head`` / ``.v-row``: fixed columns (``None`` takes the rest), padded 0 / 18; rows at least 46 high,
    radius 10."""
    items = []
    for cell, width in zip(cells, widths, strict=True):
        style = {"gap": 0, "minWidth": 0}
        style.update({"width": width, "shrink": 0} if width is not None else {"grow": 1, "width": 0})
        items.append(b.stack(cell, style=style))
    return ef.row(*items, padding=[0, 18], radius=10 if background else None, background=background,
                  minHeight=height)


# --- items ----------------------------------------------------------------------------------------------------------


def stack_chip(stack: RecipeItemView, art: cc.ChallengeArt, *, output: bool = False):
    """``.rcp-item``: white (a product: #fffbe6, #e8dc96 line), a 1px --line border with a 2.5px rarity bottom,
    radius 10, padded 6 / 12 / 6 / 7: the 34px icon, 9, the name 15/700, 9, 「×N」 14/700 --text-2."""
    rarity = RARITY_COLORS.get(stack.rarity, RARITY_NONE)
    line = OUTPUT_LINE if output else "line"
    return ef.row(
        b.image(small_icon_src(art, stack.icon_url), alt="", fit="fill", style={"width": 34, "height": 34,
                                                                                "shrink": 0}),
        text(stack.name, 15, weight=700, wrap=False, lift=lift("rcp_name")),
        text(f"×{stack.count}", 14, weight=700, color="text2", wrap=False, lift=lift("rcp_qty")),
        gap=9, padding=[6, 12, 6, 7], radius=10, background=OUTPUT_GROUND if output else "#ffffff", shrink=0,
        border={"top": {"width": 1, "color": line}, "left": {"width": 1, "color": line},
                "right": {"width": 1, "color": line}, "bottom": {"width": 2.5, "color": rarity}},
    )


def _plus():
    return text("+", 18, weight=700, color="text3", line=1, wrap=False, lift=lift("plus"))


def _joined(chips: Sequence[Any]) -> list[Any]:
    joined: list[Any] = []
    for index, chip in enumerate(chips):
        if index:
            joined.append(_plus())
        joined.append(chip)
    return joined


def recipe_row(recipe, art: cc.ChallengeArt):
    """``.rcp-row``: --block, radius 14, padded 12 / 16: the machine (138 wide, a 1px --line on its right, padded
    16 on that side: the name 15/700, 2 above 「Ns / 轮」 14/500 --text-3), 16, then the ingredients joined by
    「+」, the arrow in a 40px column and the products right-aligned in 210, 14 apart."""
    machine = ef.column(text(recipe.machine, 15, weight=700, max_lines=1, lift=lift("mach_name")),
                        text(f"{recipe.seconds:g}s / 轮", 14, weight=MEDIUM, color="text3", wrap=False,
                             lift=lift("mach_cycle")) if recipe.seconds else None,
                        gap=2, width=138, shrink=0, padding=[0, 16, 0, 0], border={"right": {"width": 1,
                                                                                              "color": "line"}})
    ingredients = b.stack(*_joined([stack_chip(stack, art) for stack in recipe.inputs]), direction="row",
                          wrap=True, style={"gap": 9, "align": "center", "grow": 1, "width": 0, "minWidth": 0})
    arrow = b.stack(b.image(svg_uri(ARROW), alt="", style={"width": 24, "height": 14}),
                    style={"width": 40, "shrink": 0, "align": "center", "justify": "center", "gap": 0})
    products = b.stack(*_joined([stack_chip(stack, art, output=True) for stack in recipe.outputs]),
                       direction="row", wrap=True,
                       style={"gap": 9, "align": "center", "justify": "end", "width": 210, "shrink": 0})
    return ef.row(machine, ef.row(ingredients, arrow, products, gap=14, grow=1, minWidth=0), gap=16,
                  padding=[12, 16], radius=14, background="block")


def use_card(use, art: cc.ChallengeArt):
    """``.use-card``: --block, radius 11, padded 8 / 11, a 2.5px rarity bottom line: the 34px icon, 10, the product
    15/700 2 above the machine 14/500 --text-3."""
    product = use.product
    return ef.row(
        b.image(small_icon_src(art, product.icon_url), alt="", fit="fill",
                style={"width": 34, "height": 34, "shrink": 0}),
        ef.column(text(product.name, 15, weight=700, max_lines=1, lift=lift("use_name")),
                  text(use.machine, 14, weight=MEDIUM, color="text3", max_lines=1, lift=lift("use_machine"))
                  if use.machine else None,
                  gap=2, grow=1, minWidth=0),
        gap=10, padding=[8, 11], radius=11, background="block",
        border={"bottom": {"width": 2.5, "color": RARITY_COLORS.get(product.rarity, RARITY_NONE)}},
    )


def item_document(view: ItemView, art: cc.ChallengeArt) -> PortableDocument:
    accent, kind = KIND_ACCENTS["item"]
    facts = [("物品分类", view.type_name), ("稀有度", f"{view.rarity}★" if view.rarity else "")]
    if view.recipes:
        facts.append(("生产配方", f"{len(view.recipes)} 条"))
    if view.uses:
        facts.append(("下游用途", f"{len(view.uses)} 项"))
    if view.obtain_ways:
        facts.append(("获取途径", f"{len(view.obtain_ways)} 条"))
    elif not view.recipes and not view.no_obtain_hint:
        facts.append(("获取途径", "暂无"))
    panels: list[Any] = [panel(stat_bar(facts), prose(view.description), deco_box(view.deco_description))]
    if view.specs:
        panels.append(panel(section_head(view.spec_title or "参数"), stat_bar(view.specs)))
    if view.recipes:
        panels.append(panel(section_head("生产配方", f"{len(view.recipes)} 条配方"),
                            ef.column(*(recipe_row(recipe, art) for recipe in view.recipes), gap=10)))
    if view.uses:
        shown = sorted(view.uses, key=lambda use: -(use.product.rarity or 0))[:USES_SHOWN]
        count = (f"前 {USES_SHOWN} / 共 {len(view.uses)} 项" if len(view.uses) > USES_SHOWN
                 else f"{len(view.uses)} 项产物")
        panels.append(panel(section_head("下游用途", count), grid([use_card(use, art) for use in shown], 4)))
    if view.obtain_ways or not view.recipes:
        panels.append(panel(section_head("获取途径", f"{len(view.obtain_ways)} 条" if view.obtain_ways else ""),
                            pills(view.obtain_ways) if view.obtain_ways
                            else muted(view.no_obtain_hint or "暂无记录")))
    return document(view, title=view.name or view.item_id, subtitle=kind, accent=accent, icon_mode="contain",
                    art=art, panels=panels)


# --- props ----------------------------------------------------------------------------------------------------------


def _seconds(value: float | None) -> str:
    return f"{value:g} 秒" if value else ""


def prop_document(view: PropView, art: cc.ChallengeArt) -> PortableDocument:
    accent, kind = KIND_ACCENTS["prop"]
    facts = [("道具分类", view.type_name), ("稀有度", f"{view.rarity}★" if view.rarity else ""),
             ("使用效果", f"{len(view.effect_lines)} 条" if view.effect_lines else "")]
    params = [("持续时间", _seconds(view.duration)), ("冷却", _seconds(view.cooldown)),
              ("施放", _seconds(view.cast_time)), ("装填", f"{view.charge_count} 次" if view.charge_count else ""),
              ("回复上限", f"{view.recover_upper_count} 次" if view.recover_upper_count else ""),
              ("持续生效", "是" if view.is_persistent else "")]
    params = [(label, value) for label, value in params if value]
    panels: list[Any] = [panel(stat_bar(facts))]
    if view.effect_lines:
        panels.append(panel(section_head("使用效果", f"{len(view.effect_lines)} 条"),
                            numbered([("", line) for line in view.effect_lines], view.term_styles)))
    if params:
        panels.append(panel(section_head("施放参数", f"{len(params)} 项"), stat_bar(params)))
    return document(view, title=view.name or view.item_id, subtitle=kind, accent=accent, icon_mode="contain",
                    art=art, panels=panels)


# --- enemies --------------------------------------------------------------------------------------------------------


def resist_headline(row: EnemyResistanceView) -> tuple[str, str]:
    percent = row.percent
    if percent is None:
        return "未提供", "std"
    if abs(percent - 100.0) < 1e-6:
        return "标准", "std"
    if percent < 100.0:
        return f"抗 {100.0 - percent:g}%", "res"
    return f"易伤 {percent - 100.0:g}%", "weak"


def _hex(value: str, default: str = "#8a9296") -> str:
    raw = str(value or "").lstrip("#")
    return f"#{raw}" if len(raw) in (3, 6) and all(c in "0123456789abcdefABCDEF" for c in raw) else default


def resist_cards(rows: Sequence[EnemyResistanceView]):
    """``.res-card``: five columns 10 apart; --block (resisted #fffbef, weak #f0f9f2), radius 12, a 3px element top
    line, padded 11 / 14 / 12: the element 14/500 --text-2, the headline 20/700 (standard: 500 --text-3), 「受伤 N%」
    14/500 --text-3, 4 apart."""
    cards = []
    for row in rows:
        headline, kind = resist_headline(row)
        cards.append(ef.column(
            text(row.label, 14, weight=MEDIUM, color="text2", wrap=False, lift=lift("res_label")),
            text(headline, 20, weight=MEDIUM if kind == "std" else 700, color="text3" if kind == "std" else "text",
                 wrap=False, lift=lift("res_value")),
            text(f"受伤 {row.percent:g}%" if row.percent is not None else "--", 14, weight=MEDIUM, color="text3",
                 wrap=False, lift=lift("res_sub")),
            gap=4, padding=[11, 14, 12, 14], radius=12,
            background={"res": RESIST_GROUND, "weak": WEAK_GROUND}.get(kind, "block"),
            border={"top": {"width": 3, "color": _hex(row.color)}},
        ))
    return grid(cards, 5)


def stats_table(view: EnemyView):
    """``.v-table.is-stats``: the head 14/500 --text-3 (4 above the rows), then rows 6 apart alternating --block /
    #f9fafb: 「Lv.N」 16/700 --text-2 in 120, the three figures 17/700 right-aligned."""
    widths = [120, None, None, None]
    head = table_row([text(label, 14, weight=MEDIUM, color="text3", wrap=False, lift=lift("th"),
                           **({"textAlign": "end"} if index else {}))
                      for index, label in enumerate(("等级", "生命", "攻击", "防御"))], widths)
    rows = [table_row([text(f"Lv.{stat.level}", 16, weight=700, color="text2", wrap=False, lift=lift("lv")),
                       *(text(number(value), 17, weight=700, wrap=False, textAlign="end", lift=lift("num"))
                         for value in (stat.hp, stat.attack, stat.defense))],
                      widths, background="block" if index % 2 == 0 else ROW_ALT, height=46)
            for index, stat in enumerate(view.stats)]
    return ef.column(b.stack(head, style={"margin": [0, 0, -2, 0], "gap": 0}), *rows, gap=6)


def enemy_document(view: EnemyView, art: cc.ChallengeArt) -> PortableDocument:
    accent, kind = KIND_ACCENTS["enemy"]
    subtitle = kind + (f" · 别名 · {view.nickname}" if view.nickname and view.nickname != view.name else "")
    facts = [("分类", view.display_type_name), ("实例变体", f"{view.variant_count} 个" if view.variant_count else ""),
             ("初始霸体/韧性", str(view.poise) if view.poise else ""),
             ("对塔攻击", f"{view.tower_attack:g}" if view.tower_attack else "")]
    regions = view.distributions and ef.row(
        text("出现区域", 14, weight=700, color="text3", wrap=False, lift=lift("region")), pills(view.distributions),
        gap=12, padding=[14, 0, 0, 0], border={"top": {"width": 1, "color": "lineSoft"}})
    panels: list[Any] = [panel(stat_bar(facts), prose(view.description), regions or None)]
    if view.stats:
        count = (f"{len(view.stats)} / {view.stat_node_count} 个节点" if view.stat_node_count > len(view.stats)
                 else f"{view.stat_node_count or len(view.stats)} 个节点")
        panels.append(panel(section_head("等级成长", count), stats_table(view)))
    if view.resistances:
        panels.append(panel(section_head("元素抗性", "受伤比例越低越抗"), resist_cards(view.resistances)))
    elif view.resistance_template_count:
        panels.append(panel(section_head("元素抗性"), muted(f"{view.resistance_template_count} 种属性模板，抗性不唯一")))
    if view.abilities:
        panels.append(panel(section_head("敌人能力", f"{len(view.abilities)} 项"),
                            numbered([(ability.name, ability.description) for ability in view.abilities])))
    return document(view, title=view.name or view.template_id, subtitle=subtitle, accent=accent, icon_mode="cover",
                    art=art, panels=panels)


# --- terms ----------------------------------------------------------------------------------------------------------


def value_cell(value: str):
    """``.v-val``: the number 17/700 with its unit 14/500 --text-2, 2 apart, centred."""
    import re

    match = re.match(r"^(-?[0-9.]+)\s*(.*)$", str(value))
    number_part, unit = match.groups() if match else (str(value), "")
    return b.text(spans=[b.span(number_part, font_size=17, font_weight=700, color="text"),
                         unit and b.span(" " + unit if not unit.startswith("%") else unit, font_size=14,
                                         font_weight=MEDIUM, color="text2")],
                  style=ef.lifted(17, None, {"fontSize": 17, "lineHeight": ef.lh(17), "textAlign": "center",
                                             "wrap": False}))


def values_table(view: TermView):
    """``.v-table.is-vals``: the item (15/700, its calc 14/500 --text-3 8 after) and four 120px level columns."""
    widths = [None, 120, 120, 120, 120]
    head = table_row([text(label, 14, weight=MEDIUM, color="text3", wrap=False, lift=lift("th"),
                           **({"textAlign": "center"} if index else {}))
                      for index, label in enumerate(("项目", "Lv1", "Lv2", "Lv3", "Lv4"))], widths)
    rows = []
    for index, row in enumerate(view.values):
        label = b.text(spans=[b.span(row.label, font_size=15, font_weight=700, color="text"),
                              row.calc and b.span("  " + row.calc, font_size=14, font_weight=MEDIUM, color="text3")],
                       max_lines=1, style=ef.lifted(15, None, {"fontSize": 15, "lineHeight": ef.lh(15)}))
        background = "block" if index % 2 == 0 else ROW_ALT
        if len(row.values) == 1:
            rows.append(table_row([label, value_cell(row.values[0])], [None, 480], background=background, height=46))
        else:
            values = list(row.values[:4]) + [""] * (4 - len(row.values[:4]))
            rows.append(table_row([label, *(value_cell(value) if value else None for value in values)], widths,
                                  background=background, height=46))
    return ef.column(b.stack(head, style={"margin": [0, 0, -2, 0], "gap": 0}), *rows, gap=6)


def sources_block(view: TermView):
    """``.src-group``: the role pill (施加 / 增强 / 触发 / 消耗 colours, 14/700 white, padded 4 / 11 / 5, radius 8)
    and the count; rows in two columns 8 apart (--block, radius 10, padded 10 / 14): the name 15/700 and, right,
    「类型 · 技能」 14/500 --text-2."""
    groups = []
    for role in TERM_SOURCE_ROLES:
        rows = [source for source in view.sources if source.role == role]
        if not rows:
            continue
        cells = [ef.row(text(source.name, 15, weight=700, wrap=False, shrink=0, lift=lift("src_name")),
                        ef.spacer(),
                        text(" · ".join(part for part in (source.kind, source.skill) if part), 14, weight=MEDIUM,
                             color="text2", max_lines=1, shrink=1, minWidth=0, textAlign="end",
                             lift=lift("src_detail")),
                        gap=12, align="baseline", padding=[10, 14], radius=10, background="block")
                 for source in rows]
        groups.append(ef.column(
            ef.row(text(TERM_SOURCE_ROLE_NAMES[role], 14, weight=700, color="#ffffff", line=1, wrap=False,
                        padding=[4, 11, 5, 11], radius=8, background=SOURCE_COLORS.get(role, "#5a6570"),
                        lift=lift("src_pill")),
                   text(f"{len(rows)} 条", 14, weight=MEDIUM, color="text3", wrap=False, lift=lift("src_count")),
                   gap=10),
            grid(cells, 2, gap=8), gap=8))
    rest = view.source_total - len(view.sources)
    return ef.column(*groups, muted(f"还有 {rest} 条来源") if rest > 0 else None, gap=16)


def term_document(view: TermView, art: cc.ChallengeArt) -> PortableDocument:
    accent = _hex(view.color, KIND_ACCENTS["term"][0])
    facts = [("词条分类", view.family), ("关联词条", f"{len(view.related)} 个" if view.related else "无"),
             ("技能来源", f"{view.source_total} 条" if view.source_total else "")]
    panels: list[Any] = [panel(stat_bar(facts), prose(view.summary))]
    if view.values:
        panels.append(panel(section_head("效果数值", "异常等级 Lv1–4"), values_table(view),
                            text(view.values_note, 14, weight=MEDIUM, color="text3", line=1.55, lift=lift("note"))
                            if view.values_note else None))
    labels = view.related_names or view.related
    if labels:
        panels.append(panel(section_head("关联词条", f"{len(labels)} 个"), pills(labels)))
    if view.sources:
        panels.append(panel(section_head("关联来源", f"{view.source_total} 条"), sources_block(view)))
    elif view.mention_total:
        panels.append(panel(section_head("关联来源"),
                            muted(f"暂无直接来源 · 另有 {view.mention_total} 处技能文本提及")))
    return document(view, title=view.name or view.term_id, subtitle=KIND_ACCENTS["term"][1], accent=accent,
                    icon_mode="badge", art=art, panels=panels)


# --- archive entries ------------------------------------------------------------------------------------------------


@lru_cache(maxsize=32)
def _illustration(content: bytes) -> tuple[str, int, int]:
    """An archive illustration at most the panel's inner width (at the render's pixel ratio), corners radius 12;
    ``(src, logical width, logical height)``."""
    from PIL import Image, ImageChops

    k = ef.PIXEL_RATIO
    image = cc._open(content)
    width = min(INNER, image.width)
    height = max(1, round(image.height * width / image.width))
    scaled = image.resize((width * k, height * k), Image.LANCZOS)
    scaled.putalpha(ImageChops.multiply(scaled.getchannel("A"), cc._rounded_mask(scaled.size, 12 * k)))
    return cc._encode(scaled), width, height


def illustration(art: cc.ChallengeArt, url: str):
    content = art.get(url)
    if content is None:
        return None
    try:
        src, width, height = _illustration(content)
    except cc._art_errors():
        logger.debug("[endfield-ency] archive illustration skipped: {}", url, exc_info=True)
        return None
    return ef.row(b.image(src, alt="", fit="fill", style={"width": width, "height": height, "shrink": 0}),
                  justify="center")


def archive_body(view: ArchiveEntryView, art: cc.ChallengeArt):
    """正文: paragraphs 16/500 at 1.75 (centred / right-aligned as the archive sets them), 10 apart; a blank line
    for ``nar.enter``; illustrations centred at most the panel's width."""
    parts: list[Any] = []
    for block in view.content:
        if block.kind == "image":
            parts.append(illustration(art, block.image_url))
        elif block.kind == "break":
            parts.append(b.stack(style={"height": 12, "gap": 0}))
        else:
            parts.append(rich_text(block.text, 16, line=1.75, looks=ARCHIVE_LOOKS, lift=lift("archive"),
                                   textAlign={"center": "center", "right": "end"}.get(block.align)))
    return ef.column(*parts, gap=10)


def archive_document(view: ArchiveEntryView, art: cc.ChallengeArt) -> PortableDocument:
    accent, kind = KIND_ACCENTS["archive_entry"]
    group = " · ".join(part for part in (view.group_name, view.group_sub_name) if part)
    facts = [("档案页", view.page_name), ("分类", view.category_name), ("分组", group), ("版本", view.version)]
    panels: list[Any] = [panel(stat_bar(facts) or muted("暂无目录信息"))]
    if view.content:
        panels.append(panel(section_head(view.content_title or "正文"), archive_body(view, art)))
    # Names may carry the redaction tag too (「<@nar.mark>■■■</>文明…协定」): the header draws them plain.
    return document(view, title=strip_rich_tags(view.name).strip() or view.item_id, subtitle=kind, accent=accent,
                    icon_mode="contain", art=art, panels=panels)


# --- drawing --------------------------------------------------------------------------------------------------------


BUILDERS = {ItemView: item_document, PropView: prop_document, EnemyView: enemy_document, TermView: term_document,
            ArchiveEntryView: archive_document}
KINDS = {ItemView: "item", PropView: "prop", EnemyView: "enemy", TermView: "term", ArchiveEntryView: "archive_entry"}


def entry_document(view: Any, art: cc.ChallengeArt | None = None) -> PortableDocument:
    return BUILDERS[type(view)](view, art or cc.ChallengeArt())


async def draw_entry_card(view: Any) -> bytes:
    started = perf_counter()
    art = await cc.load_art(image_urls(view))
    built = await asyncio.to_thread(entry_document, view, art)
    image = await sc.render(built, width=WIDTH, label=f"ency-{KINDS[type(view)]}")
    logger.info(f"[endfield] draw kind={KINDS[type(view)]} total={perf_counter() - started:.3f}s")
    return image


__all__ = [
    "WIDTH",
    "draw_entry_card",
    "entry_document",
    "image_urls",
    "resist_headline",
    "rich_spans",
]
