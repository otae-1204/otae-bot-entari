"""战争回响卡（/ef 回响、/ef 回响 <关卡>、/ef 回响 历史）：Afterglow 版，定稿
/home/otae/style_audit/out/restyle_C/war/after_overview_c13_2a.png（总览，路线 2A）、after_detail_r8.png（单关详情）、
after_history_r2.png（历史）。

- 全套 1280 宽。表头右侧：总览与历史放官方赛季评级章（按星数与追加目标选章，烘焙投影），单关详情放「最高通关
  记录」三行（标签 / 最高已通关档用时 / 关卡组星标 + 「残酷 · 10-28」），与左侧小标、标题、副标题逐行对齐。
- 总览：当前轮换一块面板，每个关卡组一张卡（炭灰单行卡头 + 2px #3d7fd1 蓝线：组名、最高通关档标签、官方星标、
  用时；下面四人配队，三列）；「荣誉记录」一条炭灰横带（四列，多于四项时分行）。
- 单关详情：左「本组三档记录」三张档位卡（左条按档位身份色：普通 --fill、困难回响蓝、残酷 --hard，正在查看的
  档带「当前查看」），右「关卡档案」（描述、机制特性，本档独有的条目按该档身份色标出），下方通栏「敌方情报」。
- 历史：一个赛季一页（沿用线上分页），轮换由新到旧各一块面板（当前赛季的当前轮换带「当期」），卡片同总览；
  最后是「荣誉记录」。页码按规范 §6 写在页脚右侧「更新时间 … · 1 / 3」（只有一页时不写）。
- 小标 SKLAND，水印 ECHOES；强调色 #2c63a8，表头底线与卡头蓝线提亮为 #3d7fd1（§5）；残酷档身份色 --hard
  #d6453a。官方星标的原图带黑底，烘焙时逆合成去掉黑框（``challenge_common.star_marks``）。

头像、敌人图经素材通道取回，在 Pillow 里烘焙后内联（``challenge_common``）。注释里的 ``.xxx`` 是定稿的 CSS 类。
"""

from __future__ import annotations

import asyncio
import io
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from functools import lru_cache
from time import perf_counter, time
from typing import Any

from afterglow_frame import PortableDocument
from afterglow_frame import builders as b
from loguru import logger

from otae_bot.infrastructure.rendering.afterglow import svg_uri
from otae_bot.infrastructure.rendering.pages import render_pages

from ..account.challenge.draw import (
    _difficulty_label,
    _enemy_note,
    _feature_diff,
    _feature_entries,
    _war_rating_key,
)
from ..account.challenge.models import (
    ChallengeIdentity,
    WarAchievement,
    WarDungeon,
    WarEchoPayload,
    WarGroup,
    WarSeason,
    WarWeek,
)
from ..account.i18n import server_timezone
from ..paths import IMAGE_DIR
from . import challenge_common as cc
from . import shell as ef
from .challenge_common import (
    ChallengeArt,
    DetailLifts,
    DiffMarks,
    SectionStyle,
    draw_challenge_empty,
    text,
)

WIDTH = 1280
PADDING = 30
WATERMARK = "ECHOES"
FAMILY = "war"
ACCENT = cc.ACCENTS[FAMILY]
#: ``--accent-head``: the header line and the cards' head line (§5 暗色强调色提亮).
HEAD_BLUE = cc.HEAD_LINES[FAMILY]
HARD = cc.HARD
#: The rotation cards' ground (``.war-card`` / ``.wc-team``).
CARD_GROUND = "#f5f7f9"
#: ``.wc-top``: ``linear-gradient(180deg, #2d3034, #25272b)``.
HEAD_TOP, HEAD_BOTTOM = "#2d3034", "#25272b"
#: History ``.honor-strip`` ground.
STRIP_GROUND = "#282b2f"
#: ``.op-av{background:#e6eaee;border:1px solid rgba(23,27,31,.11)}``.
AVATAR_GROUND = (0xE6, 0xEA, 0xEE, 255)
AVATAR_LINE = (23, 27, 31, round(0.11 * 255))
#: ``.team-empty`` ground.
TEAM_EMPTY = "#eaeef1"
#: ``.hs-sub`` / ``.hsa-sub``: the header's tier · date, the light blue of the dark tier pill.
LIGHT_BLUE = "#7cb6ff"
#: Feature entries shown on the detail card (the design shows up to 8).
FEATURE_LIMIT = 8

RATING_DIR = IMAGE_DIR / "challenges" / "war_rating"
RATING_FILES = {
    "unrated": "unrated.png", "d": "d.png", "c": "c.png", "b": "b.png", "a": "a.png", "s": "s.png",
    "s_plus": "s_plus.png",
}
#: ``.rating-badge img{height:78px}`` at the art's 204 × 96 (C is 189 × 96).
RATING_HEIGHT = 78

#: Tier identity (``.tier-card`` bar, ``.tc-tier`` ink): 普通 --fill / --text, 困难 the accent, 残酷 --hard.
TIER_BAR = {"normal": "fill", "hard": ACCENT, "cruel": HARD}
TIER_INK = {"normal": "text", "hard": ACCENT, "cruel": HARD}
#: ``.tier-pill`` on the dark card head: (ground, ink, border); ``none`` for a group not cleared yet.
DARK_PILL = {
    "cruel": ("rgba(232,78,68,0.22)", "#ff8278", "rgba(232,78,68,0.44)"),
    "hard": ("rgba(61,127,209,0.24)", "#7cb6ff", "rgba(61,127,209,0.48)"),
    "normal": ("rgba(255,255,255,0.12)", "rgba(255,255,255,0.82)", "rgba(255,255,255,0.22)"),
    "none": ("rgba(255,255,255,0.07)", "rgba(255,255,255,0.45)", "rgba(255,255,255,0.14)"),
}
#: Rules only the viewed tier has, marked in its identity colour (the design shows 残酷's red; its legend rule
#: already turns 困难's blue, the items follow it so legend and marks agree).
DIFF_MARKS = {
    "cruel": DiffMarks(color=HARD, ground="rgba(214,69,58,0.06)", ink="#3a1a18", note_ground="rgba(214,69,58,0.055)",
                       note_ink=HARD, note_weight=400, legend_weight=400),
    "hard": DiffMarks(color=ACCENT, ground="rgba(44,99,168,0.06)", ink="text", note_ground="rgba(44,99,168,0.055)",
                      note_ink=ACCENT, note_weight=400, legend_weight=400),
    "normal": DiffMarks(color="fill", ground="rgba(63,69,75,0.06)", ink="text", note_ground="rgba(63,69,75,0.055)",
                        note_ink="text2", note_weight=400, legend_weight=400),
}

#: Star boxes (size, horizontal margin), the designs' ``.os`` classes.
STAR_LIT, STAR_SUN, STAR_EMPTY = (28, -2), (31, -2), (28, -2)
STAR_SMALL = (25, -2)
STAR_HEAD, STAR_HEAD_SUN = (22, -2), (25, -2)

SECTION = SectionStyle(title=24, count=15, count_weight=400, title_lift=-0.5)
GRID_GAP = 20


# --- glyph lifts (px, + raises), measured in context against the approved HTMLs in Chromium -----------------------

#: Card-side glyph lifts on top of ``shell.GLYPH_DROP``, measured in context against the approved HTMLs in
#: Chromium with the same data (ink relative to its container). They include the designs' own
#: ``transform: translateY`` (a negative lift moves the glyphs down).
LIFTS: dict[str, float] = {
    "card_name": -1,         # .wc-left h3 19/700 line 1, translateY(1.5)
    "card_pill": 0.5,        # .tier-pill 14/500 line 1
    "card_time": -1,         # .wc-t 19/700 line 1, translateY(1)
    "card_colon": 1.5,       # .t-col top: -1px
    "honor": 0,              # .hb-item span 17/500 line 1, translateY(1)
    "honor_history": -0.5,   # the history's (``overflow: hidden``: Chromium snaps the clipped run lower)
    "team_empty": 0,
    "tier": 0,               # .tc-tier 19/700 line 1
    "reco": 0.5,             # .tc-reco 14/500 line 1
    "tag": 1,                # .cur-tag 14/500 line 1
    "duration": 0,           # .tc-dur 22/700 line 1.05
    "duration_colon": 1,
    "miss": 0,               # .tc-dur.is-miss 16/500
    "when": 1,               # .tc-when 14/500 line 1
    "side_label": 0,         # .hsa-kicker 15/500 line 1.2
    "side_figure": 0,        # .hsa-big 44/700 line 1.08
    "side_colon": 3,         # .hsa-big .t-col top: -3px
    "side_note": 0,          # .hsa-sub 16/500 line 1.3
    "week_pill": 0.5,        # .wk-cur 14/500 line 1
    "footer": 0,
}
DETAIL_LIFTS = DetailLifts(enemy_name=0.5, enemy_level=0.5, enemy_note=0.5)


def lift(name: str) -> float:
    return LIFTS.get(name, 0.0)


# --- data ---------------------------------------------------------------------------------------------------------


def tiers(group: WarGroup) -> tuple[WarDungeon, ...]:
    return tuple(item for item in (group.normal, group.hard, group.cruel) if item is not None)


def best_cleared(group: WarGroup) -> WarDungeon | None:
    """残酷 > 困难 > 普通: the highest tier cleared; ``None`` when none is (the card then says 未通关 instead of
    naming a tier that was never cleared)."""
    return next((item for item in (group.cruel, group.hard, group.normal) if item is not None and item.passed), None)


def is_viewed(item: WarDungeon, dungeon: WarDungeon) -> bool:
    """The three tiers often share a name: the viewed one is the same object, or the same id and difficulty."""
    return item is dungeon or (bool(item.id) and item.id == dungeon.id and item.difficulty == dungeon.difficulty)


def current_week(season: WarSeason, now_ts: int | None) -> WarWeek | None:
    return season.current_week(now_ts) or (season.weeks[-1] if season.weeks else None)


def history_has_records(season: WarSeason, achievements: Sequence[WarAchievement]) -> bool:
    return bool(achievements) or any(
        dungeon.passed or dungeon.record.available
        for week in season.weeks for group in week.groups for dungeon in tiers(group)
    )


def _team_urls(group: WarGroup) -> list[str]:
    best = best_cleared(group)
    return [member.avatar_url for member in best.record.members[:4]] if best is not None else []


def overview_urls(season: WarSeason | None, *, now_ts: int | None = None) -> list[str]:
    """Only the cleared teams of the rotation shown (the old card also fetched every tier's enemies)."""
    week = current_week(season, now_ts) if season is not None else None
    urls = [url for group in (week.groups if week else ()) for url in _team_urls(group)]
    return [url for url in urls if url]


def detail_urls(group: WarGroup, dungeon: WarDungeon) -> list[str]:
    urls = [member.avatar_url for item in tiers(group) if item.passed for member in item.record.members[:4]]
    urls.extend(enemy.image_url for enemy in dungeon.enemies[:6])
    return [url for url in urls if url]


def history_urls(seasons: Sequence[WarSeason]) -> list[str]:
    urls = [url for season in seasons for week in season.weeks for group in week.groups for url in _team_urls(group)]
    return [url for url in urls if url]


def record_day(dungeon: WarDungeon) -> int:
    return dungeon.record.record_ts or dungeon.record.first_pass_ts or dungeon.first_pass_ts


# --- shared pieces ------------------------------------------------------------------------------------------------


def clock_node(seconds: int, size: float, *, color: str, colon: str, colon_lift: float, lift_by: float = 0,
               spacing: float = 0, line: float | None = 1):
    """「02:58」 with the colon (``.t-col``) at 78 % opacity, ``colon_lift`` higher, half a pixel either side."""
    value = max(0, int(seconds or 0))
    minutes, rest = f"{value // 60:02d}", f"{value % 60:02d}"

    def part(content: str, ink: str, extra: float = 0, **style: Any):
        return text(content, size, weight=700, color=ink, line=line, wrap=False, lift=lift_by + extra,
                    **({"letterSpacing": spacing} if spacing else {}), **style)

    return ef.row(part(minutes, color), part(":", colon, colon_lift, margin=[0, 0.5]), part(rest, color),
                  align="start", shrink=0)


def _alpha(color: str, opacity: float) -> str:
    """``color`` (``#rrggbb`` or ``rgba(r,g,b,a)``) at ``opacity`` more."""
    if color.startswith("#"):
        red, green, blue = (int(color[index:index + 2], 16) for index in (1, 3, 5))
        return f"rgba({red},{green},{blue},{opacity:.4g})"
    red, green, blue, alpha = (part.strip() for part in color[color.index("(") + 1:-1].split(","))
    return f"rgba({red},{green},{blue},{float(alpha) * opacity:.4g})"


def rating_badge(season: WarSeason, *, fallback: bool = True):
    """``.rating-badge``: the official rating art 78 high, ``drop-shadow(0 6px 14px rgba(0,0,0,.45))``; without
    the art a header tag with the season's stars."""
    art = _rating_art(_war_rating_key(season))
    if art is not None:
        content, (width, height) = art
        badge = cc.shadowed_box(content, width=width * RATING_HEIGHT / height, height=RATING_HEIGHT, dy=6, blur=14,
                                alpha=0.45)
        if badge is not None:
            return badge
    return ef.head_tag(f"{season.stars}/9 星") if fallback else None


@lru_cache(maxsize=8)
def _rating_art(key: str) -> tuple[bytes, tuple[int, int]] | None:
    """The rating art's bytes and pixel size."""
    from PIL import Image

    path = RATING_DIR / RATING_FILES.get(key, "")
    if not path.is_file():
        return None
    with open(path, "rb") as handle:
        content = handle.read()
    try:
        with Image.open(io.BytesIO(content)) as image:
            return content, image.size
    except cc._art_errors():
        logger.debug("[endfield-war] rating art unreadable: {}", path, exc_info=True)
        return None


def _dark_pill(label: str, kind: str):
    """``.tier-pill``: padded 4 / 8, a 1px border, radius 6, 14/500 (Regular) at line height 1."""
    ground, ink, line = DARK_PILL.get(kind, DARK_PILL["none"])
    return b.stack(text(label, 14, color=ink, line=1, wrap=False, lift=lift("card_pill")),
                   style={"padding": [4, 8], "radius": 6, "background": ground, "gap": 0, "shrink": 0,
                          "border": {"width": 1, "color": line}})


@lru_cache(maxsize=8)
def _head_svg(width: float) -> str:
    """The card head's ground: ``linear-gradient(180deg, #2d3034, #25272b)`` over its 48px border box."""
    return svg_uri(
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width:g}" height="48" viewBox="0 0 {width:g} 48">'
        '<defs><linearGradient id="g" x1="0" y1="0" x2="0" y2="1">'
        f'<stop offset="0" stop-color="{HEAD_TOP}"/><stop offset="1" stop-color="{HEAD_BOTTOM}"/>'
        '</linearGradient></defs>'
        f'<rect width="{width:g}" height="48" fill="url(#g)"/></svg>'
    )


def group_card(group: WarGroup, art: ChallengeArt, *, width: float):
    """``.war-card``: #f5f7f9, radius 14, a 1px rgba(23,27,31,.09) border, ``0 3px 10px rgba(23,27,31,.045)``.
    ``.wc-top`` (48 high with its 2px #3d7fd1 bottom line, padded 0 / 14, the dark gradient): the group name
    19/700 white and the best tier's pill 8 apart on the left; the stars, a 1×15 rule and the time 19/700, 9
    apart, on the right. ``.wc-team`` padded 12 / 13 / 13: four avatars 8 apart filling the width (82 at 380),
    or a 78-high slot saying why there is no team."""
    best = best_cleared(group)
    inner = width - 2
    if best is not None:
        pill = _dark_pill(_difficulty_label(best.difficulty), best.difficulty)
        seconds = best.record.pass_time
    else:
        pill = _dark_pill("未通关", "none")
        seconds = 0
    stars = cc.star_marks(group.star, plus=group.plus_task, lit=STAR_SUN if group.plus_task else STAR_LIT,
                          empty=STAR_EMPTY)
    white = "rgba(255,255,255,0.96)"
    if seconds > 0:
        time_node = clock_node(seconds, 19, color=white, colon=_alpha(white, 0.78), colon_lift=lift("card_colon"),
                               lift_by=lift("card_time"), spacing=0.19)
    else:
        time_node = text("--:--", 19, weight=700, color=white, line=1, wrap=False, lift=lift("card_time"),
                         letterSpacing=0.19)
    head = ef.row(
        ef.row(text(group.name or "未命名关卡组", 19, weight=700, color="#ffffff", line=1, max_lines=1, shrink=1,
                    minWidth=0, lift=lift("card_name")),
               pill, gap=8, shrink=1, minWidth=0),
        ef.spacer(),
        ef.row(stars, b.stack(style={"width": 1, "height": 15, "background": "rgba(255,255,255,0.16)", "gap": 0,
                                     "shrink": 0}),
               time_node, gap=9, shrink=0),
        gap=6, height=48, padding=[0, 14], border={"bottom": {"width": 2, "color": HEAD_BLUE}},
    )
    avatar = (inner - 26 - 3 * 8) / 4
    if best is not None and best.record.members:
        team = cc.team_row(art, best.record.members, size=avatar, radius=10, pip=24, gap=8, ground=AVATAR_GROUND,
                           line=AVATAR_LINE)
    else:
        team = ef.row(text("队伍未返回" if best is not None else "暂无通关记录", 15, color="text3", wrap=False,
                           lift=lift("team_empty")),
                      justify="center", height=78, radius=10, background=TEAM_EMPTY)
    return b.stack(
        head,
        b.stack(team, style={"padding": [12, 13, 13, 13], "gap": 0}),
        background=[b.color_layer(CARD_GROUND),
                    b.image_layer(_head_svg(inner), size=inner, position={"x": "start", "y": "start"})],
        style={"radius": 14, "border": {"width": 1, "color": "rgba(23,27,31,0.09)"}, "gap": 0, "width": width,
               "shrink": 0, "minWidth": 0, "shadow": "0 3px 10px rgba(23,27,31,0.045)"},
    )


def group_grid(groups: Sequence[WarGroup], art: ChallengeArt, *, width: float):
    """``.war-grid``: three columns 16 apart (a fourth group wraps to a new row)."""
    if not groups:
        return ef.empty_block("暂无轮换记录")
    card = (width - 2 * 16) / 3
    cards = [group_card(group, art, width=card) for group in groups]
    return ef.column(*(ef.row(*cards[start:start + 3], gap=16, align="stretch") for start in range(0, len(cards), 3)),
                     gap=16)


def honor_strip(achievements: Sequence[WarAchievement], *, width: float, ground: Any, name_lift: float = 0):
    """``.honor-strip``: a dark band (``ground``), radius 12, a 2px #3d7fd1 bottom line; four columns (fewer
    items: that many, stretched), 44 high cells padded 0 / 18: the name 17/500 white 92 % and the item's stars
    (25px). 1px rules 10 in from the top and bottom between columns; rows after the first under a 1px rule,
    every second row lifted to 3 % white; the last row's gaps left empty."""
    items = [item for item in achievements if item.name]
    if not items:
        return ef.row(text("暂无荣誉记录", 15, color="text3", wrap=False), justify="center", height=46, radius=12,
                      background="block")
    columns = min(4, len(items))
    cell = width / columns
    rows = []
    for row_index, start in enumerate(range(0, len(items), columns)):
        chunk = items[start:start + columns]
        cells: list[Any] = []
        for col, item in enumerate(chunk):
            stars = cc.star_marks(item.star, lit=STAR_SMALL, empty=STAR_SMALL)
            if col:
                cells.append(b.stack(style={"width": 1, "height": 24, "background": "rgba(255,255,255,0.11)",
                                            "gap": 0, "shrink": 0}))
            cells.append(ef.row(
                text(item.name, 17, color="rgba(255,255,255,0.92)", line=1, max_lines=1, shrink=1, minWidth=0,
                     lift=name_lift),
                ef.spacer(), stars, gap=10, padding=[0, 18, 0, 18 - (1 if col else 0)],
                width=cell - (1 if col else 0), shrink=0, minWidth=0,
            ))
        style: dict[str, Any] = {"height": 44}
        if row_index:
            style["border"] = {"top": {"width": 1, "color": "rgba(255,255,255,0.08)"}}
        if row_index % 2:
            style["background"] = "rgba(255,255,255,0.03)"
        rows.append(ef.row(*cells, **style))
    strip_style: dict[str, Any] = {"radius": 12, "gap": 0, "border": {"bottom": {"width": 2, "color": HEAD_BLUE}}}
    if isinstance(ground, str):
        strip_style["background"] = ground
        return b.stack(*rows, style=strip_style)
    return b.stack(*rows, background=ground, style=strip_style)


def _panel(*children: Any, gap: float = 16, **extra: Any):
    return b.stack(*children, style={"background": "panel", "radius": 18, "shadow": "panel", "padding": [22, 24],
                                     "gap": gap, **extra})


def _subtitle(*parts: str, identity: ChallengeIdentity) -> str:
    return " · ".join([*parts, *cc.identity_parts(identity)])


def _spaced(node: Any):
    """The designs' page gap is 20, the shell's 16."""
    return b.stack(node, style={"margin": [cc.PAGE_GAP - 16, 0, 0, 0], "gap": 0})


# --- overview -----------------------------------------------------------------------------------------------------

#: The panel's content width: 1280 − 2 × 30 page padding − 2 × 24 panel padding.
CONTENT = WIDTH - 2 * PADDING - 2 * 24


def overview_document(identity: ChallengeIdentity, payload: WarEchoPayload, season: WarSeason, art: ChallengeArt,
                      *, now_ts: int | None = None) -> PortableDocument:
    week = current_week(season, now_ts)
    groups = list(week.groups) if week else []
    rotation = _panel(
        cc.section_head(week.name if week else "暂无轮换", f"{len(groups)} 关卡组 · 共 {len(season.weeks)} 期轮换",
                        SECTION),
        group_grid(groups, art, width=CONTENT),
    )
    honors = _panel(
        cc.section_head("荣誉记录", f"{len([item for item in payload.achievements if item.name])} 项", SECTION),
        honor_strip(payload.achievements, width=CONTENT,
                    ground=[b.gradient_layer([HEAD_TOP, HEAD_BOTTOM], angle=180)], name_lift=lift("honor")),
    )
    subtitle = _subtitle(
        week.name if week else "暂无轮换",
        "赛季进行中" if season.current(now_ts) else "历史赛季",
        f"全部追加目标 {'已完成' if season.all_plus_tasks else '未全清'}",
        identity=identity,
    )
    return ef.page(
        _spaced(rotation),
        _spaced(honors),
        cc.footer(cc.updated_text(identity), left=f"{cc.source_note(identity)} · 当前轮换仅展示各组最高通关难度",
                  lift=lift("footer")),
        header=cc.header(f"战争回响 · {season.name}", subtitle, server=identity.server_name, family=FAMILY, width=WIDTH,
                         side=rating_badge(season), watermark=WATERMARK),
        title="战争回响",
    )


# --- detail -------------------------------------------------------------------------------------------------------

#: ``.detail-top-grid``: the tier column 412 wide.
TIER_COLUMN = 412


@dataclass(frozen=True, slots=True)
class TierView:
    """One tier of the group on the detail card (``.tier-card``)."""

    dungeon: WarDungeon
    viewed: bool


def _tier_card(view: TierView, art: ChallengeArt, *, year: int, server: str):
    """``.tier-card``: --block, radius 13, padded 11 / 14 / 12, a 6px left bar in the tier's colour, 9 between
    the top row and the team. The top row: the tier 19/700, 7, 「推荐 Lv.」 14/500 --text-3, 7, the 「当前查看」
    tag (accent, white 14/500); on the right the time 22/700 (line 1.05; a word 16/500 --text-3) over the date
    14/500 --text-3, 2 apart. The viewed tier gets ``inset 0 0 0 1px rgba(23,27,31,.09)``. The team: four avatars
    7 apart filling the width, or a slot saying why there is none."""
    dungeon = view.dungeon
    difficulty = dungeon.difficulty
    record = dungeon.record
    title = ef.row(
        text(_difficulty_label(difficulty), 19, weight=700, color=TIER_INK.get(difficulty, "text"), line=1,
             wrap=False, lift=lift("tier")),
        dungeon.recommend_level > 0 and text(f"推荐 Lv.{dungeon.recommend_level}", 14, color="text3", line=1,
                                             wrap=False, lift=lift("reco")),
        view.viewed and cc.pill("当前查看", background=ACCENT, color="#ffffff", padding=(3, 7, 4, 7),
                                lift=lift("tag"), weight=400),
        gap=7,
    )
    if dungeon.passed and record.pass_time > 0:
        figure: Any = clock_node(record.pass_time, 22, color="text", colon=_alpha("#22262a", 0.78),
                                 colon_lift=lift("duration_colon"), lift_by=lift("duration"), line=1.05)
    else:
        figure = text("用时未返回" if dungeon.passed else "未通关", 16, color="text3", wrap=False, lift=lift("miss"))
    stamp = record_day(dungeon) if dungeon.passed else 0
    when = text(cc.short_day(stamp, year=year, server=server) or "--", 14, color="text3", line=1, wrap=False, lift=lift("when"))
    stat = ef.column(figure, when, gap=2, align="end", shrink=0)
    inner = TIER_COLUMN - 2 * 24 - 6 - 2 * 14
    if dungeon.passed and record.members:
        team = cc.team_row(art, record.members, size=(inner - 3 * 7) / 4, radius=10, pip=24, gap=7,
                           ground=AVATAR_GROUND, line=AVATAR_LINE)
    else:
        team = ef.row(text("队伍未返回" if dungeon.passed else "暂无通关配队记录", 15, color="text3", wrap=False),
                      justify="center", padding=[14, 14], radius=10, background="block2")
    style: dict[str, Any] = {"padding": [11, 14, 12, 14], "radius": 13, "background": "block", "gap": 9,
                             "border": {"left": {"width": 6, "color": TIER_BAR.get(difficulty, "fill")}}}
    if view.viewed:
        style["shadow"] = "inset 0 0 0 1px rgba(23,27,31,0.09)"
    return b.stack(ef.row(title, ef.spacer(), stat, gap=8), team, style=style)


def detail_side(group: WarGroup, *, year: int, server: str = ""):
    """The header's right (``.is-grid-head``), lined up with the shell's left block row by row: 「最高通关记录」
    15/500 white 52 % (letter-spacing .04em) on the kicker's line; the best cleared time 44/700 on the title's
    baseline (the colon 3 higher); the group's stars and 「残酷 · 10-28」 16/500 #7cb6ff after a 1×13 rule, 9
    apart, centred on the subtitle's line."""
    best = best_cleared(group)
    white = "#ffffff"
    if best is not None and best.record.pass_time > 0:
        figure: Any = clock_node(best.record.pass_time, 44, color=white, colon=_alpha(white, 0.78),
                                 colon_lift=lift("side_colon"), lift_by=lift("side_figure"), line=1.1)
    else:
        figure = text("用时未返回" if best is not None else "--:--", 44, weight=700, color=white, line=1.1,
                      wrap=False, lift=lift("side_figure"))
    if best is not None:
        stamp = record_day(best)
        note = _difficulty_label(best.difficulty) + (f" · {cc.short_day(stamp, year=year, server=server)}" if stamp else "")
    else:
        note = "暂无通关记录"
    stars = cc.star_marks(group.star, plus=group.plus_task, lit=STAR_HEAD_SUN if group.plus_task else STAR_HEAD,
                          empty=STAR_HEAD)
    foot = ef.row(
        stars,
        stars is not None and b.stack(style={"width": 1, "height": 13, "background": "rgba(255,255,255,0.22)",
                                             "gap": 0, "shrink": 0}),
        text(note, 16, color=LIGHT_BLUE, line=1.3, wrap=False, lift=lift("side_note")),
        gap=9, height=22,
    )
    # The shell's left block: kicker 18 high, title 8 below (48.5), subtitle 8 below (19px, 23 high).
    title_box = ef.lh(44, 1.1) * 44
    subtitle_box = ef.normal_px(19)
    return ef.column(
        text("最高通关记录", 15, color="rgba(255,255,255,0.52)", letterSpacing=0.6, wrap=False,
             lift=lift("side_label")),
        b.stack(figure, style={"margin": [8, 0, 0, 0], "gap": 0, "height": title_box}),
        b.stack(foot, style={"margin": [8 + (subtitle_box - 22) / 2, 0, 0, 0], "gap": 0}),
        align="end",
    )


def detail_document(identity: ChallengeIdentity, season: WarSeason, week: WarWeek, group: WarGroup,
                    dungeon: WarDungeon, art: ChallengeArt, *, now_ts: int | None = None) -> PortableDocument:
    server = identity.server_name
    year = datetime.fromtimestamp(now_ts if now_ts is not None else time(), server_timezone(server)).year
    group_tiers = tiers(group)
    label = _difficulty_label(dungeon.difficulty)
    position = next((index for index, item in enumerate(week.groups, 1) if item is group or item.name == group.name),
                    0)
    cards = [_tier_card(TierView(item, is_viewed(item, dungeon)), art, year=year, server=server) for item in group_tiers]
    tier_panel = _panel(
        cc.section_head("本组三档记录", cc.period_short(week.start_ts, week.end_ts, year=year, server=server), SECTION),
        ef.column(*cards, gap=11, grow=1, justify="between"),
        gap=14, width=TIER_COLUMN, shrink=0,
    )
    entries = _feature_entries(dungeon.feature, limit=FEATURE_LIMIT)
    diff = _feature_diff(dungeon, group_tiers)
    intel = cc.intel_panel(count=f"{label}模式", description=_plain_desc(dungeon.desc), entries=entries, diff=diff,
                           diff_label=label, section=SECTION, lifts=DETAIL_LIFTS,
                           marks=DIFF_MARKS.get(dungeon.difficulty, DIFF_MARKS["cruel"]), grow=1, minWidth=0)
    enemies = cc.enemy_panel(dungeon.enemies, art, note=lambda enemy: _enemy_note(enemy, limit=76), section=SECTION,
                             lifts=DETAIL_LIFTS, width=WIDTH - 2 * PADDING, gap=16, level_pill=True)
    subtitle = _subtitle(
        season.name or "未命名赛季",
        week.name or "未命名轮换",
        *([f"第 {position:02d}/{len(week.groups):02d} 组"] if position else []),
        f"{label}难度",
        identity=identity,
    )
    return ef.page(
        _spaced(ef.row(tier_panel, intel, gap=GRID_GAP, align="stretch")),
        _spaced(enemies),
        cc.footer(cc.updated_text(identity), left=cc.source_note(identity), lift=lift("footer")),
        header=cc.header(f"战争回响 · {group.name or '未命名关卡组'}", subtitle, server=identity.server_name, family=FAMILY, width=WIDTH,
                         side=detail_side(group, year=year, server=server), watermark=WATERMARK, align="start"),
        title="战争回响",
    )


def _plain_desc(value: str) -> str:
    from ..account.challenge.parsing import _plain

    return _plain(value)[:420]


# --- history ------------------------------------------------------------------------------------------------------


def _week_panel(season: WarSeason, week: WarWeek, art: ChallengeArt, *, current: WarWeek | None, year: int, server: str):
    """A rotation: 「错视轮换 III」 (with 「当期」 for the running season's current rotation), its period and stars
    on the right (「10-19 — 11-02 · 8/9 星」), then the group cards."""
    is_current = current is not None and (week is current or (bool(week.id) and week.id == current.id))
    title = ef.row(
        text(week.name or "未命名轮换", SECTION.title, weight=700, wrap=False, lift=SECTION.title_lift),
        is_current and cc.pill("当期", background=ACCENT, color="#ffffff", lift=lift("week_pill"), weight=400),
        gap=10, shrink=0,
    )
    count = f"{cc.period_short(week.start_ts, week.end_ts, year=year, server=server)} · {week.stars}/{len(week.groups) * 3} 星"
    head = ef.row(title, cc.fade_line(), text(count, SECTION.count, color="text3", wrap=False), gap=14)
    return _panel(head, group_grid(week.groups, art, width=CONTENT))


def history_document(identity: ChallengeIdentity, season: WarSeason, achievements: Sequence[WarAchievement],
                     art: ChallengeArt, *, page: int, page_count: int, now_ts: int | None = None) -> PortableDocument:
    server = identity.server_name
    year = datetime.fromtimestamp(now_ts if now_ts is not None else time(), server_timezone(server)).year
    current = current_week(season, now_ts) if season.current(now_ts) else None
    weeks = [_spaced(_week_panel(season, week, art, current=current, year=year, server=server)) for week in reversed(season.weeks)]
    items = [item for item in achievements if item.name]
    honors = _panel(cc.section_head("荣誉记录", f"{len(items)} 项", SECTION),
                    honor_strip(items, width=CONTENT, ground=STRIP_GROUND, name_lift=lift("honor_history")))
    subtitle = _subtitle(
        f"全部追加目标 {'已完成' if season.all_plus_tasks else '未全清'}",
        cc.period_days(season.start_ts, season.end_ts, server),
        f"{len(season.weeks)} 个轮换周期",
        identity=identity,
    )
    right = cc.updated_text(identity) + (f" · {page} / {page_count}" if page_count > 1 else "")
    return ef.page(
        *(weeks or [_spaced(ef.empty_block("暂无轮换记录"))]),
        _spaced(honors),
        cc.footer(right, left=f"{cc.source_note(identity)} · 各轮换仅展示每组最高通关难度", lift=lift("footer")),
        header=cc.header(f"战争回响 · {season.name}", subtitle, server=identity.server_name, family=FAMILY, width=WIDTH, side=rating_badge(season),
                         watermark=WATERMARK),
        title="战争回响历史",
    )


# --- drawing ------------------------------------------------------------------------------------------------------


async def _render(document: PortableDocument, *, label: str) -> bytes:
    started = perf_counter()
    png = await ef.render(document, width=WIDTH, padding=PADDING, label=label)
    logger.debug(f"[endfield-war] {label} rendered in {perf_counter() - started:.2f}s")
    return png


async def draw_war_overview(identity: ChallengeIdentity, payload: WarEchoPayload) -> bytes:
    """当期赛季的当前轮换与荣誉记录；没有个人记录或没有可见赛季时出查询回执。"""
    if not payload.has_records:
        return await draw_challenge_empty(identity, "战争回响", query="暂无个人挑战记录")
    season = payload.current()
    if season is None:
        return await draw_challenge_empty(identity, "战争回响", query="暂无可见赛季")
    art = await cc.load_art(overview_urls(season))
    document = await asyncio.to_thread(overview_document, identity, payload, season, art)
    return await _render(document, label="war-overview")


async def draw_war_detail(identity: ChallengeIdentity, season: WarSeason, week: WarWeek, group: WarGroup,
                          dungeon: WarDungeon) -> bytes:
    """单关详情：同组三档记录、关卡档案与敌方情报。"""
    art = await cc.load_art(detail_urls(group, dungeon))
    document = await asyncio.to_thread(detail_document, identity, season, week, group, dungeon, art)
    return await _render(document, label="war-detail")


async def draw_war_history(identity: ChallengeIdentity, season: WarSeason, *, page: int, page_count: int,
                           achievements: Sequence[WarAchievement] = ()) -> bytes:
    """历史的一页（一个赛季）；这个赛季没有任何记录时出查询回执。"""
    if not history_has_records(season, achievements):
        return await draw_challenge_empty(identity, "战争回响", query="暂无历史赛季记录")
    art = await cc.load_art(history_urls((season,)))
    document = await asyncio.to_thread(history_document, identity, season, tuple(achievements), art, page=page,
                                       page_count=page_count)
    return await _render(document, label=f"war-history-{page}")


async def draw_war_history_pages(identity: ChallengeIdentity, seasons: Sequence[WarSeason], *,
                                 achievements: Sequence[WarAchievement] = ()) -> tuple[bytes, ...]:
    """全部历史页：素材一次取齐，各页并发出图，按页序返回。"""
    chunks = tuple(seasons)
    if not chunks:
        return ()
    honors = tuple(achievements)
    art = await cc.load_art(history_urls(chunks))
    count = len(chunks)

    def factory(index: int, season: WarSeason):
        async def run() -> bytes:
            if not history_has_records(season, honors):
                return await draw_challenge_empty(identity, "战争回响", query="暂无历史赛季记录")
            document = await asyncio.to_thread(history_document, identity, season, honors, art, page=index,
                                               page_count=count)
            return await _render(document, label=f"war-history-{index}")
        return run

    return await render_pages([factory(index, season) for index, season in enumerate(chunks, 1)])


__all__ = [
    "WIDTH",
    "best_cleared",
    "detail_document",
    "draw_war_detail",
    "draw_war_history",
    "draw_war_history_pages",
    "draw_war_overview",
    "history_document",
    "history_has_records",
    "overview_document",
]
