"""干员图鉴列表（/ef 干员）on Afterglow, after the approved ``after_operator_catalog_r9`` design.

1600 wide on a 32 page, 18 between the blocks: the dark head (title, the element and operator counts, an
``OPERATOR`` watermark), then a panel per element — its emblem (the element glyph trimmed and centred on the
element colour), name, a fading line and the per-profession counts — over five columns of compact cards: the
portrait with a 3.5px rarity line under it, the name, the rarity stars, the profession with its icon and the weapon
type. Operators added in the current minor version get a white card with a thin yellow frame and a ``NEW`` tab on
the portrait (style B).
"""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
from functools import lru_cache
from time import perf_counter
from typing import Any

from afterglow_frame import PortableDocument
from afterglow_frame import builders as b
from loguru import logger

from ..catalog.models import (
    OperatorCatalogElementView,
    OperatorCatalogItemView,
    OperatorCatalogView,
)
from ..paths import IMAGE_DIR
from ..providers.assets import (
    element_icon_urls,
    operator_icon_urls,
    profession_icon_urls,
)
from . import challenge_common as cc
from . import shell as ef
from . import stage_common as sc
from .operator import share
from .stage_common import MEDIUM, text

WIDTH = 1600
PADDING = 32
#: The catalogs (operators, weapons, equipment) are large cards (an image per entry, up to ~3300 tall): rendered
#: and their images baked at 1.5x.
PIXEL_RATIO = ef.LARGE_PIXEL_RATIO
GAP = 18
PANEL_PAD = (20, 26, 22, 26)
INNER = WIDTH - 2 * PADDING - PANEL_PAD[1] - PANEL_PAD[3]          # 1484
COLUMNS = 5
CARD_GAP = 12
AVATAR = 82
RARITY_LINE = 3.5
STAR = 18
STAR_PAD = 3                                                          # room round a star for its shadow
EMBLEM = 38
EMBLEM_GLYPH = 22
#: ``--rar``: the portrait's bottom line by rarity
RARITY_COLORS = {6: "#e05836", 5: "#d49b1a", 4: "#835cb8", 3: "#3b7dd4", 2: "#8a9296", 1: "#8a9296"}
#: ``.el-emblem`` grounds
ELEMENT_COLORS = {"物理": "#5c646d", "灼热": "#d9573b", "电磁": "#d49b1a", "寒冷": "#239aa8", "自然": "#649622"}
NEW_LINE = "#ebd35e"


# --- data -----------------------------------------------------------------------------------------------------------


def operators(element: OperatorCatalogElementView) -> list[OperatorCatalogItemView]:
    """The element's operators by rarity (high first), then profession and name."""
    return sorted((item for job in element.professions for item in job.items),
                  key=lambda item: (-item.rarity, item.profession, item.name))


def heading(view: OperatorCatalogView) -> str:
    return view.title if view.element_filter or view.profession_filter else "干员图鉴"


def profession_counts(element: OperatorCatalogElementView) -> str:
    return " · ".join(f"{job.name} {len(job.items)}" for job in element.professions)


# --- art ------------------------------------------------------------------------------------------------------------


def avatar_urls(item: OperatorCatalogItemView) -> tuple[str, ...]:
    return operator_icon_urls(item.operator_id, item.icon_url)


def element_urls(element: OperatorCatalogElementView) -> tuple[str, ...]:
    return element_icon_urls(element.name, element.icon_url)


def profession_urls(name: str, url: str = "") -> tuple[str, ...]:
    return profession_icon_urls(name, url)


def image_urls(view: OperatorCatalogView) -> list[str]:
    urls: list[str] = []
    for element in view.elements:
        urls.extend(element_urls(element))
        for job in element.professions:
            urls.extend(profession_urls(job.name, job.icon_url))
            for item in job.items:
                urls.extend(avatar_urls(item))
    return [url for url in dict.fromkeys(urls) if url]


def first(art: cc.ChallengeArt, urls: Sequence[str]) -> bytes | None:
    return next((content for content in (art.get(url) for url in urls) if content is not None), None)


@lru_cache(maxsize=4)
def star_src(size: int = STAR) -> str:
    """``.star-ico``: ``size`` px, ``drop-shadow(0 1px 1.5px rgba(23,27,31,.38))``, ``STAR_PAD`` round it."""
    return cc._shadowed((IMAGE_DIR / "rarity-star.png").read_bytes(), size, 1, 1.5, 0.38, (23, 27, 31), STAR_PAD,
                        PIXEL_RATIO)


def stars(count: int, size: int = STAR):
    """``.ht-stars``: the rarity stars, 3 apart, in a 20px row."""
    return ef.row(*(b.image(star_src(size), alt="", fit="fill",
                            style={"width": size + 2 * STAR_PAD, "height": size + 2 * STAR_PAD,
                                   "margin": [-STAR_PAD] * 4, "shrink": 0})
                    for _ in range(max(0, count))), gap=3, height=20)


@lru_cache(maxsize=8)
def _new_tab(k: int, size: int = 11, padding: tuple[int, int, int, int] = (2, 6, 3, 6), radius: int = 7,
             tracking: float = 0.03):
    """``.new-av-badge``: 「NEW」 ``size``/800 (Bold here) tracked ``tracking`` em, #22262a on the accent, padded
    ``padding``, rounded only bottom-right, ``box-shadow: 0 1px 3px rgba(23,27,31,.16)``; drawn at ``k`` pixels
    per px."""
    from PIL import Image, ImageDraw, ImageFilter, ImageFont

    top, right, bottom, left = padding
    font = ImageFont.truetype(str(ef.BOLD_FONT), size * k)
    spacing = tracking * size * k
    advances = [font.getlength(char) for char in "NEW"]
    width = round(sum(advances) + spacing * 3 + (left + right) * k)
    height = round((size + top + bottom) * k)
    pad = 4 * k
    shape = Image.new("L", (width + pad, height + pad), 0)
    ImageDraw.Draw(shape).rounded_rectangle((-radius * k, -radius * k, width - 1, height - 1), radius * k, fill=255)
    tab = Image.new("RGBA", shape.size, (0, 0, 0, 0))
    shadow = Image.new("L", shape.size, 0)
    shadow.paste(shape, (0, k))
    tab.putalpha(shadow.filter(ImageFilter.GaussianBlur(1.5 * k)).point(lambda value: round(value * 0.16)))
    yellow = Image.new("RGBA", shape.size, (0xF8, 0xD5, 0x2E, 255))
    tab.paste(yellow, (0, 0), shape)
    draw = ImageDraw.Draw(tab)
    x = left * k
    # Line height 1: the line box starts ``top`` down; the glyphs sit where the font's metrics put them.
    ascent, descent = font.getmetrics()
    y = top * k + (size * k - (ascent + descent)) / 2
    for char, advance in zip("NEW", advances):
        draw.text((x, y), char, font=font, fill=(0x22, 0x26, 0x2A, 255))
        x += advance + spacing
    return tab


@lru_cache(maxsize=128)
def _avatar(content: bytes | None, rarity_color: str, new: bool) -> str:
    """``.ht-av``: 82 white, radius 10, a 1px rgba(23,27,31,.07) border; the portrait covers it; a 3.5px rarity
    line along the bottom; with ``new`` the 「NEW」 tab in the top-left corner."""
    from PIL import Image, ImageChops, ImageDraw

    k = ef.PIXEL_RATIO  # drawn on the 2x grid, resampled to the card's PIXEL_RATIO
    side = AVATAR * k
    outer = cc._rounded_mask((side, side), 10 * k)
    inner = cc._rounded_mask((side, side), 10 * k, inset=k)
    result = Image.new("RGBA", (side, side), (23, 27, 31, 255))
    result.putalpha(outer.point(lambda value: round(value * 0.07)))
    face = Image.new("RGBA", (side, side), (255, 255, 255, 255))
    if content is not None:
        face.alpha_composite(cc._cover(cc._open(content), side, side))
    colour = tuple(int(rarity_color.lstrip("#")[i:i + 2], 16) for i in (0, 2, 4))
    ImageDraw.Draw(face).rectangle((0, side - round(RARITY_LINE * k), side, side), fill=colour + (255,))
    if new:
        face.alpha_composite(_new_tab(k), (0, 0))
    face.putalpha(ImageChops.multiply(face.getchannel("A"), inner))
    result.alpha_composite(face)
    return cc._encode(ef.rescaled(result, PIXEL_RATIO))


def avatar(item: OperatorCatalogItemView, art: cc.ChallengeArt):
    content = first(art, avatar_urls(item))
    color = RARITY_COLORS.get(item.rarity, "#8a9296")
    try:
        src = _avatar(content, color, item.is_new)
    except cc._art_errors():
        logger.debug("[endfield-operator-catalog] avatar skipped: {}", item.operator_id, exc_info=True)
        src = _avatar(None, color, item.is_new)
    return b.image(src, alt="", fit="fill", style={"width": AVATAR, "height": AVATAR, "shrink": 0})


@lru_cache(maxsize=8)
def _emblem(content: bytes | None, color: str) -> str:
    """``.el-emblem``: 38, radius 10, the element colour; the glyph trimmed of its margin, contained in 22 and
    centred."""
    from PIL import Image, ImageChops

    k = ef.PIXEL_RATIO  # drawn on the 2x grid, resampled to the card's PIXEL_RATIO
    side = EMBLEM * k
    rgb = tuple(int(color.lstrip("#")[i:i + 2], 16) for i in (0, 2, 4))
    result = Image.new("RGBA", (side, side), rgb + (255,))
    result.putalpha(cc._rounded_mask((side, side), 10 * k))
    if content is not None:
        glyph = cc._open(content)
        box = glyph.getchannel("A").point(lambda value: 255 if value > 16 else 0).getbbox()
        glyph = glyph.crop(box) if box else glyph
        glyph = cc._contain(glyph, EMBLEM_GLYPH * k, EMBLEM_GLYPH * k)
        layer = Image.new("RGBA", (side, side), (0, 0, 0, 0))
        offset = (side - EMBLEM_GLYPH * k) // 2
        layer.alpha_composite(glyph, (offset, offset))
        layer.putalpha(ImageChops.multiply(layer.getchannel("A"), result.getchannel("A")))
        result.alpha_composite(layer)
    return cc._encode(ef.rescaled(result, PIXEL_RATIO))


def emblem(element: OperatorCatalogElementView, art: cc.ChallengeArt):
    color = ELEMENT_COLORS.get(element.name, element.color or "#6d767f")
    content = first(art, element_urls(element))
    try:
        src = _emblem(content, color)
    except cc._art_errors():
        src = _emblem(None, color)
    return b.image(src, alt="", fit="fill", style={"width": EMBLEM, "height": EMBLEM, "shrink": 0})


@lru_cache(maxsize=16)
def _profession_icon(content: bytes) -> str:
    """``.m-ico``: 16, ``brightness(0) opacity(.54)``."""
    from PIL import Image

    k = ef.PIXEL_RATIO  # drawn on the 2x grid, resampled to the card's PIXEL_RATIO
    image = cc._contain(cc._open(content), 16 * k, 16 * k)
    result = Image.new("RGBA", image.size, (0, 0, 0, 0))
    result.putalpha(image.getchannel("A").point(lambda value: round(value * 0.54)))
    return cc._encode(ef.rescaled(result, PIXEL_RATIO))


def profession_icon(item: OperatorCatalogItemView, art: cc.ChallengeArt):
    content = first(art, profession_urls(item.profession, item.profession_icon_url))
    if content is None:
        return None
    try:
        src = _profession_icon(content)
    except cc._art_errors():
        return None
    return b.image(src, alt="", fit="fill", style={"width": 16, "height": 16, "shrink": 0})


# --- parts ----------------------------------------------------------------------------------------------------------


def catalog_head(title: str, source_name: str, counts: Sequence[tuple[str, str]], watermark: str, *,
                 subtitle: str = ""):
    """The catalogs' head: kicker 17/500 tracked .30em, the title 50/700, the counts (46/700 over 15/500, the last
    in the accent) parted by 1px white 16 % lines, a 110px watermark tracked .04em; #292929, radius 20, an 8px
    accent line. ``subtitle`` (a scope such as 「金色装备」): 18/500 white 70 %, 9 under the title."""

    def kpi(value: str, label: str, highlight: bool):
        return ef.column(text(value, 46, weight=700, color="accent" if highlight else "#ffffff", line=1, wrap=False),
                         text(label, 15, weight=MEDIUM, color="rgba(255,255,255,0.62)", wrap=False),
                         gap=5, align="end")

    parts: list[Any] = []
    for index, (value, label) in enumerate(counts):
        if index:
            parts.append(b.stack(style={"width": 1, "height": 50, "background": "rgba(255,255,255,0.16)",
                                        "shrink": 0}))
        parts.append(kpi(value, label, index == len(counts) - 1))
    left = ef.column(
        text("ENDFIELD / AKEDATA" if source_name == "AKEData" else "ENDFIELD / FZ WIKI", 17, weight=MEDIUM,
             color="rgba(255,255,255,0.46)", letterSpacing=17 * 0.30, wrap=False),
        text(title, 50, weight=700, color="#ffffff", line=1.08, wrap=False, margin=[9, 0, 0, 0]),
        text(subtitle, 18, weight=MEDIUM, color="rgba(255,255,255,0.70)", wrap=False, margin=[9, 0, 0, 0])
        if subtitle else None,
        grow=1, minWidth=0)
    return b.stack(
        ef.row(left, ef.row(*parts, gap=28), gap=28, padding=[34, 42, 30, 42]),
        background=[b.color_layer("#292929"),
                    ef.watermark_layer(watermark, 110, bottom=4.5, right=26, tracking=0.04)],
        style={"radius": 20, "shadow": "0 14px 34px rgba(23,27,31,0.13)", "gap": 0,
               "border": {"bottom": {"width": 8, "color": "accent"}}},
    )


def new_card_style(new: bool) -> dict[str, Any]:
    """``.is-new-card``: white with an inset 1.5px #ebd35e frame (otherwise --block)."""
    if not new:
        return {"background": "block"}
    return {"background": "#ffffff", "shadow": f"inset 0 0 0 1.5px {NEW_LINE}, 0 2px 8px rgba(217,178,24,0.10)"}


def grid(cells: Sequence[Any], columns: int, gap: float):
    rows = []
    for start in range(0, len(cells), columns):
        chunk = list(cells[start:start + columns])
        chunk += [b.stack(style={"gap": 0})] * (columns - len(chunk))
        rows.append(share(*chunk, gap=gap))
    return ef.column(*rows, gap=gap)


def hero(view: OperatorCatalogView):
    return catalog_head(heading(view), view.source_name,
                        [(str(len(view.elements)), "元素"), (str(view.total_count), "位干员")], "OPERATOR")


def card(item: OperatorCatalogItemView, art: cc.ChallengeArt):
    body = ef.column(
        text(item.name, 19, weight=700, line=1.15, max_lines=1, minWidth=0),
        stars(item.rarity),
        ef.row(ef.row(profession_icon(item, art), text(item.profession, 14, weight=MEDIUM, color="text2",
                                                       wrap=False), gap=4),
               ef.spacer(),
               text(item.weapon_type, 14, weight=MEDIUM, color="text3", wrap=False), gap=6, padding=[2, 0, 0, 0]),
        justify="between", padding=[2, 0], grow=1, shrink=1, minWidth=0)
    return ef.row(avatar(item, art), body, gap=13, align="stretch", padding=[10, 14, 10, 10], radius=13,
                  **new_card_style(item.is_new))


def element_panel(element: OperatorCatalogElementView, art: cc.ChallengeArt):
    items = operators(element)
    count = sc.spans_text([(f"{len(items)} 位", "code"), f" · {profession_counts(element)}"], 15)
    head = ef.row(emblem(element, art), text(element.name, 26, weight=700, wrap=False), sc.fade_line(), count,
                  gap=13)
    return ef.panel(head, grid([card(item, art) for item in items], COLUMNS, CARD_GAP), padding=PANEL_PAD, gap=16)


def operator_catalog_document(view: OperatorCatalogView, art: cc.ChallengeArt | None = None) -> PortableDocument:
    art = art or cc.ChallengeArt()
    revision = str(view.source_version or "").split("|", 1)[0]
    blocks = [element_panel(element, art) for element in view.elements]
    footer = sc.footer([f"数据来源 {view.source_name or 'AKEData'} · 发送 ", ("/ef 干员 <名称>", "code"), " 查看干员详情"],
                       revision, size=15)
    return ef.page(*(b.stack(block, style={"margin": [GAP - 16, 0, 0, 0], "gap": 0}) for block in (*blocks, footer)),
                   header=hero(view), title=heading(view))


async def draw_operator_catalog_card(view: OperatorCatalogView) -> bytes:
    started = perf_counter()
    art = await cc.load_art(image_urls(view))
    document = await asyncio.to_thread(operator_catalog_document, view, art)
    image = await ef.render(document, width=WIDTH, padding=PADDING, pixel_ratio=PIXEL_RATIO,
                            label="operator_catalog")
    logger.info(f"[endfield] draw kind=operator_catalog total={perf_counter() - started:.3f}s")
    return image


__all__ = ["WIDTH", "draw_operator_catalog_card", "image_urls", "operator_catalog_document", "operators"]
