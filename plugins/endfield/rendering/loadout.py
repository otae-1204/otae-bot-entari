"""配装 / 角色面板卡（/ef 配装）on Afterglow, after the approved ``after_loadout_*_r4`` designs.

1600 wide on a 32 page: the dark head pairs the operator (106px portrait, level, potential, main / sub
attribute, weapon type) with the weapon (art, base attack, skill levels) under a ``GEAR PLAN`` watermark; then
「核心与进阶面板」 (three core values, the four abilities with 主属性 / 副属性 marked, the combat stats and the six
resistances), 「装备配置」 (four equal cards with the forge levels and each stat's icon; the active suit's
「XX N件套」 badge), 「最终异常效果」 (only with 导电 / 腐蚀 / 碎甲: four levels, or one forced row) and 「效果明细」
(常驻生效 | 条件触发, rich text with the terms' own colours and icons).
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import Sequence
from functools import lru_cache
from time import perf_counter
from typing import Any

from afterglow_frame import PortableDocument
from afterglow_frame import builders as b
from loguru import logger

from ..catalog.models import LoadoutEffectView, LoadoutStatusEffectView, LoadoutView
from ..catalog.views.constants import LOADOUT_STATUS_TAGS
from ..providers.assets import item_icon_urls, operator_icon_urls
from . import challenge_common as cc
from . import shell as ef
from . import stage_common as sc
from .equipment import SQUARE_GLYPHS, attr_icons, rich_spans, signed, term_url
from .operator import BLUE, share
from .stage_common import MEDIUM, text

WIDTH = 1600
PADDING = 32
PANEL_PAD = (22, 26, 24, 26)
INNER = WIDTH - 2 * PADDING - PANEL_PAD[1] - PANEL_PAD[3]          # 1484
HERO_HEIGHT = 196
AVATAR = 106
WEAPON_ART = 104
EQ_ART = 78
#: the four equipment slots, in the card's order
SLOTS = ("护甲", "护手", "配件", "配件")
RESISTANCES = ("PhysicalResistance", "FireResistance", "PulseResistance", "CrystResistance", "NaturalResistance",
               "EtherResistance")
WHITE = "#ffffff"
PROSE = "#363f47"


# --- data -----------------------------------------------------------------------------------------------------------


def grouped(value: str) -> str:
    """「3783」 → 「3,783」 (whole numbers of four digits or more)."""
    value = str(value or "").strip()
    return f"{int(value):,}" if re.fullmatch(r"\d{4,}", value) else value


def forge_summary(levels: Sequence[int]) -> str:
    if not levels:
        return "无精锻"
    if len(set(levels)) == 1:
        return f"全部 {levels[0]}锻"
    return " / ".join(f"{level}锻" for level in levels)


def split_effects(view: LoadoutView) -> tuple[list[LoadoutEffectView], list[LoadoutEffectView]]:
    """常驻生效, 条件触发."""
    return [e for e in view.effects if e.active], [e for e in view.effects if not e.active]


def icon_label(label: str) -> str:
    """「主能力（智识）」 draws the 主能力 glyph."""
    return next((glyph for glyph in SQUARE_GLYPHS if label.startswith(glyph)), label)


# --- art ------------------------------------------------------------------------------------------------------------


def operator_urls(view: LoadoutView) -> tuple[str, ...]:
    return operator_icon_urls(view.operator_id, view.operator_icon_url)


def weapon_urls(view: LoadoutView) -> tuple[str, ...]:
    return item_icon_urls(view.weapon_id, view.weapon_icon_url)


def equipment_urls(view: LoadoutView) -> list[tuple[str, ...]]:
    return [item_icon_urls(item.equipment_id, item.icon_url) for item in view.equipment]


def status_tag(status: LoadoutStatusEffectView) -> str:
    return LOADOUT_STATUS_TAGS.get(status.name, "")


def term_urls(view: LoadoutView) -> list[str]:
    tags = {tag for effect in view.effects for tag in re.findall(r"<#([A-Za-z0-9_.-]+)>", effect.description)}
    tags.update(status_tag(status) for status in view.status_effects)
    return [term_url(view.term_styles.get(tag)) for tag in sorted(tag for tag in tags if tag)]


def image_urls(view: LoadoutView) -> list[str]:
    urls = [*operator_urls(view), *weapon_urls(view), *(url for urls in equipment_urls(view) for url in urls),
            *term_urls(view)]
    return [url for url in dict.fromkeys(urls) if url]


def first_url(art: cc.ChallengeArt, urls: Sequence[str]) -> str:
    """The first candidate that loaded (the operator / item sprites come in several sizes)."""
    return next((url for url in urls if art.get(url) is not None), "")


def complete(view: LoadoutView, art: cc.ChallengeArt) -> bool:
    """Every portrait, weapon and equipment image loaded (a miss leaves the card uncached)."""
    groups = [operator_urls(view), weapon_urls(view), *equipment_urls(view)]
    return all(first_url(art, urls) or not urls for urls in groups)


@lru_cache(maxsize=16)
def _avatar(content: bytes) -> str:
    side = (AVATAR - 4) * ef.PIXEL_RATIO
    return cc._encode(cc._cover(cc._open(content), side, side))


def avatar(view: LoadoutView, art: cc.ChallengeArt):
    """``.op-avatar``: 106, radius 16, #35393e with a 2px white 16 % border, 0 8 20 black 35 %; the portrait
    covers it."""
    url = first_url(art, operator_urls(view))
    src = None
    if url:
        try:
            src = _avatar(art.get(url))
        except cc._art_errors():
            logger.debug("[endfield-loadout] avatar skipped: {}", url, exc_info=True)
    image = b.image(src, alt="", fit="fill", style={"width": AVATAR - 4, "height": AVATAR - 4}) if src else None
    return b.card(image, style={
        "width": AVATAR, "height": AVATAR, "radius": 16, "background": "#35393e", "padding": 0, "gap": 0,
        "shrink": 0, "border": {"width": 2, "color": "rgba(255,255,255,0.16)"},
        "shadow": "0 8px 20px rgba(0,0,0,0.35)",
    })


@lru_cache(maxsize=16)
def _term_icon(content: bytes) -> tuple[str, float]:
    image = cc._open(content)
    return cc._encode(image), image.width / image.height


def term_icon(view: LoadoutView, art: cc.ChallengeArt, tag: str, height: float):
    """``.st-term-ico``: the term sprite ``height`` high at its own width."""
    content = art.get(term_url(view.term_styles.get(tag))) if tag else None
    if content is None:
        return None
    try:
        src, ratio = _term_icon(content)
    except cc._art_errors():
        return None
    return b.image(src, alt="", fit="fill", style={"width": round(height * ratio, 1), "height": height,
                                                    "shrink": 0})


# --- head -----------------------------------------------------------------------------------------------------------


def pill(*children: Any, align: str = "baseline", gap: float = 7):
    """``.spec-pill``: padded 6 / 14, radius 9, white 8 % with a 1px white 12 % border."""
    return ef.row(*children, gap=gap, align=align, padding=[6, 14], radius=9, background="rgba(255,255,255,0.08)",
                  border={"width": 1, "color": "rgba(255,255,255,0.12)"}, shrink=0)


def pill_label(content: str):
    return text(content, 14, weight=MEDIUM, color="rgba(255,255,255,0.52)", wrap=False)


def pill_value(content: str, color: str = WHITE):
    return text(content, 16, weight=700, color=color, wrap=False)


def operator_side(view: LoadoutView, art: cc.ChallengeArt):
    title = ef.row(
        text(view.operator_name, 46, weight=700, color=WHITE, line=1.04, wrap=False),
        text("配装面板", 19, weight=MEDIUM, color="rgba(255,255,255,0.44)", wrap=False),
        gap=14, align="baseline")
    attributes = pill(
        pill_label("主"), pill_value(view.main_attribute, "accent"),
        b.stack(style={"width": 1, "height": 13, "background": "rgba(255,255,255,0.22)", "shrink": 0}),
        pill_label("副"), pill_value(view.sub_attribute), align="center", gap=10)
    specs = b.stack(
        pill(pill_label("等级"), pill_value(f"Lv.{view.operator_level}")),
        pill(pill_label("潜能"), pill_value(f"{view.operator_potential}潜")),
        attributes,
        pill(pill_label("武器"), pill_value(view.weapon_type)),
        direction="row", wrap=True, style={"gap": 9, "align": "center"})
    info = ef.column(
        text(f"ENDFIELD / {'AKEDATA' if view.source_name == 'AKEData' else 'FZ WIKI'}", 15, weight=MEDIUM,
             color="rgba(255,255,255,0.46)", letterSpacing=15 * 0.30, wrap=False),
        title, specs, gap=10, minWidth=0)
    return ef.row(avatar(view, art), info, gap=24, grow=1, shrink=1, minWidth=0)


def divider():
    """``.hero-div``: 1 × 96, white 22 % fading out at both ends."""
    return b.stack(style={"width": 1, "height": 96, "shrink": 0, "gap": 0}, background=[b.gradient_layer(
        [{"color": "rgba(255,255,255,0)", "at": 0}, {"color": "rgba(255,255,255,0.22)", "at": 0.25},
         {"color": "rgba(255,255,255,0.22)", "at": 0.75}, {"color": "rgba(255,255,255,0)", "at": 1}], angle=180)])


def inline(parts: Sequence[str | tuple[str, str]], size: float, *, color: str, **style: Any):
    """One run of Medium text whose ``(text, colour)`` parts are Bold in that colour (``<b>`` inside the line)."""
    spans = [part if isinstance(part, str) else b.span(part[0], font_weight=700, color=part[1]) for part in parts]
    values = ef._style({"fontSize": size, "fontWeight": MEDIUM, "color": color, "lineHeight": ef.lh(size),
                        "wrap": False, **style})
    return b.text(spans=spans, style=ef.lifted(size, None, values))


def weapon_side(view: LoadoutView, art: cc.ChallengeArt):
    weapon = cc.shadowed_image(art, first_url(art, weapon_urls(view)), size=WEAPON_ART, dy=10, blur=18, alpha=0.55)
    skills = [inline([f"{name} ", (f"Lv.{level}", WHITE)], 14, color="rgba(255,255,255,0.84)",
                     padding=[4, 10, 5, 10], radius=7, background="rgba(255,255,255,0.06)",
                     border={"width": 1, "color": "rgba(255,255,255,0.16)"}, shrink=0)
              for name, level in view.weapon_skills]
    top = ef.row(
        text(view.weapon_name, 30, weight=700, color=WHITE, line=1.08, wrap=False),
        inline(["基础攻击 ", (f"+{view.weapon_attack}", "accent")], 16, color="rgba(255,255,255,0.68)")
        if view.weapon_attack else None,
        gap=14, align="baseline")
    info = ef.column(
        text(f"Lv.{view.weapon_level} · 潜能 {view.weapon_potential} · {view.weapon_type}", 14, weight=MEDIUM,
             color="rgba(255,255,255,0.46)", letterSpacing=14 * 0.04, wrap=False),
        top,
        b.stack(*skills, direction="row", wrap=True, style={"gap": 8, "align": "center"}) if skills else None,
        gap=8, minWidth=0)
    return ef.row(b.stack(weapon, style={"width": WEAPON_ART, "height": WEAPON_ART, "shrink": 0, "gap": 0,
                                         "align": "center", "justify": "center"}),
                  info, gap=20, shrink=1, maxWidth=760, minWidth=0)


def hero(view: LoadoutView, art: cc.ChallengeArt):
    return b.stack(
        ef.row(operator_side(view, art), divider(), weapon_side(view, art), gap=36, grow=1,
               padding=[26, 40, 36, 40]),
        background=[b.gradient_layer([{"color": "#232528", "at": 0}, {"color": "#292929", "at": 0.54},
                                      {"color": "#1e2022", "at": 1}], angle=112),
                    ef.watermark_layer("GEAR PLAN", 108, bottom=3.5, right=28)],
        style={"radius": 20, "minHeight": HERO_HEIGHT, "shadow": "0 14px 34px rgba(23,27,31,0.14)", "gap": 0,
               "justify": "center", "border": {"bottom": {"width": 8, "color": "accent"}}},
    )


# --- panels ---------------------------------------------------------------------------------------------------------


def panel(*children: Any):
    return ef.panel(*children, padding=PANEL_PAD, gap=16)


def panel_head(title: str, *badges: Any):
    """``.panel-head``: the title 22/700, badges on the right; 12 above a --line-soft line."""
    return ef.row(text(title, 22, weight=700, wrap=False), ef.spacer(), *badges, gap=12,
                  padding=[0, 0, 12, 0], border={"bottom": {"width": 1, "color": "lineSoft"}})


def head_badge(content: str, *, suit: bool = False):
    """``.ph-pill`` (blue on #edf4fd) / ``.suit-active-pill`` (#7a5c00 on #fff8d6, a #ebd35e border)."""
    return text(content, 14, weight=700, color="#7a5c00" if suit else BLUE, wrap=False, padding=[4, 12, 5, 12],
                radius=7, background="#fff8d6" if suit else "#edf4fd",
                border={"width": 1, "color": "#ebd35e"} if suit else None)


def grid(cells: Sequence[Any], columns: int, gap: float):
    """CSS grid: ``columns`` equal tracks, rows stretched to their tallest cell."""
    rows = []
    for start in range(0, len(cells), columns):
        chunk = list(cells[start:start + columns])
        chunk += [b.stack(style={"gap": 0})] * (columns - len(chunk))
        rows.append(share(*chunk, gap=gap))
    return ef.column(*rows, gap=gap) if rows else None


def icon(label: str, size: int, alpha: float):
    return attr_icons(icon_label(label), size, alpha=alpha, glyph="#5b636b")


def core_box(row) -> Any:
    attack = row.key == "Atk"
    return ef.column(
        ef.row(icon(row.label, 20, 0.58), text(row.label, 15, weight=MEDIUM, color="text2", wrap=False), gap=8),
        text(grouped(row.value), 40, weight=700, color=BLUE if attack else "text", line=1.04, wrap=False),
        text(row.detail, 14, weight=MEDIUM, color="text2", line=1.3) if row.detail else None,
        gap=6, padding=[15, 18], radius=14, background="#f3f7fd" if attack else "block",
        border={"width": 1, "color": "#c8ddf6" if attack else "line"}, grow=1)


def ability_box(row, view: LoadoutView) -> Any:
    main, sub = row.label == view.main_attribute, row.label == view.sub_attribute
    tag = None
    if main or sub:
        tag = text("主属性" if main else "副属性", 14, weight=700, color="#22262a" if main else "#46505a", line=1.05,
                   wrap=False, padding=[2, 7, 3, 7], radius=5, background="accent" if main else "#e3e8ee")
    return ef.row(
        ef.row(ef.row(icon(row.label, 19, 0.58), text(row.label, 16, weight=MEDIUM, wrap=False), gap=7), tag,
               gap=8),
        ef.spacer(),
        text(grouped(row.value), 28, weight=700, color="#9a6d00" if main else "text", line=1, wrap=False),
        gap=10, padding=[12, 16], radius=12,
        background="#fffdf0" if main else "#f6f8fa" if sub else "block",
        border={"width": 1, "color": "#ebd35e" if main else "#cdd6df" if sub else "lineSoft"}, grow=1)


def advanced_tile(row) -> Any:
    return ef.row(
        ef.row(icon(row.label, 18, 0.56),
               text(row.label, 15, weight=MEDIUM, color="text2", max_lines=1, shrink=1, minWidth=0), gap=7,
               shrink=1, minWidth=0),
        ef.spacer(),
        text(row.value, 17, weight=700, color=BLUE, wrap=False, shrink=0),
        gap=8, padding=[9, 13], radius=10, background="#f9fafb", border={"width": 1, "color": "lineSoft"},
        grow=1, minWidth=0)


def resistance_tile(row) -> Any:
    return ef.row(
        ef.row(icon(row.label, 16, 0.52), text(f"{row.label.replace('抗性', '')}抗", 14, weight=MEDIUM,
                                               color="text2", wrap=False), gap=6),
        ef.spacer(),
        text(row.value, 15, weight=700, wrap=False),
        gap=6, padding=[7, 11], radius=9, background="block", border={"width": 1, "color": "lineSoft"}, grow=1)


def stats_panel(view: LoadoutView):
    combat = [row for row in view.advanced_stats if row.key not in RESISTANCES]
    resistances = [row for row in view.advanced_stats if row.key in RESISTANCES]
    return panel(
        panel_head("核心与进阶面板"),
        grid([core_box(row) for row in view.primary_stats], 3, 12),
        grid([ability_box(row, view) for row in view.ability_stats], 4, 12),
        ef.column(grid([advanced_tile(row) for row in combat], 4, 8),
                  grid([resistance_tile(row) for row in resistances], 6, 8),
                  gap=10, padding=[12, 0, 0, 0], border={"top": {"width": 1, "color": "lineSoft"}}),
    )


@lru_cache(maxsize=16)
def _equipment_art(content: bytes | None) -> str:
    """``.eq-art``: 78 white, radius 12, a 1px rgba(23,27,31,.08) border, padded 6; the art contained with
    ``drop-shadow(0 4px 8px rgba(0,0,0,.14))``."""
    from PIL import Image, ImageFilter

    k = ef.PIXEL_RATIO
    side = EQ_ART * k
    result = Image.new("RGBA", (side, side), (23, 27, 31, 255))
    result.putalpha(cc._rounded_mask((side, side), 12 * k).point(lambda value: round(value * 0.08)))
    white = Image.new("RGBA", (side, side), (255, 255, 255, 255))
    white.putalpha(cc._rounded_mask((side, side), 12 * k, inset=k))
    result.alpha_composite(white)
    if content is not None:
        inner = (EQ_ART - 14) * k
        art = cc._contain(cc._open(content), inner, inner)
        shadow = Image.new("L", (side, side), 0)
        shadow.paste(art.getchannel("A"), (7 * k, 11 * k))
        shadow = shadow.filter(ImageFilter.GaussianBlur(4 * k)).point(lambda value: round(value * 0.14))
        dark = Image.new("RGBA", (side, side), (0, 0, 0, 0))
        dark.putalpha(shadow)
        result.alpha_composite(dark)
        result.alpha_composite(art, (7 * k, 7 * k))
    return cc._encode(result)


def equipment_art(art: cc.ChallengeArt, urls: Sequence[str]) -> str:
    url = first_url(art, urls)
    try:
        return _equipment_art(art.get(url) if url else None)
    except cc._art_errors():
        logger.debug("[endfield-loadout] equipment art skipped: {}", url, exc_info=True)
        return _equipment_art(None)


def mixed_forges(item) -> bool:
    """The piece's forged lines are at different levels."""
    return len(set(item.enhance_levels)) > 1


def forge_tag(level: int, top: int):
    """A line's forge level when the piece's lines differ: blue at the piece's highest level, grey below it."""
    below = level < top
    return text(f"{level}锻", 14, weight=700, color="text3" if below else BLUE, line=1.05, wrap=False,
                padding=[1, 6, 2, 6], radius=4, background="#eef1f3" if below else "#e8eff8", shrink=0)


def equipment_card(item, urls: Sequence[str], art: cc.ChallengeArt) -> Any:
    mixed = mixed_forges(item)
    top = max(item.enhance_levels, default=0)
    forges = list(item.stat_forges) + [None] * (len(item.stats) - len(item.stat_forges))
    stats = [ef.row(
        ef.row(icon(stat.label, 16, 0.56), text(stat.label, 14, weight=MEDIUM, max_lines=1, shrink=1, minWidth=0),
               gap=6, shrink=1, minWidth=0),
        ef.spacer(),
        forge_tag(level, top) if mixed and level is not None else None,
        text(signed(stat.value), 15, weight=700, color=BLUE if not mixed or level is None or level >= top
             else "text2", wrap=False, shrink=0),
        gap=8, padding=[6, 10], radius=8, background=WHITE, border={"width": 1, "color": "lineSoft"})
        for stat, level in zip(item.stats, forges)]
    return ef.column(
        ef.row(text(item.slot_type, 14, weight=700, color=WHITE, line=1.05, wrap=False, padding=[3, 10, 4, 10],
                    radius=6, background="#3f454b"),
               ef.spacer(),
               None if mixed else text(forge_summary(item.enhance_levels), 14, weight=700, color=BLUE, wrap=False),
               gap=8),
        ef.row(b.image(equipment_art(art, urls), alt="", fit="fill",
                       style={"width": EQ_ART, "height": EQ_ART, "shrink": 0}),
               ef.column(text(item.name, 17, weight=700, line=1.2),
                         text(f"{item.suit_name}套组" if item.suit_name else "独立装备", 14, weight=MEDIUM,
                              color="text3", wrap=False),
                         gap=4, grow=1, shrink=1, minWidth=0),
               gap=12),
        ef.column(*stats, gap=6) if stats else None,
        gap=12, padding=14, radius=14, background="block", border={"width": 1, "color": "line"}, grow=1)


def slotted(view: LoadoutView) -> list[tuple[str, Any, tuple[str, ...]]]:
    """The four slots 护甲 / 护手 / 配件 / 配件 with what fills them (``None``: empty), the items in their given
    order within a slot type; items of a slot type the card doesn't know follow."""
    items = list(zip(view.equipment, equipment_urls(view)))
    result: list[tuple[str, Any, tuple[str, ...]]] = []
    for slot in SLOTS:
        index = next((i for i, (item, _urls) in enumerate(items) if item.slot_type == slot), None)
        item, urls = items.pop(index) if index is not None else (None, ())
        result.append((slot, item, urls))
    result.extend((item.slot_type, item, urls) for item, urls in items)
    return result


def empty_card(slot: str) -> Any:
    """An empty slot: the card's frame, the slot muted, a blank art box and 「未装备」."""
    return ef.column(
        ef.row(text(slot, 14, weight=700, color="#6f777d", line=1.05, wrap=False, padding=[3, 10, 4, 10],
                    radius=6, background="#e3e8ee")),
        ef.row(b.image(_equipment_art(None), alt="", fit="fill",
                       style={"width": EQ_ART, "height": EQ_ART, "shrink": 0}),
               text("未装备", 17, weight=700, color="text3", line=1.2, wrap=False), gap=12),
        gap=12, padding=14, radius=14, background="#f9fafb", border={"width": 1, "color": "lineSoft"}, grow=1)


def equipment_panel(view: LoadoutView, art: cc.ChallengeArt):
    badges = [head_badge(f"{name} {count}件套", suit=True) for name, count in view.active_suits]
    cards = [equipment_card(item, urls, art) if item is not None else empty_card(slot)
             for slot, item, urls in slotted(view)]
    return panel(panel_head("装备配置", *badges), grid(cards, 4, 14))


def level_cell(level) -> Any:
    return ef.column(
        ef.row(text(f"Lv.{level.level}", 14, weight=700, color="text2", wrap=False), ef.spacer(),
               text(level.duration, 14, color="text3", wrap=False)),
        text(level.value, 18, weight=700, color=BLUE, wrap=False),
        text(level.detail, 14, weight=MEDIUM, color="text2", wrap=False),
        gap=4, padding=[10, 13], radius=10, background=WHITE, border={"width": 1, "color": "lineSoft"}, grow=1)


def single_level(level, note: str) -> Any:
    def sep():
        return b.stack(style={"width": 1, "height": 15, "background": "line", "shrink": 0})

    return ef.row(
        text(f"Lv.{level.level}", 14, weight=700, color=BLUE, wrap=False, padding=[2, 8, 3, 8], radius=5,
             background="#e8eff8"),
        text(level.value, 18, weight=700, color=BLUE, wrap=False),
        sep(), text(level.detail, 14, weight=MEDIUM, color="text2", wrap=False),
        sep(), text(f"持续 {level.duration}", 15, weight=MEDIUM, wrap=False),
        ef.spacer(),
        text(note, 14, weight=MEDIUM, color="text3", max_lines=1, shrink=1, minWidth=0) if note else None,
        gap=14, padding=[11, 16], radius=10, background=WHITE, border={"width": 1, "color": "lineSoft"})


def status_card(status: LoadoutStatusEffectView, view: LoadoutView, art: cc.ChallengeArt) -> Any:
    forced = status.forced
    single = len(status.levels) == 1
    head = ef.row(
        ef.row(term_icon(view, art, status_tag(status), 22), text(status.name, 19, weight=700, wrap=False),
               text(status.source, 14, weight=MEDIUM, color="text2", wrap=False), gap=9),
        ef.spacer(),
        text("强制异常" if forced else "常规异常", 14, weight=700, color=WHITE if forced else "#444e58", line=1.05,
             wrap=False, padding=[3, 10, 4, 10], radius=6, background=BLUE if forced else "#e5eaef"),
        gap=12)
    if single:
        body = single_level(status.levels[0], status.note)
        note = None
    else:
        body = grid([level_cell(level) for level in status.levels], 4, 10)
        note = text(status.note, 14, weight=MEDIUM, color="text3") if status.note else None
    return ef.column(head, body, note, gap=10, padding=[14, 16], radius=14,
                     background="#f3f7fd" if forced else "block",
                     border={"width": 1, "color": "#c5dcf6" if forced else "line"})


def status_panel(view: LoadoutView, art: cc.ChallengeArt):
    if not view.status_effects:
        return None
    return panel(panel_head("最终异常效果", head_badge(f"源石技艺增益 +{view.status_effect_bonus * 100:.1f}%")),
                 ef.column(*(status_card(status, view, art) for status in view.status_effects), gap=12))


def effect_row(effect: LoadoutEffectView, view: LoadoutView, art: cc.ChallengeArt) -> Any:
    style = ef.lifted(14, 1.56, {"fontSize": 14, "fontWeight": 400, "color": PROSE, "lineHeight": ef.lh(14, 1.56)})
    return ef.column(
        text(effect.source, 14, weight=700),
        b.text(spans=rich_spans(effect.description, view.term_styles, art, icon_once=False, numbers=True),
               style=style),
        gap=4, padding=[10, 14], radius=10, background="block", border={"width": 1, "color": "lineSoft"})


def effect_column(title: str, effects: list[LoadoutEffectView], view: LoadoutView, art: cc.ChallengeArt) -> Any:
    rows = [effect_row(effect, view, art) for effect in effects] or [
        ef.column(text("无", 14, color="text3", wrap=False), align="center", padding=14, radius=10,
                  background="block")]
    return ef.column(
        ef.row(text(title, 15, weight=700, color="text2", wrap=False), ef.spacer(),
               text(f"{len(effects)} 项", 14, weight=MEDIUM, color="text3", wrap=False), padding=[0, 2, 4, 2]),
        *rows, gap=8)


def effects_panel(view: LoadoutView, art: cc.ChallengeArt):
    active, triggered = split_effects(view)
    return panel(panel_head("效果明细"),
                 share(effect_column("常驻生效", active, view, art), effect_column("条件触发", triggered, view, art),
                       gap=18, align="start"))


def loadout_document(view: LoadoutView, art: cc.ChallengeArt | None = None) -> PortableDocument:
    art = art or cc.ChallengeArt()
    revision = str(view.source_version or "").split("|", 1)[0]
    return sc.page(
        stats_panel(view),
        equipment_panel(view, art),
        status_panel(view, art),
        effects_panel(view, art),
        sc.footer([f"数据来源 {view.source_name or 'AKEData'}"], revision, size=15),
        header=hero(view, art), title=f"{view.operator_name} 配装面板",
    )


async def draw_loadout_card_with_status(view: LoadoutView) -> tuple[bytes, bool]:
    """The card and whether every portrait / weapon / equipment image made it."""
    started = perf_counter()
    art = await cc.load_art(image_urls(view))
    document = await asyncio.to_thread(loadout_document, view, art)
    image = await ef.render(document, width=WIDTH, padding=PADDING, label="loadout")
    logger.info(f"[endfield] draw kind=loadout total={perf_counter() - started:.3f}s")
    return image, complete(view, art)


__all__ = ["PADDING", "WIDTH", "draw_loadout_card_with_status", "image_urls", "loadout_document"]
