"""账号详情卡（/ef 账号）：Afterglow 版，定稿 /home/otae/style_audit/out/restyle_B/B_account_detail_final.png。

1600 宽（规范 §2 宽数据卡）。表头按卡宽等比放大（§5）：头像、昵称、「UID · 区服 · 权限等级 · 探索等级 ·
主线」、右上「N 位干员」描边标签、ENDMIN 水印。第一页表头下是统计块面板（理智、日常、周常、通行证、
货币），然后是「干员数据」面板：一行列头，每位干员一行圆角行（6px 属性色左条），四列依次是
头像与名字 / 星级 / 等级 / 属性·职业·武器类型 / 潜能，武器，四个技能，四件装备与战术道具和套装。

星级：干员名后是彩色星级小标签（6★ 暖橙金、5★ 琥珀金、4★ 柔紫，§6 星级标记的「排行」写法，定稿如此）；
武器与装备不写星级，只在格子的底边 / 顶边用同一套品阶色。

图片都经素材通道取回，在 Pillow 里缩到显示尺寸后内联（``prepare_art``，放线程里跑）。技能图标连同
圆形底、白边、伤害类型扇区、内阴影与图标投影一起烘成一张图；属性图标按定稿的 mask 染成属性色。
注释里的 ``.xxx`` 是定稿的 CSS 类。
"""

from __future__ import annotations

import asyncio
import io
from dataclasses import dataclass, field, replace
from functools import lru_cache, partial
from typing import Any

from afterglow_frame import PageTooLargeError, PortableDocument
from afterglow_frame import builders as b
from loguru import logger

from otae_bot.infrastructure.rendering.afterglow import (
    RenderError,
    data_uri,
    sniff_image_type,
    svg_uri,
)
from otae_bot.infrastructure.rendering.pages import render_pages

from ..account.detail.models import (
    ACCOUNT_DETAIL_PAGE_BUDGETS,
    ACCOUNT_DETAIL_PAGE_LIMIT,
    AccountDetailView,
    AccountEquipView,
    AccountOperatorView,
    AccountSkillView,
    AccountWeaponView,
)
from ..account.i18n import server_label
from ..providers.assets import element_icon_urls
from . import shell as ef

WIDTH = 1600
PADDING = 30
#: A large card (tall, five images a row): rendered and its images baked at 1.5x.
PIXEL_RATIO = ef.LARGE_PIXEL_RATIO
SCALE = ef.header_scale(WIDTH)
MAX_POTENTIAL_LEVEL = 5

#: ``.account-columns, .account-operator { grid-template-columns: 360px 230px 350px minmax(0,1fr); gap: 14px }``
IDENTITY_COLUMN, WEAPON_COLUMN, SKILL_COLUMN, COLUMN_GAP = 360, 230, 350, 14
#: ``.account-operator``: 6px left bar, then 16px; 12 / 14 round the rest.
ROW_BAR, ROW_PADDING = 6, [12, 14, 12, 16]
#: Chrome's row: 12 + the 83.59px identity block (a 28.6px name line) + 12. Lines here land on half pixels
#: (28.5), so the height is kept explicitly or twelve rows would end 2 device pixels short.
ROW_HEIGHT = 107.59
PORTRAIT, WEAPON_FRAME, WEAPON_ICON, SKILL, SLOT, SLOT_ICON = 72, 64, 56, 54, 62, 54
SKILL_GAP, SLOT_GAP = 10, 6
SKILL_ORDER = ("普攻", "战技", "连携", "终结")
SLOT_LABELS = ("护甲", "护手", "配件Ⅰ", "配件Ⅱ")
TACTICAL_LABEL = "道具"

#: Rarity colours of the design (spec §6 星级标记): 6★ warm orange-gold, 5★ amber, 4★ soft purple, 3★ blue.
RARITY_COLORS = {6: "#e07b1a", 5: "#c89a18", 4: "#7b56b3", 3: "#2c78b8"}
#: Element colours of the design, by the element's Chinese name: the row's left bar and the skill wedges.
#: The approved card was drawn with these (physical grey, not the brown of ``service.ELEMENT_COLORS``);
#: an element missing here keeps the view's colour.
ELEMENT_COLORS = {"物理": "#969a99", "灼热": "#ec654d", "寒冷": "#2f86c4", "电磁": "#f0cf2f", "自然": "#77c92f"}
#: ``.account-tag-element .elem-ico``: the element glyph tinted, the light ones darkened for the white tag.
ELEMENT_ICON_COLORS = {**ELEMENT_COLORS, "物理": "#747a80", "电磁": "#d4a308", "自然": "#55a818"}
INFO = "info"

#: ``.account-skill-mastery svg``: three hexagons, lit one by one from M1 to M3.
MASTERY_UNITS = (
    "156.01,449.99 243.22,325.05 377.80,324.95 424.37,450.01 377.85,575.03 243.17,574.96",
    "597.00,704.61 445.15,691.59 377.85,575.03 462.80,472.17 594.35,450.03 661.65,566.59",
    "596.99,195.39 661.63,333.36 594.35,450.03 462.83,427.81 377.80,324.95 445.18,208.45",
)


# --- data helpers -------------------------------------------------------------------------------------------------


def _number(value: int | None) -> str:
    return "--" if value is None else str(value)


def element_color(operator: AccountOperatorView) -> str:
    return ELEMENT_COLORS.get(operator.element, "") or _hex(operator.element_color, "#888888")


def skill_color(skill: AccountSkillView) -> str:
    return ELEMENT_COLORS.get(skill.damage_type, "") or _hex(skill.damage_color, "#969a99")


def _hex(value: str, default: str) -> str:
    color = str(value or "").strip().lower()
    if len(color) == 7 and color.startswith("#") and all(char in "0123456789abcdef" for char in color[1:]):
        return color
    return default


def skill_level_label(level: int | None) -> str:
    if level is None:
        return ""
    if level >= 12:
        return "M3"
    if level >= 10:
        return f"M{level - 9}"
    return f"Lv{level}"


def identity_line(view: AccountDetailView) -> str:
    parts = [f"UID {view.uid or '--'}"]
    server = server_label(view.server_name)
    if server:
        parts.append(server)
    parts.append(f"权限等级 {_number(view.level)}")
    parts.append(f"探索等级 {_number(view.world_level)}")
    if view.main_mission:
        parts.append(f"主线「{view.main_mission}」")
    return " · ".join(parts)


def suit_counts(operator: AccountOperatorView) -> list[tuple[str, int]]:
    counts: dict[str, int] = {}
    for equip in operator.equips:
        if equip is not None and equip.suit_name:
            counts[equip.suit_name] = counts.get(equip.suit_name, 0) + 1
    return sorted(counts.items(), key=lambda item: (-item[1], item[0]))


def footer_right(view: AccountDetailView) -> str:
    right = f"数据更新 {ef.saved_at_text(view.saved_at, view.server_name)}"
    return f"{right} · {view.page_number} / {view.page_count}" if view.page_count > 1 else right


# --- images -------------------------------------------------------------------------------------------------------


@dataclass(slots=True)
class DetailArt:
    """The card's images as data URIs, keyed by the view's URL (portraits, icons) or element name."""

    avatar: str | None = None
    portraits: dict[str, str] = field(default_factory=dict)
    icons: dict[str, str] = field(default_factory=dict)
    skills: dict[tuple[str, str, bool], str] = field(default_factory=dict)
    elements: dict[str, str] = field(default_factory=dict)


def image_urls(view: AccountDetailView) -> list[str]:
    """Every remote image the card draws, element glyphs included (the prefetch covers the same set)."""
    urls = [view.avatar_url]
    for operator in view.operators:
        urls.append(operator.portrait_url)
        urls.extend(element_icon_urls(operator.element))
        urls.append(operator.tactical_icon_url)
        urls.extend(skill.icon_url for skill in operator.skills)
        if operator.weapon is not None:
            urls.append(operator.weapon.icon_url)
        urls.extend(equip.icon_url for equip in operator.equips if equip is not None)
    return list(dict.fromkeys(url for url in urls if url))


def _png(image) -> str:
    buffer = io.BytesIO()
    image.save(buffer, format="PNG", compress_level=1)
    return data_uri(buffer.getvalue(), "image/png")


def _open(content: bytes):
    from PIL import Image

    with Image.open(io.BytesIO(content)) as source:
        return source.convert("RGBA")


@lru_cache(maxsize=256)
def cover_src(content: bytes, size: int, pixel_ratio: float) -> str:
    """``object-fit: cover`` into a ``size`` logical square, at the card's ``pixel_ratio``."""
    from PIL import ImageOps

    pixels = ef.device_px(size, pixel_ratio)
    return _png(ImageOps.fit(_open(content), (pixels, pixels), method=3))


def _contained(content: bytes, size: int, pixel_ratio: float):
    """``object-fit: contain`` into a ``size`` logical square, at ``pixel_ratio``, centred."""
    from PIL import Image

    pixels = ef.device_px(size, pixel_ratio)
    image = _open(content)
    scale = min(pixels / image.width, pixels / image.height)
    image = image.resize((max(1, round(image.width * scale)), max(1, round(image.height * scale))), Image.LANCZOS)
    canvas = Image.new("RGBA", (pixels, pixels), (0, 0, 0, 0))
    canvas.paste(image, ((pixels - image.width) // 2, (pixels - image.height) // 2), image)
    return canvas


@lru_cache(maxsize=512)
def contain_src(content: bytes, size: int, pixel_ratio: float) -> str:
    return _png(_contained(content, size, pixel_ratio))


def _rgb(color: str) -> tuple[int, int, int]:
    value = color.lstrip("#")
    return int(value[0:2], 16), int(value[2:4], 16), int(value[4:6], 16)


@lru_cache(maxsize=16)
def element_icon_src(content: bytes, color: str) -> str:
    """``.elem-ico``: ``background: <colour>; mask: <glyph> center / contain``, 25px."""
    from PIL import Image

    glyph = _contained(content, 25, PIXEL_RATIO)
    tinted = Image.new("RGBA", glyph.size, (*_rgb(color), 0))
    tinted.putalpha(glyph.getchannel("A"))
    return _png(tinted)


#: ``.account-skill-icon``: 54px circle, 3px white border (96 %) over #4a4f55, ``0 0 0 1px var(--line)`` outside,
#: ``inset 0 0 10px rgba(0,0,0,.22)``; ``::before`` paints the damage colour from 120° to 240° (the whole disc
#: for an ultimate) over the inset shadow; the icon, 88 % of the 48px inside, carries
#: ``drop-shadow(0 1px 2px rgba(0,0,0,.28))``. Baked 56px wide (the outer line included) at ``PIXEL_RATIO``.
_SKILL_SUPER = 8  # pixels per logical pixel while drawing (supersampled, then resized to PIXEL_RATIO)


@lru_cache(maxsize=512)
def skill_icon_src(content: bytes | None, color: str, ultimate: bool) -> str:
    from PIL import Image, ImageChops, ImageDraw, ImageFilter

    k = _SKILL_SUPER
    size = (SKILL + 2) * k
    image = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    draw.ellipse((0, 0, size - 1, size - 1), fill=(*_rgb("#e1e6ea"), 255))
    draw.ellipse((k, k, size - 1 - k, size - 1 - k), fill=(*_rgb("#4a4f55"), 255))
    ring = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    ImageDraw.Draw(ring).ellipse((k, k, size - 1 - k, size - 1 - k), fill=(255, 255, 255, round(0.96 * 255)))
    inner_box = (4 * k, 4 * k, size - 1 - 4 * k, size - 1 - 4 * k)
    ImageDraw.Draw(ring).ellipse(inner_box, fill=(0, 0, 0, 0))
    image.alpha_composite(ring)
    inner = Image.new("L", (size, size), 0)
    ImageDraw.Draw(inner).ellipse(inner_box, fill=255)
    # Inset shadow: the outside of the inner disc, blurred (CSS blur 10px is a sigma of 5), kept inside it.
    shadow_alpha = ImageChops.invert(inner).filter(ImageFilter.GaussianBlur(5 * k))
    shadow_alpha = ImageChops.multiply(shadow_alpha, inner).point(lambda value: round(value * 0.22))
    shadow = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    shadow.putalpha(shadow_alpha)
    image.alpha_composite(shadow)
    wedge = Image.new("L", (size, size), 0)
    if ultimate:
        wedge = inner.copy()
    else:
        # CSS conic angles run clockwise from 12 o'clock, Pillow's from 3 o'clock.
        ImageDraw.Draw(wedge).pieslice(inner_box, 30, 150, fill=255)
    paint = Image.new("RGBA", (size, size), (*_rgb(color), 0))
    paint.putalpha(wedge)
    image.alpha_composite(paint)
    if content:
        icon = _open(content)
        side = round(48 * 0.88 * k)
        scale = min(side / icon.width, side / icon.height)
        icon = icon.resize((max(1, round(icon.width * scale)), max(1, round(icon.height * scale))), Image.LANCZOS)
        layer = Image.new("RGBA", (size, size), (0, 0, 0, 0))
        layer.paste(icon, ((size - icon.width) // 2, (size - icon.height) // 2), icon)
        drop = Image.new("RGBA", (size, size), (0, 0, 0, 0))
        drop.putalpha(layer.getchannel("A").point(lambda value: round(value * 0.28)))
        drop = drop.filter(ImageFilter.GaussianBlur(1 * k))
        drop = ImageChops.offset(drop, 0, k)
        both = Image.new("RGBA", (size, size), (0, 0, 0, 0))
        both.alpha_composite(drop)
        both.alpha_composite(layer)
        both.putalpha(ImageChops.multiply(both.getchannel("A"), inner))
        image.alpha_composite(both)
    out = ef.device_px(size // k, PIXEL_RATIO)
    return _png(image.resize((out, out), Image.LANCZOS))


def _content(contents: dict[str, bytes], url: str) -> bytes | None:
    content = contents.get(url) if url else None
    return content if content and sniff_image_type(content) not in (None, "image/svg+xml") else None


def prepare_art(view: AccountDetailView, contents: dict[str, bytes]) -> DetailArt:
    """Image bytes by URL → the card's sources (Pillow work: run it off the event loop).
    A missing or unreadable image leaves its slot to the fallback."""
    art = DetailArt()

    def bake(label: str, work):
        try:
            return work()
        except (OSError, ValueError) as error:  # Pillow: truncated or unreadable image
            logger.debug(f"[endfield] account detail image {label} skipped: {error}")
            return None

    def put(target: dict, key, label: str, work) -> None:
        if key not in target and (src := bake(label, work)):
            target[key] = src

    avatar = _content(contents, view.avatar_url)
    if avatar:
        art.avatar = bake("avatar", partial(cover_src, avatar, round(96 * SCALE), PIXEL_RATIO))
    for operator in view.operators:
        portrait = _content(contents, operator.portrait_url)
        if portrait:
            put(art.portraits, operator.portrait_url, "portrait", partial(cover_src, portrait, PORTRAIT, PIXEL_RATIO))
        glyph = next((content for url in element_icon_urls(operator.element)
                      if (content := _content(contents, url))), None)
        if operator.element and glyph:
            color = ELEMENT_ICON_COLORS.get(operator.element) or element_color(operator)
            put(art.elements, operator.element, "element", partial(element_icon_src, glyph, color))
        icons = [(operator.weapon.icon_url, WEAPON_ICON)] if operator.weapon is not None else []
        icons += [(equip.icon_url, SLOT_ICON) for equip in operator.equips if equip is not None]
        icons.append((operator.tactical_icon_url, SLOT_ICON))
        for url, size in icons:
            content = _content(contents, url)
            if content:
                put(art.icons, url, "icon", partial(contain_src, content, size, PIXEL_RATIO))
        for skill in operator.skills:
            key = (skill.icon_url, skill_color(skill), skill.is_ultimate)
            put(art.skills, key, "skill", partial(skill_icon_src, _content(contents, skill.icon_url), *key[1:]))
    return art


# --- header and stats ---------------------------------------------------------------------------------------------


def _header(view: AccountDetailView, art: DetailArt):
    return ef.header(
        view.nickname or "--", source=ef.community_tag(view.server_name), watermark="ENDMIN", subtitle=identity_line(view),
        side=ef.head_tag(f"{view.operator_count} 位干员", scale=SCALE), width=WIDTH,
        avatar=ef.header_avatar(art.avatar, fallback="管理员", scale=SCALE),
    )


def _stats(view: AccountDetailView):
    """``.acc-stats-panel``: a panel padded 16 round one stat block, cells 14 / 18, label 15, value 30."""
    items = [(stat.label, stat.value, stat.note or None) for stat in view.stats]
    return ef.panel(ef.stat_block(items, label=15, value=30, padding=(14, 18)), padding=(16, 16), gap=0)


# --- operator rows ------------------------------------------------------------------------------------------------


def _blank(message: str):
    """``.account-blank``."""
    return ef.text(message, 14, weight=700, color="text3")


def _chip(content: str, ground: str):
    """``.rarity-chip`` / ``.account-lv-chip``: 14px bold white, line 1.35, padded 2 / 7, radius 6."""
    return b.stack(ef.text(content, 14, weight=700, color="#ffffff", line=1.35, wrap=False),
                   style={"padding": [2, 7], "radius": 6, "background": ground, "gap": 0, "shrink": 0})


def _tag(content: str, icon: str | None = None):
    """``.account-tag``: white, radius 6, 14px bold --text-2; the element tag leads with its tinted glyph
    (25px, ``margin: -5px -2px -5px -3px``, 4px before the word)."""
    glyph = b.stack(b.image(icon, alt="", fit="contain", style={"width": 25, "height": 25}),
                    style={"width": 25, "height": 25, "margin": [-5, -2, -5, -3], "gap": 0, "shrink": 0}) if icon else None
    return ef.row(glyph, ef.text(content, 14, weight=700, color="text2", wrap=False),
                  gap=4, padding=[3, 7], radius=6, background="panel", shrink=0)


def _pips(level: int | None):
    filled = max(0, min(MAX_POTENTIAL_LEVEL, level or 0))
    return ef.row(*(b.stack(style={"width": 13, "height": 13, "radius": 3, "gap": 0,
                                   "background": INFO if index < filled else "track"})
                    for index in range(MAX_POTENTIAL_LEVEL)), gap=3, shrink=0)


def _portrait(operator: AccountOperatorView, art: DetailArt):
    """``.account-op-portrait.x-frame.lg``: 72px white, radius 14, the frame hairline, the portrait covering it
    (its transparent edges let both show)."""
    src = art.portraits.get(operator.portrait_url)
    content = (b.image(src, alt="", fit="cover", style={"width": PORTRAIT, "height": PORTRAIT}) if src
               else ef.text("暂无头像", 14, weight=700, color="text3"))
    # A plain Card clips the portrait to the radius.
    return b.card(content, style={"width": PORTRAIT, "height": PORTRAIT, "radius": 14, "background": "panel",
                                  "shadow": FRAME_LINE, "padding": 0, "gap": 0, "shrink": 0,
                                  "align": "center", "justify": "center"})


def _identity(operator: AccountOperatorView, art: DetailArt):
    rarity = operator.rarity
    tags = [_tag(operator.element, art.elements.get(operator.element))] if operator.element else []
    tags += [_tag(label) for label in (operator.profession, operator.weapon_type) if label]
    names = ef.row(
        ef.text(operator.name, 26, weight=700, line=1.1, max_lines=1, shrink=1, minWidth=0),
        _chip(f"{rarity}★", RARITY_COLORS.get(rarity, "fill")) if rarity else None,
        _chip(f"Lv.{_number(operator.level)}", "fill"),
        gap=8,
    )
    progress = ef.row(
        ef.text("潜能", 14, weight=700, color="text2"),
        _pips(operator.potential_level),
        ef.text(_number(operator.potential_level), 15, weight=700, color=INFO),
        gap=8, margin=[8, 0, 0, 0],
    )
    details = ef.column(
        names,
        b.stack(*(tags or [_tag("--")]), direction="row", wrap=True,
                style={"gap": 5, "margin": [7, 0, 0, 0], "align": "center"}),
        progress,
        grow=1, minWidth=0,
    )
    return ef.row(_portrait(operator, art), details, gap=12, width=IDENTITY_COLUMN, shrink=0)


def _weapon(weapon: AccountWeaponView | None, art: DetailArt):
    """``.account-weapon-frame``: 64px white, radius 10, the 56px icon, a 4px rarity line along the bottom."""
    if weapon is None:
        return ef.row(_blank("未装备武器"), width=WEAPON_COLUMN, shrink=0, minHeight=WEAPON_FRAME)
    src = art.icons.get(weapon.icon_url)
    icon = (b.image(src, alt="", fit="contain", style={"width": WEAPON_ICON, "height": WEAPON_ICON}) if src
            else ef.text("--", 14, weight=700, color="text3"))
    frame = b.stack(icon, style={
        "width": WEAPON_FRAME, "height": WEAPON_FRAME, "radius": 10, "background": "panel", "gap": 0, "shrink": 0,
        "padding": [4, 4, 0, 4], "align": "center", "justify": "center" if not src else "start",
        "shadow": FRAME_LINE, "border": {"bottom": {"width": 4, "color": RARITY_COLORS.get(weapon.rarity, "neutral")}},
    })
    detail = " · ".join(part for part in (
        f"Lv.{_number(weapon.level)}",
        f"潜能 {weapon.potential_level}" if weapon.potential_level is not None else "",
    ) if part)
    main = ef.column(
        ef.text(weapon.name or "--", 18, weight=700, line=1.15, max_lines=1),
        ef.text(detail, 14, weight=700, color="text2", max_lines=1, margin=[5, 0, 0, 0]),
        grow=1, minWidth=0,
    )
    return ef.row(frame, main, gap=12, width=WEAPON_COLUMN, shrink=0)


#: ``box-shadow: inset 0 0 0 1px var(--frame-line)``: a hairline inside the border, so a rarity line keeps the
#: box's full width and tapers into its rounded corners.
FRAME_LINE = "inset 0 0 0 1px rgba(23,27,31,0.08)"


def mastery_svg(mastery: int) -> str:
    """``.account-skill-mastery``: a 48×25 pill (rgba(23,27,31,.28)) with three hexagons, 23px, 1.5px left of
    centre; M1 lights the left one, M2 the bottom one too, M3 all."""
    lit = {0: 0, 1: 1, 2: 2, 3: 3}.get(mastery, 0)
    polygons = "".join(
        f'<polygon points="{points}" fill="{"#ffffff" if index < lit else "#5f6365"}"/>'
        for index, points in enumerate(MASTERY_UNITS)
    )
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" width="48" height="25" viewBox="0 0 48 25">'
        '<rect width="48" height="25" rx="12.5" fill="rgb(23,27,31)" fill-opacity="0.28"/>'
        f'<svg x="11" y="1" width="23" height="23" viewBox="130 170 560 560">{polygons}</svg></svg>'
    )


def _skill_marker(skill: AccountSkillView):
    """Lv1–Lv8 as a dark pill, Lv9 and M1–M3 as the hexagon mark; 2px over the icon (``margin-top: -2px``)."""
    if skill.level is not None and skill.level < 9:
        return b.stack(ef.text(skill_level_label(skill.level), 14, weight=700, color="#ffffff", line=1),
                       style={"width": 48, "height": 25, "radius": 12.5, "background": "#555b5e", "gap": 0,
                              "align": "center", "justify": "center", "margin": [3, 0, 0, 0]})
    return b.image(svg_uri(mastery_svg(skill.mastery_level), pixel_ratio=PIXEL_RATIO), alt=skill_level_label(skill.level),
                   style={"width": 48, "height": 25, "margin": [3, 0, 0, 0]})


def _skill(skill: AccountSkillView, art: DetailArt):
    src = art.skills.get((skill.icon_url, skill_color(skill), skill.is_ultimate))
    # The baked icon carries the 1px outer line: 56px drawn round the 54px box.
    icon = b.stack(
        b.stack(b.image(src, alt="", style={"width": SKILL + 2, "height": SKILL + 2}),
                style={"margin": [-1, -1, -1, -1], "gap": 0}) if src else None,
        style={"width": SKILL, "height": SKILL, "gap": 0},
    )
    return ef.column(icon, _skill_marker(skill), width=SKILL, align="center", shrink=0)


def _skills(operator: AccountOperatorView, art: DetailArt):
    if not operator.skills:
        return ef.row(_blank("技能数据缺失"), width=SKILL_COLUMN, shrink=0)
    return ef.row(*(_skill(skill, art) for skill in operator.skills), gap=SKILL_GAP, width=SKILL_COLUMN,
                  shrink=0)


def _slot(src: str | None, *, label: str, rarity: int | None):
    """``.account-slot``: 62px white, radius 10, the 54px icon; a 3px rarity line along the top of a piece of
    equipment (none on the tactical item); an empty slot is --block-2 with its label."""
    if not src:
        return b.stack(ef.text(label, 14, weight=700, color="text3", line=1.2, wrap=False), style={
            "width": SLOT, "height": SLOT, "radius": 10, "background": "block2", "gap": 0, "shrink": 0,
            "align": "center", "justify": "center", "shadow": "inset 0 0 0 1px #e1e6ea",
        })
    line = rarity is not None
    return b.stack(b.image(src, alt="", fit="contain", style={"width": SLOT_ICON, "height": SLOT_ICON}), style={
        "width": SLOT, "height": SLOT, "radius": 10, "background": "panel", "gap": 0, "shrink": 0,
        "padding": [3 if line else 4, 4, 0, 4], "align": "center", "shadow": FRAME_LINE,
        **({"border": {"top": {"width": 3, "color": RARITY_COLORS.get(rarity, "neutral")}}} if line else {}),
    })


def _equip_slot(equip: AccountEquipView | None, label: str, art: DetailArt):
    if equip is None:
        return _slot(None, label=label, rarity=None)
    src = art.icons.get(equip.icon_url)
    return _slot(src, label=equip.slot_label or label, rarity=equip.rarity if src else None)


def _equips(operator: AccountOperatorView, art: DetailArt):
    equips = list(operator.equips[:len(SLOT_LABELS)]) + [None] * max(0, len(SLOT_LABELS) - len(operator.equips))
    slots = [_equip_slot(equip, label, art) for equip, label in zip(equips, SLOT_LABELS)]
    slots.append(_slot(art.icons.get(operator.tactical_icon_url), label=TACTICAL_LABEL, rarity=None))
    suits = suit_counts(operator)
    chips = [_suit(name, "text2", f"×{count}") for name, count in suits] or [_suit("未成套", "text3")]
    return ef.row(
        ef.row(*slots, gap=SLOT_GAP, shrink=0),
        b.stack(*chips, direction="row", wrap=True, style={"gap": 5, "grow": 1, "minWidth": 0, "align": "center"}),
        gap=12, grow=1, minWidth=0,
    )


def _suit(name: str, color: str, count: str = ""):
    """``.account-suit``: white, radius 6, 14px bold, padded 2 / 7. A long suit name is cut short (its count
    kept) rather than pushed out of the row."""
    return ef.row(ef.text(name, 14, weight=700, color=color, max_lines=1, shrink=1, minWidth=0),
                  # The space of "名 ×4" (3.78px at 14px Bold) as a gap: a text run drops its leading space.
                  ef.text(count, 14, weight=700, color=color, wrap=False, shrink=0) if count else None,
                  gap=3.78, padding=[2, 7], radius=6, background="panel", maxWidth="100%")


def operator_row(operator: AccountOperatorView, art: DetailArt):
    """``.account-operator``: --block, radius 14, a 6px left bar in the element colour bending along it."""
    return ef.row(
        _identity(operator, art),
        _weapon(operator.weapon, art),
        _skills(operator, art),
        _equips(operator, art),
        gap=COLUMN_GAP, padding=ROW_PADDING, radius=14, background="block", minHeight=ROW_HEIGHT,
        border={"left": {"width": ROW_BAR, "color": element_color(operator)}},
    )


def _column_head():
    """``.account-columns``: 14px --text-3 (600, Bold) captions over the columns, centred over the portrait,
    the weapon frame, each skill and each slot; 22px in (the rows' bar and padding), 10 above the rows."""

    def caption(content: str, width: float | None = None, **style: Any):
        return ef.text(content, 14, weight=700, color="text3", wrap=False,
                       **({"width": width, "textAlign": "center", "shrink": 0} if width else {}), **style)

    identity = ef.row(caption("干员", PORTRAIT), caption("属性 / 等级", grow=1), gap=12, width=IDENTITY_COLUMN,
                      shrink=0)
    weapon = ef.row(caption("武器", WEAPON_FRAME), width=WEAPON_COLUMN, shrink=0)
    skills = ef.row(*(caption(label, SKILL) for label in SKILL_ORDER), gap=SKILL_GAP, width=SKILL_COLUMN, shrink=0)
    equips = ef.row(*(caption(label, SLOT) for label in (*SLOT_LABELS, TACTICAL_LABEL)),
                    caption("套装", margin=[0, 0, 0, 6]), gap=SLOT_GAP, grow=1, minWidth=0)
    return ef.row(identity, weapon, skills, equips, gap=COLUMN_GAP, align="end",
                  padding=[0, ROW_PADDING[1], 10, ROW_BAR + ROW_PADDING[3]])


def _roster(view: AccountDetailView, art: DetailArt):
    if not view.operators:
        body = ef.empty_block("该账号暂无可展示的干员数据")
    else:
        body = ef.column(_column_head(), ef.column(*(operator_row(op, art) for op in view.operators), gap=10))
    return ef.panel(ef.section_title("干员数据"), body, gap=14)


def account_detail_document(view: AccountDetailView, art: DetailArt | None = None) -> PortableDocument:
    art = art or DetailArt()
    return ef.page(
        _stats(view) if view.stats else None,
        _roster(view, art),
        header=_header(view, art),
        footer_left=f"数据来源 {ef.community_source(view.server_name)}",
        footer_right=footer_right(view),
        title="账号详情",
    )


# --- drawing ------------------------------------------------------------------------------------------------------


async def load_art(view: AccountDetailView) -> DetailArt:
    """The card's images through the asset lane (inline bytes), processed off the loop. A miss leaves its slot
    to the fallback and marks the render incomplete (``rendering.health``), so it is not cached."""
    from ..cold_start import REMOTE_ASSET_NAMESPACE, note_remote_assets
    from .cards import _prepare_assets

    urls = image_urls(view)
    await note_remote_assets(urls, namespace=REMOTE_ASSET_NAMESPACE)
    assets = await _prepare_assets(urls, inline=True)
    return await asyncio.to_thread(prepare_art, view, assets.contents)


async def render_account_detail(view: AccountDetailView, art: DetailArt) -> bytes:
    # The first build bakes the header watermark with Pillow (cached afterwards).
    document = await asyncio.to_thread(account_detail_document, view, art)
    return await ef.render(document, width=WIDTH, padding=PADDING, pixel_ratio=PIXEL_RATIO, label="account-detail")


def is_too_large(error: BaseException) -> bool:
    """The render-server refused the page as too large (takumi's 64-megapixel canvas)."""
    return isinstance(error, RenderError) and isinstance(error.__cause__, PageTooLargeError)


def paginate_operators(view: AccountDetailView, operator_budget: int) -> tuple[AccountDetailView, ...]:
    """Slice the roster into pages; only the first keeps the account stat strip."""
    operators = view.operators
    chunks = [operators[start:start + operator_budget] for start in range(0, len(operators), operator_budget)] or [()]
    return tuple(
        replace(view, operators=chunk, stats=view.stats if index == 0 else (), page_number=index + 1,
                page_count=len(chunks), roster_count=len(operators))
        for index, chunk in enumerate(chunks)
    )


async def draw_account_detail_cards(view: AccountDetailView) -> tuple[bytes, ...]:
    """One image for a normal roster; several once it grows past what one image can show.

    Splitting happens on operator count first and on the canvas ceiling second: a roster only grows, so the
    card must degrade into extra images rather than either fail or hand back a picture too tall to read.
    Images are fetched once for the whole roster.
    """
    art = await load_art(view)
    last_error: BaseException | None = None
    if len(view.operators) <= ACCOUNT_DETAIL_PAGE_LIMIT:
        try:
            return (await render_account_detail(view, art),)
        except RenderError as error:
            if not is_too_large(error):
                raise
            last_error = error
    for operator_budget in ACCOUNT_DETAIL_PAGE_BUDGETS:
        pages = paginate_operators(view, operator_budget)
        try:
            rendered = await render_pages([partial(render_account_detail, page, art) for page in pages])
        except RenderError as error:
            if not is_too_large(error):
                raise
            last_error = error
            continue
        logger.info(f"[endfield] account detail paginated pages={len(rendered)} "
                    f"operators={len(view.operators)} operator_budget={operator_budget}")
        return tuple(rendered)
    raise last_error or RenderError("账号详情分页失败")


__all__ = [
    "DetailArt",
    "account_detail_document",
    "draw_account_detail_cards",
    "image_urls",
    "load_art",
    "mastery_svg",
    "operator_row",
    "paginate_operators",
    "prepare_art",
    "render_account_detail",
    "skill_level_label",
]
