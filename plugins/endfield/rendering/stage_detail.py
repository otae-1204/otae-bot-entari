"""关卡详情卡（/ef 副本 <关卡>）：Afterglow 版，定稿 /home/otae/style_audit/out/restyle_C/stage_detail/after_rodin_r5.png
（多失衡节点示例 poise_showcase_r5.png；样式同 scripts/render_c_stage_detail.py 生成的 after_*_r5.html）。

- 1280 宽，外壳表头：标题是关卡名（同名关卡与目录同名），副标题「玩法 · 系列 · 当前变体（共 N 个变体）」，右侧 96px
  首领头像；小标 AKEDATA，水印 STAGES。
- 第一块面板：变体分段胶囊（当前变体深色、等级强调色）、统计条（所属玩法 / 关卡系列 / 推荐等级 / 理智消耗 / 首通奖励
  项数……，理智消耗 0 与内部 ID 不写）、关卡说明、本变体机制。
- 敌人资料：唯一首领时是定稿的首领档案（112px 头像、名字与 Lv 胶囊、三围统计条、5 列元素抗性块、失衡参数条与
  失衡节点条）；多个敌人时（定稿没有）用同样的部件拼：两列敌人卡，元素抗性全员相同时仍是 5 列块，否则是与变体对比
  同款的轻表，失衡参数同款轻表。
- 首通奖励：官方物品图标（AKEData itemiconbig，经素材通道取图后缩小内联），底边 3px 稀有度色；3 项及以内 3 列，
  4 / 5 项 4 / 5 列，更多 4 列（定稿规则，末行不补齐）。
- 变体对比：轻表，当前变体 --hl-row 底、5px 强调色左条与「当前」小标。
- 总览模式（/ef 副本 <关卡> 总览，定稿没有单独设计）：同样的部件，统计条写推荐等级范围与变体数，变体对比不标当前，
  各变体独有机制分组列出，敌人资料取最高一档。
- 只出一张图（与原浏览器版一致）；块列表超过 ``BLOCK_ENTRY_BUDGET`` 条时截断并在小节计数里写明。

定稿的 @font-face 把 500–600 映射到 HarmonyOS Sans SC Medium，这里 500 一律用 Medium（``sc.MEDIUM``）。
注释里的 ``.xxx`` 是定稿的 CSS 类。
"""

from __future__ import annotations

import asyncio
import io
import math
from collections.abc import Iterable, Sequence
from functools import lru_cache
from time import perf_counter
from typing import Any

from afterglow_frame import PortableDocument
from afterglow_frame import builders as b
from loguru import logger

from otae_bot.infrastructure.rendering.afterglow import data_uri, svg_uri

from ..paths import IMAGE_DIR
from ..richtext import rich_tag_at, split_rich_lines, stray_rich_tag_len, strip_rich_tags
from ..stages.models import (
    BossRushStageDetails,
    EnergyDepositStageDetails,
    Stage,
    StageBlock,
    StageBlockEntry,
    StageCardView,
    StageEnemy,
    StageEnemyPoise,
    StageEnemyResistance,
    StageReward,
    StageRewards,
    StageVariant,
    StageWave,
)
from . import challenge_common as cc
from . import shell as ef
from . import stage_common as sc
from .operator import BLUE, NOTE, TERM_DEFAULT, light_ground_color
from .stage_common import MEDIUM, text

WIDTH = 1280
PANEL_PAD = (24, 26)                     # .x-panel
PANEL_GAP = 18
INNER = WIDTH - 2 * sc.PADDING - 2 * PANEL_PAD[1]   # 1168
#: A block that would dominate the card is trimmed; its count says how many rows were left out.
BLOCK_ENTRY_BUDGET = 24
#: Ether is deliberately not shown; matched on the stable code with the label as a fallback.
HIDDEN_RESIST_ELEMENTS = frozenset({"Ether"})
HIDDEN_RESIST_LABELS = frozenset({"超域"})
#: The parser's label for a lone variant without a name of its own.
PLACEHOLDER_LABEL = "详情"
SOURCE_NAMES = {"AkeData": "AKEData"}

# --- colours (the design's :root and rules) -----------------------------------------------------------------------

#: ``.rw-card.r-N`` bottom line by rarity; other rarities ``#cfd6dc``.
RARITY_LINES = {6: "#e07b1a", 5: "#d49b1a", 4: "#7b56b3", 3: "#3b7dd4"}
RARITY_DEFAULT = "#cfd6dc"
#: ``.res-card``: --el falls back to #8a9296; resisted / weak cards get a tinted ground.
ELEMENT_FALLBACK = "#8a9296"
RESIST_GROUND = "#fffbef"
WEAK_GROUND = "#f0f9f2"
MECH_LINE = "#c5cdd4"                    # .mech-list li border-left
REWARD_ICON_GROUND = (0x2B, 0x2F, 0x35, 255)
HEAD_AVATAR_GROUND = (0x3A, 0x3D, 0x40, 255)
HEAD_AVATAR_LINE = (255, 255, 255, round(0.15 * 255))
POISE_ICON = IMAGE_DIR / "equipment" / "icon_poise_efficiency.png"
#: ``.sg-bar`` / ``.sg-clamp``.
GROOVE = "#dde3e9"
GROOVE_LINE = "#c2cbd4"
CLASP = "#292929"

# --- geometry -----------------------------------------------------------------------------------------------------

RAIL_HEIGHT = 24                         # .sg-rail
ICON_BOX, ICON_GAP = 20, 10              # .sg-ico, .sg-row gap
GROOVE_PAD = (14, 20, 13, 20)            # .sg-wrap
RAIL_WIDTH = INNER - GROOVE_PAD[1] - GROOVE_PAD[3] - ICON_BOX - ICON_GAP   # 1098
COMPARE_NAME = 180                       # .cmp-head / .cmp-row first column
COMPARE_PAD = 18
ENEMY_COLUMNS_GAP = 14
MAX_TABS_PER_ROW = 6

# --- glyph lifts (px, + raises), measured in context against after_rodin_r5.html in Chromium ----------------------

LIFTS: dict[str, float] = {
    "tab_label": 0.0,     # .v-tab strong 17/700, line height 1, transform: translateY(1px) (the box moves down 1)
    "tab_level": -0.5,    # .v-tab span 14/500, the same
    "sec_title": -0.5,    # .sec-head h2 24/700, line normal (as on the catalog)
    "boss_name": -0.5,    # .boss-title h3 24/700
    "sub_title": 0.5,     # .sub-head h3 17/700
    "stat_value": 0.5,    # .st-cell strong 20/700
    "poise_value": 0.5,   # .ps-cell strong 20/700
    "metric_value": 0.5,  # .bm-cell strong 26/700 at 1.1
    "res_value": -0.5,    # .res-val 19/500 (standard)
    "res_value_bold": 0.0,  # .res-val 19/700 (resisted / weak; after_babyents_r1)
    "reward_name": 0.5,   # .rw-meta strong 15/700
    "reward_count": 0.5,  # .rw-meta span 14/500
    "table_name": 0.5,    # .cmp-name strong 17/700
    "table_value": 0.5,   # .cmp-num 17/500 (current row 700)
}


def lift(name: str) -> float:
    return LIFTS.get(name, 0.0)


# --- formatting ---------------------------------------------------------------------------------------------------


def level_text(level: int | None) -> str:
    """「Lv.90」; nothing for a missing or zero level (challenge events, tutorials)."""
    return f"Lv.{level}" if level is not None and level > 0 else ""


def amount(value: float | None) -> str:
    """Thousands-separated; a fractional stat keeps two decimals, as in game (2,905,574.76)."""
    if value is None:
        return ""
    if isinstance(value, float) and not value.is_integer():
        return f"{value:,.2f}"
    return f"{int(value):,}"


def number(value: float | None) -> str:
    """A poise figure: whole numbers thousands-separated, else at most two decimals (no float tails)."""
    if value is None:
        return ""
    rounded = round(float(value), 2)
    if rounded.is_integer():
        return f"{int(rounded):,}"
    return f"{rounded:.2f}".rstrip("0").rstrip(".")


def percent(value: float | None) -> str:
    return "--" if value is None else f"{number(value)}%"


def coefficient(value: float | None) -> str:
    return "" if value is None else f"{value:.2f}×"


def knots(poise: StageEnemyPoise) -> tuple[float, ...]:
    """The knots inside the bar, in order (the source sometimes repeats the ends)."""
    return tuple(sorted(knot for knot in poise.knots or () if 0.0 < knot < 1.0))


def knot_label(poise: StageEnemyPoise, knot: float) -> str:
    """The poise value at a knot (``round(max × ratio)``: 白垩界卫 320 × 0.33000001311302185 → 106), or the ratio
    as a percentage with one decimal at most when the ceiling is unknown."""
    if poise.max_value:
        return number(round(poise.max_value * knot))
    return percent(round(knot * 100, 1))


def knot_summary(poise: StageEnemyPoise) -> str:
    if poise.knots is None:
        return ""
    found = knots(poise)
    return f"{len(found)} 处" if found else "无"


def hex_color(value: str) -> str:
    """Only a literal hex colour from the source; anything else the neutral fallback."""
    raw = str(value or "").lstrip("#")
    if len(raw) in (3, 6) and all(char in "0123456789abcdefABCDEF" for char in raw):
        return f"#{raw}"
    return ELEMENT_FALLBACK


# --- data helpers -------------------------------------------------------------------------------------------------


def ordered(variants: Iterable[StageVariant]) -> tuple[StageVariant, ...]:
    return tuple(sorted(variants, key=lambda item: item.sort_order))


def has_metrics(enemy: StageEnemy) -> bool:
    return enemy.hp is not None or enemy.attack is not None or enemy.defense is not None


def energy_details(variant: StageVariant | None) -> EnergyDepositStageDetails | None:
    if variant is None or not isinstance(variant.extension, EnergyDepositStageDetails):
        return None
    return variant.extension


def variant_waves(variant: StageVariant) -> tuple[StageWave, ...] | None:
    energy = energy_details(variant)
    if energy is not None and energy.waves is not None:
        return energy.waves
    return variant.waves


def enemy_subjects(variant: StageVariant) -> tuple[StageEnemy, ...]:
    """Whichever list names this variant's enemies — the waves or the roster — once each, the most detailed copy."""
    seen: dict[tuple[str, str], StageEnemy] = {}
    waves = variant_waves(variant)
    subjects = tuple(wave.enemy for wave in waves) if waves is not None else variant.enemies or ()
    for enemy in subjects:
        key = (enemy.enemy_id, enemy.name)
        current = seen.get(key)
        if current is None or _detail_score(enemy) > _detail_score(current):
            seen[key] = enemy
    return tuple(seen.values())


def _detail_score(enemy: StageEnemy) -> int:
    return sum(value is not None for value in (enemy.hp, enemy.attack, enemy.defense, enemy.resistances,
                                                 enemy.poise))


def is_solo_boss(enemies: Sequence[StageEnemy]) -> bool:
    return len(enemies) == 1 and has_metrics(enemies[0])


def visible_resistances(rows: tuple[StageEnemyResistance, ...] | None) -> tuple[StageEnemyResistance, ...] | None:
    """Keeps None (never answered) distinct from () while dropping hidden elements."""
    if rows is None:
        return None
    return tuple(row for row in rows
                 if row.element not in HIDDEN_RESIST_ELEMENTS and row.label not in HIDDEN_RESIST_LABELS)


def resist_headline(row: StageEnemyResistance) -> tuple[str, str]:
    """「标准」/「抗 20%」/「易伤 20%」/「未提供」 and the card kind. FZ and AKEData publish damage TAKEN: 80% is a
    20% resistance, 120% a weakness, never a resistance."""
    reduction = row.reduction
    if reduction is None:
        return "未提供", "std"
    if abs(reduction) < 1e-9:
        return "标准", "std"
    return (f"抗 {percent(reduction)}", "res") if reduction > 0 else (f"易伤 {percent(-reduction)}", "weak")


def taken_text(row: StageEnemyResistance) -> str:
    return f"受伤 {percent(row.percent)}" if row.percent is not None else "受伤未提供"


def element_key(row: StageEnemyResistance) -> str:
    return row.element or row.label


def headline_enemy(variant: StageVariant) -> StageEnemy | None:
    enemies = variant.enemies or ()
    detailed = [enemy for enemy in enemies if has_metrics(enemy)]
    if detailed:
        return max(detailed, key=lambda enemy: enemy.hp or enemy.attack or 0)
    return enemies[0] if enemies else None


def levels_agree(rows: Sequence[tuple[StageVariant, StageEnemy | None]]) -> bool:
    """Enemy level usually mirrors the recommended level; the duplicate column goes when it does."""
    return all(enemy is not None and enemy.level == variant.recommended_level for variant, enemy in rows)


def mechanics(variant: StageVariant, summary: str) -> tuple[str, ...]:
    """The variant's mechanic lines without the stage description it repeats (compared without tags; a line
    that only starts with it keeps its plain remainder)."""
    shared = strip_rich_tags(summary).strip()
    lines = [line.strip() for line in variant.mechanics or () if line and strip_rich_tags(line).strip()]
    result = []
    for line in lines:
        plain = strip_rich_tags(line).strip()
        if shared and plain == shared:
            continue
        if shared and plain.startswith(shared):
            line = plain[len(shared):].strip()
        if line:
            result.append(line)
    return tuple(result)


def stage_icon_url(stage: Stage) -> str:
    if stage.icon_url:
        return stage.icon_url
    if isinstance(stage.extension, BossRushStageDetails):
        return stage.extension.icon_url
    return ""


def series_name(stage: Stage) -> str:
    return next((fact.value for fact in stage.facts if fact.label == "关卡系列"), "")


def shown_variant(view: StageCardView) -> StageVariant | None:
    """The variant whose enemies and rewards the card draws: the selected one, the hardest in the overview."""
    if view.mode == "overview":
        variants = ordered(view.stage.variants)
        return variants[-1] if variants else None
    return view.selected_variant


def variant_named(variant: StageVariant, stage: Stage, count: int) -> bool:
    """A lone variant named like the stage (puzzles) or by the parser's placeholder says nothing of its own."""
    return count > 1 or variant.label not in {stage.name, PLACEHOLDER_LABEL, ""}


def image_urls(view: StageCardView) -> tuple[str, ...]:
    """Every remote image the card draws: the header portrait, the shown variant's enemies and reward icons."""
    urls = [portrait_url(view)]
    variant = shown_variant(view)
    if variant is not None:
        urls.extend(enemy.icon_url for enemy in enemy_subjects(variant))
        urls.extend(item.icon_url for item in _reward_items(variant))
    return tuple(dict.fromkeys(url for url in urls if url))


def _reward_items(variant: StageVariant) -> tuple[StageReward, ...]:
    if variant.reward_sets is not None:
        return variant.reward_sets.items
    return variant.rewards or ()


# --- baked images -------------------------------------------------------------------------------------------------


@lru_cache(maxsize=16)
def _head_avatar(content: bytes | None) -> str:
    """``.head-avatar``: 96 square, radius 16, #3a3d40 ground, a 2px white 15 % border, the portrait covering the
    inside (clipped to the inner radius)."""
    from PIL import Image, ImageChops

    k = ef.PIXEL_RATIO
    side, line = 96 * k, 2 * k
    outer = cc._rounded_mask((side, side), 16 * k)
    inner = cc._rounded_mask((side, side), 16 * k, inset=line)
    result = Image.new("RGBA", (side, side), HEAD_AVATAR_GROUND)
    result.putalpha(outer)
    if content is not None:
        inside = Image.new("RGBA", (side, side), (0, 0, 0, 0))
        inside.alpha_composite(cc._cover(cc._open(content), side - 2 * line, side - 2 * line), (line, line))
        inside.putalpha(ImageChops.multiply(inside.getchannel("A"), inner))
        result.alpha_composite(inside)
    ring = Image.new("RGBA", (side, side), HEAD_AVATAR_LINE[:3] + (0,))
    ring.putalpha(ImageChops.subtract(outer, inner).point(lambda value: round(value * HEAD_AVATAR_LINE[3] / 255)))
    result.alpha_composite(ring)
    return cc._encode(result)


def head_avatar_src(art: cc.ChallengeArt, url: str) -> str | None:
    content = art.get(url)
    if content is None:
        return None
    try:
        return _head_avatar(content)
    except cc._art_errors():
        logger.debug("[endfield-stage] header portrait skipped: {}", url, exc_info=True)
        return None


@lru_cache(maxsize=128)
def _reward_icon(content: bytes | None) -> str:
    """``.rw-icon``: 52 square, radius 10, #2b2f35, padded 3, the item contained in the 46px inside."""
    from PIL import Image

    k = ef.PIXEL_RATIO
    side = 52 * k
    result = Image.new("RGBA", (side, side), REWARD_ICON_GROUND)
    result.putalpha(cc._rounded_mask((side, side), 10 * k))
    if content is not None:
        inner = 46 * k
        result.alpha_composite(cc._contain(cc._open(content), inner, inner), (3 * k, 3 * k))
    return cc._encode(result)


def reward_icon_src(art: cc.ChallengeArt, url: str) -> str:
    content = art.get(url)
    try:
        return _reward_icon(content)
    except cc._art_errors():
        logger.debug("[endfield-stage] reward icon skipped: {}", url, exc_info=True)
        return _reward_icon(None)


@lru_cache(maxsize=1)
def poise_icon_src() -> str:
    """``.sg-ico img``: the official poise icon, ``filter: brightness(0) opacity(.62)``."""
    from PIL import Image

    with Image.open(POISE_ICON) as source:
        image = source.convert("RGBA")
    black = Image.new("RGBA", image.size, (0, 0, 0, 255))
    black.putalpha(image.getchannel("A").point(lambda value: round(value * 0.62)))
    buffer = io.BytesIO()
    black.save(buffer, format="PNG", compress_level=1)
    return data_uri(buffer.getvalue(), "image/png")


def groove_svg(width: float, ratios: Sequence[float]) -> str:
    """``.sg-rail``: the 10px groove (#dde3e9, 1px #c2cbd4 line, a faint inset shade) across ``width``, a ⊓/⊔ clasp
    (12 × 24, 2px #292929, caps 5.5 tall, a 2px white notch from 6 to 18) centred on each knot."""
    w = round(width, 2)
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{RAIL_HEIGHT}" viewBox="0 0 {w} {RAIL_HEIGHT}">',
        ('<defs><linearGradient id="s" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#171b1f" '
         'stop-opacity="0.09"/><stop offset="1" stop-color="#171b1f" stop-opacity="0"/></linearGradient></defs>'),
        f'<rect x="0" y="7" width="{w}" height="10" fill="{GROOVE}"/>',
        f'<rect x="1" y="8" width="{round(w - 2, 2)}" height="3" fill="url(#s)"/>',
        (f'<rect x="0.5" y="7.5" width="{round(w - 1, 2)}" height="9" fill="none" stroke="{GROOVE_LINE}" '
         'stroke-width="1"/>'),
    ]
    for ratio in ratios:
        # Whole device pixels, as Chrome snaps the translated clasp.
        x = round((width * ratio - 6) * ef.PIXEL_RATIO) / ef.PIXEL_RATIO
        parts.append(
            f'<path d="M{x} 0h12v2h-12z M{x} 0h2v5.5h-2z M{x + 10} 0h2v5.5h-2z '
            f'M{x} 22h12v2h-12z M{x} 18.5h2v5.5h-2z M{x + 10} 18.5h2v5.5h-2z" fill="{CLASP}"/>'
            f'<rect x="{x + 5}" y="6" width="2" height="12" fill="#ffffff"/>')
    parts.append("</svg>")
    return "".join(parts)


# --- parts --------------------------------------------------------------------------------------------------------


def panel(*children: Any, gap: float = PANEL_GAP):
    """``.x-panel``: --panel, radius 18, the panel shadow, padded 24 / 26, its parts 18 apart."""
    return b.stack(*children, style={"background": "panel", "radius": 18, "shadow": "panel",
                                     "padding": list(PANEL_PAD), "gap": gap})


def section_head(title: str, count: str | None = None):
    """``.sec-head``: 24/700, the fading hairline, the count 15/500 --text-3."""
    return sc.section_head(title, count, count_size=15, title_lift=lift("sec_title"), count_lift=lift("sec_count"))


#: ``.sub-head{align-items:baseline}``: the 14px hint's line box sits this much below the 17px title's (Chrome: the
#: rounded hhea ascents, 16 − 13).
HINT_DROP = round(0.928 * 17) - round(0.928 * 14)


def sub_block(title: str, body: Any, hint: str = ""):
    """``.sub-block``: the head (17/700, an optional hint 14/500 --text-3 on the right, baselines aligned), 10 above
    the body."""
    head = ef.row(text(title, 17, weight=700, wrap=False, lift=lift("sub_title")), ef.spacer(),
                  text(hint, 14, weight=MEDIUM, color="text3", wrap=False, margin=[HINT_DROP, 0, 0, 0],
                       lift=lift("sub_hint")) if hint else None,
                  gap=12, align="start")
    return ef.column(head, body, gap=10)


def _rule(inset: float):
    """The cells' ``::before`` line: 1px --line at the cell's left edge, ``inset`` from its top and bottom; takes no
    room (the cells keep ``flex: 1`` widths)."""
    return b.stack(style={"width": 1, "background": "line", "margin": [inset, -1, inset, 0], "gap": 0,
                          "shrink": 0})


def cell_bar(cells: Sequence[Any], *, padding: Sequence[float], radius: float, inset: float):
    """A row of equal cells on --block with a 1px --line between (``.stat-bar`` / ``.boss-metrics`` / ``.poise-bar``)."""
    items: list[Any] = []
    for index, cell in enumerate(cells):
        if index:
            items.append(_rule(inset))
        items.append(cell)
    return ef.row(*items, align="stretch", padding=list(padding), radius=radius, background="block")


def _cell(*children: Any, gap: float, padding: Sequence[float]):
    return ef.column(*children, gap=gap, padding=list(padding), width=0, grow=1, minWidth=0)


def stat_bar(cells: Sequence[tuple[str, str]]):
    """``.stat-bar``: radius 14, padded 14 / 0; cells padded 2 / 20, the label 14/500 --text-3 6 above the value
    20/700; lines 4 in from the cell's ends."""
    return cell_bar([_cell(text(label, 14, weight=MEDIUM, color="text3", lift=lift("stat_label")),
                           text(value, 20, weight=700, lift=lift("stat_value")),
                           gap=6, padding=(2, 20)) for label, value in cells],
                    padding=(14, 0), radius=14, inset=4)


def variant_rail(variants: Sequence[StageVariant], selected: StageVariant | None):
    """``.v-rail``: --block-2, radius 14, padded 6; the tabs share the width 8 apart, 42 high, radius 10: the label
    17/700 --text-2 and the level 14/500 --text-3, 8 apart, centred; the current one on --head with a soft shadow,
    white and the level --accent. More than six variants take several rows."""
    rows = []
    per_row = math.ceil(len(variants) / math.ceil(len(variants) / MAX_TABS_PER_ROW))
    for start in range(0, len(variants), per_row):
        tabs = []
        for variant in variants[start:start + per_row]:
            active = selected is not None and variant.id == selected.id
            level = level_text(variant.recommended_level)
            tabs.append(ef.row(
                text(variant.label, 17, weight=700, color="#ffffff" if active else "text2", line=1, max_lines=1,
                     shrink=1, minWidth=0, lift=lift("tab_label")),
                text(level, 14, weight=MEDIUM, color="accent" if active else "text3", line=1, wrap=False,
                     shrink=0, lift=lift("tab_level")) if level else None,
                gap=8, justify="center", height=42, padding=[0, 14], radius=10, width=0, grow=1, minWidth=0,
                background="head" if active else None,
                shadow="0 3px 10px rgba(23,27,31,0.14)" if active else None,
            ))
        rows.append(ef.row(*tabs, gap=8, align="stretch"))
    return ef.column(*rows, gap=8, padding=6, radius=14, background="block2")


def lines_of(content: str) -> list[str]:
    """The source's own line breaks (危机合约's 「- 」 list): one text per line, the renderer draws "\n" as a space.
    A rich-text tag spanning lines is closed and reopened, so each line keeps its colours."""
    return [line.strip() for line in split_rich_lines(content) if strip_rich_tags(line).strip()]


# --- rich text ----------------------------------------------------------------------------------------------------

#: Tags drawn as plain text: ``ct.key`` wraps whole 干员教学 introductions in a near-white meant for a dark ground.
PLAIN_TAGS = {"ct.key"}


def tag_look(kind: str, tag_id: str, styles: dict[str, str]) -> tuple[str | None, int | None]:
    """A tag's (colour, weight) on the card, as the operator card draws the same tags: ``ba.vup`` blue,
    ``ba.key`` the text colour in Bold, ``ba.info`` the quiet note grey; other tags (elements, 「<#…>」 terms)
    their game colour pulled darker for the light ground, in Bold."""
    if tag_id in PLAIN_TAGS:
        return None, None
    if tag_id == "ba.info":
        return NOTE, None
    if tag_id == "ba.vup":
        return BLUE, 700
    if tag_id == "ba.key":
        return "text", 700
    color = styles.get(tag_id)
    if color:
        return light_ground_color(color), 700
    return (TERM_DEFAULT, 700) if kind == "#" else (None, 700)


def rich_runs(content: str, styles: dict[str, str], look: tuple[str | None, int | None] = (None, None)
              ) -> list[tuple[str, tuple[str | None, int | None]]]:
    """``<@id>…</>`` / ``<#id>…</>`` (nested by depth) as runs of a look; an inner tag only overrides what it
    sets, stray marks are dropped."""
    runs: list[tuple[str, tuple[str | None, int | None]]] = []
    index = 0
    while index < len(content):
        tag = rich_tag_at(content, index)
        if tag:
            kind, tag_id, inner, index = tag
            color, weight = tag_look(kind, tag_id, styles)
            runs += rich_runs(inner, styles, (color or look[0], weight or look[1]))
            continue
        stray = stray_rich_tag_len(content, index)
        if stray:
            index += stray
            continue
        if runs and runs[-1][1] == look:
            runs[-1] = (runs[-1][0] + content[index], look)
        else:
            runs.append((content[index], look))
        index += 1
    return runs


def rich_line(content: str, size: float, styles: dict[str, str], *, weight: int = MEDIUM, color: str = "text",
              line: float | None = None, lift: float = 0, **style: Any):
    """``text`` for a line that may carry rich-text tags: plain lines stay plain text nodes."""
    runs = rich_runs(content, styles)
    if all(look == (None, None) for _value, look in runs):
        return text("".join(value for value, _look in runs), size, weight=weight, color=color, line=line,
                    lift=lift, **style)
    spans = [value if look == (None, None) else b.span(value, color=look[0], font_weight=look[1])
             for value, look in runs]
    values = ef.lifted(size, line, ef._style({"fontSize": size, "fontWeight": weight, "color": color,
                                              "lineHeight": ef.lh(size, line), **style}))
    if lift:
        values["margin"] = sc.raised(lift, ef._sides(values.get("margin")))
    return b.text(spans=spans, style=values)


def desc_box(content: str, styles: dict[str, str] | None = None):
    """``.desc-box``: --block, radius 12, padded 13 / 16, 15/500 at 1.62, --text-2."""
    return ef.column(*(rich_line(line, 15, styles or {}, color="text2", line=1.62, lift=lift("desc"))
                       for line in lines_of(content)),
                     padding=[13, 16], radius=12, background="block")


def mech_list(lines: Sequence[str], styles: dict[str, str] | None = None):
    """``.mech-list``: rows 8 apart on --block, radius 10, a 5px #c5cdd4 left line, padded 10 / 15 / 10 / 18,
    15/500 at 1.56."""
    return ef.column(*(ef.column(*(rich_line(part, 15, styles or {}, line=1.56, lift=lift("mech"))
                                   for part in lines_of(line)),
                                 padding=[10, 15, 10, 18], radius=10, background="block",
                                 border={"left": {"width": 5, "color": MECH_LINE}})
                       for line in lines), gap=8)


def pill(content: str, *, background: str = "fill", color: str = "#ffffff", weight: int = MEDIUM,
         padding: Sequence[float] = (3, 9, 4, 9), name: str = "pill"):
    """``.lv-pill`` (--fill, white, 14/500) / ``.cur-pill`` (--accent, 14/700, padded 3 / 7 / 4): line height 1,
    radius 6."""
    return b.stack(text(content, 14, weight=weight, color=color, line=1, wrap=False, lift=lift(name)),
                   style={"padding": list(padding), "radius": 6, "background": background, "gap": 0, "shrink": 0})


def enemy_tags(enemy: StageEnemy) -> list[str]:
    tags = []
    if enemy.level is not None:
        tags.append(f"Lv.{enemy.level}")
    if enemy.count:
        tags.append(f"{enemy.count} 只")
    if enemy.endless:
        tags.append("持续刷新")
    return tags


def metric_cells(enemy: StageEnemy) -> list[tuple[str, str]]:
    return [(label, value) for label, value in (("生命", amount(enemy.hp)), ("攻击", amount(enemy.attack)),
                                                ("防御", amount(enemy.defense))) if value]


def boss_hero(enemy: StageEnemy, art: cc.ChallengeArt):
    """``.boss-hero``: the 112px portrait (radius 14, #23272c, 1px line), 20, the name 24/700 with its Lv pill
    10 after, the stats bar at the bottom (``justify-content: space-between``): radius 12, padded 11 / 0, cells
    padded 0 / 20, the label 14/500 4 above the value 26/700 at 1.1."""
    metrics = metric_cells(enemy)
    title = ef.row(text(enemy.name, 24, weight=700, max_lines=1, shrink=1, minWidth=0, lift=lift("boss_name")),
                   *(pill(tag, name="lv_pill") for tag in enemy_tags(enemy)), gap=10)
    bar = cell_bar([_cell(text(label, 14, weight=MEDIUM, color="text3", lift=lift("metric_label")),
                          text(value, 26, weight=700, line=1.1, lift=lift("metric_value")),
                          gap=4, padding=(0, 20)) for label, value in metrics],
                   padding=(11, 0), radius=12, inset=3) if metrics else None
    return ef.row(
        b.image(cc.enemy_src(art, enemy.icon_url, size=112, radius=14), alt="", fit="fill",
                style={"width": 112, "height": 112, "shrink": 0}),
        ef.column(title, bar, gap=12, justify="between", grow=1, minWidth=0),
        gap=20, align="stretch",
    )


def resist_cards(rows: Sequence[StageEnemyResistance]):
    """``.res-grid``: five equal columns 10 apart (fewer elements leave the rest empty); ``.res-card``: --block
    (resisted #fffbef, weak #f0f9f2), radius 12, a 3px element-colour top line, padded 11 / 14 / 12: the element
    14/500 --text-2, the headline 19/700 (standard: 500 --text-3), 「受伤 N%」 14/500 --text-3, 4 apart."""
    columns = 5
    width = (INNER - (columns - 1) * 10) / columns
    cards = []
    for row in rows:
        headline, kind = resist_headline(row)
        cards.append(ef.column(
            text(row.label, 14, weight=MEDIUM, color="text2", max_lines=1, lift=lift("res_label")),
            text(headline, 19, weight=MEDIUM if kind == "std" else 700, color="text3" if kind == "std" else "text",
                 wrap=False, lift=lift("res_value" if kind == "std" else "res_value_bold")),
            text(taken_text(row), 14, weight=MEDIUM, color="text3", wrap=False, lift=lift("res_sub")),
            gap=4, padding=[11, 14, 12, 14], radius=12, width=width, shrink=0, minWidth=0,
            background={"res": RESIST_GROUND, "weak": WEAK_GROUND}.get(kind, "block"),
            border={"top": {"width": 3, "color": hex_color(row.color)}},
        ))
    lines = [ef.row(*cards[start:start + columns], gap=10, align="stretch")
             for start in range(0, len(cards), columns)]
    return ef.column(*lines, gap=10)


def poise_box(poise: StageEnemyPoise):
    """``.poise-box``: --block, radius 12: the values bar (padded 12 / 0, cells padded 0 / 18, label 14/500, value
    20/700, 4 apart) and, with knots, ``.sg-wrap`` under a 1px --line-soft line: the poise icon, 10, the groove
    with its clasps; under it the knot values (14/700) centred on their clasp and the ceiling (14/500 --text-3) at
    the right end."""
    cells = [(label, value) for label, value in (
        ("失衡值上限", number(poise.max_value)),
        ("处决承伤系数", coefficient(poise.damage_scalar)),
        ("失衡恢复时间", f"{number(poise.recover_seconds)}s" if poise.recover_seconds is not None else ""),
        ("恢复时间系数", coefficient(poise.recover_scalar)),
        ("失衡节点", knot_summary(poise)),
    ) if value]
    if not cells:
        return None
    bar = cell_bar([_cell(text(label, 14, weight=MEDIUM, color="text3", lift=lift("poise_label")),
                          text(value, 20, weight=700, lift=lift("poise_value")),
                          gap=4, padding=(0, 18)) for label, value in cells],
                   padding=(12, 0), radius=0, inset=3)
    found = knots(poise)
    groove = _groove(poise, found) if found else None
    return ef.column(bar, groove, radius=12, background="block")


def _groove(poise: StageEnemyPoise, found: Sequence[float]):
    rail = b.image(svg_uri(groove_svg(RAIL_WIDTH, found)), alt="", fit="fill",
                   style={"width": RAIL_WIDTH, "height": RAIL_HEIGHT, "shrink": 0})
    icon = b.stack(b.image(poise_icon_src(), alt="", fit="fill", style={"width": 18, "height": 18, "shrink": 0}),
                   style={"width": ICON_BOX, "height": ICON_BOX, "align": "center", "justify": "center", "gap": 0,
                          "shrink": 0})
    labels = [(RAIL_WIDTH * knot, knot_label(poise, knot)) for knot in found]
    ceiling = number(poise.max_value) if poise.max_value is not None else "100%"
    axis = _axis(labels, ceiling)
    return ef.column(
        ef.row(icon, rail, gap=ICON_GAP),
        ef.row(axis, padding=[0, 0, 0, ICON_BOX + ICON_GAP]),
        gap=6, padding=list(GROOVE_PAD), border={"top": {"width": 1, "color": "lineSoft"}},
    )


def _axis(labels: Sequence[tuple[float, str]], ceiling: str):
    """``.sg-axis-rail``: 18 high; each knot value centred on its x (a box as wide as the room to its neighbours,
    80 at most), the ceiling right-aligned."""
    items: list[Any] = []
    cursor = 0.0
    for index, (x, label) in enumerate(labels):
        room = min(40.0, x, RAIL_WIDTH - x)
        if index:
            room = min(room, (x - labels[index - 1][0]) / 2)
        if index + 1 < len(labels):
            room = min(room, (labels[index + 1][0] - x) / 2)
        room = max(room, 14.0)
        left = x - room
        items.append(text(label, 14, weight=700, line=1.2, wrap=False, textAlign="center", width=2 * room,
                          shrink=0, margin=[0, 0, 0, left - cursor], lift=lift("knot")))
        cursor = x + room
    items.append(ef.spacer())
    items.append(text(ceiling, 14, weight=MEDIUM, color="text3", line=1.2, wrap=False, shrink=0, lift=lift("knot")))
    return ef.row(*items, align="start", width=RAIL_WIDTH, minHeight=18)


# --- light tables (.cmp-table) ------------------------------------------------------------------------------------


def light_table(head: Sequence[str | tuple[str, str]], rows: Sequence[tuple[Any, Sequence[Any], str]], *,
                name_width: float = COMPARE_NAME):
    """``.cmp-table``: the head 14/500 --text-3 (padded 0 / 18, 4 below), rows 6 apart: min 46 high, radius 10,
    padded 0 / 18, --block and --row-alt by turn; the current one --hl-row with a 5px --accent left line. The first
    column ``name_width``, the others share the rest, right-aligned. ``rows``: (name cell, value cells, kind) with
    kind ``""`` / ``"current"``. A head label given as (label, colour) gets an 8px dot in that colour before it
    (the element tables)."""
    columns = len(head) - 1
    inner = INNER - 2 * COMPARE_PAD
    width = (inner - name_width) / columns if columns else 0
    header = ef.row(
        text(head[0], 14, weight=MEDIUM, color="text3", wrap=False, width=name_width, shrink=0,
             lift=lift("table_head")),
        *(_head_cell(label, width) for label in head[1:]),
        align="start", padding=[0, COMPARE_PAD, 4, COMPARE_PAD],
    )
    body = []
    for index, (name, cells, kind) in enumerate(rows):
        current = kind == "current"
        style: dict[str, Any] = {"padding": [0, COMPARE_PAD, 0, COMPARE_PAD - 5 if current else COMPARE_PAD],
                                 "background": "hlRow" if current else ("rowAlt" if index % 2 else "block")}
        if current:
            style["border"] = {"left": {"width": 5, "color": "accent"}}
        body.append(ef.row(
            ef.row(name, width=name_width, shrink=0, minWidth=0),
            *(ef.row(cell, justify="end", width=width, shrink=0, minWidth=0) for cell in cells),
            minHeight=46, radius=10, **style,
        ))
    return ef.column(header, ef.column(*body, gap=6), gap=6)


def _head_cell(label: str | tuple[str, str], width: float):
    if isinstance(label, str):
        return text(label, 14, weight=MEDIUM, color="text3", wrap=False, textAlign="end", width=width, shrink=0,
                    lift=lift("table_head"))
    name, color = label
    dot = b.stack(style={"width": 8, "height": 8, "radius": 4, "background": color, "gap": 0, "shrink": 0})
    return ef.row(dot, text(name, 14, weight=MEDIUM, color="text3", wrap=False, lift=lift("table_head")),
                  gap=6, justify="end", width=width, shrink=0, height=ef.normal_px(14))


def table_name(content: str, *, current: bool = False):
    """``.cmp-name``: 17/700, a 「当前」 pill 8 after it on the current row."""
    return ef.row(text(content, 17, weight=700, max_lines=1, shrink=1, minWidth=0, lift=lift("table_name")),
                  pill("当前", background="accent", color="accentInk", weight=700, padding=(3, 7, 4, 7),
                       name="cur_pill") if current else None,
                  gap=8, minWidth=0)


def table_value(content: str, *, current: bool = False, muted: bool = False):
    """``.cmp-num``: 17, 700 --text on the current row, 500 --text-2 on the others."""
    weight, color = (700, "text") if current else (MEDIUM, "text2")
    if muted:
        weight, color = MEDIUM, "text3"
    return text(content or "--", 17, weight=weight, color=color, wrap=False, lift=lift("table_value"))


def compare_panel(variants: Sequence[StageVariant], selected: StageVariant | None):
    """「变体对比」: one row per variant with its headline enemy's stats; the current one highlighted."""
    if len(variants) < 2:
        return None
    rows = [(variant, headline_enemy(variant)) for variant in variants]
    if not any(enemy is not None and has_metrics(enemy) for _, enemy in rows):
        return None
    columns: list[tuple[str, Any]] = [("推荐等级", lambda variant, enemy: level_text(variant.recommended_level))]
    if not levels_agree(rows):
        columns.append(("敌人等级", lambda variant, enemy: f"Lv.{enemy.level}"
                        if enemy is not None and enemy.level is not None else ""))
    columns.extend([
        ("生命", lambda variant, enemy: amount(enemy.hp if enemy else None)),
        ("攻击", lambda variant, enemy: amount(enemy.attack if enemy else None)),
        ("防御", lambda variant, enemy: amount(enemy.defense if enemy else None)),
    ])
    columns = [column for column in columns if any(column[1](variant, enemy) for variant, enemy in rows)]
    body = []
    for variant, enemy in rows:
        current = selected is not None and variant.id == selected.id
        body.append((table_name(variant.label, current=current),
                     [table_value(getter(variant, enemy), current=current) for _, getter in columns],
                     "current" if current else ""))
    return panel(section_head("变体对比", f"{len(variants)} 个变体"),
                 light_table(["变体", *(label for label, _ in columns)], body))


# --- enemies ------------------------------------------------------------------------------------------------------


def enemy_card(enemy: StageEnemy, art: cc.ChallengeArt, width: float):
    """Several enemies (no design; the boss dossier's parts): --block, radius 12, padded 14 / 16: the 72px portrait,
    14, the name 18/700 with its Lv pill and, under it, the stats (label 14/500 --text-3 over the value 19/700)
    with 1px lines between."""
    metrics = metric_cells(enemy)
    title = ef.row(text(enemy.name, 18, weight=700, max_lines=1, shrink=1, minWidth=0, lift=lift("enemy_name")),
                   *(pill(tag, name="lv_pill") for tag in enemy_tags(enemy)), gap=8)
    stats = None
    if metrics:
        items: list[Any] = []
        for index, (label, value) in enumerate(metrics):
            if index:
                items.append(b.stack(style={"width": 1, "background": "line", "margin": [3, 0], "gap": 0,
                                            "shrink": 0}))
            items.append(ef.column(text(label, 14, weight=MEDIUM, color="text3", lift=lift("metric_label")),
                                   text(value, 19, weight=700, wrap=False, lift=lift("enemy_value")),
                                   gap=2, width=0, grow=1, minWidth=0,
                                   padding=[0, 0, 0, 14 if index else 0]))
        stats = ef.row(*items, align="stretch", gap=0)
    return ef.row(
        b.image(cc.enemy_src(art, enemy.icon_url, size=72, radius=12), alt="", fit="fill",
                style={"width": 72, "height": 72, "shrink": 0}),
        ef.column(title, stats, gap=8, grow=1, minWidth=0, justify="center"),
        gap=14, padding=[14, 16], radius=12, background="block", width=width, shrink=0, minWidth=0,
    )


def enemy_grid(enemies: Sequence[StageEnemy], art: cc.ChallengeArt):
    columns = 2
    width = (INNER - (columns - 1) * ENEMY_COLUMNS_GAP) / columns
    cards = [enemy_card(enemy, art, width) for enemy in enemies]
    return ef.column(*(ef.row(*cards[start:start + columns], gap=ENEMY_COLUMNS_GAP, align="stretch")
                       for start in range(0, len(cards), columns)), gap=ENEMY_COLUMNS_GAP)


def resist_block(enemies: Sequence[StageEnemy], unreachable: int):
    """元素抗性: the five cards for one boss or when every enemy shares them; else a light table (one row per enemy,
    one column per element, the headline in each cell)."""
    provided = [enemy for enemy in enemies if enemy.resistances is not None]
    if not provided:
        if unreachable:
            return sub_block("元素抗性", ef.empty_block(f"{unreachable} 个敌人的资料本次未能取得，稍后重试"))
        return None
    known = [enemy for enemy in provided if visible_resistances(enemy.resistances)]
    if not known:
        return sub_block("元素抗性", ef.empty_block("来源明确标注暂无元素抗性"))
    hint = "受伤比例越低越抗"
    signatures = {tuple((element_key(row), row.percent) for row in visible_resistances(enemy.resistances) or ())
                  for enemy in known}
    missing = len(enemies) - len(known)
    if len(signatures) == 1 and not missing:
        if len(known) > 1:
            hint = f"{len(known)} 种敌人相同 · {hint}"
        return sub_block("元素抗性", resist_cards(visible_resistances(known[0].resistances) or ()), hint)
    elements: dict[str, StageEnemyResistance] = {}
    for enemy in known:
        for row in visible_resistances(enemy.resistances) or ():
            elements.setdefault(element_key(row), row)
    rows = []
    for enemy in enemies:
        lookup = {element_key(row): row for row in visible_resistances(enemy.resistances) or ()}
        cells = []
        for key in elements:
            row = lookup.get(key)
            if row is None or row.percent is None:
                cells.append(table_value("--", muted=True))
                continue
            headline, kind = resist_headline(row)
            cells.append(table_value(headline, current=kind != "std", muted=kind == "std"))
        rows.append((table_name(enemy.name), cells, ""))
    head: list[str | tuple[str, str]] = ["敌人", *((row.label, hex_color(row.color)) for row in elements.values())]
    if missing:
        hint = f"{missing} 个敌人未提供 · {hint}"
    return sub_block("元素抗性", light_table(head, rows), hint)


def poise_block(enemies: Sequence[StageEnemy]):
    """失衡参数: the box with the groove for one boss; a light table for several."""
    with_poise = [enemy for enemy in enemies if enemy.poise is not None and not enemy.poise.is_empty]
    if not with_poise:
        return None
    if len(enemies) == 1:
        box = poise_box(with_poise[0].poise)
        return sub_block("失衡参数", box) if box is not None else None
    columns: list[tuple[str, Any]] = [
        ("失衡值上限", lambda poise: number(poise.max_value)),
        ("处决承伤系数", lambda poise: coefficient(poise.damage_scalar)),
        ("失衡恢复时间", lambda poise: f"{number(poise.recover_seconds)}s"
         if poise.recover_seconds is not None else ""),
        ("恢复时间系数", lambda poise: coefficient(poise.recover_scalar)),
        ("失衡节点", lambda poise: " · ".join(knot_label(poise, knot) for knot in knots(poise))
         or knot_summary(poise)),
    ]
    columns = [column for column in columns if any(column[1](enemy.poise) for enemy in with_poise)]
    if not columns:
        return None
    rows = [(table_name(enemy.name), [table_value(getter(enemy.poise)) for _, getter in columns], "")
            for enemy in with_poise]
    missing = len(enemies) - len(with_poise)
    return sub_block("失衡参数", light_table(["敌人", *(label for label, _ in columns)], rows),
                     f"{missing} 个敌人未提供" if missing else "")


def wave_block(waves: Sequence[StageWave]):
    """波次 (FZ sources): one --block row per wave: 「第 N 波」 17/700, the trigger 14/500 --text-3, then the
    enemies 15/500 (×count · Lv · time)."""
    groups: dict[tuple[object, str], list[StageWave]] = {}
    for wave in waves:
        groups.setdefault((wave.wave, wave.condition), []).append(wave)
    rows = []
    for (index, condition), items in groups.items():
        names = []
        for item in items:
            tags = [f"×{item.enemy.count}" if item.enemy.count is not None else "",
                    f"Lv.{item.enemy.level}" if item.enemy.level is not None else "",
                    f"{item.time:g}s" if item.time is not None else ""]
            names.append(" ".join([item.enemy.name, *(tag for tag in tags if tag)]))
        rows.append(ef.column(
            ef.row(text(f"第 {index} 波" if index is not None else "波次未提供", 17, weight=700, wrap=False,
                        lift=lift("wave")),
                   text(condition or "触发条件未提供", 14, weight=MEDIUM, color="text3", max_lines=1, shrink=1,
                        minWidth=0, lift=lift("sub_hint")), gap=12, align="end"),
            text(" · ".join(names), 15, weight=MEDIUM, color="text2", line=1.56, lift=lift("mech")),
            gap=6, padding=[12, 16], radius=12, background="block"))
    return sub_block("波次", ef.column(*rows, gap=8), f"{len(groups)} 波")


def enemy_panel(variant: StageVariant, art: cc.ChallengeArt, unreachable: int, *, count_prefix: str = ""):
    waves = variant_waves(variant)
    enemies = enemy_subjects(variant)
    if not enemies and not waves:
        return None
    solo = is_solo_boss(enemies) and not waves
    count = "首领单位" if solo else f"{len(enemies)} 种敌人"
    if not solo and enemies and all(enemy.count and not enemy.endless for enemy in enemies):
        count = f"{count} · 共 {sum(enemy.count or 0 for enemy in enemies)} 只"
    if count_prefix:
        count = f"{count_prefix} · {count}"
    parts: list[Any] = [section_head("敌人资料", count)]
    if solo:
        parts.append(boss_hero(enemies[0], art))
    elif enemies:
        parts.append(enemy_grid(enemies, art))
    if waves:
        parts.append(wave_block(waves))
    parts.append(resist_block(enemies, unreachable))
    parts.append(poise_block(enemies))
    return panel(*parts)


# --- rewards ------------------------------------------------------------------------------------------------------


def reward_columns(count: int) -> int:
    """``.rw-grid.cols-N``: 3 up to three items, 4 for four, 5 for five, 4 beyond (the last row left short)."""
    if count <= 3:
        return 3
    return count if count in (4, 5) else 4


def reward_grid(items: Sequence[StageReward], art: cc.ChallengeArt):
    """``.rw-card``: --block, radius 12, padded 10 / 13, a 3px rarity line at the bottom; the icon, 12, the name
    15/700 (one line) 3 above the amount 14/500 --text-2."""
    columns = reward_columns(len(items))
    width = (INNER - (columns - 1) * 12) / columns
    cards = []
    for item in items:
        cards.append(ef.row(
            b.image(reward_icon_src(art, item.icon_url), alt="", fit="fill",
                    style={"width": 52, "height": 52, "shrink": 0}),
            ef.column(text(item.name, 15, weight=700, max_lines=1, lift=lift("reward_name")),
                      text(item.quantity_text, 14, weight=MEDIUM, color="text2", wrap=False,
                           lift=lift("reward_count")) if item.quantity_text else None,
                      gap=3, grow=1, minWidth=0),
            gap=12, padding=[10, 13], radius=12, background="block", width=width, shrink=0, minWidth=0,
            border={"bottom": {"width": 3, "color": RARITY_LINES.get(item.rarity or 0, RARITY_DEFAULT)}},
        ))
    return ef.column(*(ef.row(*cards[start:start + columns], gap=12, align="stretch")
                       for start in range(0, len(cards), columns)), gap=12)


def reward_panel(variant: StageVariant, art: cc.ChallengeArt):
    rewards: StageRewards | None = variant.reward_sets
    if rewards is not None:
        if not rewards.items:
            return None
        title = rewards.title or "奖励与掉落"
        if rewards.is_choice:
            groups = [sub_block(group.label or f"奖励组 {index}", reward_grid(group.items, art),
                                f"{len(group.items)} 项")
                      for index, group in enumerate(rewards.groups, 1) if group.items]
            return panel(section_head(title, f"{len(rewards.groups)} 选 {rewards.select_count}"), *groups)
        return panel(section_head(title, f"{len(rewards.items)} 项"), reward_grid(rewards.items, art))
    if not variant.rewards:
        return None
    return panel(section_head("奖励与掉落", f"{len(variant.rewards)} 项"), reward_grid(variant.rewards, art))


# --- adapter blocks (FZ-style gameplays) --------------------------------------------------------------------------


def block_entry(entry: StageBlockEntry, width: float):
    """One entry of an adapter block: --block, radius 12, padded 12 / 16: the name 17/700 and its meta 14/500
    --text-3, soft tags, the description 15/500 at 1.56 --text-2, the rewards 14/500 --text-2."""
    badges = ef.row(*(ef.tag(badge, "line", 14) for badge in entry.badges[:6]), gap=6) if entry.badges else None
    rewards = " · ".join(f"{item.name} {item.quantity_text}".strip() for item in entry.rewards)
    return ef.column(
        ef.row(text(entry.name, 17, weight=700, max_lines=1, shrink=1, minWidth=0, lift=lift("entry_name")),
               ef.spacer(),
               text(entry.meta, 14, weight=MEDIUM, color="text3", wrap=False, shrink=0, lift=lift("sub_hint"))
               if entry.meta else None, gap=12, align="end") if entry.name or entry.meta else None,
        badges,
        text(entry.desc, 15, weight=MEDIUM, color="text2", line=1.56, lift=lift("mech")) if entry.desc else None,
        text(f"奖励 {rewards}", 14, weight=MEDIUM, color="text2", lift=lift("sub_hint")) if rewards else None,
        gap=6, padding=[12, 16], radius=12, background="block", width=width, shrink=0, minWidth=0,
    )


def block_panel(block: StageBlock):
    shown = block.entries[:BLOCK_ENTRY_BUDGET]
    hidden = len(block.entries) - len(shown)
    count = block.note
    if hidden:
        extra = f"另有 {hidden} 项未展示"
        count = f"{count} · {extra}" if count else f"共 {len(block.entries)} 项 · {extra}"
    width = (INNER - 12) / 2
    cards = [block_entry(entry, width) for entry in shown]
    grid = ef.column(*(ef.row(*cards[start:start + 2], gap=12, align="stretch")
                       for start in range(0, len(cards), 2)), gap=12) if cards else None
    facts = stat_bar([(fact.label, fact.value) for fact in block.facts]) if block.facts else None
    return panel(section_head(block.title, count or None), facts, grid)


def weapons_panel(variant: StageVariant):
    energy = energy_details(variant)
    weapons = energy.weapon_references if energy else None
    if not weapons:
        return None
    return panel(section_head("相关武器", f"{len(weapons)} 把"), desc_box("、".join(weapons)))


# --- the card -----------------------------------------------------------------------------------------------------


def subtitle(view: StageCardView, variants: Sequence[StageVariant]) -> str:
    """「危境再现 · 四级（共 4 个变体）」: the family, the series when it adds something, the variant."""
    stage = view.stage
    parts = [stage.family_name]
    series = series_name(stage)
    if series and series != stage.name and not series.startswith(stage.family_name):
        parts.append(series)
    if view.mode == "overview":
        parts.append(f"全部 {len(variants)} 个变体总览")
    elif view.selected_variant is not None and variant_named(view.selected_variant, stage, len(variants)):
        label = view.selected_variant.label
        parts.append(f"{label}（共 {len(variants)} 个变体）" if len(variants) > 1 else label)
    return " · ".join(part for part in parts if part)


def stat_cells(stage: Stage, selected: StageVariant | None, variants: Sequence[StageVariant]) -> list[tuple[str,
                                                                                                         str]]:
    """``.stat-bar``: 所属玩法, 关卡系列 (unless it is the stage's own name), 推荐等级 (> 0), 理智消耗 (> 0), 地区, the
    adapter's facts, the reward count; the overview writes the level range and the variant count instead."""
    cells: list[tuple[str, str]] = [("所属玩法", stage.family_name)]
    series = series_name(stage)
    if series and series != stage.name:
        cells.append(("关卡系列", series))
    energy = energy_details(selected) or (stage.extension if isinstance(stage.extension, EnergyDepositStageDetails)
                                          else None)
    if selected is not None:
        cells.append(("推荐等级", level_text(selected.recommended_level)))
        if selected.stamina_cost:
            cells.append(("理智消耗", str(selected.stamina_cost)))
    else:
        levels = sorted({variant.recommended_level for variant in variants
                         if variant.recommended_level is not None and variant.recommended_level > 0})
        if levels:
            cells.append(("推荐等级", f"Lv.{levels[0]}–{levels[-1]}" if len(levels) > 1 else f"Lv.{levels[0]}"))
        if len(variants) > 1:
            cells.append(("变体", f"{len(variants)} 个"))
    cells.append(("地区", stage.location or (energy.region if energy else "")))
    if energy and energy.intensity:
        cells.append(("强度", energy.intensity))
    cells.append(("开放条件", stage.unlock_condition))
    cells.extend((fact.label, fact.value) for fact in (*stage.facts, *(selected.facts if selected else ()))
                 if fact.label != "关卡系列")
    if selected is not None:
        items = _reward_items(selected)
        if items:
            title = selected.reward_sets.title if selected.reward_sets and selected.reward_sets.title else "掉落奖励"
            cells.append((title, f"{len(items)} 项"))
    seen: dict[str, str] = {}
    for label, value in cells:
        if value and label not in seen:
            seen[label] = value
    return list(seen.items())


def missing_fields(variant: StageVariant | None) -> list[str]:
    if variant is None:
        return []
    missing = []
    if variant.mechanics is None:
        missing.append("关卡机制")
    if variant.enemies is None and variant_waves(variant) is None:
        missing.append("敌人资料")
    if variant.rewards is None and variant.reward_sets is None:
        missing.append("奖励")
    return missing


def footer_left(view: StageCardView, variants: Sequence[StageVariant]) -> list[str | tuple[str, str]]:
    stage = view.stage
    source = SOURCE_NAMES.get(stage.source.source, stage.source.source) or "AKEData"
    parts: list[str | tuple[str, str]] = [f"数据来源 {source}"]
    missing = missing_fields(shown_variant(view))
    if missing:
        parts.append(f" · 暂未提供{'、'.join(missing)}")
    if view.mode == "overview":
        if variants:
            parts.extend([" · 发送 ", (f"/ef 副本 {stage.name} {variants[-1].label}", "code"), " 查看单个变体"])
    elif len(variants) > 1:
        parts.extend([" · 发送 ", (f"/ef 副本 {stage.name} 总览", "code"), " 对比全部变体"])
    return parts


def footer_right(stage: Stage) -> str:
    updated = sc.updated_text(stage.source.updated_at)
    return " · ".join(part for part in (stage.source.revision, updated) if part)


def portrait_url(view: StageCardView) -> str:
    """The header portrait: the shown variant's headline enemy (the boss; with several, the one with the most HP),
    else the stage's icon."""
    variant = shown_variant(view)
    enemy = headline_enemy(variant) if variant is not None else None
    return (enemy.icon_url if enemy is not None and enemy.icon_url else "") or stage_icon_url(view.stage)


def header(view: StageCardView, variants: Sequence[StageVariant], art: cc.ChallengeArt):
    src = head_avatar_src(art, portrait_url(view))
    side = b.stack(b.image(src, alt="", fit="fill", style={"width": 96, "height": 96, "shrink": 0}),
                   style={"width": 96, "height": 96, "radius": 16, "shadow": "0 6px 16px rgba(0,0,0,0.35)",
                          "gap": 0, "shrink": 0}) if src else None
    return sc.header(view.stage.name, subtitle(view, variants), width=WIDTH, side=side)


def stage_document(view: StageCardView, art: cc.ChallengeArt | None = None) -> PortableDocument:
    art = art or cc.ChallengeArt()
    stage = view.stage
    variants = ordered(stage.variants)
    overview = view.mode == "overview"
    selected = None if overview else view.selected_variant
    if not overview and selected is None:
        raise ValueError("详情卡缺少选中的关卡变体")
    unreachable = len(view.unreachable_enemies)
    styles = dict(stage.text_styles)

    first = [
        variant_rail(variants, selected) if not overview and len(variants) > 1 else None,
        stat_bar(stat_cells(stage, selected, variants)),
        desc_box(stage.summary, styles)
        if stage.summary and strip_rich_tags(stage.summary).strip() != stage.family_name else None,
    ]
    blocks: list[Any] = []
    if overview:
        shown = variants[-1] if variants else None
        notes = [(variant, mechanics(variant, stage.summary)) for variant in variants]
        notes = [(variant, lines) for variant, lines in notes if lines]
        blocks.append(compare_panel(variants, None))
        if notes:
            blocks.append(panel(section_head("各变体机制", f"{len(notes)} 个变体"),
                                *(sub_block(f"{variant.label} · 机制特性", mech_list(lines, styles))
                                  for variant, lines in notes)))
        if shown is not None:
            blocks.append(enemy_panel(shown, art, unreachable,
                                      count_prefix=shown.label if len(variants) > 1 else ""))
    else:
        lines = mechanics(selected, stage.summary)
        if lines:
            label = selected.label if variant_named(selected, stage, len(variants)) else ""
            first.append(sub_block(f"{label} · 机制特性" if label else "机制特性", mech_list(lines, styles)))
        blocks.extend(block_panel(block) for block in selected.blocks if not block.is_empty)
        blocks.append(enemy_panel(selected, art, unreachable))
        blocks.append(reward_panel(selected, art))
        blocks.append(weapons_panel(selected))
        blocks.append(compare_panel(variants, selected))
    blocks.extend(block_panel(block) for block in stage.blocks if not block.is_empty)
    return sc.page(
        panel(*first),
        *blocks,
        sc.footer(footer_left(view, variants), footer_right(stage), size=14, lift=lift("footer")),
        header=header(view, variants, art),
        title=stage.name,
    )


async def draw_stage_card(view: StageCardView) -> bytes:
    started = perf_counter()
    art = await cc.load_art(image_urls(view))
    document = await asyncio.to_thread(stage_document, view, art)
    image = await sc.render(document, width=WIDTH, label=f"stage-{view.mode}")
    logger.info(f"[endfield] draw kind=stage mode={view.mode} total={perf_counter() - started:.3f}s")
    return image


__all__ = [
    "WIDTH",
    "draw_stage_card",
    "image_urls",
    "knot_label",
    "stage_document",
    "stat_cells",
    "subtitle",
]
