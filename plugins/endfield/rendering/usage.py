"""关卡使用率卡（/ef 影拓 使用率、/ef 回响 使用率）：Afterglow 版，定稿 /home/otae/style_audit/out/restyle_B/usage_prod/
stage_r4.png（单关卡）、history_r4.png（历史总使用率）、ov_m4.png（当期总览，关少）与 ov_m6 / ov_w9_fix（关多）。

- 单关卡与历史总使用率是排行（规范 §6a 单栏）：统计块；「干员使用率」前 8 名一行一名（名次前三金 / 银 / 铜大字，
  头像、名字、星级彩色标签与职业，深灰条（第一名强调色），百分比（前三大一号），人数或次数），其余折成一行
  「其余 N 名干员各 ≤ X 人」；另一块面板「常用队伍」前 3 支（第一支整行浅强调底）。
- 当期总览是「干员 × 关卡」对照表（§6a 对照表代替重复格子）：按各关平均使用率取前 8 名干员，每格百分比与细条，
  每关使用率最高的那格浅强调底。关卡不超过 5 个时卡宽 1080，表头关名下写「样本 N · 覆盖 x%」，不超过 4 个时
  格内另写人数；6 个起卡宽 1600，格内只留百分比，表头只写样本数。样本太少的关卡不进表，页脚写明隐藏了几关。
  关卡不超过 2 个（service.OVERVIEW_TEAM_MAX_STAGES）时表下每关一块面板，以关名为小节，列前 3 支常用队伍
  （与单关卡卡同一种队伍行），上下排列。
- 表头按卡宽相对 1280 等比缩放（§5，1080 宽时缩小）；小标 SKLAND、水印 USAGE，右上「全局统计 / 群内统计 /
  个人统计」描边标签。强调色影拓丰碑 #ffb300，战争回响 #2c63a8（表头底线提亮成 #3d7fd1，§5）。
- 表头下一条状态行：「最佳记录口径 | 最新记录 11-18 10:33 | 快照 11-19 15:00」。页脚左「数据来源 森空岛 · 国服」，
  多页时右侧页码「1 / 2」。

头像经素材通道取回，在 Pillow 里缩到显示尺寸后内联（放线程里跑）；取不到的写名字首字。
注释里的 ``.xxx`` 是定稿的 CSS 类。
"""

from __future__ import annotations

import asyncio
import math
import time
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

from afterglow_frame import PortableDocument
from afterglow_frame import builders as b
from loguru import logger

from otae_bot.infrastructure.rendering.afterglow import sniff_image_type, svg_uri
from otae_bot.infrastructure.rendering.pages import render_pages

from ..account.i18n import REGION_LABELS
from ..usage.models import (
    FAMILY_WAR_ECHO,
    UsageHistoryReport,
    UsageOperator,
    UsageOverviewReport,
    UsageStageReport,
    UsageStageSummary,
    UsageTeam,
)
from . import shell as ef
from .account_detail import RARITY_COLORS, cover_src

#: Card widths: the rankings and an overview of up to ``NARROW_MAX_STAGES`` stages are 1080 wide, more stages 1600.
WIDTH = 1080
WIDE = 1600
PADDING = 30
#: A large card (dozens of operator avatars, the overview paginated): rendered and its images baked at 1.5x.
PIXEL_RATIO = ef.LARGE_PIXEL_RATIO
NARROW_MAX_STAGES = 5
#: Stages on one overview page; more go on further pages with the same operators.
MAX_STAGES_PER_PAGE = 9
#: ``.x-sect`` margin-bottom, and its margin-top after the stat block.
SECTION_GAP = 18
SECTION_TOP = 24
#: Ranking rows and teams shown.
RANK_LIMIT = 8
TEAM_LIMIT = 3
#: The insufficient stage card lists this many of the records there are.
RECORD_LIMIT = 5
#: Rows of the overview table.
MATRIX_ROWS = 8
#: Fewer samples than this and a stage card or the history shows no ranking (service.MIN_SAMPLE_COUNT).
MIN_SAMPLES = 3
#: The overview hides a stage with fewer samples than half the best stage's, at most ``HIDE_BELOW`` (the design's
#: generator hid stages under 20 of a global pool of ~450) and at least ``MIN_SAMPLES``; a personal overview
#: shows every stage with a record.
HIDE_BELOW = 20

SCOPE_LABELS = {"global": "全局统计", "group": "群内统计"}

# --- colours ------------------------------------------------------------------------------------------------------

#: ``.u-row .x-bar`` track and fill, ``.mt-bar``.
TRACK = "#dce3e8"
FILL = "#4a5157"
#: §6a 名次强调: gold / silver / bronze.
MEDALS = ("#d9930a", "#8e9aa4", "#b0764a")
#: Card-side glyph shifts on top of shell.GLYPH_DROP (px, + raises), measured in context against the approved
#: HTMLs in Chromium (ink relative to its panel, same data). Other cards measure these pairs differently, so they
#: stay local.
STRUT_LIFT = -1.5       # .mt-col span: 14px inline in a 16px block line (19px box)
COUNT_LIFT = -1.0       # .x-sect small 17px
NAME_LIFT = -1.0        # .u-id b 24/800
RATE_LIFT = {36: -0.5, 30: -1.0}  # .u-rate 36/800 (top three), 30/800
RANK_LIFT = 0.5         # .u-rank 20/800 (from the fourth on)
DETAIL_LIFT = -0.5      # .u-tmeta span 14px
CELL_LIFT = -0.5        # .mt-v: 22/800 and its 14px count on one baseline; .mt-rank 22/800
#: ``box-shadow: inset 0 0 0 1px var(--frame-line)``.
FRAME_LINE = "inset 0 0 0 1px rgba(23,27,31,0.08)"


@dataclass(frozen=True, slots=True)
class Palette:
    """The card's accent family (§3): the line under the header, the status dot and the bar of the first row, the
    lead cell of the table, the first team's row."""

    accent: str
    head_line: str
    cell: str
    cell_text: str
    team: str


#: 影拓丰碑 as in the designs (``--accent:#ffb300``, ``.mt-cell.hl``, ``.u-team.hl``). 战争回响: the bar and the cell
#: as ov_w9_fix (#2c63a8, its 12 % tint), the header line the brighter #3d7fd1 (§5); the first team's row, which
#: no design shows for 回响, the same blue at about the amber's strength on white.
PALETTES = {
    "monument": Palette("#ffb300", "#ffb300", "rgba(255,179,0,0.14)", "#b67a00", "#fff6e0"),
    FAMILY_WAR_ECHO: Palette("#2c63a8", "#3d7fd1", "rgba(44,99,168,0.12)", "#2c63a8", "#eaf0f7"),
}


def palette(family: str) -> Palette:
    return PALETTES.get(family, PALETTES["monument"])


# --- formatting ---------------------------------------------------------------------------------------------------


def percent(rate: float | None) -> str:
    if rate is None:
        return "--"
    return f"{max(0.0, min(1.0, float(rate))) * 100:.0f}%"


def share(rate: float | None) -> float:
    return 0.0 if rate is None else max(0.0, min(1.0, float(rate)))


def clock(stamp: int, *, now: int | None = None) -> str:
    """``11-18 10:33``; the year in front when it is not this year (§7). Empty for a missing time."""
    seconds = int(stamp or 0)
    if seconds <= 0:
        return ""
    local = time.localtime(seconds)
    current = time.localtime(int(now if now is not None else time.time()))
    return time.strftime("%m-%d %H:%M" if local.tm_year == current.tm_year else "%Y-%m-%d %H:%M", local)


def pass_time(seconds: int) -> str:
    total = int(seconds or 0)
    if total <= 0:
        return ""
    minutes, rest = divmod(total, 60)
    return f"{minutes}:{rest:02d}"


def scope_label(scope: str, subject: str) -> str:
    """The header tag: the subject (个人统计) first, else the scope."""
    subject = str(subject or "").strip()
    return subject or SCOPE_LABELS.get(scope, scope or "群内统计")


def footer_left(regions: Sequence[str], note: str = "") -> str:
    """数据来源 and the servers of the roles counted; the scope is the header tag's."""
    labels = [REGION_LABELS.get(region, region) for region in dict.fromkeys(regions)]
    parts = [f"数据来源 {ef.community_source(*labels)}"]
    if labels:
        parts.append(" / ".join(labels))
    if note:
        parts.append(note)
    return " · ".join(parts)


def stage_subtitle(report: UsageStageReport) -> str:
    location = " / ".join(part for part in (report.scope_name, report.stage_name) if part)
    return " · ".join(part for part in (location, report.difficulty_label, report.activity_name) if part)


def overview_subtitle(report: UsageOverviewReport) -> str:
    return " · ".join(part for part in (report.scope_name, report.activity_name, report.difficulty_label) if part)


def history_subtitle(report: UsageHistoryReport) -> str:
    periods = f"{report.period_count} 期" if report.period_count else "全部期次"
    return " · ".join(part for part in (report.difficulty_label, periods) if part)


def coverage(sample_count: int, bound: int, given: float | None = None) -> str:
    if given is not None:
        return percent(given)
    return percent(min(1.0, sample_count / bound)) if bound > 0 else "--"


def is_personal(subject: str) -> bool:
    return bool(str(subject or "").strip())


# --- the overview table -------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class MatrixPlan:
    """What the overview shows: the stages (columns), the operators (rows), each stage's lead, how many stages were
    hidden for too few samples and how many operators are left out."""

    stages: tuple[UsageStageSummary, ...]
    operators: tuple[UsageOperator, ...]
    leads: dict[str, str]
    hidden: int
    threshold: int
    rest: int


def stage_operators(stage: UsageStageSummary) -> tuple[UsageOperator, ...]:
    return stage.operators or stage.leads


def hide_threshold(stages: Sequence[UsageStageSummary], personal: bool) -> int:
    """Fewest samples a stage needs to get a column (see ``HIDE_BELOW``)."""
    if personal:
        return 1
    best = max((stage.sample_count for stage in stages), default=0)
    return max(MIN_SAMPLES, min(HIDE_BELOW, math.ceil(best / 2)))


def matrix_plan(report: UsageOverviewReport) -> MatrixPlan:
    threshold = hide_threshold(report.stages, is_personal(report.subject_label))
    shown = tuple(stage for stage in report.stages
                  if stage.sample_count >= threshold and stage_operators(stage))
    hidden = sum(1 for stage in report.stages if stage.sample_count < threshold)
    seen: dict[str, UsageOperator] = {}
    totals: dict[str, float] = {}
    used: dict[str, int] = {}
    for stage in shown:
        for operator in stage_operators(stage):
            seen.setdefault(operator.operator_key, operator)
            totals[operator.operator_key] = totals.get(operator.operator_key, 0.0) + share(operator.usage_rate)
            used[operator.operator_key] = used.get(operator.operator_key, 0) + operator.used_count
    # Mean usage over the shown stages (a stage without the operator counts 0); ties by total uses, then name.
    order = sorted(seen, key=lambda key: (-totals[key], -used[key], seen[key].name, key))
    leads: dict[str, str] = {}
    for stage in shown:
        operators = stage_operators(stage)
        if operators:
            top = max(operators, key=lambda item: share(item.usage_rate))
            leads[stage.stage_id or stage.stage_name] = top.operator_key
    rows = tuple(seen[key] for key in order[:MATRIX_ROWS])
    return MatrixPlan(shown, rows, leads, hidden, threshold, max(0, len(order) - len(rows)))


def matrix_width(count: int) -> int:
    return WIDE if count > NARROW_MAX_STAGES else WIDTH


# --- images -------------------------------------------------------------------------------------------------------


@dataclass(slots=True)
class UsageArt:
    """Operator avatars as data URIs, keyed by their URL."""

    avatars: dict[str, str] = field(default_factory=dict)


def stage_urls(report: UsageStageReport) -> list[str]:
    if report.insufficient:
        operators: Sequence[UsageOperator] = ()
        teams = report.teams[:RECORD_LIMIT]
    else:
        operators, teams = report.operators[:RANK_LIMIT], report.teams[:TEAM_LIMIT]
    return _urls(operators, teams)


def history_urls(report: UsageHistoryReport) -> list[str]:
    if history_insufficient(report):
        return []
    return _urls(report.operators[:RANK_LIMIT], report.teams[:TEAM_LIMIT])


def overview_urls(report: UsageOverviewReport) -> list[str]:
    plan = matrix_plan(report)
    return _urls(plan.operators, [team for stage in plan.stages for team in stage.teams[:TEAM_LIMIT]])


def overview_avatar_size(report: UsageOverviewReport) -> int:
    """The team rows' 56px frames when the overview lists teams, else the table's 44px."""
    return 56 if any(stage.teams for stage in matrix_plan(report).stages) else 44


def _urls(operators: Sequence[UsageOperator], teams: Sequence[UsageTeam]) -> list[str]:
    urls = [operator.avatar_url for operator in operators]
    urls += [member.avatar_url for team in teams for member in team.members[:4]]
    return list(dict.fromkeys(url for url in urls if url))


def prepare_art(contents: dict[str, bytes], size: int) -> UsageArt:
    """Avatar bytes by URL → ``size`` px covers at ``PIXEL_RATIO`` (Pillow work: run it off the event loop). A
    missing or unreadable image leaves the initial in its frame."""
    art = UsageArt()
    for url, content in contents.items():
        if not content or sniff_image_type(content) in (None, "image/svg+xml"):
            continue
        try:
            art.avatars[url] = cover_src(content, size, PIXEL_RATIO)
        except (OSError, ValueError) as error:  # Pillow: truncated or unreadable image
            logger.debug(f"[endfield] usage avatar skipped: {error}")
    return art


# --- shared pieces ------------------------------------------------------------------------------------------------


def _raised(by: float, top: float = 0, right: float = 0, bottom: float = 0, left: float = 0) -> list[float]:
    """A margin that moves a text's glyphs up by ``by`` and keeps its box where it was."""
    return [top - by, right, bottom + by, left]


def _fade_line():
    return b.stack(style={"grow": 1, "height": 1, "background": "transparent", "gap": 0},
                   background=[b.gradient_layer(["#e1e6ea", "rgba(225,230,234,0)"], angle=90)])


def _section(title: str, count: str | None = None, *, top: float = 0):
    """``.x-sect``: 28/800, 16, a fading hairline, 16, an optional 17px --text-3 count; 18 below."""
    return ef.row(ef.text(title, 28, weight=700, wrap=False), _fade_line(),
                  ef.text(count, 17, color="text3", wrap=False, margin=_raised(COUNT_LIFT)) if count else None,
                  gap=16, margin=[top, 0, SECTION_GAP, 0])


def _status(report_ts: int, snapshot_ts: int, colors: Palette):
    """``.x-status``: white, radius 10, panel shadow, 12 / 20 padding; a 9px accent dot, then 17px --text-2 parts
    10 apart, the times 700 --text, a --line 「|」 between."""
    dot = b.stack(style={"width": 9, "height": 9, "radius": 4.5, "background": colors.accent, "gap": 0,
                         "shrink": 0})
    parts: list[Any] = [ef.text("最佳记录口径", 17, color="text2", wrap=False)]
    for caption, stamp in (("最新记录", report_ts), ("快照", snapshot_ts)):
        value = clock(stamp)
        if not value:
            continue
        parts.append(ef.text("|", 17, color="line", wrap=False))
        parts.append(b.text(spans=[f"{caption} ", b.span(value, color="text", font_weight=700)],
                            style=ef.lifted(17, None, {"fontSize": 17, "fontWeight": 400, "color": "text2",
                                                       "lineHeight": ef.lh(17), "wrap": False})))
    return ef.row(dot, *parts, gap=10, padding=[12, 20], radius=10, background="panel", shadow="panel")


def _stats(items: Sequence[tuple[str, str, str]]):
    """``.x-stats``: four equal cells on --block, 1px --line between; the label 16/600 --text-2, 6 under it the value
    42/700 (line 1.05) with an optional 「/ N」 26px --text-3 4 after it on its baseline; padded 18 / 22."""
    cells: list[Any] = []
    for index, (caption, value, small) in enumerate(items):
        if index:
            cells.append(ef.vline())
        number = ef.text(value, 42, weight=700, line=1.05, wrap=False)
        if small:
            # Chrome sets the inline 「/ N」 in the value's line, its 30px box 12 below the line's top.
            number = ef.row(number, ef.text(small, 26, color="text3", wrap=False, margin=[12, 0, 0, 0]),
                            gap=4, align="start")
        cells.append(ef.column(
            ef.text(caption, 16, weight=700, color="text2"),
            ef.column(number, margin=[6, 0, 0, 0]),
            width=0, grow=1, minWidth=0, padding=[18, 22],
        ))
    return ef.row(*cells, align="stretch", background="block", radius=14)


def _avatar(art: UsageArt, url: str, name: str, size: float, radius: float, background: str):
    """``.x-frame`` / ``.mt-av``: the image covers the box; without one, the name's first character 18/800 --text-3
    on the frame's ground with its 1px inset line."""
    src = art.avatars.get(url) if url else None
    if src:
        content = b.image(src, alt="", fit="cover", style={"width": size, "height": size})
    else:
        content = ef.text((name or "?")[:1], 18, weight=700, color="text3", line=1)
    return b.card(content, style={
        "width": size, "height": size, "radius": radius, "background": background, "padding": 0, "gap": 0,
        "shrink": 0, "align": "center", "justify": "center", "shadow": FRAME_LINE,
    })


def _empty_slot_svg(size: int) -> str:
    """``.u-squad .empty``: ``repeating-linear-gradient(45deg, --block-2 0 6px, --line-soft 6px 12px)``."""
    period = 12 * 2 ** 0.5
    stripes = "".join(
        f'<path d="M{x:.2f} 0L{x + size:.2f} {size}" />' for x in _frange(-size - period, size + period, period))
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{size}" height="{size}" viewBox="0 0 {size} {size}">'
            f'<rect width="{size}" height="{size}" fill="#eef1f3"/>'
            f'<g stroke="#eceff1" stroke-width="6">{stripes}</g></svg>')


def _frange(start: float, stop: float, step: float):
    value = start
    while value < stop:
        yield value
        value += step


def _empty_slot(size: float = 56):
    return b.card(b.image(svg_uri(_empty_slot_svg(int(size)), pixel_ratio=PIXEL_RATIO), alt="", fit="fill",
                          style={"width": size, "height": size}),
                  style={"width": size, "height": size, "radius": 12, "padding": 0, "gap": 0, "shrink": 0,
                         "shadow": FRAME_LINE})


def _bar(rate: float | None, *, color: str, height: float, radius: float, width: float | None = None,
         grow: bool = False):
    """``.x-bar`` / ``.mt-bar``: a #dce3e8 track, the fill at the rate."""
    part = share(rate)
    fill = part > 0 and b.stack(style={"width": f"{part * 100:.1f}%", "height": height, "radius": radius,
                                       "background": color, "gap": 0})
    style: dict[str, Any] = {"height": height, "radius": radius, "background": TRACK, "gap": 0}
    if width is not None:
        style.update(width=width, shrink=0)
    if grow:
        style.update(grow=1, minWidth=0)
    return b.stack(fill or None, style=style)


def _more(content: str):
    """``.u-more``: --block, radius 10, padded 10 / 16, 15px --text-3 centred; 8 above."""
    return ef.row(ef.text(content, 15, color="text3", wrap=False), justify="center", padding=[10, 16], radius=10,
                  background="block", margin=[8, 0, 0, 0])


def _header(title: str, subtitle: str, tag: str, width: int, colors: Palette, regions: Sequence[str]):
    scale = ef.header_scale(width)
    return ef.header(title, source=ef.community_tag(*(REGION_LABELS.get(r, r) for r in regions)), watermark="USAGE", subtitle=subtitle or None,
                     side=ef.head_tag(tag, scale=scale), width=width, accent=colors.head_line)


# --- rankings -----------------------------------------------------------------------------------------------------

#: ``.u-row``: 44 / 56 / 150 / 1fr / 92 / 66, 16 apart, padded 12 18 12 12.
ROW_COLUMNS = (44, 56, 150, 92, 66)
ROW_GAP = 16
ROW_PADDING = [12, 18, 12, 12]
BAR_WIDTH = WIDTH - 2 * PADDING - 2 * 28 - ROW_PADDING[1] - ROW_PADDING[3] - sum(ROW_COLUMNS) - 5 * ROW_GAP


def _chip(content: str, background: str, color: str):
    """``.u-chip``: 14/700, line 1.4, padded 1 / 8, radius 6."""
    return b.stack(ef.text(content, 14, weight=700, color=color, line=1.4, wrap=False),
                   style={"padding": [1, 8], "radius": 6, "background": background, "gap": 0, "shrink": 0})


def _rarity_chip(rarity: int):
    """§6 星级标记, ranking kind: 6★ / 5★ / 4★ coloured, white text; an unknown rarity has none."""
    if rarity <= 0:
        return None
    return _chip(f"{rarity}★", RARITY_COLORS.get(rarity, "fill"), "#ffffff")


def _rank(index: int, size_top: float = 28, size: float = 20, *, width: float = 44, lift_top: float = 0,
          lift: float = RANK_LIFT):
    """The rank: the top three gold / silver / bronze 28/900, the rest 20/800 --text-3, centred."""
    if index <= 3:
        return ef.text(str(index), size_top, weight=700, color=MEDALS[index - 1], width=width, shrink=0,
                       textAlign="center", wrap=False, margin=_raised(lift_top))
    return ef.text(str(index), size, weight=700, color="text3", width=width, shrink=0, textAlign="center",
                   wrap=False, margin=_raised(lift))


def _rank_row(operator: UsageOperator, index: int, unit: str, art: UsageArt, colors: Palette):
    """``.u-row``: rank, the 56px avatar (radius 12), the name 24/800 over its star tag and profession (6 apart),
    the bar (14 high, radius 5; the first row's in the accent), the rate 30/800 right-aligned (36 for the top
    three), the count 15px --text-3."""
    rate_size = 36 if index <= 3 else 30
    chips = [_rarity_chip(operator.rarity),
             _chip(operator.profession, "panel", "text2") if operator.profession else None]
    identity = ef.column(
        ef.text(operator.name, 24, weight=700, max_lines=1, margin=_raised(NAME_LIFT)),
        ef.row(*chips, gap=6) if any(chips) else None,
        gap=6, width=ROW_COLUMNS[2], shrink=0, minWidth=0,
    )
    return ef.row(
        _rank(index),
        _avatar(art, operator.avatar_url, operator.name, 56, 12, "block"),
        identity,
        _bar(operator.usage_rate, color=colors.accent if index == 1 else FILL, height=14, radius=5,
             width=BAR_WIDTH),
        ef.text(percent(operator.usage_rate), rate_size, weight=700, width=ROW_COLUMNS[3], shrink=0,
                textAlign="end", wrap=False, margin=_raised(RATE_LIFT[rate_size])),
        ef.text(f"{operator.used_count:,} {unit}", 15, color="text3", width=ROW_COLUMNS[4], shrink=0, wrap=False),
        gap=ROW_GAP, padding=ROW_PADDING, radius=10, background="block",
    )


def _ranking(operators: Sequence[UsageOperator], unit: str, art: UsageArt, colors: Palette) -> list[Any]:
    shown = operators[:RANK_LIMIT]
    nodes: list[Any] = [ef.column(*(_rank_row(operator, index, unit, art, colors)
                                    for index, operator in enumerate(shown, 1)), gap=8)]
    rest = operators[len(shown):]
    if rest:
        ceiling = max(operator.used_count for operator in rest)
        nodes.append(_more(f"其余 {len(rest)} 名干员各 ≤ {ceiling:,} {unit}"))
    return nodes


def _team_row(team: UsageTeam, index: int, art: UsageArt, colors: Palette, *, record: bool = False):
    """``.u-team``: rank (the first 24/900 gold), four 56px frames on --panel 8 apart (empty slots striped), the
    names 17/600 --text-2, and right-aligned the rate 28/800 over 「N 次 · 平均用时 m:ss」 14px --text-3 (2 under it);
    the first team's row in the accent tint, its small line --text-2. ``record``: the insufficient card's list,
    the count instead of a rate."""
    lead = index == 1 and not record
    members = team.members[:4]
    squad = ef.row(*(_avatar(art, member.avatar_url, member.name, 56, 12, "panel") for member in members),
                   *(_empty_slot() for _ in range(4 - len(members))), gap=8, shrink=0)
    time_text = pass_time(team.avg_pass_time)
    if record:
        figure = f"{team.count:,} 次"
        detail = f"平均用时 {time_text}" if time_text else ""
    else:
        figure = percent(team.rate)
        detail = " · ".join(part for part in (f"{team.count:,} 次", time_text and f"平均用时 {time_text}") if part)
    meta = ef.column(
        ef.text(figure, 28, weight=700, wrap=False),
        ef.text(detail, 14, color="text2" if lead else "text3", wrap=False,
                margin=_raised(DETAIL_LIFT, top=2)) if detail else None,
        align="end", shrink=0,
    )
    rank = (ef.text(str(index), 24, weight=700, color=MEDALS[0], width=44, shrink=0, textAlign="center",
                    wrap=False) if lead else
            ef.text(str(index), 20, weight=700, color="text3", width=44, shrink=0, textAlign="center", wrap=False,
                    margin=_raised(RANK_LIFT)))
    return ef.row(
        rank, squad,
        ef.text(" · ".join(member.name for member in members), 17, weight=700, color="text2", max_lines=1, grow=1,
                minWidth=0),
        meta,
        gap=16, padding=[12, 20, 12, 14], radius=10, background=colors.team if lead else "block",
    )


def _teams(teams: Sequence[UsageTeam], art: UsageArt, colors: Palette, *, record: bool = False):
    return ef.column(*(_team_row(team, index, art, colors, record=record) for index, team in enumerate(teams, 1)),
                     gap=8)


def _panel(*children: Any):
    return ef.panel(*children, gap=0)


# --- single stage -------------------------------------------------------------------------------------------------


def stage_stats(report: UsageStageReport) -> list[tuple[str, str, str]]:
    return [
        ("有记录样本", f"{report.sample_count:,}", ""),
        ("绑定角色", f"{report.bound_role_count:,}", ""),
        ("覆盖率", coverage(report.sample_count, report.bound_role_count, report.coverage), ""),
        ("队伍组合", f"{report.team_combo_total or len(report.teams):,}", ""),
    ]


def insufficient_message(report: UsageStageReport) -> str:
    """One line, how far the stage is from a ranking; no guesses at command syntax."""
    if report.bound_role_count <= 0:
        return "统计范围内还没有绑定角色"
    if report.sample_count <= 0:
        return f"还没有人在这关留下记录（0 / {MIN_SAMPLES}）"
    need = max(1, MIN_SAMPLES - report.sample_count)
    return f"样本不足：{report.sample_count} / {MIN_SAMPLES}，再有 {need} 人打这关就会出排行"


def stage_document(report: UsageStageReport, art: UsageArt | None = None) -> PortableDocument:
    art = art or UsageArt()
    colors = palette(report.key.family)
    first = [_stats(stage_stats(report))]
    second = None
    if report.insufficient:
        first += [_section("干员使用率", top=SECTION_TOP), ef.empty_block(insufficient_message(report))]
        records = report.teams[:RECORD_LIMIT]
        if records:
            second = _panel(_section("已有记录", f"{len(records)} 支队伍"), _teams(records, art, colors, record=True))
    else:
        first.append(_section("干员使用率", f"{len(report.operators)} 名干员" if report.operators else None,
                              top=SECTION_TOP))
        first += (_ranking(report.operators, "人", art, colors) if report.operators
                  else [ef.empty_block("这关还没有干员使用记录")])
        teams = report.teams[:TEAM_LIMIT]
        if teams:
            second = _panel(_section("常用队伍"), _teams(teams, art, colors))
    return ef.page(
        _status(report.latest_record_ts, report.snapshot_updated_at, colors),
        _panel(*first), second,
        header=_header(f"{report.family_label} · 使用率", stage_subtitle(report),
                       scope_label(report.scope, report.subject_label), WIDTH, colors, report.regions),
        footer_left=footer_left(report.regions), title=f"{report.family_label}使用率",
    )


# --- history ------------------------------------------------------------------------------------------------------


def history_insufficient(report: UsageHistoryReport) -> bool:
    """Too few records for a ranking; a personal history (one player) is drawn whatever its size."""
    return report.sample_count < MIN_SAMPLES and not is_personal(report.subject_label)


def history_stats(report: UsageHistoryReport) -> list[tuple[str, str, str]]:
    return [
        ("有记录角色", f"{report.recorded_role_count:,}", ""),
        ("绑定角色", f"{report.bound_role_count:,}", ""),
        ("覆盖期数", f"{report.period_count:,}", ""),
        ("记录样本", f"{report.sample_count:,}", ""),
    ]


def history_document(report: UsageHistoryReport, art: UsageArt | None = None) -> PortableDocument:
    art = art or UsageArt()
    colors = palette(report.family)
    first = [_stats(history_stats(report))]
    second = None
    if history_insufficient(report):
        need = max(1, MIN_SAMPLES - report.sample_count)
        first += [_section("干员总使用率", top=SECTION_TOP),
                  ef.empty_block(f"样本不足：{report.sample_count} / {MIN_SAMPLES}，再有 {need} 条最佳记录才会出总榜")]
    else:
        first.append(_section("干员总使用率", f"{len(report.operators)} 名干员" if report.operators else None,
                              top=SECTION_TOP))
        first += (_ranking(report.operators, "次", art, colors) if report.operators
                  else [ef.empty_block("还没有干员使用记录")])
        teams = report.teams[:TEAM_LIMIT]
        if teams:
            second = _panel(_section("常用队伍"), _teams(teams, art, colors))
    return ef.page(
        _status(report.latest_record_ts, report.snapshot_updated_at, colors),
        _panel(*first), second,
        header=_header(f"{report.family_label} · 历史总使用率", history_subtitle(report),
                       scope_label(report.scope, report.subject_label), WIDTH, colors, report.regions),
        footer_left=footer_left(report.regions), title=f"{report.family_label}历史总使用率",
    )


# --- overview -----------------------------------------------------------------------------------------------------

#: ``.mt-row``: the operator column 230 (210 on the wide card), the stages share the rest 14 apart (10 from five
#: stages on), padded 8 / 12; the head row padded 0 12 10 with a 1px --line under it, 6 above the first row.
MATRIX_PADDING = 12


def overview_stats(report: UsageOverviewReport, plan: MatrixPlan) -> list[tuple[str, str, str]]:
    bound = report.bound_role_count
    rate = min(1.0, report.recorded_role_count / bound) if bound > 0 else None
    return [
        ("有记录角色", f"{report.recorded_role_count:,}", ""),
        ("绑定角色", f"{bound:,}", ""),
        ("覆盖率", percent(rate), ""),
        ("可统计关卡", str(len(plan.stages)), f"/ {len(report.stages)}"),
    ]


def _matrix_geometry(count: int, width: int) -> tuple[float, float, float, bool]:
    """(operator column, gap, stage column, wide) of a table of ``count`` stages on a ``width`` card."""
    wide = width > WIDTH
    operator_column = 210 if wide else 230
    gap = 14 if count <= 4 else 10
    inner = width - 2 * PADDING - 2 * 28 - 2 * MATRIX_PADDING
    column = (inner - operator_column - count * gap) / max(1, count)
    return operator_column, gap, column, wide


def _matrix_head(stages: Sequence[UsageStageSummary], bound: int, geometry):
    """``.mt-head``: per stage its name 19/800 (17 with an ellipsis from five stages on) over 「样本 N · 覆盖 x%」
    14px --text-3 (only 「样本 N」 on the wide card), bottom-aligned."""
    operator_column, gap, column, wide = geometry
    small = len(stages) > 4
    cells = []
    for stage in stages:
        note = f"样本 {stage.sample_count:,}"
        if not wide:
            note += f" · 覆盖 {coverage(stage.sample_count, stage.bound_role_count or bound)}"
        cells.append(ef.column(
            ef.text(stage.stage_name, 17 if small else 19, weight=700, max_lines=1),
            # An inline run in the column's 16px line: a 19px line box.
            ef.text(note, 14, color="text3", wrap=False, line=19 / 14, margin=_raised(STRUT_LIFT)),
            width=column, shrink=0, minWidth=0,
        ))
    return ef.row(b.stack(style={"width": operator_column, "shrink": 0, "gap": 0}), *cells, gap=gap, align="end",
                  padding=[0, MATRIX_PADDING, 10, MATRIX_PADDING], border={"bottom": {"width": 1, "color": "line"}},
                  margin=[0, 0, 6, 0])


def _matrix_cell(operator: UsageOperator | None, lead: bool, counts: bool, column: float, colors: Palette):
    """``.mt-cell``: padded 6 / 10, radius 8 (the stage's lead in the accent tint); the rate 22/800 (the lead's in
    the accent's dark shade, a stage without the operator 0% --text-3) with 「N 人」 14px --text-3 6 after it on
    its baseline, 4 above a 6px bar (radius 3)."""
    rate = operator.usage_rate if operator is not None else 0.0
    color = colors.cell_text if lead else ("text" if operator is not None else "text3")
    if counts and operator is not None:
        # A baseline row: lifting a text would move its box, not its glyphs; the row moves instead.
        value = ef.row(ef.text(percent(rate), 22, weight=700, color=color, wrap=False),
                       ef.text(f"{operator.used_count:,} 人", 14, color="text3", wrap=False), gap=6,
                       align="baseline", margin=_raised(CELL_LIFT))
    else:
        value = ef.text(percent(rate), 22, weight=700, color=color, wrap=False, margin=_raised(CELL_LIFT))
    return ef.column(
        value,
        ef.column(_bar(rate if operator is not None else None, color=colors.accent if lead else FILL, height=6,
                       radius=3), margin=[4, 0, 0, 0]),
        width=column, shrink=0, padding=[6, 10], radius=8, background=colors.cell if lead else None,
    )


def _matrix_row(operator: UsageOperator, index: int, plan: MatrixPlan, stages, geometry, counts: bool,
                art: UsageArt, colors: Palette):
    """``.mt-row``: the rank 18/800 --text-3 centred in 28 (the top three 22, gold / silver / bronze), 10, the 44px
    avatar (radius 11), 10, the name 19/800; then a cell per stage. Every second row --row-alt, the first one
    included."""
    operator_column, gap, column, _ = geometry
    identity = ef.row(
        _rank(index, 22, 18, width=28, lift_top=CELL_LIFT, lift=0),
        _avatar(art, operator.avatar_url, operator.name, 44, 11, "panel"),
        ef.text(operator.name, 19, weight=700, max_lines=1, shrink=1, minWidth=0),
        gap=10, width=operator_column, shrink=0, minWidth=0,
    )
    cells = []
    for stage in stages:
        found = next((item for item in stage_operators(stage) if item.operator_key == operator.operator_key), None)
        lead = found is not None and plan.leads.get(stage.stage_id or stage.stage_name) == operator.operator_key
        cells.append(_matrix_cell(found, lead, counts, column, colors))
    return ef.row(identity, *cells, gap=gap, padding=[8, MATRIX_PADDING], radius=10,
                  background="rowAlt" if index % 2 == 1 else None)


def overview_pages(report: UsageOverviewReport) -> list[tuple[UsageStageSummary, ...]]:
    stages = matrix_plan(report).stages
    if not stages:
        return [()]
    # Pages of even size, so every page of one overview is as wide.
    pages = math.ceil(len(stages) / MAX_STAGES_PER_PAGE)
    size = math.ceil(len(stages) / pages)
    return [stages[start:start + size] for start in range(0, len(stages), size)]


def overview_document(report: UsageOverviewReport, art: UsageArt | None = None, *,
                      stages: Sequence[UsageStageSummary] | None = None, page: int = 1, pages: int = 1
                      ) -> PortableDocument:
    art = art or UsageArt()
    colors = palette(report.family)
    plan = matrix_plan(report)
    stages = tuple(plan.stages if stages is None else stages)
    width = matrix_width(len(stages))
    body: list[Any] = [_stats(overview_stats(report, plan)), _section("各关使用率", top=SECTION_TOP)]
    if stages and plan.operators:
        geometry = _matrix_geometry(len(stages), width)
        counts = len(stages) <= 4
        body.append(ef.column(
            _matrix_head(stages, report.bound_role_count, geometry),
            *(_matrix_row(operator, index, plan, stages, geometry, counts, art, colors)
              for index, operator in enumerate(plan.operators, 1)),
        ))
        if plan.rest:
            body.append(_more(f"其余 {plan.rest} 名干员未列出"))
    elif report.stages:
        body.append(ef.empty_block("各关样本都还太少，暂不出对照表"))
    else:
        body.append(ef.empty_block("这一期还没有可统计的关卡"))
    note = f"另有 {plan.hidden} 关样本不足 {plan.threshold}，未列出" if plan.hidden else ""
    # Few stages (service.OVERVIEW_TEAM_MAX_STAGES): each one's common teams, a panel per stage under the table.
    team_panels = [_panel(_section(stage.stage_name, "常用队伍"), _teams(stage.teams[:TEAM_LIMIT], art, colors))
                   for stage in stages if stage.teams]
    return ef.page(
        _status(report.latest_record_ts, report.snapshot_updated_at, colors),
        _panel(*body), *team_panels,
        header=_header(f"{report.family_label} · 使用率总览", overview_subtitle(report),
                       scope_label(report.scope, report.subject_label), width, colors, report.regions),
        footer_left=footer_left(report.regions, note),
        footer_right=f"{page} / {pages}" if pages > 1 else "", title=f"{report.family_label}使用率总览",
    )


def overview_documents(report: UsageOverviewReport, art: UsageArt) -> list[tuple[PortableDocument, int]]:
    """(document, width) per page."""
    chunks = overview_pages(report)
    return [(overview_document(report, art, stages=chunk, page=index, pages=len(chunks)), matrix_width(len(chunk)))
            for index, chunk in enumerate(chunks, 1)]


# --- drawing ------------------------------------------------------------------------------------------------------


async def load_art(urls: Sequence[str], size: int) -> UsageArt:
    """Avatars through the asset lane (inline bytes), scaled off the loop. A miss leaves the initial and marks the
    render incomplete (``rendering.health``)."""
    from ..cold_start import REMOTE_ASSET_NAMESPACE, note_remote_assets
    from .cards import _prepare_assets

    urls = list(urls)
    if not urls:
        return UsageArt()
    await note_remote_assets(urls, namespace=REMOTE_ASSET_NAMESPACE)
    assets = await _prepare_assets(urls, inline=True)
    return await asyncio.to_thread(prepare_art, assets.contents, size)


async def render_stage(report: UsageStageReport, art: UsageArt) -> tuple[bytes, ...]:
    document = await asyncio.to_thread(stage_document, report, art)
    return (await ef.render(document, width=WIDTH, padding=PADDING, pixel_ratio=PIXEL_RATIO, label="usage-stage"),)


async def render_history(report: UsageHistoryReport, art: UsageArt) -> tuple[bytes, ...]:
    document = await asyncio.to_thread(history_document, report, art)
    return (await ef.render(document, width=WIDTH, padding=PADDING, pixel_ratio=PIXEL_RATIO,
                           label="usage-history"),)


async def render_overview(report: UsageOverviewReport, art: UsageArt) -> tuple[bytes, ...]:
    docs = await asyncio.to_thread(overview_documents, report, art)
    return await render_pages([
        (lambda doc=doc, width=width, index=index:
         ef.render(doc, width=width, padding=PADDING, pixel_ratio=PIXEL_RATIO, label=f"usage-overview-{index}"))
        for index, (doc, width) in enumerate(docs, start=1)
    ])


async def draw_usage_stage(report: UsageStageReport) -> tuple[bytes, ...]:
    """单关卡使用率卡：前 8 名排行与前 3 支常用队伍；样本不足时列出已有记录。"""
    return await render_stage(report, await load_art(stage_urls(report), 56))


async def draw_usage_history(report: UsageHistoryReport) -> tuple[bytes, ...]:
    """历史总使用率卡：跨全部期次合并的排行与常用队伍；样本不足时给一行提示。"""
    return await render_history(report, await load_art(history_urls(report), 56))


async def draw_usage_overview(report: UsageOverviewReport) -> tuple[bytes, ...]:
    """当期总览：干员 × 关卡对照表，关卡很少时表下另列各关常用队伍；关卡多于一页（9 关）时按页拆分，每页同一批干员。"""
    return await render_overview(report, await load_art(overview_urls(report), overview_avatar_size(report)))


__all__ = [
    "UsageArt",
    "draw_usage_history",
    "draw_usage_overview",
    "draw_usage_stage",
    "history_document",
    "matrix_plan",
    "overview_document",
    "overview_documents",
    "palette",
    "prepare_art",
    "render_history",
    "render_overview",
    "render_stage",
    "stage_document",
]
