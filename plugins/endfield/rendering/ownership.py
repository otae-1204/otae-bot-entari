"""干员持有率卡（/ef 持有率）：Afterglow 版，定稿 /home/otae/style_audit/out/restyle_B/prod/own_overview_r3.png
（总览）与 own_list_国服_r4.png（每个服一张列表）。

1600 宽（规范 §2 宽数据卡），拆成几张图（HANDOFF「持有率定稿要点」）：

- 第一页「总览」：「样本概况」统计块（每个服一格：色点、服名、有效样本数、「合格 N · 已排除 N」）与潜能图例；
  「6星干员收集概况」（不含管理员）两行——全部 6 星 / 非常驻 6 星：组名与人数、黄色「全收集」百分比与人数、
  「每人持有几名」柱状分布（全收集那根柱子黄色）、2×2 最多 / 最少人持有与满潜率最高 / 最低；「平均收集率」
  左右两块（按职业 / 按稀有度），每个服一列细条。
- 之后每个有样本的服一张列表：潜能图例；6 星干员单栏排行（名次、头像、名字与职业、持有率、持有人数、24px
  潜能堆叠条，条内文字按段宽逐级缩短「1潜 19%」→「19%」→ 留空）；4 / 5 星（及观测补录干员）折叠成头像格
  （名字 + 持有率），组标题右侧给平均持有率与持有者满潜率。管理员照原样留在 6 星排行里（用户特意如此）。
- 只有一个服有样本时不显示总计与空服；两个服都有样本时，样本概况与平均收集率多出总计列，收集概况按总计算，
  列表依次为总计、国服、亚服、欧美服。旧卡「刷新批次」条不再出现（刷新命令只回文字）。

表头按卡宽等比放大（§5），小标 SKLAND、水印 OWNED、右上「全局统计 / 群内统计」描边标签；页脚左「数据来源
森空岛 · AKEData」，几张图时右侧页码「1 / 3」。列表已按星级分组，不逐行标星级（§6 星级标记）。

头像经素材通道取回，在 Pillow 里缩到显示尺寸后内联（放线程里跑）；取不到的写名字首字。
注释里的 ``.xxx`` 是定稿的 CSS 类。
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Sequence
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Any

from afterglow_frame import PortableDocument
from afterglow_frame import builders as b
from loguru import logger

from otae_bot.infrastructure.rendering.afterglow import sniff_image_type, svg_uri
from otae_bot.infrastructure.rendering.pages import render_pages

from ..account.i18n import REGION_LABELS, SERVER_REGIONS
from ..ownership.service import (
    HoldingDistribution,
    OperatorOwnership,
    OwnershipStatsReport,
    OwnershipStatsSegment,
    holding_group,
)
from . import shell as ef
from .account_detail import cover_src

WIDTH = 1600
PADDING = 30
#: A large card (paginated, an avatar per operator): rendered and its images baked at 1.5x.
PIXEL_RATIO = ef.LARGE_PIXEL_RATIO
SCALE = ef.header_scale(WIDTH)
#: ``.x-panel`` content width: 1600 - 2 × 30 page - 2 × 28 panel padding.
PANEL_INNER = WIDTH - 2 * PADDING - 2 * 28
#: ``.x-sect`` margin-bottom.
SECTION_GAP = 18

# AKEData 精灵图 CDN，头像按 charId 拼 URL；观测补录干员没有 source_id，写首字。
AKEDATA_SPRITES_BASE = "https://data.akedata.wiki/public/images/assets/beyond/dynamicassets/gameplay/ui/sprites"
#: ``.sample-dot``, the design generator's server colours (render_b_ownership_real.REGION_COLORS): 国服 the card's blue,
#: 亚服 amber, 总计 --fill.
REGION_COLORS = {"all": "#3f454b", "cn": "#2c63a8", "asia": "#c89a18", "americas_europe": "#218178"}
SCOPE_LABELS = {"global": "全局统计", "group": "群内统计"}
BUCKET_ORDER = ("unowned", *(f"potential_{level}" for level in range(6)), "unknown")
BUCKET_LABELS = {"unowned": "未持有", "unknown": "未知", **{f"potential_{level}": f"{level}潜" for level in range(6)}}
#: ``.op-bucket`` / ``.pot-swatch`` backgrounds.
BUCKET_COLORS = {
    "unowned": "#e1e6ea", "potential_0": "#c9d9e6", "potential_1": "#a6c4da", "potential_2": "#7fa9cc",
    "potential_3": "#5a8cba", "potential_4": "#3a6fa5", "potential_5": "#f8d52e", "unknown": "#cfd5da",
}
#: ``.op-bucket span`` colours. The design's few script-made labels on narrow 未持有 segments came out #1e2730;
#: by meaning every 未持有 / 未知 label keeps the grey of the others.
BUCKET_TEXT = {
    "unowned": "#5b656c", "potential_0": "#222b33", "potential_1": "#1e2730", "potential_2": "#19222b",
    "potential_3": "#ffffff", "potential_4": "#ffffff", "potential_5": "#22262a", "unknown": "#5b656c",
}
#: ``.fc-big b``, ``.hc.full``, ``.fd-sum b.y``: the dark yellow for text on white.
GOLD = "#b38f00"
#: ``.hc-bar i``.
HIST_COLOR = "#7fa9cc"
#: ``.sum-track i``.
INFO = "#2c63a8"
#: ``.sum-track`` / ``.op-bar-track`` ground.
TRACK = "#dce3e8"

# --- the 6★ collection rows (``.fc-row``): 120 / 150 / 1fr / 380, 24 apart, padded 18 / 22 ---
FC_COLUMNS = (120, 150, 380)
FC_GAP = 24
FC_PADDING = [18, 22]
FC_DIST = PANEL_INNER - 2 * FC_PADDING[1] - sum(FC_COLUMNS) - 3 * FC_GAP
#: ``.hc-wrap``: 118 high, columns 4 apart; under each bar a 16px label 4 below it.
HIST_HEIGHT = 118
HIST_GAP = 4
HIST_AREA = HIST_HEIGHT - 4 - 16
#: ``.hc-bar em``: a 16px label 3 above its bar; a bar's share of the area shrinks by it when it would not fit.
HIST_LABEL = 16 + 3
#: A bar is labelled when at least this share of the samples sits in it.
HIST_LABEL_MIN_SHARE = 0.05
FC_AVATAR = 44
# --- the ranking rows (``.rl``): 30 / 34 / 200 / 82 / 76 / 1fr, 12 apart, padded 5 / 10 ---
RL_COLUMNS = (30, 34, 200, 82, 76)
RL_GAP = 12
RL_PADDING = [5, 10]
TRACK_WIDTH = PANEL_INNER - 2 * RL_PADDING[1] - sum(RL_COLUMNS) - len(RL_COLUMNS) * RL_GAP
TRACK_HEIGHT = 24
#: The bar segments keep their label 3 clear of each side.
BUCKET_TEXT_ROOM = 6
#: The design's bar labels before its shortening pass: every segment of at least 9 % of the samples.
BUCKET_FIRST_LABEL = 0.09
#: 6★ rows on one page; a longer list goes on over more pages (ranks continue).
ROWS_PER_PAGE = 60
# --- the folded tiles (``.fd-grid``): ten columns, 8 apart ---
TILE_COLUMNS = 10
TILE_GAP = 8
TILE_WIDTH = (PANEL_INNER - (TILE_COLUMNS - 1) * TILE_GAP) / TILE_COLUMNS
TILE_AVATAR = 40
#: Avatars are baked once, at the largest size they are shown (the collection rows' 44).
AVATAR_SIZE = FC_AVATAR
#: ``box-shadow: inset 0 0 0 1px var(--frame-line)``.
FRAME_LINE = "inset 0 0 0 1px rgba(23,27,31,0.08)"

BOLD_FONT = ef.BOLD_FONT
#: Card-side glyph shifts on top of shell.GLYPH_DROP (px, + raises), measured in context against the approved
#: HTMLs in Chromium (ink relative to its panel, same data). Other cards measure these pairs differently (the
#: investment card lowers the same 17px count by 1), so they stay local.
COUNT_LIFT = -1.0       # .x-sect small 17px
STRUT_LIFT = -1.5       # .fc-big em: 14px inline in a 16px block line (19px box)
STRUT_LIFT_15 = -1.0    # .fc-opv em: 15/700 inline in a 16px block line
IDENTITY_LIFT = -0.5    # .rl-id: the name 16/800 and the profession 14px on one baseline
FIGURE_LIFT = -0.5      # .fd-sum: 14/600 caption and 16/800 value on one baseline


# --- data helpers -------------------------------------------------------------------------------------------------


def operator_avatar_url(operator: OperatorOwnership) -> str:
    source_id = str(operator.source_id or "").strip()
    return f"{AKEDATA_SPRITES_BASE}/charremoteicon/icon_{source_id}.png" if source_id else ""


def percent(rate: float | None) -> str:
    return "--" if rate is None else f"{rate * 100:.1f}%"


def subtitle(report: OwnershipStatsReport) -> str:
    if report.snapshot_updated_at is not None:
        stamp = time.strftime("%Y-%m-%d %H:%M", time.localtime(report.snapshot_updated_at))
        snapshot = f"快照更新 {stamp}"
    else:
        snapshot = "暂无有效快照"
    catalog = f"AKEData {report.catalog_version}" if report.catalog_version else "AKEData 目录不可用"
    return f"{snapshot} · {catalog}"


def populated_regions(report: OwnershipStatsReport) -> list[OwnershipStatsSegment]:
    return [segment for segment in report.segments
            if segment.region in SERVER_REGIONS.values() and segment.valid_sample_count > 0]


def shown_segments(report: OwnershipStatsReport) -> list[OwnershipStatsSegment]:
    """The servers the card shows: just the one with samples, or 总计 and every server when both have samples."""
    regions = populated_regions(report)
    if len(regions) == 1:
        return regions
    if not regions:
        total = report.segment("all")
        return [total] if total is not None else []
    total = report.segment("all")
    return ([total] if total is not None and total.valid_sample_count > 0 else []) + regions


def overview_segment(report: OwnershipStatsReport) -> OwnershipStatsSegment | None:
    """The segment the 6★ collection rows describe: 总计 with several servers, else the only one."""
    shown = [segment for segment in shown_segments(report) if segment.valid_sample_count > 0]
    return shown[0] if shown else None


def bucket_counts(operator: OperatorOwnership) -> dict[str, int]:
    counts = dict.fromkeys(BUCKET_ORDER, 0)
    for bucket in operator.potential_buckets:
        if bucket.key in counts:
            counts[bucket.key] = max(0, bucket.count)
    return counts


def max_potential_rate(operator: OperatorOwnership) -> float | None:
    """满潜率: 5潜 among the operator's holders."""
    if operator.owned_count <= 0:
        return None
    return bucket_counts(operator)["potential_5"] / operator.owned_count


@dataclass(frozen=True, slots=True)
class CollectionRow:
    """One ``.fc-row``: a 6★ group, its full-collection figure and its four standouts."""

    label: str
    operators: tuple[OperatorOwnership, ...]
    sample_count: int
    distribution: HoldingDistribution | None
    most: OperatorOwnership | None
    least: OperatorOwnership | None
    best: OperatorOwnership | None
    worst: OperatorOwnership | None


def collection_rows(segment: OwnershipStatsSegment) -> list[CollectionRow]:
    """全部 6 星 and 非常驻 6 星 of the segment (the statistics' grouping); a group without operators is left out.
    Reports built before the distribution existed still get their rows, without the chart."""
    rows: list[CollectionRow] = []
    for key, label in (("six_star", "全部 6 星"), ("limited_six_star", "非常驻 6 星")):
        operators = tuple(operator for operator in segment.operators
                          if holding_group(key, operator.rarity, operator.source_id, operator.name,
                                           operator.standard_pool))
        if not operators:
            continue
        rated = [operator for operator in operators if operator.ownership_rate is not None]
        # Ties: the first in the report's order for the top, the last for the bottom.
        most = max(rated, key=lambda item: item.ownership_rate, default=None)
        least = min(reversed(rated), key=lambda item: item.ownership_rate, default=None)
        maxed = [operator for operator in operators if max_potential_rate(operator) is not None]
        best = max(maxed, key=max_potential_rate, default=None)
        worst = min(reversed(maxed), key=max_potential_rate, default=None)
        distribution = segment.holding_distribution(key)
        if distribution is not None and len(distribution.holders) < 2:
            distribution = None
        rows.append(CollectionRow(label, operators, segment.valid_sample_count, distribution,
                                  most, least, best, worst))
    return rows


def group_label(rarity: int) -> str:
    return f"{rarity}星干员" if rarity > 0 else "观测补录干员"


def rarity_groups(segment: OwnershipStatsSegment) -> list[tuple[int, list[OperatorOwnership]]]:
    """The operators by rarity, in the report's order (rarity first)."""
    groups: list[tuple[int, list[OperatorOwnership]]] = []
    for operator in segment.operators:
        if groups and groups[-1][0] == operator.rarity:
            groups[-1][1].append(operator)
        else:
            groups.append((operator.rarity, [operator]))
    return groups


def group_summary(operators: Sequence[OperatorOwnership], sample_count: int) -> tuple[float | None, float | None]:
    """(平均持有率, 持有者满潜率) of a folded group."""
    owned = sum(operator.owned_count for operator in operators)
    possible = sample_count * len(operators)
    maxed = sum(bucket_counts(operator)["potential_5"] for operator in operators)
    return (owned / possible if possible else None), (maxed / owned if owned else None)


# --- potential bar segments ---------------------------------------------------------------------------------------


#: Advances of the 14/700 bar labels as Chrome set them in the design (whole pixels, measured in its page). Segment
#: widths and the shortening follow these, so both come out as in the design; takumi's glyphs are a little narrower.
LABEL_ADVANCES = {**dict.fromkeys("0256789", 9.0), "1": 8.0, "3": 8.0, "4": 10.0, "%": 14.0, " ": 4.0}


@lru_cache(maxsize=1)
def _label_font():
    from PIL import ImageFont

    return ImageFont.truetype(str(BOLD_FONT), 14)


@lru_cache(maxsize=256)
def label_width(content: str) -> float:
    """Width of a 14/700 bar label: the design's per-character advances, other characters (CJK, 14) from the font."""
    return sum(LABEL_ADVANCES.get(char) or round(_label_font().getlength(char)) for char in content)


def flex_widths(bases: Sequence[float], grows: Sequence[int], width: float) -> list[float]:
    """Chrome's flexbox for ``.op-bucket``: each segment starts at its label's width (``flex-basis: auto``), the free
    space is shared by ``flex-grow`` (the count), a segment with samples is at least 2 wide (``min-width: 2px``)."""
    mins = [2.0 if grow > 0 else 0.0 for grow in grows]
    sizes = list(bases)
    frozen = [grow <= 0 for grow in grows]
    while True:
        free = width - sum(sizes[i] if frozen[i] else bases[i] for i in range(len(bases)))
        total = sum(grows[i] for i in range(len(bases)) if not frozen[i])
        for i in range(len(bases)):
            if not frozen[i]:
                sizes[i] = bases[i] + (free * grows[i] / total if total else 0.0)
        low = [i for i in range(len(bases)) if not frozen[i] and sizes[i] < mins[i]]
        if not low:
            return [max(size, minimum) for size, minimum in zip(sizes, mins)]
        for i in low:
            sizes[i], frozen[i] = mins[i], True


def bar_segments(operator: OperatorOwnership, width: float = TRACK_WIDTH) -> list[tuple[str, float, str]]:
    """(bucket key, width, label) of the potential bar. Labels shorten by the segment's room, as the design's script
    did, segment by segment from the left: 「1潜 19%」→「19%」→ none, with the share of all samples rounded; a
    segment under 1 % stays bare. The widths follow the labels (flex-basis: auto), as in the design."""
    counts = bucket_counts(operator)
    grows = [counts[key] for key in BUCKET_ORDER]
    total = sum(grows) or 1
    shares = [grow / total for grow in grows]

    def full(index: int) -> str:
        return f"{BUCKET_LABELS[BUCKET_ORDER[index]]} {round(shares[index] * 100)}%"

    labels = [full(index) if grows[index] and shares[index] >= BUCKET_FIRST_LABEL else ""
              for index in range(len(grows))]
    for index, grow in enumerate(grows):
        share = round(shares[index] * 100)
        if not grow or share < 1:
            labels[index] = ""
            continue
        room = flex_widths([label_width(label) for label in labels], grows, width)[index] - BUCKET_TEXT_ROOM
        for candidate in (full(index), f"{share}%", ""):
            if not candidate or label_width(candidate) <= room:
                labels[index] = candidate
                break
    widths = flex_widths([label_width(label) for label in labels], grows, width)
    return [(key, size, label) for key, size, label in zip(BUCKET_ORDER, widths, labels) if size > 0]


# --- images -------------------------------------------------------------------------------------------------------


@dataclass(slots=True)
class OwnershipArt:
    """Operator avatars as data URIs, keyed by ``operator_avatar_url``."""

    avatars: dict[str, str] = field(default_factory=dict)


def image_urls(report: OwnershipStatsReport) -> list[str]:
    urls = [operator_avatar_url(operator) for segment in shown_segments(report) for operator in segment.operators]
    return list(dict.fromkeys(url for url in urls if url))


def prepare_art(contents: dict[str, bytes]) -> OwnershipArt:
    """Avatar bytes by URL → 44px covers at ``PIXEL_RATIO`` (Pillow work: run it off the event loop). A missing
    or unreadable image leaves the initial in its frame."""
    art = OwnershipArt()
    for url, content in contents.items():
        if not content or sniff_image_type(content) in (None, "image/svg+xml"):
            continue
        try:
            art.avatars[url] = cover_src(content, AVATAR_SIZE, PIXEL_RATIO)
        except (OSError, ValueError) as error:  # Pillow: truncated or unreadable image
            logger.debug(f"[endfield] ownership avatar skipped: {error}")
    return art


# --- shared pieces ------------------------------------------------------------------------------------------------


def _raised(by: float, top: float = 0, right: float = 0, bottom: float = 0, left: float = 0) -> list[float]:
    """A margin that moves a text's glyphs up by ``by`` and keeps its box where it was."""
    return [top - by, right, bottom + by, left]


def _fade_line():
    return b.stack(style={"grow": 1, "height": 1, "background": "transparent", "gap": 0},
                   background=[b.gradient_layer(["#e1e6ea", "rgba(225,230,234,0)"], angle=90)])


def _section(title: str, count: str | None = None, *, gap: float = SECTION_GAP):
    """``.x-sect``: 28/800, a fading hairline, an optional 17px --text-3 count; ``gap`` below."""
    return ef.row(ef.text(title, 28, weight=700, wrap=False), _fade_line(),
                  ef.text(count, 17, color="text3", wrap=False, margin=_raised(COUNT_LIFT)) if count else None,
                  gap=16, margin=[0, 0, gap, 0])


def _panel(*children: Any):
    return ef.panel(*children, gap=0)


def _avatar(art: OwnershipArt, operator: OperatorOwnership | None, size: float, radius: float, *,
            outline: bool = False):
    """An avatar box on --panel: the image covers it; without one, the name's first character."""
    src = art.avatars.get(operator_avatar_url(operator)) if operator is not None else None
    if src:
        content = b.image(src, alt="", fit="cover", style={"width": size, "height": size})
    else:
        initial = (operator.name[:1] if operator is not None and operator.name else "?")
        content = ef.text(initial, round(size * 0.45), weight=700, color="text3", line=1)
    style = {"width": size, "height": size, "radius": radius, "background": "panel", "padding": 0, "gap": 0,
             "shrink": 0, "align": "center", "justify": "center", "shadow": FRAME_LINE if outline else "none"}
    return b.card(content, style=style)


def _swatch_svg(color: str, *, stripes: bool = False) -> str:
    """``.pot-swatch``: 14px, radius 4, inset 1px rgba(23,27,31,.12); 未知 adds white 55 % stripes at 45°."""
    pattern = ""
    if stripes:
        pattern = ('<g clip-path="url(#c)" stroke="rgba(255,255,255,0.55)" stroke-width="2.83">'
                   + "".join(f'<path d="M{x} 14L{x + 14} 0"/>' for x in range(-14, 15, 8)) + "</g>")
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="14" height="14" viewBox="0 0 14 14"><defs>'
            f'<clipPath id="c"><rect width="14" height="14" rx="4"/></clipPath></defs>'
            f'<rect width="14" height="14" rx="4" fill="{color}"/>{pattern}'
            f'<rect x="0.5" y="0.5" width="13" height="13" rx="3.5" fill="none" stroke="rgba(23,27,31,0.12)"/></svg>')


def _stripes_svg(width: float, height: float) -> str:
    """The 未知 segment's stripes: ``repeating-linear-gradient(45deg, white 55 % 0 4px, transparent 4px 8px)``."""
    w, h = round(width, 2), height
    paths = "".join(f'<path d="M{x:.2f} {h}L{x + h:.2f} 0"/>' for x in _frange(-h, w + h, 8 * 2 ** 0.5))
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{w:g}" height="{h:g}" viewBox="0 0 {w:g} {h:g}">'
            f'<g stroke="rgba(255,255,255,0.55)" stroke-width="{4:g}">{paths}</g></svg>')


def _frange(start: float, stop: float, step: float):
    value = start
    while value < stop:
        yield value
        value += step


def _legend(margin: list[float]):
    """``.pot-legend``: --block, radius 10, padded 10 / 16; the title 14/700 --text, then the eight swatches
    (14px, 6 to the label 14/600 --text-2), 16 apart."""
    chips = [ef.row(b.image(svg_uri(_swatch_svg(BUCKET_COLORS[key], stripes=key == "unknown"), pixel_ratio=PIXEL_RATIO), alt="",
                            style={"width": 14, "height": 14, "shrink": 0}),
                    ef.text(BUCKET_LABELS[key], 14, weight=700, color="text2", wrap=False,
                            minWidth=label_width(BUCKET_LABELS[key]), shrink=0), gap=6)
             for key in BUCKET_ORDER]
    return ef.row(ef.text("潜能图例", 14, weight=700, wrap=False), *chips, gap=16, padding=[10, 16],
                  background="block", radius=10, margin=margin)


def _header(report: OwnershipStatsReport, servers: list[str]):
    return ef.header("干员持有率统计", source=ef.community_tag(*servers), watermark="OWNED", subtitle=subtitle(report),
                     side=ef.head_tag(SCOPE_LABELS.get(report.scope, report.scope), scale=SCALE), width=WIDTH)


def _page(report: OwnershipStatsReport, *panels: Any, page: int, pages: int, region: str = "all") -> PortableDocument:
    servers = ([REGION_LABELS[s.region] for s in populated_regions(report)] if region == "all"
               else [REGION_LABELS[region]])
    return ef.page(*panels, header=_header(report, servers), footer_left=f"数据来源 {ef.community_source(*servers)} · AKEData",
                   footer_right=f"{page} / {pages}" if pages > 1 else "", title="干员持有率统计")


# --- page 1: overview ---------------------------------------------------------------------------------------------


def _sample_cell(segment: OwnershipStatsSegment, *, divided: bool):
    """``.x-stat`` of ``.sample-stats``: a 9px dot, 8, the server 16/700 --text-2; 8 under it the count 36/700
    (line 1.05); 6 under that 「合格 N · 已排除 N」 14px --text-3; padded 18 / 22."""
    dot = b.stack(style={"width": 9, "height": 9, "radius": 4.5, "background": REGION_COLORS.get(segment.region, "fill"),
                         "gap": 0, "shrink": 0})
    label = ef.row(dot, ef.text(REGION_LABELS.get(segment.region, segment.region), 16, weight=700, color="text2"),
                   gap=8, height=20)
    return ef.column(
        label,
        ef.text(f"{segment.valid_sample_count:,}", 36, weight=700, line=1.05, margin=[8, 0, 0, 0]),
        ef.text(f"合格 {segment.eligible_sample_count:,} · 已排除 {segment.excluded_sample_count:,}", 14,
                color="text3", margin=[6, 0, 0, 0]),
        width=0, grow=1, minWidth=0, padding=[18, 22],
        border={"left": {"width": 1, "color": "line"}} if divided else None,
    )


def _samples(report: OwnershipStatsReport):
    # 单独的分隔线在缩小渲染时可能被取整为零宽，使用单元格边框。
    cells = [_sample_cell(segment, divided=index > 0) for index, segment in enumerate(shown_segments(report))]
    body = [ef.row(*cells, align="stretch", background="block", radius=14)] if cells else []
    if not populated_regions(report):
        body.append(ef.empty_block("暂无 48 小时内的有效快照", ) if cells else ef.empty_block("暂无绑定的游戏角色"))
        return _panel(_section("样本概况"), *_spaced(body, 12))
    return _panel(_section("样本概况"), *body, _legend([12, 0, 0, 0]))


def _spaced(nodes: list[Any], gap: float) -> list[Any]:
    return [ef.column(node, margin=[gap if index else 0, 0, 0, 0]) for index, node in enumerate(nodes)]


def _bar_svg(width: float, height: float, color: str) -> str:
    """``.hc-bar i``: the top corners rounded 4 (CSS scales both down on a bar lower than 4)."""
    r = min(4.0, height, width / 2)
    w, h = round(width, 3), round(height, 3)
    path = (f"M0 {h}V{r}Q0 0 {r} 0H{w - r}Q{w} 0 {w} {r}V{h}Z" if r > 0 else f"M0 0H{w}V{h}H0Z")
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{w:g}" height="{h:g}" viewBox="0 0 {w:g} {h:g}">'
            f'<path d="{path}" fill="{color}"/></svg>')


def histogram_bars(distribution: HoldingDistribution) -> list[tuple[str, float, str, bool]]:
    """(axis label, bar height, label above, full) per column: heights in percent of the tallest, at least 2 for a
    non-empty one (``height: N%`` of the 98px area, rounded), labels for columns with ≥ 5 % of the samples."""
    peak = max(distribution.holders) or 1
    total = distribution.sample_count or 1
    last = len(distribution.holders) - 1
    bars = []
    for owned, count in enumerate(distribution.holders):
        share = count / total
        label = f"{round(share * 100)}%" if count and share >= HIST_LABEL_MIN_SHARE else ""
        percent_height = max(2, round(count / peak * 100)) if count else 0
        height = percent_height / 100 * HIST_AREA
        if label:
            # The label and the bar share the 98px area: a bar that would push its label out shrinks.
            height = min(height, HIST_AREA - HIST_LABEL)
        bars.append(("全" if owned == last else str(owned), height, label, owned == last))
    return bars


def _histogram(distribution: HoldingDistribution):
    """``.fc-dist``: 「每人持有几名」 14/600 --text-3, 6 above the chart; per column the bar (#7fa9cc, the full one
    --accent) with its share 14/700 --text-2 (gold) 3 above it, and the count 14px --text-3 (「全」 gold 800) 4 below."""
    bars = histogram_bars(distribution)
    width = (FC_DIST - HIST_GAP * (len(bars) - 1)) / len(bars)
    columns = []
    for axis, height, label, full in bars:
        bar = None
        if height > 0:
            svg = _bar_svg(width, height, "#f8d52e" if full else HIST_COLOR)
            bar = b.image(svg_uri(svg, pixel_ratio=PIXEL_RATIO), alt="", fit="fill",
                          style={"width": width, "height": round(height, 3), "shrink": 0})
        area = ef.column(
            ef.text(label, 14, weight=700, color=GOLD if full else "text2", wrap=False,
                    margin=[0, 0, 3, 0]) if label else None,
            bar,
            height=HIST_AREA, justify="end", align="center", shrink=0,
        )
        columns.append(ef.column(
            area,
            ef.text(axis, 14, weight=700 if full else 400, color=GOLD if full else "text3", wrap=False,
                    margin=[4, 0, 0, 0]),
            width=width, align="center", shrink=0,
        ))
    return ef.column(
        ef.text("每人持有几名", 14, weight=700, color="text3", margin=[0, 0, 6, 0]),
        ef.row(*columns, gap=HIST_GAP, align="end", height=HIST_HEIGHT),
        width=FC_DIST, shrink=0,
    )


def _standout(caption: str, operator: OperatorOwnership | None, value: str, art: OwnershipArt, *, indent: float):
    """``.fc-op``: caption 14/600 --text-2; 6 under it a 44px avatar, 10, the name 16/800 over the value 15/700
    --text-2."""
    if operator is None:
        body = ef.text("--", 16, weight=700, color="text3", margin=[6, 0, 0, 0])
    else:
        body = ef.row(
            _avatar(art, operator, FC_AVATAR, 11, outline=True),
            ef.column(ef.text(operator.name, 16, weight=700, max_lines=1),
                      ef.text(value, 15, weight=700, color="text2", line=19 / 15, margin=_raised(STRUT_LIFT_15)),
                      grow=1, minWidth=0),
            gap=10, margin=[6, 0, 0, 0],
        )
    return ef.column(ef.text(caption, 14, weight=700, color="text2"), body,
                     width=(FC_COLUMNS[2] - 21) / 2, shrink=0, padding=[0, 0, 0, indent])


def _collection_row(row: CollectionRow, art: OwnershipArt):
    distribution = row.distribution
    if distribution is not None:
        big = (percent(distribution.full_rate), f"{distribution.full_count:,} / {distribution.sample_count:,} 人")
    else:
        big = ("--", f"{row.sample_count:,} 人样本")
    name = ef.column(
        ef.text(row.label, 18, weight=700, wrap=False),
        ef.text(f"共 {len(row.operators)} 名", 14, color="text3", margin=[2, 0, 0, 0]),
        width=FC_COLUMNS[0], shrink=0,
    )
    figure = ef.column(
        ef.text("全收集", 14, weight=700, color="text2"),
        ef.text(big[0], 38, weight=700, color=GOLD if distribution is not None else "text3", line=1.1,
                margin=[2, 0, 0, 0], wrap=False),
        # An inline run in the block's 16px line: a 19px line box.
        ef.text(big[1], 14, color="text3", line=19 / 14, margin=_raised(STRUT_LIFT)),
        width=FC_COLUMNS[1], shrink=0,
    )
    chart = _histogram(distribution) if distribution is not None else b.stack(
        style={"width": FC_DIST, "shrink": 0, "gap": 0})
    half = lambda operator: percent(operator.ownership_rate) if operator else ""
    maxed = lambda operator: percent(max_potential_rate(operator)) if operator else ""
    standouts = ef.column(
        ef.row(_standout("最多人持有", row.most, half(row.most), art, indent=0),
               _standout("最少人持有", row.least, half(row.least), art, indent=16), align="start"),
        ef.row(_standout("满潜率最高", row.best, maxed(row.best), art, indent=0),
               _standout("满潜率最低", row.worst, maxed(row.worst), art, indent=16), align="start"),
        gap=12, width=FC_COLUMNS[2], shrink=0, padding=[0, 0, 0, 20],
        border={"left": {"width": 1, "color": "line"}},
    )
    return ef.row(name, figure, chart, standouts, gap=FC_GAP, padding=FC_PADDING, background="block", radius=14)


def _collection(report: OwnershipStatsReport, art: OwnershipArt):
    segment = overview_segment(report)
    rows = collection_rows(segment) if segment is not None else []
    if not rows:
        return None
    return _panel(_section("6星干员收集概况", "不含管理员"),
                  ef.column(*(_collection_row(row, art) for row in rows), gap=12))


def _summary_track(rate: float | None):
    """``.sum-track``: 10px pill #dce3e8 with a 1px inset line; the fill #2c63a8 at the rounded percentage
    (at least 2)."""
    fill_pct = 0 if rate is None else max(2, min(100, round(rate * 100)))
    fill = fill_pct and b.stack(style={"width": f"{fill_pct}%", "height": 10, "radius": 5, "background": INFO,
                                       "gap": 0})
    return b.stack(fill or None, style={"height": 10, "radius": 5, "background": TRACK, "gap": 0, "grow": 1,
                                        "minWidth": 0, "shadow": "inset 0 0 0 1px rgba(23,27,31,0.07)"})


def _summary_box(title: str, kind: str, segments: list[OwnershipStatsSegment], width: float):
    """``.sum-box`` with the matrix rows: --block, radius 14, padded 16 / 18; the title 17/800 with a fading line
    10 below; a head row of server names 14/600 --text-3, then one row per label: the label 15/800 in 76, per
    server a track and the value 15/800 right-aligned in 54 (8 apart); rows padded 6, 1px --line-soft between."""
    inner = width - 36
    columns = len(segments)
    cell = (inner - 76 - 14 * columns) / columns
    labels: list[str] = []
    for segment in segments:
        for item in (segment.professions if kind == "profession" else segment.rarities):
            if item.label not in labels:
                labels.append(item.label)

    def find(segment: OwnershipStatsSegment, label: str):
        items = segment.professions if kind == "profession" else segment.rarities
        return next((item for item in items if item.label == label), None)

    def line(*children: Any, top: bool):
        return ef.row(*children, gap=14, padding=[6, 0],
                      border={"top": {"width": 1, "color": "lineSoft"}} if top else None)

    rows = [line(b.stack(style={"width": 76, "shrink": 0, "gap": 0}),
                 *(ef.text(REGION_LABELS.get(segment.region, segment.region), 14, weight=700, color="text3",
                           width=cell, shrink=0) for segment in segments), top=False)]
    for label in labels:
        cells = []
        for segment in segments:
            item = find(segment, label)
            rate = item.collection_rate if item is not None else None
            cells.append(ef.row(_summary_track(rate),
                                ef.text(percent(rate) if item is not None else "—", 15, weight=700, width=54,
                                        shrink=0, textAlign="end"),
                                gap=8, width=cell, shrink=0))
        shown = label
        if kind == "rarity":
            # Observed operators without a rarity are grouped under 0.
            shown = f"{label}★" if label.isdigit() and int(label) > 0 else "未知"
        rows.append(line(ef.text(shown, 15, weight=700, width=76, shrink=0, max_lines=1), *cells, top=True))
    head = ef.row(ef.text(title, 17, weight=700, wrap=False), _fade_line(), gap=10, margin=[0, 0, 10, 0])
    return ef.column(head, *rows, width=width, shrink=0, padding=[16, 18], background="block", radius=14)


def _averages(report: OwnershipStatsReport):
    segments = [segment for segment in shown_segments(report) if segment.valid_sample_count > 0]
    if not segments:
        return None
    width = (PANEL_INNER - 16) / 2
    return _panel(
        _section("平均收集率", gap=22),
        ef.row(_summary_box("按职业平均收集率", "profession", segments, width),
               _summary_box("按稀有度平均收集率", "rarity", segments, width), gap=16, align="stretch"),
    )


def overview_document(report: OwnershipStatsReport, art: OwnershipArt | None = None, *, pages: int = 1
                      ) -> PortableDocument:
    art = art or OwnershipArt()
    return _page(report, _samples(report), _collection(report, art), _averages(report), page=1, pages=pages)


# --- list pages ---------------------------------------------------------------------------------------------------


def _group_head(label: str, count: int, *, grow: bool = True):
    """``.rl-group``: the group 17/800, 10, its count 14/600 --text-2 on --block-2 (radius 6, padded 1 / 8), 10,
    a fading line."""
    tag = b.stack(ef.text(f"{count} 名", 14, weight=700, color="text2"),
                  style={"padding": [1, 8], "radius": 6, "background": "block2", "gap": 0, "shrink": 0})
    return ef.row(ef.text(label, 17, weight=700, wrap=False), tag, _fade_line(), gap=10, grow=1 if grow else None,
                  minWidth=0)


def _bar(operator: OperatorOwnership):
    """``.op-bar-track``: 24 high, radius 6, the segments side by side, their labels 14/700 centred."""
    segments = []
    for key, width, label in bar_segments(operator):
        background = None
        if key == "unknown" and round(width * PIXEL_RATIO) > 0:
            src = svg_uri(_stripes_svg(width, TRACK_HEIGHT), pixel_ratio=PIXEL_RATIO)
            background = [b.image_layer(src, size=round(width, 2))]
        segments.append(b.stack(
            ef.text(label, 14, weight=700, color=BUCKET_TEXT[key], wrap=False) if label else None,
            style={"width": round(width, 3), "height": TRACK_HEIGHT, "background": BUCKET_COLORS[key], "gap": 0,
                   "shrink": 0, "align": "center", "justify": "center"},
            background=background,
        ))
    return b.card(*segments, direction="row", style={
        "width": TRACK_WIDTH, "height": TRACK_HEIGHT, "radius": 6, "background": TRACK, "padding": 0, "gap": 0,
        "shrink": 0, "shadow": "none",
    })


def _rank_row(operator: OperatorOwnership, rank: int, art: OwnershipArt, *, shaded: bool):
    """``.rl``: rank 14/700 --text-3 right-aligned in 30, the 34px avatar (radius 9), the name 16/800 with the
    profession 14px --text-3 (8 apart, on a baseline) in 200, the rate 17/800 right-aligned in 82, 「N 人持有」
    14px --text-3 in 76, the bar; 12 apart, padded 5 / 10, radius 8, every second row --row-alt."""
    identity = ef.row(
        ef.text(operator.name, 16, weight=700, max_lines=1, shrink=1, minWidth=0),
        ef.text(operator.profession, 14, color="text3", wrap=False, shrink=0),
        gap=8, align="baseline", width=RL_COLUMNS[2], shrink=0, margin=_raised(IDENTITY_LIFT),
    )
    held = f"{operator.owned_count:,} 人持有" if operator.sample_count else "无有效样本"
    return ef.row(
        ef.text(str(rank), 14, weight=700, color="text3", width=RL_COLUMNS[0], shrink=0, textAlign="end"),
        _avatar(art, operator, RL_COLUMNS[1], 9),
        identity,
        ef.text(percent(operator.ownership_rate), 17, weight=700, width=RL_COLUMNS[3], shrink=0, textAlign="end",
                wrap=False),
        ef.text(held, 14, color="text3", width=RL_COLUMNS[4], shrink=0, wrap=False),
        _bar(operator),
        gap=RL_GAP, padding=RL_PADDING, radius=8, background="rowAlt" if shaded else None,
    )


def _tile(operator: OperatorOwnership, art: OwnershipArt):
    """``.fd``: --row-alt, radius 10, padded 8 / 4; the 40px avatar (radius 10), the name 14/800 4 below, the rate
    14px --text-2."""
    return ef.column(
        _avatar(art, operator, TILE_AVATAR, 10),
        ef.text(operator.name, 14, weight=700, max_lines=1, margin=[4, 0, 0, 0], maxWidth=TILE_WIDTH - 8),
        ef.text(percent(operator.ownership_rate), 14, color="text2", wrap=False),
        width=TILE_WIDTH, shrink=0, align="center", padding=[8, 4], radius=10, background="rowAlt",
    )


def _folded(rarity: int, operators: list[OperatorOwnership], sample_count: int, art: OwnershipArt):
    """``.fd-group`` + ``.fd-grid``: the group head with 平均持有率 and 持有者满潜率 (gold) on the right (14/600
    --text-3 captions, 16/800 values, 18 apart), 8 above ten columns of tiles, 8 apart."""
    average, maxed = group_summary(operators, sample_count)

    def figure(caption: str, value: str, color: str):
        # ``<span>caption <b>value</b></span>``: one 19px line on the 16px value's baseline, a 4px space between.
        return ef.row(ef.text(caption, 14, weight=700, color="text3", wrap=False),
                      ef.text(value, 16, weight=700, color=color, wrap=False), gap=4, align="baseline",
                      margin=_raised(FIGURE_LIFT))

    head = ef.row(
        _group_head(group_label(rarity), len(operators)),
        ef.row(figure("平均持有率", percent(average), "text"), figure("持有者满潜率", percent(maxed), GOLD), gap=18),
        gap=18, margin=[18, 0, 8, 0],
    )
    rows = [ef.row(*(_tile(operator, art) for operator in operators[start:start + TILE_COLUMNS]), gap=TILE_GAP)
            for start in range(0, len(operators), TILE_COLUMNS)]
    return [head, ef.column(*rows, gap=TILE_GAP)]


def list_chunks(segment: OwnershipStatsSegment) -> list[tuple[int, list[OperatorOwnership], bool]]:
    """The server's list pages: (first rank, 6★ rows, folded groups follow). One page unless the 6★ list is longer
    than ``ROWS_PER_PAGE``."""
    ranked = [operator for operator in segment.operators if operator.rarity >= 6]
    chunks = [(start + 1, ranked[start:start + ROWS_PER_PAGE], False)
              for start in range(0, len(ranked), ROWS_PER_PAGE)] or [(1, [], False)]
    first, rows, _ = chunks[-1]
    chunks[-1] = (first, rows, True)
    return chunks


def list_document(report: OwnershipStatsReport, segment: OwnershipStatsSegment, art: OwnershipArt | None = None, *,
                  first_rank: int = 1, rows: list[OperatorOwnership] | None = None, folded: bool = True,
                  page: int = 2, pages: int = 2) -> PortableDocument:
    art = art or OwnershipArt()
    if rows is None:
        rows = [operator for operator in segment.operators if operator.rarity >= 6]
    region = REGION_LABELS.get(segment.region, segment.region)
    body: list[Any] = [_legend([0, 0, 16, 0])]
    if rows:
        six = sum(1 for operator in segment.operators if operator.rarity >= 6)
        body.append(ef.column(_group_head(group_label(rows[0].rarity), six), margin=[0, 0, 6, 0]))
        body += [_rank_row(operator, first_rank + index, art, shaded=index % 2 == 1)
                 for index, operator in enumerate(rows)]
    if folded:
        for rarity, operators in rarity_groups(segment):
            if rarity >= 6:
                continue
            body += _folded(rarity, operators, segment.valid_sample_count, art)
    return _page(report, _panel(_section(f"{region}干员持有率", f"{segment.valid_sample_count:,} 份有效样本"), *body),
                 page=page, pages=pages, region=segment.region)


# --- drawing ------------------------------------------------------------------------------------------------------


def list_segments(report: OwnershipStatsReport) -> list[OwnershipStatsSegment]:
    return [segment for segment in shown_segments(report) if segment.valid_sample_count > 0]


def documents(report: OwnershipStatsReport, art: OwnershipArt) -> list[PortableDocument]:
    """The overview, then each server's list (总计 first when there are two servers)."""
    plans = [(segment, chunk) for segment in list_segments(report) for chunk in list_chunks(segment)]
    pages = 1 + len(plans)
    docs = [overview_document(report, art, pages=pages)]
    for index, (segment, (first, rows, folded)) in enumerate(plans, start=2):
        docs.append(list_document(report, segment, art, first_rank=first, rows=rows, folded=folded, page=index,
                                  pages=pages))
    return docs


async def load_art(report: OwnershipStatsReport) -> OwnershipArt:
    """Avatars through the asset lane (inline bytes), scaled off the loop. A miss leaves the initial and marks the
    render incomplete (``rendering.health``)."""
    from ..cold_start import REMOTE_ASSET_NAMESPACE, note_remote_assets
    from .cards import _prepare_assets

    urls = image_urls(report)
    await note_remote_assets(urls, namespace=REMOTE_ASSET_NAMESPACE)
    assets = await _prepare_assets(urls, inline=True)
    return await asyncio.to_thread(prepare_art, assets.contents)


async def render_ownership_pages(report: OwnershipStatsReport, art: OwnershipArt) -> tuple[bytes, ...]:
    """Every page, rendered at once. Building measures label widths and bakes the watermark with Pillow."""
    docs = await asyncio.to_thread(documents, report, art)
    return await render_pages([
        (lambda doc=doc, index=index: ef.render(doc, width=WIDTH, padding=PADDING,
                                                                 pixel_ratio=PIXEL_RATIO, label=f"ownership-{index}"))
        for index, doc in enumerate(docs, start=1)
    ])


async def draw_ownership_stats(report: OwnershipStatsReport) -> tuple[bytes, ...]:
    """The overview and one list per server with samples."""
    return await render_ownership_pages(report, await load_art(report))


__all__ = [
    "OwnershipArt",
    "bar_segments",
    "collection_rows",
    "documents",
    "draw_ownership_stats",
    "histogram_bars",
    "image_urls",
    "list_document",
    "load_art",
    "operator_avatar_url",
    "overview_document",
    "prepare_art",
    "render_ownership_pages",
    "shown_segments",
]
