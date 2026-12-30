"""影拓丰碑卡（/ef 影拓、/ef 影拓 <关卡>、/ef 影拓 历史）：Afterglow 版，定稿
/home/otae/style_audit/out/restyle_C/monument/after_overview_w1600.png（总览）、after_detail_r2.png（单关详情）、
after_history_r2.png（历史）。

- 总览 1600 宽（定稿宽度；规范 §2 把 1920 列给丰碑，定稿评审选了 1600「纯奖章」版），表头按 1600 / 1280 = 1.25
  等比放大（§5），右侧只放当期主题奖章（已镀层用镀层图）。左栏主题海报 + 「通关进度」（大数字、百分比、强调色
  进度条、普通 / 苦难两行合计）；右栏「关卡记录」对照表（# | 关卡 | 普通 | 苦难，每档用时 + 四人配队，没过的
  档写「未通关」）与「历届主题」四列小卡（当期强调色左条 +「当期」标签，其余写两档合计）。
- 单关详情 1280 宽：表头右侧「最高通关记录」（最高已通关档的用时与日期）；左「本关双档记录」两张档位卡
  （苦难红左条，正在查看的档带「当前查看」标签），右「关卡档案」（描述、机制特性，本档独有的条目标红），
  下方通栏「敌方情报」。
- 历史 1280 宽：每页两个主题（沿用线上分页），每个主题一块面板：奖章、主题名（当期带标签）、周期、两档
  通关数；下面同一张对照表，每档多一行记录日期。页码按规范 §6 写在页脚右侧「1 / 2」（定稿把它画在表头
  右侧，用户定的是页脚）。
- 小标 SKLAND，水印 MONUMENT，强调色 #ffb300；苦难档身份色 --hard #d6453a。

头像、奖章、海报、敌人图经素材通道取回，在 Pillow 里烘焙后内联（``challenge_common``）。
注释里的 ``.xxx`` 是定稿的 CSS 类。
"""

from __future__ import annotations

import asyncio
import math
from collections.abc import Sequence
from functools import lru_cache
from time import perf_counter
from typing import Any

from afterglow_frame import PortableDocument
from afterglow_frame import builders as b
from loguru import logger

from otae_bot.infrastructure.rendering.pages import render_pages

from ..account.challenge.draw import (
    _best_cleared_html,
    _display_stage_name,
    _enemy_note,
    _feature_diff,
    _feature_entries,
    _monument_difficulty_label,
    _monument_stage_context,
)
from ..account.challenge.models import ChallengeIdentity, MonumentDungeon, MonumentGroup, MonumentPayload
from . import challenge_common as cc
from . import shell as ef
from .challenge_common import ChallengeArt, DetailLifts, SectionStyle, TierRecord, draw_challenge_empty, text

OVERVIEW_WIDTH = 1600
WIDTH = 1280
PADDING = 30
WATERMARK = "MONUMENT"
FAMILY = "monument"
ACCENT = cc.ACCENTS[FAMILY]
HARD = cc.HARD
#: ``.prog-pct``, ``.prog-track``.
PERCENT_INK = "#c88900"
TRACK = "#dce3e8"
#: ``.dur.is-empty``.
EMPTY_INK = "#c2c9d0"
#: ``.hist-card`` left bar of a past theme.
PAST_BAR = "#c9d1d7"
#: Feature entries shown on the detail card (the design shows up to 8).
FEATURE_LIMIT = 8
#: Themes per history page (production's paging).
PER_PAGE = 2


# --- glyph lifts (px, + raises), measured in context against the approved HTMLs in Chromium -----------------------

OVERVIEW_SECTION = SectionStyle(title=24, count=16)
DETAIL_SECTION = SectionStyle(title=23, count=15)
DETAIL_LIFTS = DetailLifts(duration=0.5, tag=0.5)


# --- data ---------------------------------------------------------------------------------------------------------


def medal_url(group: MonumentGroup) -> str:
    """The plated medal once plated, else the plain one; either when only one came back."""
    primary = group.medal_plated_icon_url if group.medal_plated else group.medal_icon_url
    return primary or group.medal_icon_url or group.medal_plated_icon_url


def tier_counts(group: MonumentGroup) -> tuple[int, int, int]:
    """(普通 cleared, 苦难 cleared, stages)."""
    normal = sum(1 for pair in group.stages if pair[0].passed)
    hard = sum(1 for pair in group.stages if len(pair) > 1 and pair[1].passed)
    return normal, hard, len(group.stages)


def tier_note(group: MonumentGroup, index: int) -> str:
    """``.tier-note``: 「最快 01:05 · 合计 08:02」 over the cleared stages with a time; 「暂无记录」."""
    times = [pair[index].record.pass_time for pair in group.stages
             if len(pair) > index and pair[index].passed and pair[index].record.pass_time > 0]
    if not times:
        return "暂无记录"
    return f"最快 {cc.clock(min(times))} · 合计 {cc.clock(sum(times))}"


def recommend(pair: Sequence[MonumentDungeon]) -> int:
    hard = pair[1].recommend_level if len(pair) > 1 else 0
    return hard or pair[0].recommend_level


def stage_name(pair: Sequence[MonumentDungeon]) -> str:
    return _display_stage_name(pair[0].name or (pair[1].name if len(pair) > 1 else ""))


def is_current(item: MonumentGroup, current: MonumentGroup | None) -> bool:
    return current is not None and ((bool(item.id) and item.id == current.id) or item.name == current.name)


def history_has_records(groups: Sequence[MonumentGroup]) -> bool:
    return any(item.passed or item.record.available for group in groups for item in group.dungeons)


def overview_urls(payload: MonumentPayload, group: MonumentGroup) -> list[str]:
    urls = [group.pic_url, medal_url(group)]
    for dungeon in group.dungeons:
        if dungeon.passed:
            urls.extend(member.avatar_url for member in dungeon.record.members[:4])
    return [url for url in urls if url]


def detail_urls(group: MonumentGroup, dungeon: MonumentDungeon) -> list[str]:
    if group.is_ladder:
        from . import monument_ladder

        return monument_ladder.detail_urls(dungeon)
    urls: list[str] = []
    for item in _monument_stage_context(group, dungeon)[0]:
        if item.passed:
            urls.extend(member.avatar_url for member in item.record.members[:4])
    urls.extend(enemy.image_url for enemy in dungeon.enemies[:6])
    return [url for url in urls if url]


def history_urls(groups: Sequence[MonumentGroup]) -> list[str]:
    urls: list[str] = []
    for group in groups:
        urls.append(medal_url(group))
        for dungeon in group.dungeons:
            if dungeon.passed:
                urls.extend(member.avatar_url for member in dungeon.record.members[:4])
    return [url for url in urls if url]


# --- shared table pieces ------------------------------------------------------------------------------------------


class Table:
    """Geometry of a 「# | 关卡 | 普通 | 苦难」 table (``.col-head`` / ``.stage-row``) on one card."""

    def __init__(self, *, width: float, index: float, name: float, gap: float, pad_x: float, cell_gap: float,
                 hard_pad: float, duration: float, avatar: float, avatar_gap: float, pip: float, blank: float,
                 blank_height: float, stacked: bool):
        self.width = width                  # the table's width (its padding included)
        self.index, self.name, self.gap, self.pad_x = index, name, gap, pad_x
        self.tier = (width - 2 * pad_x - index - name - 3 * gap) / 2
        self.cell_gap, self.hard_pad, self.duration = cell_gap, hard_pad, duration
        self.avatar, self.avatar_gap, self.pip = avatar, avatar_gap, pip
        self.blank, self.blank_height = blank, blank_height
        self.stacked = stacked              # history: the date under the duration


#: Overview (1600): ``grid-template-columns: 36px 168px 1fr 1fr; gap 12``, rows padded 14 / 10, 22px durations
#: in 72, 74px avatars 7 apart, the 未通关 slot 317 × 48.
OVERVIEW_TABLE = Table(width=1092, index=36, name=168, gap=12, pad_x=10, cell_gap=12, hard_pad=18, duration=72,
                       avatar=74, avatar_gap=7, pip=24, blank=317, blank_height=48, stacked=False)
#: History (1280): 36 / 156 / 1fr / 1fr, gap 14, rows padded 12 / 8; a 94 wide duration + date stack, 72px avatars,
#: the slot 309 × 46.
HISTORY_TABLE = Table(width=1172, index=36, name=156, gap=14, pad_x=8, cell_gap=14, hard_pad=18, duration=94,
                      avatar=72, avatar_gap=7, pip=23, blank=309, blank_height=46, stacked=True)


#: Card-side glyph lifts on top of ``shell.GLYPH_DROP`` (px, + raises), measured in context against the approved
#: HTMLs in Chromium with the same data (ink relative to its panel). Other cards measure these pairs differently,
#: so they stay local.
LIFTS: dict[str, float] = {
    "prog_hero": 3.5,        # .prog-hero: 「6 / 8」 56 + 28 (line height 1) and 「75%」 25 on one baseline
    "table_duration": -0.5,  # overview .dur 22/800 (line normal) beside its row's 21px name
    "hg_score": 2.0,         # .hg-score 36/800 (line height 1) with 「/8」 20/600
    "pill": 0.5,             # .cur-pill 14/800 at line height 1 in its 3 / 9 / 4 padding
}


def lift(name: str) -> float:
    return LIFTS.get(name, 0.0)


def _cell(dungeon: MonumentDungeon, table: Table, art: ChallengeArt, *, width: float, hard: bool, server: str = ""):
    """``.tier-cell``: the duration (and, in the history, the date under it) then the team; a tier not cleared is
    「--:--」 and a slot saying 未通关 (无记录返回 / 队伍未返回 when the API left the record or the team out)."""
    record = dungeon.record
    blank = ""
    if not dungeon.passed:
        blank = "未通关"
    elif not record.available:
        blank = "无记录返回"
    elif not record.members:
        blank = "队伍未返回"
    duration = cc.clock(record.pass_time) if dungeon.passed and record.available else ""
    size = 22
    # Only the overview's normal-height durations sit 0.5 lower in the design; the history's (1.05) do not.
    raise_by = 0 if table.stacked else lift("table_duration")
    if duration:
        figure = text(duration, size, weight=700, line=1.05 if table.stacked else None, wrap=False,
                      lift=raise_by)
    else:
        figure = _no_time(size, line=1.05 if table.stacked else None, lift_by=raise_by)
    if table.stacked and duration:
        stamp = record.record_ts or record.first_pass_ts
        figure = ef.column(figure, text(cc.day(stamp, server) or "--", 14, color="text3", wrap=False,
                                        lift=lift("table_date")), gap=2)
    lead = ef.column(figure, width=table.duration, shrink=0)
    room = width - (table.hard_pad + 1 if hard else 0) - table.duration - table.cell_gap
    if blank:
        slot = ef.row(text(blank, 15, weight=700, color="text3", wrap=False, letterSpacing=1.2,
                           lift=lift("table_blank")),
                      justify="center", width=min(table.blank, room), height=table.blank_height, radius=10,
                      background="block", shrink=0, padding=[0, 0, 1, 0])
    else:
        slot = cc.team_row(art, record.members, size=table.avatar, radius=10, pip=table.pip, gap=table.avatar_gap)
    style: dict[str, Any] = {"width": width, "shrink": 0, "minWidth": 0}
    if hard:
        style.update(padding=[0, 0, 0, table.hard_pad], border={"left": {"width": 1, "color": "lineSoft"}})
    return ef.row(lead, slot, gap=table.cell_gap, **style)


#: Chromium kerns the colon of 「--:--」 1.75 tighter on each side (``.dur.is-empty``); takumi does not kern.
COLON_KERN = -1.75


def _no_time(size: float, *, line: float | None, lift_by: float):
    """``.dur.is-empty``: 「--:--」 #c2c9d0 (600, so Bold), kerned like the design."""
    def part(content: str):
        return text(content, size, weight=700, color=EMPTY_INK, line=line, wrap=False, lift=lift_by)
    return ef.row(part("--"), part(":"), part("--"), gap=COLON_KERN, align="start")


def _table_head(table: Table, *, size: float, padding: Sequence[float], tier_pad: float):
    """``.col-head``: #, 关卡, 普通, 苦难 (in --hard) 800 --text-2 on the grid; a 2px --fill line under it."""
    def head(content: str, width: float, *, color: str = "text2", pad: float = 0):
        return ef.row(text(content, size, weight=700, color=color, wrap=False, lift=lift("table_head")),
                      width=width, shrink=0, padding=[0, 0, 0, pad])
    return ef.row(
        head("#", table.index), head("关卡", table.name), head("普通", table.tier, pad=tier_pad),
        head("苦难", table.tier, color=HARD, pad=table.hard_pad),
        gap=table.gap, padding=list(padding), border={"bottom": {"width": 2, "color": "fill"}},
    )


def _table_row(index: int, pair: Sequence[MonumentDungeon], table: Table, art: ChallengeArt, *,
               idx_size: float, name_size: float, name_gap: float, reco_prefix: str, pad_y: float,
               last: bool, height: float | None, server: str = ""):
    """``.stage-row``: the number 800 --text-3, the name 800 (ellipsis) over 「推荐…」 14/500 --text-3, then
    a cell per tier; a 1px --line-soft line under every row but the last, every second row --row-alt."""
    level = recommend(pair)
    name = ef.column(
        text(stage_name(pair), name_size, weight=700, max_lines=1, lift=lift("table_name")),
        text(f"{reco_prefix}{level}", 14, color="text3", wrap=False, lift=lift("table_reco")) if level else None,
        gap=name_gap, width=table.name, shrink=0, minWidth=0,
    )
    cells = [_cell(pair[0], table, art, width=table.tier, hard=False, server=server)]
    if len(pair) > 1:
        cells.append(_cell(pair[1], table, art, width=table.tier, hard=True, server=server))
    style: dict[str, Any] = {"padding": [pad_y, table.pad_x], "background": "rowAlt" if index % 2 == 0 else None}
    if not last:
        style["border"] = {"bottom": {"width": 1, "color": "lineSoft"}}
    if height is not None:
        # ``.stage-list .stage-row{flex:1}`` of a stretched list: every row the same height, its content centred.
        style.update(minHeight=height + (0 if last else 1), grow=1)
    return ef.row(
        ef.row(text(f"{index:02d}", idx_size, weight=700, color="text3", wrap=False, lift=lift("table_index")),
               width=table.index, shrink=0),
        name, *cells, gap=table.gap, **style,
    )


# --- overview -----------------------------------------------------------------------------------------------------

#: Left rail (``.left-rail``): 376 wide; the poster frame 496 high, 6 above and 4 below it.
RAIL = 376
POSTER_HEIGHT = 496
POSTER_ZOOM = 1.09
GRID_GAP = 20


@lru_cache(maxsize=8)
def _poster(content: bytes) -> str:
    """``.poster-frame img``: the poster contained in the 376 × 496 frame, ``scale(1.09)`` about its centre,
    clipped to the frame and to the panel's rounded top corners (the frame starts 6 below the panel's top)."""
    from PIL import Image, ImageChops

    k = ef.PIXEL_RATIO
    width, height = RAIL * k, POSTER_HEIGHT * k
    image = cc._open(content)
    scale = min(width / image.width, height / image.height) * POSTER_ZOOM
    resized = image.resize((max(1, round(image.width * scale)), max(1, round(image.height * scale))), Image.LANCZOS)
    canvas = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    canvas.paste(resized, (round((width - resized.width) / 2), round((height - resized.height) / 2)), resized)
    panel = cc._rounded_mask((width, height), 18 * k, offset=(0, -6 * k), box=(width, height + 12 * k))
    canvas.putalpha(ImageChops.multiply(canvas.getchannel("A"), panel))
    return cc._encode(canvas)


def _poster_node(art: ChallengeArt, url: str):
    content = art.get(url)
    src = None
    if content is not None:
        try:
            src = _poster(content)
        except cc._art_errors():
            logger.debug("[endfield-monument] poster skipped: {}", url, exc_info=True)
    frame: dict[str, Any] = {"width": RAIL, "height": POSTER_HEIGHT, "gap": 0, "shrink": 0}
    if src is None:
        # No art: an empty state (§6) in the frame, inset like the panel's other blocks.
        return b.stack(ef.row(text("主题图未返回", 17, color="text3", wrap=False), justify="center", grow=1,
                              background="block", radius=14), style={**frame, "padding": [18, 24]})
    return b.stack(b.image(src, alt="", fit="fill", style={"width": RAIL, "height": POSTER_HEIGHT}), style=frame)


def _progress(group: MonumentGroup):
    """``.prog-body``: 「通关进度」; the cleared count 56/800 with 「/ 8」 28/600 --text-3 4 after it on its
    baseline, the percentage 25/800 #c88900 on the right; a 12px accent bar (track #dce3e8, inset 1px line);
    two tier rows (--block, radius 10, 6px left bar --fill / --hard, padded 11 / 14 / 11 / 12): the tier
    16/800 (苦难 in --hard) and 「4/4」 20/800 10 apart on a baseline, the times 14/500 --text-2 on the right."""
    normal, hard, total = tier_counts(group)
    passed, slots = group.passed_stages, group.total_stages
    share = passed / slots if slots else 0.0
    percent = round(passed * 100 / slots) if slots else 0
    hero = ef.row(
        ef.row(cc.plain(str(passed), 56, weight=700, line=1, wrap=False),
               cc.plain(f"/ {slots}", 28, weight=700, color="text3", line=1, wrap=False),
               gap=4, align="baseline"),
        ef.spacer(),
        cc.plain(f"{percent}%", 25, weight=700, color=PERCENT_INK, wrap=False),
        # A baseline row: lifting a text would move its box, not its glyphs; the row moves instead.
        align="baseline", margin=cc.raised(lift("prog_hero")),
    )
    fill = share > 0 and b.stack(style={"width": f"{share * 100:.2f}%", "height": 12, "radius": 6,
                                        "background": ACCENT, "gap": 0})
    track = b.stack(fill or None, style={"height": 12, "radius": 6, "background": TRACK, "gap": 0,
                                         "shadow": "inset 0 0 0 1px rgba(23,27,31,0.05)"})

    def tier(label: str, count: int, note: str, color: str):
        return ef.row(
            ef.row(cc.plain(label, 16, weight=700, color="text" if color == "fill" else color, wrap=False),
                   cc.plain(f"{count}/{total}", 20, weight=700, wrap=False),
                   gap=10, align="baseline", margin=cc.raised(lift("tier_left"))),
            ef.spacer(),
            text(note, 14, color="text2", wrap=False, lift=lift("tier_note")),
            gap=8, padding=[11, 14, 11, 12], radius=10, background="block",
            border={"left": {"width": 6, "color": color}},
        )

    return ef.column(
        cc.section_head("通关进度", None, OVERVIEW_SECTION),
        hero,
        track,
        ef.column(tier("普通", normal, tier_note(group, 0), "fill"), tier("苦难", hard, tier_note(group, 1), HARD),
                  gap=9, margin=[2, 0, 0, 0]),
        gap=12, padding=[18, 24, 22, 24], border={"top": {"width": 1, "color": "lineSoft"}}, grow=1,
        justify="center",
    )


def _history_card(item: MonumentGroup, current: bool, width: float):
    """``.hist-card``: --block, radius 12, padded 14 / 16, a 6px left bar (#c9d1d7; the accent for the current
    theme); the name 19/800 with 「当期」 (accent pill) or 「x/y」 15/700 --text-3 on the right; 8 below,
    「普通 4/4」「苦难 2/4」 15/600 --text-2 with the counts 800 --text 3 after, 14 apart (苦难 in --hard)."""
    normal, hard, total = tier_counts(item)
    right = (cc.pill("当期", background=ACCENT, lift=lift("pill")) if current
             else text(f"{normal + hard}/{total * 2}", 15, weight=700, color="text3", wrap=False,
                       lift=lift("hist_sum")))

    def tally(label: str, count: int, color: str):
        # 「普通 」 then ``<b>`` 3 after the space (4.05 at 15px): one baseline row.
        return ef.row(cc.plain(label, 15, weight=700, color=color, wrap=False),
                      cc.plain(f"{count}/{total}", 15, weight=700, color="text" if color == "text2" else color,
                               wrap=False),
                      gap=7.05, align="baseline")

    return b.stack(
        ef.row(text(item.name or "未命名主题", 19, weight=700, max_lines=1, shrink=1, minWidth=0,
                    lift=lift("hist_name")),
               ef.spacer(), right, gap=8),
        ef.row(tally("普通", normal, "text2"), tally("苦难", hard, HARD), gap=14, align="baseline",
               margin=cc.raised(lift("hist_tally") + ef.GLYPH_DROP.get((15, None), 0))),
        style={"padding": [14, 16], "radius": 12, "background": "block", "gap": 8, "width": width, "shrink": 0,
               "minWidth": 0, "border": {"left": {"width": 6, "color": ACCENT if current else PAST_BAR}}},
    )


def _rail_height() -> float:
    """The left rail's natural height (poster box 506 + progress body 276), the stretch target of the right
    column."""
    return 6 + POSTER_HEIGHT + 4 + 276


def overview_document(identity: ChallengeIdentity, payload: MonumentPayload, group: MonumentGroup,
                      art: ChallengeArt) -> PortableDocument:
    table = OVERVIEW_TABLE
    current = group
    stages = list(group.stages)
    groups = list(payload.groups)
    hist_rows = max(1, math.ceil(len(groups) / 4))
    hist_height = 20 + 28 + 12 + hist_rows * 77 + (hist_rows - 1) * 12 + 22
    ladder = None
    if group.is_ladder:
        from . import monument_ladder as ladder
    natural_rows = len(stages) * 102 - (1 if stages else 0)
    fixed = 24 + 28 + 8 + 41 + 8 + 16
    # ``.stage-row{flex:1}``: when the rail is taller the rows share its height evenly (equal heights even when
    # a row's own content is shorter); otherwise each row keeps its own height.
    stretched = stages and natural_rows + fixed + GRID_GAP + hist_height < _rail_height()
    row_height = 74 + 28 if stretched else None

    rows = [_table_row(index, pair, table, art, server=identity.server_name, idx_size=20, name_size=21, name_gap=4, reco_prefix="推荐等级 ",
                       pad_y=14, last=index == len(stages), height=row_height)
            for index, pair in enumerate(stages, 1)]
    stage_list = ef.column(*rows, grow=1) if rows else ef.empty_block("这个主题还没有关卡")

    if ladder is not None:
        stages_panel = ladder.stages_panel(group, art)
    else:
        stages_panel = b.stack(
            cc.section_head("关卡记录", f"{len(stages)} 关 · {group.total_stages} 档", OVERVIEW_SECTION),
            _table_head(table, size=16, padding=[10, 10], tier_pad=2),
            stage_list,
            style={"background": "panel", "radius": 18, "shadow": "panel", "padding": [24, 26, 16, 26], "gap": 8,
                   "grow": 1},
        )
    card_width = (table.width - 3 * 12) / 4

    def history_card(item: MonumentGroup):
        if item.is_ladder:
            from . import monument_ladder

            return monument_ladder.history_card(item, is_current(item, current), card_width)
        return _history_card(item, is_current(item, current), card_width)

    cards = [history_card(item) for item in groups]
    hist_panel = b.stack(
        cc.section_head("历届主题", f"{len(groups)} 期", OVERVIEW_SECTION),
        ef.column(*(ef.row(*cards[start:start + 4], gap=12, align="stretch") for start in range(0, len(cards), 4)),
                  gap=12),
        style={"background": "panel", "radius": 18, "shadow": "panel", "padding": [20, 26, 22, 26], "gap": 12},
    )
    rail = b.stack(
        b.stack(_poster_node(art, group.pic_url), style={"padding": [6, 0, 4, 0], "gap": 0}),
        ladder.progress(group) if ladder is not None else _progress(group),
        style={"background": "panel", "radius": 18, "shadow": "panel", "gap": 0, "width": RAIL, "shrink": 0},
    )
    body = ef.row(rail, ef.column(stages_panel, hist_panel, gap=GRID_GAP, grow=1, minWidth=0),
                  gap=GRID_GAP, align="stretch", margin=[cc.PAGE_GAP - 16, 0, 0, 0])

    medal = cc.shadowed_image(art, medal_url(group), size=112, dy=8, blur=18, alpha=0.48)
    subtitle = " · ".join([group.activity_name or "常驻挑战", cc.period_days(group.start_ts, group.end_ts, identity.server_name),
                           "活动中" if group.is_active else "历史主题", *cc.identity_parts(identity)])
    return ef.page(
        body,
        cc.footer(cc.updated_text(identity), left=cc.source_note(identity), lift=lift("footer")),
        header=cc.header(f"影拓丰碑 · {group.name}", subtitle, server=identity.server_name, family=FAMILY, width=OVERVIEW_WIDTH, side=medal,
                         watermark=WATERMARK),
        title="影拓丰碑",
    )


# --- detail -------------------------------------------------------------------------------------------------------


def _tier_record(dungeon: MonumentDungeon, current: bool, server: str = "") -> TierRecord:
    record = dungeon.record
    hard = dungeon.difficulty == "hard"
    if not dungeon.passed:
        duration, missing = "未通关", True
    elif record.pass_time > 0:
        duration, missing = cc.clock(record.pass_time), False
    else:
        duration, missing = "用时未返回", True
    stamp = record.record_ts or record.first_pass_ts
    members = tuple(record.members[:4]) if dungeon.passed else ()
    return TierRecord(
        label=_monument_difficulty_label(dungeon.difficulty),
        color=HARD if hard else "text",
        bar=HARD if hard else "fill",
        recommend=f"推荐 Lv.{dungeon.recommend_level}" if dungeon.recommend_level else "",
        duration=duration,
        missing=missing,
        when=(cc.day(stamp, server) if dungeon.passed and stamp else "") or "暂无记录",
        members=members,
        empty_note="暂无通关配队记录",
        current=current,
        tag_color=ACCENT,
    )


def detail_document(identity: ChallengeIdentity, group: MonumentGroup, dungeon: MonumentDungeon,
                    art: ChallengeArt) -> PortableDocument:
    if group.is_ladder:
        from . import monument_ladder

        return monument_ladder.detail_document(identity, group, dungeon, art)
    pair, position, total = _monument_stage_context(group, dungeon)
    label = _monument_difficulty_label(dungeon.difficulty)
    figure, note = _best_cleared_html(pair, ("hard", "normal"), _monument_difficulty_label)
    lifts = DETAIL_LIFTS
    cards = []
    for item in pair:
        viewed = item is dungeon or (bool(item.id) and item.id == dungeon.id) or item.name == dungeon.name
        cards.append(cc.tier_card(_tier_record(item, viewed, identity.server_name), art, lifts))
    duo = b.stack(
        cc.section_head("本关双档记录", f"主题进度 {group.passed_stages}/{group.total_stages}", DETAIL_SECTION),
        ef.column(*cards, gap=14, grow=1, justify="center"),
        ef.row(text(f"周期 {cc.period_days(group.start_ts, group.end_ts, identity.server_name)}", 14, color="text3", wrap=False,
                    lift=lifts.foot),
               ef.spacer(),
               text("活动中" if group.is_active else "历史主题", 14, color="text3", wrap=False, lift=lifts.foot),
               padding=[12, 0, 0, 0], border={"top": {"width": 1, "color": "lineSoft"}}),
        style={"background": "panel", "radius": 18, "shadow": "panel", "padding": [22, 24], "gap": 14,
               "width": 468, "shrink": 0, "justify": "between"},
    )
    entries = _feature_entries(dungeon.feature, limit=FEATURE_LIMIT)
    diff = _feature_diff(dungeon, pair)
    intel = cc.intel_panel(count=f"{label}模式", description=_plain_desc(dungeon.desc), entries=entries,
                           diff=diff, diff_label=label, section=DETAIL_SECTION, lifts=lifts, grow=1, minWidth=0)
    enemies = cc.enemy_panel(dungeon.enemies, art, note=lambda enemy: _enemy_note(enemy, limit=76),
                             section=DETAIL_SECTION, lifts=lifts, width=WIDTH - 2 * PADDING)
    side = cc.record_side("最高通关记录", figure, note, note_color=ACCENT,
                          lifts=(lift("side_label"), lift("side_figure"), lift("side_note")))
    subtitle = " · ".join([
        group.name or "未命名主题",
        *([f"第 {position:02d}/{total:02d} 关"] if position else []),
        f"{label}难度",
        *cc.identity_parts(identity),
    ])
    return ef.page(
        ef.row(duo, intel, gap=GRID_GAP, align="stretch", margin=[cc.PAGE_GAP - 16, 0, 0, 0]),
        b.stack(enemies, style={"margin": [cc.PAGE_GAP - 16, 0, 0, 0], "gap": 0}),
        cc.footer(cc.updated_text(identity), left=cc.source_note(identity), lift=lift("footer")),
        header=cc.header(f"影拓丰碑 · {_display_stage_name(dungeon.name)}", subtitle, server=identity.server_name, family=FAMILY, width=WIDTH,
                         side=side, watermark=WATERMARK),
        title="影拓丰碑",
    )


def _plain_desc(value: str) -> str:
    from ..account.challenge.parsing import _plain

    return _plain(value)[:420]


# --- history ------------------------------------------------------------------------------------------------------


def _history_group(group: MonumentGroup, art: ChallengeArt, server: str):
    """``.hist-group``: padded 22 / 24 / 12, 10 between its parts. ``.hg-head``: the 62px medal (drop shadow),
    14, the name 25/800 with 「当期」, 4 above the period 15/500 --text-3; 「6/8」 36/800 with 「/8」 20/600
    --text-3 on the right; 12 below it a 1px --line-soft line. Then the table."""
    table = HISTORY_TABLE
    cleared, slots = group.passed_stages, group.total_stages
    medal = cc.shadowed_image(art, medal_url(group), size=62, dy=3, blur=6, alpha=0.20, color=(23, 27, 31))
    title = ef.row(text(group.name or "未命名主题", 25, weight=700, max_lines=1, shrink=1, minWidth=0,
                        lift=lift("hg_name")),
                   group.is_active and cc.pill("当期", background=ACCENT, lift=lift("pill")), gap=10)
    left = ef.row(medal, ef.column(title, text(cc.period_days(group.start_ts, group.end_ts, server), 15, color="text3",
                                               wrap=False, lift=lift("hg_period")), gap=4, minWidth=0, shrink=1),
                  gap=14, shrink=1, minWidth=0)
    score = ef.row(cc.plain(str(cleared), 36, weight=700, line=1, wrap=False),
                   cc.plain(f"/{slots}", 20, weight=700, color="text3", line=1, wrap=False, margin=[0, 0, 0, 2]),
                   align="baseline", margin=cc.raised(lift("hg_score")), shrink=0)
    head = ef.row(left, ef.spacer(), score, gap=18, padding=[0, 0, 12, 0],
                  border={"bottom": {"width": 1, "color": "lineSoft"}})
    stages = list(group.stages)
    rows = [_table_row(index, pair, table, art, server=server, idx_size=19, name_size=19, name_gap=3, reco_prefix="推荐 Lv.",
                       pad_y=12, last=index == len(stages), height=None)
            for index, pair in enumerate(stages, 1)]
    if group.is_ladder:
        from . import monument_ladder

        return b.stack(head, monument_ladder.history_body(group, art), style={
            "background": "panel", "radius": 18, "shadow": "panel", "padding": [22, 24, 12, 24], "gap": 10})
    return b.stack(
        head,
        _table_head(table, size=15, padding=[6, 8, 9, 8], tier_pad=0),
        ef.column(*rows) if rows else ef.empty_block("这个主题还没有关卡"),
        style={"background": "panel", "radius": 18, "shadow": "panel", "padding": [22, 24, 12, 24], "gap": 10},
    )


def history_document(identity: ChallengeIdentity, groups: Sequence[MonumentGroup], art: ChallengeArt, *,
                     page: int, page_count: int) -> PortableDocument:
    subtitle = " · ".join([*cc.identity_parts(identity), f"本页 {len(groups)} 个主题"])
    right = cc.updated_text(identity) + (f" · {page} / {page_count}" if page_count > 1 else "")
    return ef.page(
        ef.column(*(_history_group(group, art, identity.server_name) for group in groups), gap=GRID_GAP,
                  margin=[cc.PAGE_GAP - 16, 0, 0, 0]),
        cc.footer(right, left=cc.source_note(identity), lift=lift("footer")),
        header=cc.header("影拓丰碑 · 历史", subtitle, server=identity.server_name, family=FAMILY, width=WIDTH, watermark=WATERMARK),
        title="影拓丰碑历史",
    )


# --- drawing ------------------------------------------------------------------------------------------------------


async def _render(document: PortableDocument, *, width: int, label: str) -> bytes:
    started = perf_counter()
    png = await ef.render(document, width=width, padding=PADDING, label=label)
    logger.debug(f"[endfield-monument] {label} rendered in {perf_counter() - started:.2f}s")
    return png


async def draw_monument_overview(identity: ChallengeIdentity, payload: MonumentPayload) -> bytes:
    """当期主题总览；没有个人记录或没有可见主题时出查询回执。"""
    if not payload.has_records:
        return await draw_challenge_empty(identity, "影拓丰碑", query="暂无个人挑战记录")
    group = payload.current()
    if group is None:
        return await draw_challenge_empty(identity, "影拓丰碑", query="暂无可见主题")
    art = await cc.load_art(overview_urls(payload, group))
    document = await asyncio.to_thread(overview_document, identity, payload, group, art)
    return await _render(document, width=OVERVIEW_WIDTH, label="monument-overview")


async def draw_monument_detail(identity: ChallengeIdentity, group: MonumentGroup, dungeon: MonumentDungeon) -> bytes:
    """单关详情：同关两档记录、关卡档案与敌方情报。"""
    art = await cc.load_art(detail_urls(group, dungeon))
    document = await asyncio.to_thread(detail_document, identity, group, dungeon, art)
    return await _render(document, width=WIDTH, label="monument-detail")


async def draw_monument_history(identity: ChallengeIdentity, groups: Sequence[MonumentGroup], *, page: int,
                                page_count: int) -> bytes:
    """历史的一页（每页两个主题）；这一页没有任何记录时出查询回执。"""
    if not history_has_records(groups):
        return await draw_challenge_empty(identity, "影拓丰碑", query="暂无历史主题记录")
    art = await cc.load_art(history_urls(groups))
    document = await asyncio.to_thread(history_document, identity, tuple(groups), art, page=page,
                                       page_count=page_count)
    return await _render(document, width=WIDTH, label=f"monument-history-{page}")


async def draw_monument_history_pages(identity: ChallengeIdentity,
                                      pages: Sequence[Sequence[MonumentGroup]]) -> tuple[bytes, ...]:
    """全部历史页：素材一次取齐，各页并发出图，按页序返回。"""
    chunks = tuple(tuple(groups) for groups in pages)
    if not chunks:
        return ()
    art = await cc.load_art(history_urls(tuple(group for groups in chunks for group in groups)))
    count = len(chunks)

    def factory(index: int, groups: tuple[MonumentGroup, ...]):
        async def run() -> bytes:
            if not history_has_records(groups):
                return await draw_challenge_empty(identity, "影拓丰碑", query="暂无历史主题记录")
            document = await asyncio.to_thread(history_document, identity, groups, art, page=index,
                                               page_count=count)
            return await _render(document, width=WIDTH, label=f"monument-history-{index}")
        return run

    return await render_pages([factory(index, groups) for index, groups in enumerate(chunks, 1)])


__all__ = [
    "OVERVIEW_WIDTH",
    "PER_PAGE",
    "WIDTH",
    "detail_document",
    "draw_monument_detail",
    "draw_monument_history",
    "draw_monument_history_pages",
    "draw_monument_overview",
    "history_document",
    "history_has_records",
    "overview_document",
]
