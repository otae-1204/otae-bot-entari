"""装备详情卡（/ef 装备 <名>）as an Afterglow document: style_audit C·装备详情 ``after_equip_*_r7``.

1280 wide. A dark hero like the weapon card's: the name 46/700 and 「<套组>套组」 / 「独立装备」 after it; one row of
pills at the bottom (quality dot and name in the quality colour, 部位, 穿戴等级, the shield icon with the base
防御力 in accent, 获取); the art (224, baked shadow) on a fading grid; GEAR watermark. 「装备属性」: a 0锻–3锻 table
(3锻 blue) with the official attribute icons (主能力 / 副能力 as the chamfered four-square glyphs), one value
column when the stats do not forge (non-gold gear); the flavour quote under it. 「套组效果」 (suits only): the
「N件套」 tag and name, 「同套组 N 件」, the effect (blue figures, coloured terms with their icons), then every
piece of the same rarity in four columns (icon, name, slot, small icons of its stats; the current one tinted
with 「当前」).
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import Mapping, Sequence
from functools import lru_cache
from time import perf_counter
from typing import Any

from afterglow_frame import PortableDocument
from afterglow_frame import builders as b
from loguru import logger

from otae_bot.infrastructure.rendering.afterglow import svg_uri

from ..catalog.models import (
    EquipmentPieceView,
    EquipmentStatView,
    EquipmentView,
    TermStyleView,
)
from ..paths import IMAGE_DIR
from ..providers.assets import term_icon_urls
from ..richtext import rich_tag_at, stray_rich_tag_len
from . import challenge_common as cc
from . import shell as ef
from . import stage_common as sc
from .cards import _equipment_attribute_icon_filename
from .operator import BLUE, NOTE, TERM_DEFAULT, clip, light_ground_color, term_icon_src
from .stage_common import MEDIUM, text
from .weapon import stage_grid

WIDTH = 1280
PANEL_PAD = (20, 24, 22, 24)
INNER = WIDTH - 2 * sc.PADDING - PANEL_PAD[1] - PANEL_PAD[3]      # 1172
TABLE_INNER = INNER - 2                                           # inside the table's 1px border
BLOCK_GAP = 18
HERO_HEIGHT = 236
ART_STAGE, ART_SIZE = 340, 224
PROSE = "#343c44"
SLOT_ORDER = {"护甲": 0, "护手": 1, "配件": 2}
#: rarity → (quality name, colour on the dark head)
QUALITY = {5: ("金色品质", "#f0c24b"), 4: ("紫色品质", "#b88cf5"), 3: ("蓝色品质", "#68b3f7"),
           2: ("绿色品质", "#6bc482"), 1: ("灰色品质", "#a6aeb6")}
#: A composite attribute 「X和Y伤害加成」: the game has no icon for it, ``dual_badge`` draws one from X's and Y's.
COMPOSITE_RE = re.compile(r"(.+?)和(.+?)(伤害加成)")
#: 主能力 / 副能力: Endfield-style chamfered four-square glyphs (the game has no icon for them).
SQUARE_GLYPHS = {
    "主能力": ('<path d="M5.2 2 H10.6 V10.6 H2 V5.2 Z"/><path d="M13.4 2 H18.8 L22 5.2 V10.6 H13.4 Z"/>'
               '<path d="M2 13.4 H10.6 V22 H5.2 L2 18.8 Z"/><path d="M13.4 13.4 H22 V18.8 L18.8 22 H13.4 Z"/>'),
    "副能力": ('<path d="M5.2 2 H10.6 V10.6 H2 V5.2 Z"/><path d="M13.4 13.4 H22 V18.8 L18.8 22 H13.4 Z"/>'
               '<path d="M13.4 2 H18.8 L22 5.2 V10.6 H19 V6.4 L17.6 5 H13.4 Z"/>'
               '<path d="M2 13.4 H5 V17.6 L6.4 19 H10.6 V22 H5.2 L2 18.8 Z"/>'),
}
EQUIPMENT_ICONS = IMAGE_DIR / "equipment"
ACCENT_ATTR = 2.2                                                # .et-tbl: minmax(260px, 2.2fr) repeat(n, 1fr)


def lift(name: str) -> float:
    return 0


# --- data -----------------------------------------------------------------------------------------------------------


def signed(value: str) -> str:
    value = str(value or "").strip()
    return value if not value or value[0] in "+-" or value == "--" else f"+{value}"


def base_stat(view: EquipmentView) -> EquipmentStatView | None:
    return next((stat for stat in view.stats if stat.is_base), None)


def forge_stats(view: EquipmentView) -> list[EquipmentStatView]:
    return [stat for stat in view.stats if not stat.is_base]


def forges(view: EquipmentView) -> bool:
    """Gold gear's stats grow over 0–3 锻; lower tiers keep one fixed value."""
    return any(len(set(stat.values[:4])) > 1 for stat in forge_stats(view))


def suit_pieces(view: EquipmentView) -> list[tuple[EquipmentPieceView, bool]]:
    """Every piece of the suit with the current one's rarity, the current one included and marked, by slot."""
    current = EquipmentPieceView(view.name, view.slot_type, view.icon_url, view.equipment_id, view.rarity,
                                 [stat.label for stat in forge_stats(view)])
    pieces = [(piece, False) for piece in view.suit_pieces
              if not view.rarity or not piece.rarity or piece.rarity == view.rarity]
    pieces.append((current, True))
    return sorted(pieces, key=lambda item: (SLOT_ORDER.get(item[0].slot_type, 9), item[0].equipment_id))


def has_suit(view: EquipmentView) -> bool:
    return bool(view.suit_name and view.suit_name != "独立装备" and (view.suit_description or view.suit_pieces))


# --- art ------------------------------------------------------------------------------------------------------------


def term_url(style: TermStyleView | None) -> str:
    return (term_icon_urls(style.icon_url) or ("",))[0] if style and style.icon_url else ""


def image_urls(view: EquipmentView) -> list[str]:
    tags = set(re.findall(r"<#([A-Za-z0-9_.-]+)>", view.suit_description or ""))
    urls = [view.icon_url, *(piece.icon_url for piece in view.suit_pieces),
            *(term_url(view.term_styles.get(tag)) for tag in sorted(tags))]
    return [url for url in dict.fromkeys(urls) if url]


def composite_parts(label: str) -> tuple[str, str] | None:
    """「灼热和自然伤害加成」 → (「灼热伤害加成」, 「自然伤害加成」); ``None`` for a single attribute."""
    match = COMPOSITE_RE.fullmatch(label or "")
    return (match.group(1) + match.group(3), match.group(2) + match.group(3)) if match else None


def icon_files(label: str) -> tuple[str, ...]:
    """The attribute's icon file, or a composite's two parts' (both, or none)."""
    parts = composite_parts(label)
    if parts:
        files = tuple(_equipment_attribute_icon_filename(part) for part in parts)
        return files if all(files) else ()
    filename = _equipment_attribute_icon_filename(label)
    return (filename,) if filename else ()


@lru_cache(maxsize=128)
def _attr_icon(filename: str, size: int, alpha: float, keep_colour: bool,
               pixel_ratio: float = ef.PIXEL_RATIO) -> str:
    """An attribute icon as ``filter: brightness(0) opacity(alpha)`` (``keep_colour``: the icon's own colours at
    ``alpha``), trimmed of its transparent margin and contained in ``size``, at ``pixel_ratio``."""
    from PIL import Image

    k = pixel_ratio
    source = cc._open((EQUIPMENT_ICONS / filename).read_bytes())
    box = source.getchannel("A").getbbox()
    source = source.crop(box) if box else source
    side = round(size * k)
    image = cc._contain(source, side, side)
    a = image.getchannel("A").point(lambda value: round(value * alpha))
    if keep_colour:
        image.putalpha(a)
        return cc._encode(image)
    result = Image.new("RGBA", image.size, (0, 0, 0, 0))
    result.putalpha(a)
    return cc._encode(result)


#: ``dual_badge`` template, in units of the badge's side: the chamfer of the two corners, the slit between the
#: halves, and how much of its half's inscribed circle a glyph's bounding box may span (diagonal / diameter).
DUAL_CHAMFER, DUAL_SLIT, DUAL_FILL = 0.22, 0.045, 0.9
#: the template's drawing grid (px); the badge is scaled down from it
DUAL_GRID = 256


def _dual_halves(side: int) -> tuple[list[tuple[float, float]], list[tuple[float, float]]]:
    """The tile — chamfered at the top-left and bottom-right — cut along the other diagonal: its two halves'
    corners (convex polygons), top-left half first."""
    edge, cut = 4.0, DUAL_CHAMFER * side
    far = side - 1 - edge
    top_left = [(edge + cut, edge), (far, edge), (edge, far), (edge, edge + cut)]
    bottom_right = [(far, edge), (far, far - cut), (far - cut, far), (edge, far)]
    return top_left, bottom_right


def _inscribed_circle(polygon: list[tuple[float, float]], slit: float) -> tuple[float, float, float]:
    """Centre and radius of the largest circle inside a convex polygon (clockwise on screen) that keeps
    ``slit / 2`` off its diagonal edge too: a coarse grid search, then a finer one round the best point. The
    chamfer runs parallel to the slit, so the circle could slide between them: of equal radii (to 0.5px), the
    point next farthest from the edges wins (distances compared smallest first), which keeps it on the axis."""
    edges = list(zip(polygon, polygon[1:] + polygon[:1]))

    def clearance(x: float, y: float) -> tuple[float, ...]:
        distances = []
        for (x0, y0), (x1, y1) in edges:
            dx, dy = x1 - x0, y1 - y0
            length = (dx * dx + dy * dy) ** 0.5
            inside = (dx * (y - y0) - dy * (x - x0)) / length      # > 0 on the inner side
            # The diagonal edge (corner to corner of the tile) carries half the slit.
            if abs(abs(dx) - abs(dy)) < 1e-6 and length > DUAL_GRID:
                inside -= slit / 2
            distances.append(inside)
        return tuple(sorted(round(distance * 2) / 2 for distance in distances))

    xs = [x for x, _ in polygon]
    ys = [y for _, y in polygon]
    best, score = (0.0, 0.0, -1.0), (-1.0,)
    centre_x, centre_y, span = (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2, max(xs) - min(xs)
    for _ in range(3):
        for i in range(33):
            for j in range(33):
                x, y = centre_x - span / 2 + i * span / 32, centre_y - span / 2 + j * span / 32
                value = clearance(x, y)
                if value > score:
                    best, score = (x, y, value[0]), value
        centre_x, centre_y, span = best[0], best[1], span / 8
    return best


@lru_cache(maxsize=32)
def dual_badge(first: str, second: str, size: int, alpha: float, pixel_ratio: float = ef.PIXEL_RATIO) -> str:
    """The template for a composite attribute's icon, from any two attribute icons: a solid tile chamfered at the
    top-left and bottom-right (the 主能力 / 副能力 glyphs' syntax), split by a slit along the other diagonal; each
    glyph is knocked out of its half, centred in the half's inscribed circle and sized to it. Drawn like
    ``_attr_icon`` (black at ``alpha``)."""
    from PIL import Image, ImageChops, ImageDraw

    side = DUAL_GRID
    slit = DUAL_SLIT * side
    tile = Image.new("L", (side, side), 0)
    draw = ImageDraw.Draw(tile)
    halves = _dual_halves(side)
    for half in halves:
        draw.polygon(half, fill=255)
    far = side - 5
    draw.line([(far, 4), (4, far)], fill=0, width=round(slit))
    for filename, half in zip((first, second), halves):
        x, y, radius = _inscribed_circle(half, slit)
        mask = cc._open((EQUIPMENT_ICONS / filename).read_bytes()).getchannel("A")
        mask = mask.crop(mask.getbbox() or (0, 0, mask.width, mask.height))
        scale = DUAL_FILL * 2 * radius / (mask.width ** 2 + mask.height ** 2) ** 0.5
        mask = mask.resize((max(1, round(mask.width * scale)), max(1, round(mask.height * scale))), Image.LANCZOS)
        layer = Image.new("L", (side, side), 0)
        layer.paste(mask, (round(x - mask.width / 2), round(y - mask.height / 2)))
        tile = ImageChops.subtract(tile, layer)
    pixels = ef.device_px(size, pixel_ratio)
    tile = tile.resize((pixels, pixels), Image.LANCZOS).point(lambda value: round(value * alpha))
    result = Image.new("RGBA", (pixels, pixels), (0, 0, 0, 0))
    result.putalpha(tile)
    return cc._encode(result)


def attr_icons(label: str, size: int, *, alpha: float = 0.62, glyph: str = "#5f6870",
               pixel_ratio: float = ef.PIXEL_RATIO):
    """The icon of an attribute label (the composite ones: ``dual_badge``) baked at ``pixel_ratio``, or ``None``
    without one."""
    files = icon_files(label)
    if len(files) == 2 and all((EQUIPMENT_ICONS / name).is_file() for name in files):
        return b.image(dual_badge(*files, size, alpha, pixel_ratio), alt="", fit="fill",
                       style={"width": size, "height": size, "shrink": 0})
    if label in SQUARE_GLYPHS:
        src = svg_uri(f'<svg xmlns="http://www.w3.org/2000/svg" width="{size}" height="{size}" viewBox="0 0 24 24" '
                      f'fill="{glyph}">{SQUARE_GLYPHS[label]}</svg>', pixel_ratio=pixel_ratio)
        return b.image(src, alt="", style={"width": size, "height": size, "shrink": 0})
    if len(files) != 1 or not (EQUIPMENT_ICONS / files[0]).is_file():
        return None
    return b.image(_attr_icon(files[0], size, alpha, False, pixel_ratio), alt="", fit="fill",
                   style={"width": size, "height": size, "shrink": 0})


@lru_cache(maxsize=64)
def _piece_icon(content: bytes | None) -> str:
    """``.pc-ico``: 40 white, radius 9, a 1px rgba(23,27,31,.08) border, the piece contained 3 in."""
    from PIL import Image, ImageChops

    k = ef.PIXEL_RATIO
    side = 40 * k
    outer = cc._rounded_mask((side, side), 9 * k)
    inner = cc._rounded_mask((side, side), 9 * k, inset=k)
    result = Image.new("RGBA", (side, side), (23, 27, 31, 255))
    result.putalpha(outer.point(lambda value: round(value * 0.08)))
    white = Image.new("RGBA", (side, side), (255, 255, 255, 255))
    white.putalpha(inner)
    result.alpha_composite(white)
    if content is not None:
        art = cc._contain(cc._open(content), side - 8 * k, side - 8 * k)
        layer = Image.new("RGBA", (side, side), (0, 0, 0, 0))
        layer.alpha_composite(art, (4 * k, 4 * k))
        layer.putalpha(ImageChops.multiply(layer.getchannel("A"), inner))
        result.alpha_composite(layer)
    return cc._encode(result)


def piece_icon_src(art: cc.ChallengeArt, url: str) -> str:
    content = art.get(url)
    try:
        return _piece_icon(content)
    except cc._art_errors():
        logger.debug("[endfield-equipment] piece icon skipped: {}", url, exc_info=True)
        return _piece_icon(None)


# --- rich text ------------------------------------------------------------------------------------------------------


_NUMBER_RE = re.compile(r"[+-]?\d+(?:\.\d+)?%?|--")


def rich_spans(content: str, styles: Mapping[str, TermStyleView], art: cc.ChallengeArt, *,
               icon_once: bool = True, numbers: bool = False) -> list[Any]:
    """The suit effect: ``ba.vup`` blue Bold, ``ba.key`` text Bold, ``ba.info`` note grey; ``<#term>`` in its
    style colour (darkened for the light ground) Bold with its icon, once per term (every time: not
    ``icon_once``). ``numbers``: every other number blue Bold too (``highlight_terms``' ``<strong>``)."""
    result: list[Any] = []
    iconed: set[str] = set()

    def push(value: str, color: str | None, bold: bool, icon: str | None = None, keep: bool = False) -> None:
        if not value:
            return
        if numbers and not keep and (color, bold) != (BLUE, True) and _NUMBER_RE.search(value):
            start = 0
            for match in _NUMBER_RE.finditer(value):
                push(value[start:match.start()], color, bold)
                result.append(b.span(match.group(0), color=BLUE, font_weight=700))
                start = match.end()
            push(value[start:], color, bold)
            return
        if (color, bold, icon, keep) == (None, False, None, False):
            result.append(value)
        else:
            result.append(b.span(value, color=color, font_weight=700 if bold else None, icon=icon,
                                 wrap=False if keep else None))

    def walk(value: str, color: str | None, bold: bool) -> None:
        index, buffer = 0, ""
        while index < len(value):
            tag = rich_tag_at(value, index)
            if tag is not None:
                push(buffer, color, bold)
                buffer = ""
                kind, tag_id, inner, index = tag
                style = styles.get(tag_id)
                raw = str(getattr(style, "color", "") or "")
                tag_color = light_ground_color(raw if raw.startswith("#") else f"#{raw}") if raw else None
                if kind == "#":
                    icon = None
                    if tag_id not in iconed:
                        content = art.get(term_url(style))
                        try:
                            icon = term_icon_src(content) if content is not None else None
                        except cc._art_errors():
                            icon = None
                        if icon and icon_once:
                            iconed.add(tag_id)
                    push(re.sub(r"<[^>]+>", "", inner), tag_color or TERM_DEFAULT, True, icon, keep=True)
                elif tag_id == "ba.vup":
                    walk(inner, BLUE, True)
                elif tag_id == "ba.key":
                    walk(inner, "text", True)
                elif tag_id == "ba.info":
                    walk(inner, NOTE, False)
                else:
                    walk(inner, tag_color or color, True)
                continue
            stray = stray_rich_tag_len(value, index)
            if stray:
                index += stray
                continue
            buffer += value[index]
            index += 1
        push(buffer, color, bold)

    walk(content, None, False)
    return result or [""]


# --- parts ----------------------------------------------------------------------------------------------------------


def hero_pill(*children: Any, padding: Sequence[float] = (8, 15), align: str = "baseline", ground: str | None = None,
              line: str | None = None):
    """``.spec-pill``: white 8 % (``.is-line``: 4 % with a white 28 % border), a 1px white 12 % border, radius 10."""
    return ef.row(*children, gap=8, align=align, padding=list(padding), radius=10,
                  background=ground or "rgba(255,255,255,0.08)",
                  border={"width": 1, "color": line or "rgba(255,255,255,0.12)"}, shrink=0)


def head_label(content: str):
    return text(content, 14, weight=MEDIUM, color="rgba(255,255,255,0.52)", wrap=False, lift=lift("spec_l"))


def hero(view: EquipmentView, art: cc.ChallengeArt):
    quality, colour = QUALITY.get(view.rarity, QUALITY[1])
    pills: list[Any] = [
        hero_pill(b.stack(style={"width": 9, "height": 9, "radius": 5, "background": colour, "shrink": 0}),
                  text(quality, 17, weight=700, color=colour, wrap=False, lift=lift("spec_v")), align="center"),
        hero_pill(head_label("部位"), text(view.slot_type, 17, weight=700, color="#ffffff", wrap=False,
                                         lift=lift("spec_v"))),
    ]
    if view.max_level:
        pills.append(hero_pill(head_label("穿戴等级"), text(f"Lv.{view.max_level}", 17, weight=700, color="#ffffff",
                                                         wrap=False, lift=lift("spec_v"))))
    base = base_stat(view)
    if base is not None:
        shield = (b.image(_attr_icon(icon_files(base.label)[0], 17, 0.82, True), alt="", fit="fill",
                          style={"width": 17, "height": 17, "shrink": 0})
                  if icon_files(base.label) and (EQUIPMENT_ICONS / icon_files(base.label)[0]).is_file() else None)
        pills.append(hero_pill(shield, head_label(base.label),
                               text(signed(base.value), 18, weight=700, color="accent", wrap=False,
                                    lift=lift("spec_atk")), align="center"))
    if view.acquisition and view.acquisition != "未知方式":
        pills.append(hero_pill(head_label("获取"), text(view.acquisition, 15, weight=MEDIUM,
                                                       color="rgba(255,255,255,0.84)", wrap=False,
                                                       lift=lift("spec_line")),
                               ground="rgba(255,255,255,0.04)", line="rgba(255,255,255,0.28)"))
    group = f"{view.suit_name}套组" if has_suit(view) else "独立装备"
    name_row = b.stack(
        text(view.name, 46, weight=700, color="#ffffff", line=1.08, lift=lift("name")),
        text(group, 18, weight=MEDIUM, color="rgba(255,255,255,0.52)", wrap=False, lift=lift("group")),
        direction="row", wrap=True, style={"gap": 14, "align": "baseline"})
    info = ef.column(
        ef.column(text("ENDFIELD / AKEDATA" if view.source_name == "AKEData" else
                       f"ENDFIELD / {'FZ WIKI' if 'fz' in view.source_name.lower() else view.source_name.upper()}",
                       15, weight=700, color="headText3", letterSpacing=15 * 0.24, lift=lift("kicker")),
                  b.stack(name_row, style={"margin": [6, 0, 0, 0], "gap": 0})),
        b.stack(*pills, direction="row", wrap=True, style={"gap": 10, "align": "center"}),
        gap=16, justify="between", padding=[28, 36, 26, 36], grow=1, minWidth=0,
    )
    gear = cc.shadowed_image(art, view.icon_url, size=ART_SIZE, dy=14, blur=26, alpha=0.52)
    stage = b.stack(gear, style={"width": ART_STAGE, "shrink": 0, "align": "center", "justify": "center",
                                 "padding": [12, 34, 12, 0], "gap": 0},
                    background=[b.image_layer(stage_grid(ART_STAGE, HERO_HEIGHT), fit="fill")])
    return b.stack(
        ef.row(info, stage, align="stretch", gap=0, grow=1),
        background=[b.gradient_layer([{"color": "#242628", "at": 0}, {"color": "#292929", "at": 0.54},
                                      {"color": "#1e2022", "at": 1}], angle=115),
                    ef.watermark_layer("GEAR", 96, bottom=4, right=24)],
        style={"radius": 18, "minHeight": HERO_HEIGHT, "shadow": "head", "gap": 0,
               "border": {"bottom": {"width": 7, "color": "accent"}}},
    )


def panel(*children: Any):
    return ef.panel(*children, padding=PANEL_PAD, gap=14)


def panel_head(title: str, *, category: str = "", right: str = ""):
    """``.panel-head``: [category pill] the title 20/700 [, the count 14/500 --text-3]; a --line-soft line under."""
    return ef.row(
        text(category, 14, weight=700, color="#36414d", line=1, wrap=False, lift=lift("cat"), padding=[3, 10, 4, 10],
             radius=6, background="#eff3f8") if category else None,
        text(title, 20, weight=700, wrap=False, lift=lift("ph")),
        ef.spacer(),
        text(right, 14, weight=MEDIUM, color="text3", wrap=False, lift=lift("ph_r")) if right else None,
        gap=10, padding=[0, 0, 11, 0], border={"bottom": {"width": 1, "color": "lineSoft"}})


def stats_table(view: EquipmentView):
    """``.et-tbl``: the label column 2.2fr then 0锻–3锻 (or one 数值 column), white, 1px --line, radius 10."""
    rows = forge_stats(view)
    if not rows:
        return None
    forged = forges(view)
    columns = 4 if forged else 1
    key_width = round(TABLE_INNER * ACCENT_ATTR / (ACCENT_ATTR + columns))
    heads = ["0锻", "1锻", "2锻", "3锻"] if forged else ["数值"]

    def cell(content: Any, *, key: bool = False, ground: str | None = None, padding: Sequence[float] = (11, 8)):
        style: dict[str, Any] = {"padding": list(padding), "background": ground, "gap": 0, "justify": "center",
                                 "align": "start" if key else "center", "minWidth": 0}
        style.update({"width": key_width, "shrink": 0} if key else {"grow": 1, "width": 0})
        return b.stack(content, style=ef._style(style))

    head = [cell(text("精锻词条" if forged else "装备词条", 14, weight=700, color="text3", wrap=False, lift=lift("th")),
                 key=True, ground="#f3f5f8", padding=(9, 10, 9, 16))]
    for index, label in enumerate(heads):
        top = index == len(heads) - 1
        head.append(cell(text(label, 14, weight=700, color=BLUE if top else "text3", wrap=False, lift=lift("th")),
                         ground="#e6effa" if top else "#f3f5f8", padding=(9, 10)))
    lines = [ef.row(*head, align="stretch", border={"bottom": {"width": 1, "color": "line"}})]
    for index, stat in enumerate(rows):
        alt = index % 2 == 1
        values = (stat.values[:4] or [stat.value]) if forged else [stat.values[0] if stat.values else stat.value]
        cells = [cell(ef.row(attr_icons(stat.label, 20), text(stat.label, 15, weight=MEDIUM, wrap=False,
                                                              lift=lift("tk")), gap=9),
                      key=True, ground="#f9fafb" if alt else None, padding=(11, 12, 11, 16))]
        for position, value in enumerate(values):
            top = position == len(values) - 1
            cells.append(cell(text(signed(value), 16, weight=700 if top else MEDIUM, color=BLUE if top else "text",
                                   wrap=False, lift=lift("tv")),
                              ground=("#e9f2fc" if alt else "#f2f7fd") if top else ("#f9fafb" if alt else None)))
        border = {"bottom": {"width": 1, "color": "lineSoft"}} if index < len(rows) - 1 else None
        lines.append(ef.row(*cells, align="stretch", border=border))
    return clip(*lines, radius=10, background="#ffffff", border={"width": 1, "color": "line"})


def flavor(view: EquipmentView):
    """``.eq-flavor``: 14 at 1.56 --text-2, padded 8 / 14, radius 8, #f7f8fa, a 3px #cbd2d9 left line."""
    lines = [line.strip() for line in (view.flavor or "").split("\n") if line.strip()]
    if not lines:
        return None
    return ef.column(*(text(line, 14, weight=400, color="text2", line=1.56, lift=lift("flavor")) for line in lines),
                     padding=[8, 14], radius=8, background="#f7f8fa",
                     border={"left": {"width": 3, "color": "#cbd2d9"}})


def piece_card(piece: EquipmentPieceView, current: bool, art: cc.ChallengeArt, width: float):
    """``.pc-item``: --block (current: #f2f7fd with a #b7d3f5 border), radius 10, padded 7 / 10: the 40px icon, 10,
    the name 14/600 (current: blue 700) with 「当前」, 4 above the slot 14 --text-3 and the stats' 15px icons."""
    icons = [attr_icons(label, 15, alpha=0.72 if current else 0.54, glyph="#3c4a58" if current else "#6e767e")
             for label in piece.stat_labels]
    icons = [icon for icon in icons if icon is not None]
    top = ef.row(
        text(piece.name, 14, weight=700 if current else MEDIUM, color=BLUE if current else "text", line=1.25,
             max_lines=1, shrink=1, minWidth=0, grow=1, lift=lift("pc_name")),
        text("当前", 14, weight=700, color=BLUE, line=1.05, wrap=False, lift=lift("pc_cur"), padding=[1, 6, 2, 6],
             radius=4, background="#e1eefc") if current else None,
        gap=6)
    sub = ef.row(text(piece.slot_type, 14, weight=400, color="text3", line=1.1, wrap=False, lift=lift("pc_slot")),
                 ef.spacer(), ef.row(*icons, gap=6) if icons else None, gap=6)
    return ef.row(
        b.image(piece_icon_src(art, piece.icon_url), alt="", fit="fill", style={"width": 40, "height": 40,
                                                                                 "shrink": 0}),
        ef.column(top, sub, gap=4, grow=1, minWidth=0),
        gap=10, padding=[7, 10], radius=10, background="#f2f7fd" if current else "block", width=width, shrink=0,
        border={"width": 1, "color": "#b7d3f5" if current else "rgba(0,0,0,0)"})


def suit_panel(view: EquipmentView, art: cc.ChallengeArt):
    if not has_suit(view):
        return None
    pieces = suit_pieces(view)
    lines = [line.strip() for line in re.sub(r"^\s*\d+\s*件套组效果\s*[：:]\s*", "", view.suit_description or "")
             .split("\n") if line.strip()]
    effect = ef.column(*(b.text(spans=rich_spans(line, view.term_styles, art),
                                style=ef.lifted(15, 1.65, {"fontSize": 15, "fontWeight": 400, "color": PROSE,
                                                           "lineHeight": ef.lh(15, 1.65)}))
                         for line in lines), gap=7) if lines else None
    width = (INNER - 3 * 8) / 4
    grid = [ef.row(*(piece_card(piece, current, art, width) for piece, current in pieces[start:start + 4]),
                   gap=8, align="stretch") for start in range(0, len(pieces), 4)]
    return panel(
        panel_head(view.suit_name, category=f"{view.suit_required_count}件套" if view.suit_required_count else "",
                   right=f"同套组 {len(pieces)} 件"),
        effect,
        b.stack(ef.column(*grid, gap=8), style={"margin": [2, 0, 0, 0], "gap": 0}),
    )


def equipment_document(view: EquipmentView, art: cc.ChallengeArt | None = None) -> PortableDocument:
    art = art or cc.ChallengeArt()
    blocks: list[Any] = [panel(panel_head("装备属性"), stats_table(view), flavor(view)), suit_panel(view, art)]
    revision = str(view.source_version or "").split("|", 1)[0]
    blocks.append(sc.footer([f"数据来源 {view.source_name or 'AKEData'}"], revision, size=15, lift=lift("footer")))
    return ef.page(*(b.stack(block, style={"margin": [BLOCK_GAP - 16, 0, 0, 0], "gap": 0})
                     for block in blocks if block is not None),
                   header=hero(view, art), title=view.name)


async def draw_equipment_card(view: EquipmentView) -> bytes:
    started = perf_counter()
    art = await cc.load_art(image_urls(view))
    document = await asyncio.to_thread(equipment_document, view, art)
    image = await sc.render(document, width=WIDTH, label="equipment")
    logger.info(f"[endfield] draw kind=equipment total={perf_counter() - started:.3f}s")
    return image


__all__ = ["WIDTH", "draw_equipment_card", "equipment_document", "forges", "image_urls", "suit_pieces"]
