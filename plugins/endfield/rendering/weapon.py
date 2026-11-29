"""武器详情卡（/ef 武器 <名>）as an Afterglow document: style_audit C·武器详情 ``after_weapon_*_r6``.

1280 wide. A 288px dark hero (no left/right split box: the name 50/700 with the English name after it, the rarity
stars, the type / max attack / recommended operators pills and the essence tags on the left; the weapon art on a
fading grid on the right; WEAPONS watermark, 7px accent line); a slim 「基础攻击力」 strip (Lv1 / 20 / 40 / 60 / 80 /
max, max in blue); 「属性词条」 as one Lv1–Lv9 table (Lv9 blue); 「专精技能」 with its text once (ranges in blue,
condition tags, term icons) and a Lv1–Lv9 table of the values that change (Lv4 warm gold: 0 潜 full essence; Lv9
blue: full potential). Data shaping is ``catalog.weapon_detail``.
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

from otae_bot.infrastructure.rendering.afterglow import svg_uri

from ..catalog.models import WeaponView
from ..catalog.weapon_detail import (
    RANGE_CLOSE,
    RANGE_OPEN,
    ParamRow,
    PassiveSkill,
    WeaponDetail,
    weapon_detail,
)
from ..paths import IMAGE_DIR
from ..providers.assets import operator_icon_urls, term_icon_urls
from ..richtext import rich_tag_at, stray_rich_tag_len
from . import challenge_common as cc
from . import shell as ef
from . import stage_common as sc
from .operator import BLUE, TERM_DEFAULT, clip, light_ground_color, term_icon_src
from .stage_common import MEDIUM, text

WIDTH = 1280
CONTENT = WIDTH - 2 * sc.PADDING                 # 1220
PANEL_PAD = (20, 24, 22, 24)
INNER = CONTENT - PANEL_PAD[1] - PANEL_PAD[3]    # 1172
KEY_WIDTH = 254                                  # label column of the strip and both tables
BLOCK_GAP = 18
HERO_HEIGHT = 288
ART_STAGE, ART_SIZE = 360, 248
STAR = 30
P0_LEVEL = 4                                     # Lv4: 0 潜 with full essence
PROSE = "#343c44"
P0_HEAD, P0_INK, P0_CELL, P0_CELL_ALT = "#faecc8", "#8c5c00", "#fdf6e3", "#fbf1d6"
MAX_HEAD, MAX_CELL, MAX_CELL_ALT = "#e6effa", "#f2f7fd", "#e9f2fc"
ROW_ALT, HEAD_GROUND = "#f9fafb", "#f3f5f8"
WHITE = "#ffffff"
_NUMBER = re.compile(r"\d+(?:\.\d+)?%?")


def lift(name: str) -> float:
    return 0


# --- art ------------------------------------------------------------------------------------------------------------


def avatar_urls(view: WeaponView) -> dict[str, str]:
    return {char_id: (operator_icon_urls(char_id) or ("",))[0] for char_id, _name in view.operators[:5]}


def term_icon_url(view: WeaponView, tag_id: str) -> str:
    link = view.rich_text_links.get(tag_id) or {}
    path = str(link.get("iconPath") or "")
    return (term_icon_urls(path) or ("",))[0] if path else ""


def image_urls(view: WeaponView) -> list[str]:
    tags = {tag for skill in view.skills for tag in re.findall(r"<#([A-Za-z0-9_.-]+)>", skill.description or "")}
    urls = [view.icon_url, *avatar_urls(view).values(), *(term_icon_url(view, tag) for tag in sorted(tags))]
    return [url for url in dict.fromkeys(urls) if url]


@lru_cache(maxsize=1)
def star_src() -> str:
    """``.star-ico``: 30px, ``drop-shadow(0 2px 4px rgba(0,0,0,.45))``."""
    return cc._shadowed((IMAGE_DIR / "rarity-star.png").read_bytes(), STAR, 2, 4, 0.45, (0, 0, 0), 6)


def stars(count: int):
    if count <= 0:
        return None
    pad = 6
    full = STAR + 2 * pad
    icon = b.stack(b.image(star_src(), alt="", fit="fill", style={"width": full, "height": full, "shrink": 0}),
                   style={"margin": [-pad] * 4, "gap": 0, "shrink": 0})
    return ef.row(*(b.stack(icon, style={"width": STAR, "height": STAR, "gap": 0, "shrink": 0})
                    for _ in range(count)), gap=3)


@lru_cache(maxsize=32)
def _round_avatar(content: bytes) -> str:
    """``.rec-op img``: 24px circle on #2c3239, the portrait covering it."""
    from PIL import Image, ImageChops

    k = ef.PIXEL_RATIO
    side = 24 * k
    result = Image.new("RGBA", (side, side), (0x2C, 0x32, 0x39, 255))
    result.alpha_composite(cc._cover(cc._open(content), side, side))
    result.putalpha(ImageChops.multiply(result.getchannel("A"), cc._rounded_mask((side, side), 12 * k)))
    return cc._encode(result)


def avatar_src(art: cc.ChallengeArt, url: str) -> str | None:
    content = art.get(url)
    if content is None:
        return None
    try:
        return _round_avatar(content)
    except cc._art_errors():
        logger.debug("[endfield-weapon] avatar skipped: {}", url, exc_info=True)
        return None


def term_src(art: cc.ChallengeArt, url: str) -> str | None:
    content = art.get(url)
    if content is None:
        return None
    try:
        return term_icon_src(content)
    except cc._art_errors():
        logger.debug("[endfield-weapon] term icon skipped: {}", url, exc_info=True)
        return None


@lru_cache(maxsize=4)
def stage_grid(width: int = ART_STAGE, height: int = HERO_HEIGHT - 7) -> str:
    """``.hero-art-stage::before``: a 32px grid in white 3.5 %, masked from transparent at the stage's left edge
    to full at its middle (so it fades into the head's own gradient instead of a flat overlay)."""
    lines = "".join(f"M{x + 0.5} 0V{height}" for x in range(0, width, 32))
    lines += "".join(f"M0 {y + 0.5}H{width}" for y in range(0, height, 32))
    return svg_uri(
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">'
        '<defs><linearGradient id="f" x1="0" y1="0" x2="1" y2="0">'
        '<stop offset="0" stop-color="#ffffff" stop-opacity="0"/><stop offset="0.5" stop-color="#ffffff"/>'
        '<stop offset="1" stop-color="#ffffff"/></linearGradient>'
        f'<mask id="m"><rect width="{width}" height="{height}" fill="url(#f)"/></mask></defs>'
        f'<path d="{lines}" stroke="#ffffff" stroke-opacity="0.035" stroke-width="1" mask="url(#m)"/></svg>')


# --- rich text ------------------------------------------------------------------------------------------------------


class Rich:
    """The weapon's tag colours and term icons, for ``spans``."""

    def __init__(self, view: WeaponView, art: cc.ChallengeArt):
        self.view, self.art = view, art
        self._iconed: set[str] = set()

    def _style_color(self, tag_id: str) -> str | None:
        raw = str((self.view.rich_text_styles.get(tag_id) or {}).get("color") or "")
        return light_ground_color(raw) if raw else None

    def term(self, tag_id: str) -> tuple[str, str | None]:
        """A ``<#term>``: its colour (the linked style, darkened) and, once per term, its icon."""
        link = self.view.rich_text_links.get(tag_id) or {}
        color = self._style_color(str(link.get("richTextId") or "")) or TERM_DEFAULT
        icon = None
        if tag_id not in self._iconed:
            url = term_icon_url(self.view, tag_id)
            icon = term_src(self.art, url) if url else None
        return color, icon

    def spans(self, content: str) -> list[Any]:
        result: list[Any] = []

        def plain(value: str, color: str | None, bold: bool) -> None:
            # Numbers outside the ranges stay in the text colour, Bold (「持续20秒」).
            position = 0
            for match in _NUMBER.finditer(value):
                if match.start() > position:
                    push(value[position:match.start()], color, bold)
                push(match.group(0), color, True)
                position = match.end()
            if position < len(value):
                push(value[position:], color, bold)

        def push(value: str, color: str | None, bold: bool, icon: str | None = None, keep: bool = False) -> None:
            if not value:
                return
            if (color, bold, icon, keep) == (None, False, None, False):
                result.append(value)
            else:
                result.append(b.span(value, color=color, font_weight=700 if bold else None, icon=icon,
                                     wrap=False if keep else None))

        def walk(value: str, color: str | None, bold: bool) -> None:
            index, buffer = 0, ""
            while index < len(value):
                if value[index] == RANGE_OPEN:
                    end = value.find(RANGE_CLOSE, index)
                    if end > index:
                        plain(buffer, color, bold)
                        buffer = ""
                        push(value[index + 1:end], BLUE, True)
                        index = end + 1
                        continue
                tag = rich_tag_at(value, index)
                if tag is not None:
                    plain(buffer, color, bold)
                    buffer = ""
                    kind, tag_id, inner, index = tag
                    if kind == "#":
                        term_color, icon = self.term(tag_id)
                        if icon:
                            self._iconed.add(tag_id)
                        push(re.sub(r"<[^>]+>", "", inner), term_color, True, icon, keep=True)
                    elif tag_id == "ba.vup":
                        walk(inner, BLUE, True)
                    else:
                        walk(inner, self._style_color(tag_id) or color, True)
                    continue
                stray = stray_rich_tag_len(value, index)
                if stray:
                    index += stray
                    continue
                buffer += value[index]
                index += 1
            plain(buffer, color, bold)

        walk(content, None, False)
        return result or [""]


def rich_text(rich: Rich, content: str, size: float, *, color: str = PROSE, line: float = 1.65, weight: int = 400,
              **style: Any):
    values = ef.lifted(size, line, ef._style({"fontSize": size, "fontWeight": weight, "color": color,
                                              "lineHeight": ef.lh(size, line), **style}))
    return b.text(spans=rich.spans(content), style=values)


def condition_tag(content: str, *, size: float = 14, padding: Sequence[float] = (2, 9, 3, 9), radius: float = 6,
                  ground: str = "#edf2f7", line: float = 1.2):
    return text(content, size, weight=700, line=line, wrap=False, lift=lift("tag"), padding=list(padding),
                radius=radius, background=ground, shrink=0)


def prose(rich: Rich, skill: PassiveSkill):
    """``.rt-wrap``: one block per source line, 8 apart: a ``<@ba.info>`` line as a quiet note; 「条件：…」 as the
    condition tag before its text (two long 「；」 clauses as dotted sub-lines); otherwise a 15/400 paragraph."""
    blocks: list[Any] = []
    for line in (part.strip() for part in skill.text.split("\n")):
        if not line:
            continue
        note = re.fullmatch(r"<@ba\.info>(.+)</>", line)
        if note:
            blocks.append(rich_text(rich, note.group(1), 14, color="text3", line=1.54, padding=[7, 12], radius=8,
                                    background="#f6f7f9"))
            continue
        colon = line.find("：")
        tag = ""
        if 0 < colon < len(line) - 1:
            plain_head = re.sub(r"<[^>]+>", "", line[:colon]).strip()
            if 2 <= len(plain_head) <= 14 and not re.search(r"[，。；]", plain_head):
                tag = re.sub(r"^装备者", "", plain_head).strip() or plain_head
        if not tag:
            blocks.append(rich_text(rich, line, 15))
            continue
        body = line[colon + 1:].strip()
        clauses = [part.strip() for part in body.split("；") if part.strip()]
        if len(clauses) >= 2 and all(len(re.sub(r"<[^>]+>", "", part)) >= 12 for part in clauses):
            lines = [ef.row(b.stack(style={"width": 5, "height": 5, "radius": 3, "background": "#9aa3ad",
                                           "margin": [10, 0, 0, 0], "shrink": 0}),
                            rich_text(rich, part + ("；" if index < len(clauses) - 1 else ""), 15, line=1.64,
                                      grow=1, minWidth=0),
                            gap=7, align="start")
                     for index, part in enumerate(clauses)]
            text_block = ef.column(*lines, gap=4, grow=1, minWidth=0)
        else:
            text_block = rich_text(rich, body, 15, line=1.64, grow=1, minWidth=0)
        blocks.append(ef.row(b.stack(condition_tag(tag), style={"margin": [2, 0, 0, 0], "gap": 0, "shrink": 0}),
                             text_block, gap=10, align="start"))
    return ef.column(*blocks, gap=8)


# --- tables ---------------------------------------------------------------------------------------------------------


def _cell(content: Any, *, ground: str | None = None, key: bool = False, padding: Sequence[float] = (10, 4),
          border: bool = True):
    style: dict[str, Any] = {"padding": list(padding), "background": ground, "gap": 0, "justify": "center",
                             "align": "start" if key else "center", "minWidth": 0}
    style.update({"width": KEY_WIDTH, "shrink": 0} if key else {"grow": 1, "width": 0})
    return b.stack(content, style=ef._style(style))


def table(header: Sequence[Any], rows: Sequence[Sequence[Any]]):
    """``.wt-tbl``: a 254px label column then the levels, white, 1px --line border, radius 10 (clipped)."""
    lines = [ef.row(*header, align="stretch", border={"bottom": {"width": 1, "color": "line"}})]
    for index, cells in enumerate(rows):
        border = {"bottom": {"width": 1, "color": "lineSoft"}} if index < len(rows) - 1 else None
        lines.append(ef.row(*cells, align="stretch", border=border))
    return clip(*lines, radius=10, background=WHITE, border={"width": 1, "color": "line"})


def level_head(title: str, count: int, *, p0: bool):
    cells = [_cell(text(title, 14, weight=700, color="text3", wrap=False, lift=lift("th")), ground=HEAD_GROUND,
                   key=True, padding=(8, 6, 8, 14))]
    for level in range(1, count + 1):
        color, ground = "text3", HEAD_GROUND
        if p0 and level == P0_LEVEL:
            color, ground = P0_INK, P0_HEAD
        elif level == count:
            color, ground = BLUE, MAX_HEAD
        cells.append(_cell(text(f"Lv{level}", 14, weight=700, color=color, wrap=False, lift=lift("th")),
                           ground=ground, padding=(8, 6)))
    return cells


def value_cells(values: Sequence[str], count: int, *, p0: bool, alt: bool):
    """One cell per level column: a source with fewer levels leaves the rest empty instead of stretching."""
    cells = []
    values = list(values[:count]) + [""] * (count - len(values[:count]))
    for index, value in enumerate(values, start=1):
        color, weight, ground = "text", MEDIUM, ROW_ALT if alt else None
        if p0 and index == P0_LEVEL:
            color, weight, ground = P0_INK, 700, P0_CELL_ALT if alt else P0_CELL
        elif index == count:
            color, weight, ground = BLUE, 700, MAX_CELL_ALT if alt else MAX_CELL
        cells.append(_cell(text(value, 15, weight=weight, color=color, wrap=False, lift=lift("tv")), ground=ground))
    return cells


def attr_table(detail: WeaponDetail):
    count = max([len(row.values) for row in detail.attr_rows] + [9])
    rows = [[_cell(text(row.name, 15, weight=MEDIUM, line=1.25, lift=lift("tk")), key=True, padding=(10, 10, 10, 14)),
             *value_cells(row.values, count, p0=False, alt=False)] for row in detail.attr_rows]
    return table(level_head("词条技能", count, p0=False), rows)


def param_key(param: ParamRow, alt: bool):
    return _cell(ef.row(condition_tag(param.condition, padding=(1, 7, 2, 7), radius=5, ground="#eaeff5", line=1.15)
                        if param.condition else None,
                        text(param.label, 14, weight=MEDIUM, color="text2", max_lines=1, shrink=1, minWidth=0,
                             lift=lift("pk")),
                        gap=7),
                 key=True, ground=ROW_ALT if alt else None, padding=(10, 10, 10, 14))


def passive_table(skill: PassiveSkill):
    if not skill.params:
        return None
    count = skill.level_count
    p0 = count >= 9
    rows = [[param_key(param, index % 2 == 1), *value_cells(param.values, count, p0=p0, alt=index % 2 == 1)]
            for index, param in enumerate(skill.params)]
    return table(level_head("技能数值", count, p0=p0), rows)


# --- parts ----------------------------------------------------------------------------------------------------------


def source_kicker(view: WeaponView) -> str:
    """The kicker names where the data came from: AKEData normally, FZ / Warfarin when they stood in."""
    name = (view.source_name or "").lower()
    if "fz" in name:
        return "FZ WIKI"
    if "warfarin" in name:
        return "WARFARIN"
    return "AKEDATA"


def hero_pill(*children: Any, padding: Sequence[float] = (8, 15), align: str = "baseline"):
    """``.spec-pill``: white 8 % on the dark head, a 1px white 12 % border, radius 11."""
    return ef.row(*children, gap=8, align=align, padding=list(padding), radius=11,
                  background="rgba(255,255,255,0.08)", border={"width": 1, "color": "rgba(255,255,255,0.12)"},
                  shrink=0)


def operator_chip(art: cc.ChallengeArt, url: str, name: str):
    """``.rec-op``: a 24px round portrait and the name 15/700 white in a pill (white 10 %, radius 99)."""
    src = avatar_src(art, url) if url else None
    return ef.row(b.image(src, alt="", fit="fill", style={"width": 24, "height": 24, "shrink": 0}) if src else None,
                  text(name, 15, weight=700, color="#ffffff", wrap=False, lift=lift("op")),
                  gap=6, align="center", padding=[2, 9, 2, 3 if src else 9], radius=99,
                  background="rgba(255,255,255,0.10)", border={"width": 1, "color": "rgba(255,255,255,0.12)"},
                  shrink=0)


def hero(view: WeaponView, detail: WeaponDetail, art: cc.ChallengeArt):
    head_label = "rgba(255,255,255,0.52)"
    name_row = b.stack(
        text(view.name, 50, weight=700, color="#ffffff", line=1.06, lift=lift("name")),
        text(view.english_name or view.weapon_id, 18, weight=MEDIUM, color=head_label, wrap=False,
             letterSpacing=0.54, lift=lift("eng")) if (view.english_name or view.weapon_id) else None,
        direction="row", wrap=True, style={"gap": 14, "align": "baseline"})
    star_row = stars(view.rarity)
    avatars = avatar_urls(view)
    operators = ([operator_chip(art, avatars.get(char_id, ""), name) for char_id, name in view.operators[:5]]
                 or ([operator_chip(art, "", name) for name in view.operator_names[:5]])
                 or [operator_chip(art, "", "通用")])
    specs = b.stack(
        hero_pill(text("武器类型", 14, weight=MEDIUM, color=head_label, wrap=False, lift=lift("spec_l")),
                  text(view.weapon_type, 17, weight=700, color="#ffffff", wrap=False, lift=lift("spec_v"))),
        hero_pill(text("满级攻击", 14, weight=MEDIUM, color=head_label, wrap=False, lift=lift("spec_l")),
                  text(str(view.max_atk), 19, weight=700, color="accent", wrap=False, lift=lift("spec_atk"))),
        hero_pill(text("推荐干员", 14, weight=MEDIUM, color=head_label, wrap=False, lift=lift("spec_l")),
                  ef.row(*operators, gap=8), padding=(5, 12, 5, 14), align="center"),
        direction="row", wrap=True, style={"gap": 10, "align": "center"})
    tags = ef.row(
        text("基质词条", 14, weight=MEDIUM, color="rgba(255,255,255,0.46)", wrap=False, lift=lift("sub_l")),
        b.stack(*(text(tag, 14, weight=700, color="rgba(255,255,255,0.84)", line=1, wrap=False, lift=lift("tag"),
                       padding=[4, 11, 5, 11], radius=6, background="rgba(255,255,255,0.06)",
                       border={"width": 1, "color": "rgba(255,255,255,0.28)"}) for tag in detail.essence_tags),
                direction="row", wrap=True, style={"gap": 8, "align": "center"}),
        gap=10, margin=[10, 0, 0, 0]) if detail.essence_tags else None
    info = ef.column(
        ef.column(
            text(f"ENDFIELD / {source_kicker(view)}", 15, weight=700, color="headText3", letterSpacing=15 * 0.24, lift=lift("kicker")),
            b.stack(name_row, style={"margin": [6, 0, 0, 0], "gap": 0}),
            b.stack(star_row, style={"margin": [9, 0, 0, 0], "gap": 0}) if star_row else None,
        ),
        ef.column(specs, tags),
        gap=16, justify="between", padding=[28, 36, 26, 36], grow=1, minWidth=0,
    )
    weapon = cc.shadowed_image(art, view.icon_url, size=ART_SIZE, dy=14, blur=26, alpha=0.52)
    stage = b.stack(weapon, style={"width": ART_STAGE, "shrink": 0, "align": "center", "justify": "center",
                                   "padding": [12, 34, 12, 0], "gap": 0},
                    background=[b.image_layer(stage_grid(), fit="fill")])
    return b.stack(
        ef.row(info, stage, align="stretch", gap=0, grow=1),
        background=[b.gradient_layer([{"color": "#242628", "at": 0}, {"color": "#292929", "at": 0.54},
                                      {"color": "#1e2022", "at": 1}], angle=115),
                    ef.watermark_layer("WEAPONS", 96, bottom=4, right=24)],
        style={"radius": 18, "minHeight": HERO_HEIGHT, "shadow": "head", "gap": 0,
               "border": {"bottom": {"width": 7, "color": "accent"}}},
    )


def atk_strip(view: WeaponView, detail: WeaponDetail):
    """``.atk-card``: the 254px head (#f6f8fa, 「基础攻击力」 16/700 and 「Lv1 — LvN」 14/500) and one cell per
    milestone (「Lv.N」 14/500 --text-3, the value 17/700; the max level on #eef5fd in blue)."""
    if not detail.atk_milestones:
        return None
    cells = [ef.row(text("基础攻击力", 16, weight=700, wrap=False, lift=lift("atk_h")),
                    text(f"Lv1 — Lv{view.max_level}", 14, weight=MEDIUM, color="text3", wrap=False,
                         lift=lift("atk_s")),
                    gap=10, align="baseline", width=KEY_WIDTH, shrink=0, padding=[13, 22], background="#f6f8fa",
                    border={"right": {"width": 1, "color": "line"}})]
    for index, (level, atk) in enumerate(detail.atk_milestones):
        top = level == view.max_level
        last = index == len(detail.atk_milestones) - 1
        cells.append(ef.row(
            text(f"Lv.{level}", 14, weight=MEDIUM, color=BLUE if top else "text3", wrap=False, lift=lift("atk_l")),
            text(str(atk), 18 if top else 17, weight=700, color=BLUE if top else "text", wrap=False,
                 lift=lift("atk_v")),
            gap=7, align="baseline", justify="center", padding=[11, 8], grow=1, width=0,
            background="#eef5fd" if top else None,
            border=None if last else {"right": {"width": 1, "color": "lineSoft"}}))
    return b.card(ef.row(*cells, align="stretch"), style={"padding": 0, "gap": 0, "radius": 16, "shadow": "panel",
                                                           "background": "panel"})


def panel_head(title: str, levels: int, *, category: str = ""):
    """``.panel-head``: [category pill] the title 20/700, 「Lv1 — LvN」 14/500 --text-3; a --line-soft line under."""
    return ef.row(
        text(category, 14, weight=700, color="#36414d", line=1, wrap=False, lift=lift("cat"), padding=[3, 10, 4, 10],
             radius=6, background="#eff3f8") if category else None,
        text(title, 20, weight=700, wrap=False, lift=lift("ph")),
        ef.spacer(),
        text(f"Lv1 — Lv{levels}", 14, weight=MEDIUM, color="text3", wrap=False, lift=lift("ph_r")),
        gap=10, padding=[0, 0, 11, 0], border={"bottom": {"width": 1, "color": "lineSoft"}})


def panel(*children: Any):
    return ef.panel(*children, padding=PANEL_PAD, gap=14)


def weapon_document(view: WeaponView, art: cc.ChallengeArt | None = None) -> PortableDocument:
    art = art or cc.ChallengeArt()
    detail = weapon_detail(view)
    rich = Rich(view, art)
    count = max([len(row.values) for row in detail.attr_rows] + [9])
    blocks: list[Any] = [atk_strip(view, detail)]
    if detail.attr_rows:
        blocks.append(panel(panel_head("属性词条", count), attr_table(detail)))
    if detail.passive is not None:
        skill = detail.passive
        blocks.append(panel(panel_head(skill.name, skill.level_count, category="专精技能"), prose(rich, skill),
                            passive_table(skill)))
    revision = str(view.source_version or "").split("|", 1)[0]
    blocks.append(sc.footer([f"数据来源 {view.source_name or 'AKEData'}"], revision, size=15, lift=lift("footer")))
    return ef.page(*(b.stack(block, style={"margin": [BLOCK_GAP - 16, 0, 0, 0], "gap": 0})
                     for block in blocks if block is not None),
                   header=hero(view, detail, art), title=view.name)


async def draw_weapon_card(view: WeaponView) -> bytes:
    started = perf_counter()
    art = await cc.load_art(image_urls(view))
    document = await asyncio.to_thread(weapon_document, view, art)
    image = await sc.render(document, width=WIDTH, label="weapon")
    logger.info(f"[endfield] draw kind=weapon total={perf_counter() - started:.3f}s")
    return image


__all__ = ["WIDTH", "draw_weapon_card", "image_urls", "weapon_document"]
