"""资源流水卡（/ef 资源流水）：Afterglow 版，定稿 /home/otae/style_audit/out/restyle_A/A_currency_r4.png。

标准表头（小标 OFFICIAL：数据直连官方客服资源流水接口；水印 LEDGER），副标题「角色 · 时间段 · 类型」，
右侧 56px 记录总数。第一块面板：每种资源一格（--block 底、6px 资源色左条），名称与条数、期末余额
（42px）与期初、细线下获取 / 消耗 / 净变化。中间按金额绘制获取来源或消耗去向环形图。下方“流水类型明细”小节，每种资源一栏（色点 +
名称、按原因汇总 · N 类），栏间 1px 竖线；栏内「获取类型」「消耗类型」两块，各是按原因合计的表
（原因、次数、数额）。

数额颜色按定稿：获取绿、消耗与负的净变化红、正的净变化蓝。原因按 (获取 / 消耗, 原因码) 归并，
每栏行数以原因码种类为上限（已知 25 种），所以和旧卡一样总是一张图。
"""

from __future__ import annotations

import asyncio
from collections import Counter
from collections.abc import Sequence
from datetime import date
from functools import lru_cache

from afterglow_frame import builders as b
from PIL import Image, ImageDraw

from ..account.currency.service import (
    CurrencyLogSummary,
    CurrencyReasonSummary,
    change_type_name,
    currency_name,
)
from . import donut
from . import shell as ef

SOURCE_NOTE = "数据来自官方资源流水接口"
RANGE_NOTE = "接口仅查源石/嵌晶玉近 90 天、武库配额近 30 天，更早依赖本地增量保存"
INTERNATIONAL_RANGE_NOTE = "Gryphline 标注可查询近 90 天，实际范围以返回记录和本地备份为准"
MINUS = "−"
#: ``.x-panel`` content width: 1280 - 2 × 30 page - 2 × 28 panel padding.
PANEL_INNER = 1164
#: ``.currency-summary-grid`` / ``.currency-detail-grid`` gaps.
SUMMARY_GAP = 12
DETAIL_GAP = 28
#: ``.x-sect`` margin-bottom.
SECTION_GAP = 18
#: Resource colours (``--cur-c``), by currency type: 源石, 嵌晶玉, 武库配额.
CURRENCY_COLORS = {1: "#c48a1d", 2: "#a84674", 3: "#2c63a8"}
PALETTES = {1: donut.STONE, 2: donut.JADE, 3: donut.STANDARD}
MAX_SECTORS = 5
OTHER_CURRENCY = "fill"
GAIN = "#267850"
CONSUME = "#b84b44"
NET_UP = "#2c63a8"
#: ``.currency-summary-card``: 6px left bar, then 18 / 22 / 16 / 18 padding.
SUMMARY_BAR = 6
SUMMARY_PADDING = [18, 22, 16, 18]
#: ``.reason-group``: 14 / 16 / 10 padding.
GROUP_PADDING = [14, 16, 10, 16]
#: ``.cur-table td``: 7 / 2 padding; the count cell keeps 10 on its right; ``border-spacing: 0 2px``.
CELL_PADDING = 2
COUNT_RIGHT = 10
ROW_PADDING = 7
ROW_SPACING = 2
#: Card-side glyph shifts on top of shell.GLYPH_DROP, measured in context against the approved r4 HTML in
#: Chromium (ink centroid relative to its container, same data). Chrome sets the 17px and 19px bold numbers
#: half a pixel higher than the shared values put them, the 22px names, the 16px reasons and the section
#: count lower; the other cards measure those pairs differently, so the corrections stay here.
NUMBER_LIFT = 0.5
NAME_DROP = 0.5
TITLE_LIFT = 0.5
COUNT_DROP = 1.0
#: Chrome lays the header out 170.39 high and paints what follows on whole pixels (216.0); the shell's header
#: is 170.5, so the content below it moves up by the difference to land where the design has it.
HEADER_SNAP = 0.5


def _raised(by: float, top: float = 0, right: float = 0, bottom: float = 0, left: float = 0) -> list[float]:
    """A text margin that moves its glyphs up by ``by`` and keeps its box where it was."""
    return [top - by, right, bottom + by, left]


# --- numbers ----------------------------------------------------------------------------------------------------------


def number(value: int | None) -> str:
    return "--" if value is None else f"{value:,}"


def signed(value: int) -> str:
    """Thousands with a sign; the minus is U+2212 like the design; zero has none."""
    if value > 0:
        return f"+{value:,}"
    if value < 0:
        return f"{MINUS}{-value:,}"
    return "0"


def _tone(value: int, color: str) -> str:
    """Zero stays in --text: only a real gain or spend is coloured."""
    return color if value else "text"


def _net_color(value: int) -> str:
    return NET_UP if value > 0 else CONSUME if value < 0 else "text"


@lru_cache(maxsize=32)
def _font(weight: int, size: int):
    from PIL import ImageFont

    name = "Bold" if weight >= 600 else "Regular"
    return ImageFont.truetype(str(ef.BOLD_FONT.with_name(f"HarmonyOS_Sans_SC_{name}.ttf")), size)


def text_width(content: str, size: int, weight: int = 400) -> int:
    """A run's width as Chrome laid out the design's number columns: each glyph advance rounded to whole
    pixels (measured: the count column edges land within 0.5px of the design this way, ~0.7px left of it
    with the exact advances)."""
    font = _font(weight, size)
    return sum(round(font.getlength(char)) for char in content)


# --- header ---------------------------------------------------------------------------------------------------------


def _total(total: int):
    """``.x-head-big``: 56/700 line 1, then 6 later ``条`` 18px Regular white 60 %, on one baseline."""
    return ef.row(
        ef.text(f"{total:,}", 56, weight=700, color="headText", line=1.0, wrap=False),
        ef.text("条", 18, color="headText2", wrap=False),
        gap=6, align="baseline",
    )


def subtitle(role_label: str, period: str, change_type: int) -> str:
    return " · ".join(part for part in (role_label, period, f"类型 {change_type_name(change_type)}") if part)


# --- summary panel --------------------------------------------------------------------------------------------------


def _color(summary: CurrencyLogSummary) -> str:
    return CURRENCY_COLORS.get(summary.currency_type, OTHER_CURRENCY)


def _metric(label: str, value: str, color: str, width: float):
    """``.currency-summary-metrics span``: 14/600 (Bold) --text-2, 4 below the value 19/700 line 1.1."""
    return ef.column(
        ef.text(label, 14, weight=700, color="text2"),
        ef.text(value, 19, weight=700, color=color, line=1.1, wrap=False, margin=_raised(NUMBER_LIFT, top=4)),
        width=width, shrink=0,
    )


def _summary_card(summary: CurrencyLogSummary, width: float):
    inner = width - SUMMARY_BAR - SUMMARY_PADDING[1] - SUMMARY_PADDING[3]
    metric = (inner - 2 * 8) / 3
    # ``align-items: baseline`` rows, laid out as Chrome placed them: a 14px run beside 22px normal text
    # starts 7 lower (ascent 20 vs 13); beside the 42px balance (line 1.05) 23 lower.
    head = ef.row(
        ef.text(currency_name(summary.currency_type), 22, weight=700, max_lines=1, shrink=1, minWidth=0,
                margin=_raised(-NAME_DROP)),
        ef.spacer(),
        ef.text(f"{len(summary.records):,} 条", 14, color="text3", wrap=False, shrink=0, margin=[7, 0, 0, 10]),
        align="start",
    )
    balance = ef.row(
        ef.text(number(summary.closing), 42, weight=700, line=1.05, wrap=False, shrink=0),
        ef.text(f"期末 · 期初 {number(summary.opening)}", 14, color="text3", wrap=False, margin=[23, 0, 0, 0]),
        gap=10, align="start", margin=[8, 0, 0, 0],
    )
    def amount(value: int) -> str:
        return signed(value) if summary.records else "--"

    metrics = ef.row(
        _metric("获取", amount(summary.gain), _tone(summary.gain, GAIN), metric),
        _metric("消耗", amount(-summary.consume), _tone(summary.consume, CONSUME), metric),
        _metric("净变化", amount(summary.net), _net_color(summary.net), metric),
        gap=8, align="start", margin=[12, 0, 0, 0],
    )
    divider = b.stack(style={"height": 1, "background": "line", "gap": 0, "margin": [14, 0, 0, 0]})
    return ef.column(
        head, balance, divider, metrics,
        width=width, shrink=0, background="block", radius=14, padding=SUMMARY_PADDING,
        border={"left": {"width": SUMMARY_BAR, "color": _color(summary)}},
    )


def _panel(*children, gap: float = 16, top: float = 0):
    """shell.panel, optionally pulled up by ``top``."""
    return b.stack(*children, style={"background": "panel", "radius": 18, "shadow": "panel", "padding": [26, 28],
                                     "gap": gap, "margin": [-top, 0, 0, 0]})


def _summary_panel(summaries: Sequence[CurrencyLogSummary]):
    width = (PANEL_INNER - SUMMARY_GAP * (len(summaries) - 1)) / len(summaries)
    return _panel(ef.row(*(_summary_card(summary, width) for summary in summaries), gap=SUMMARY_GAP,
                         align="stretch"), top=HEADER_SNAP)


# --- amount distribution ---------------------------------------------------------------------------------------------

def _shares(summary: CurrencyLogSummary, kind: str) -> list[tuple[str, int]]:
    """图上最多五项。具体原因按金额降序排列，合并项固定在末尾。"""
    amounts = Counter()
    for reason in summary.reasons:
        if reason.kind == kind and reason.amount > 0:
            amounts[reason.label] += reason.amount
    parts = amounts.most_common()
    # 三环并排时，低于 2% 的扇区弧长约为 9 px，多条引线的端点容易相互遮挡。
    total = sum(amounts.values())
    keep = min(MAX_SECTORS - 1, sum(n * 100 >= total * 2 for _, n in parts))
    if len(parts) - keep > 1:
        rest = parts[keep:]
        parts = parts[:keep] + [(f"其余 {len(rest)} 项", sum(n for _, n in rest))]
    return parts


def _percentage(value: int, total: int) -> str:
    result = f"{value / total:.1%}"
    if result == "0.0%":
        return "<0.1%"
    if result == "100.0%" and value < total:
        return ">99.9%"
    return result


def _chart(currency_type: int, caption: str, parts: list[tuple[str, int]], columns: int):
    total = sum(n for _, n in parts)
    color = CURRENCY_COLORS[currency_type]
    colors = donut.shades(PALETTES[currency_type], len(parts))
    width, radius = {1: (480, 124), 2: (460, 106), 3: (364, 86)}[columns]
    height = radius * 2 + 52
    cx, cy = width // 2, height // 2
    image = Image.new("RGB", (width * donut.SCALE, height * donut.SCALE), donut.PAPER)
    draw = ImageDraw.Draw(image)
    points = donut.draw_ring(draw, cx, cy, radius, parts, colors, reach=24 if columns == 3 else 40,
                             spacing=26, seam=.9)
    for x, y, align, _, value in points:
        donut.draw_text(draw, x, y, _percentage(value, total), 16 if columns == 3 else 18,
                        align=align, width=cx - abs(x - cx) - 2)
    donut.draw_text(draw, cx, cy - 15, caption, 17, donut.MUTED, "center")
    digits = number(total)
    natural_width = donut.font_at(30, True).getlength(digits) / donut.SCALE
    size = min(30, max(14, int(30 * radius * 1.08 / natural_width)))
    donut.draw_text(draw, cx, cy + 14, digits, size, color, "center")
    picture = donut.image_node(image, f"{caption} {digits}")

    lines = []
    label_size = 19 if columns == 1 else 16
    for index, ((label, amount), shade) in enumerate(zip(parts, colors, strict=True)):
        lines.append(ef.row(
            ef.column(width=12, height=12, radius=3, background=shade, shrink=0),
            ef.text(label, label_size, weight=500, grow=1, minWidth=0),
            ef.text(number(amount), label_size + 1, weight=700, color=color, wrap=False, shrink=0),
            ef.column(ef.text(_percentage(amount, total), label_size, weight=700, wrap=False),
                      width=label_size * 4, align="end", shrink=0),
            gap=8, padding=[8, 12], radius=10, background="block" if index % 2 == 0 else None,
        ))
    if columns == 1:
        return ef.row(picture, ef.column(*lines, gap=8, grow=1, minWidth=0), gap=24)
    return ef.column(ef.row(picture, justify="center"), ef.column(*lines, gap=4),
                     width=0, grow=1, minWidth=0, gap=12)


def _distribution_panel(summaries: Sequence[CurrencyLogSummary], change_type: int):
    kinds = ("consume",) if change_type == 2 else ("gain",)
    if len(summaries) == 1 and change_type == 0:
        kinds = ("gain", "consume")
    charts = []
    for summary in summaries:
        if summary.currency_type not in PALETTES:
            continue
        for kind in kinds:
            parts = _shares(summary, kind)
            if len(parts) >= 2:
                charts.append((summary.currency_type, kind, parts))
    if not charts:
        return None

    dual = len(kinds) == 2 and len(charts) == 2
    title = "获取来源" if charts[0][1] == "gain" else "消耗去向"
    if dual:
        title = f"{currency_name(charts[0][0])}收支分布"
    cells = []
    for currency_type, kind, parts in charts:
        if cells:
            cells.append(ef.vline())
        caption = currency_name(currency_type)
        if dual:
            caption = "获取" if kind == "gain" else "消耗"
        cells.append(_chart(currency_type, caption, parts, len(charts)))
    content = cells[0] if len(cells) == 1 else ef.row(*cells, gap=8, align="stretch")
    return _panel(ef.section_title(title), content, gap=SECTION_GAP)


# --- detail panel ---------------------------------------------------------------------------------------------------


def _detail_head(summary: CurrencyLogSummary):
    """``.currency-detail-panel-head``: an 8px dot (radius 3, ``vertical-align: 2px``: 10 below the top of the
    22px line), 8 gap, the name 22/800; the reason count 14px --text-3 on the right (7 lower, baseline);
    12 padding and a 1px --line under it, 12 margin."""
    dot = b.stack(style={"width": 8, "height": 8, "radius": 3, "background": _color(summary), "gap": 0,
                         "shrink": 0, "margin": [10, 8, 0, 0]})
    return ef.row(
        dot,
        ef.text(currency_name(summary.currency_type), 22, weight=700, max_lines=1, shrink=1, minWidth=0,
                margin=_raised(-NAME_DROP)),
        ef.spacer(),
        ef.text(f"按原因汇总 · {len(summary.reasons)} 类", 14, color="text3", wrap=False, shrink=0,
                margin=[7, 0, 0, 10]),
        align="start", padding=[0, 0, 12, 0], margin=[0, 0, 12, 0],
        border={"bottom": {"width": 1, "color": "line"}},
    )


def _amount(row: CurrencyReasonSummary) -> str:
    return signed(row.amount if row.kind == "gain" else -row.amount)


def _cell(content, width: float, padding: list[float]):
    """A right-aligned number cell as wide as Chrome made the column; takumi's slightly wider glyphs
    overflow to the left instead of wrapping."""
    return ef.row(content, width=width, shrink=0, justify="end", padding=padding)


def _table(rows: Sequence[CurrencyReasonSummary], color: str):
    """``.cur-table``: reason (16 Regular, wraps), count (14px --text-3, right) and amount (17/700, right);
    the two number columns as wide as their widest cell, rows 7 / 2 padded, 2 apart, a 1px --line-soft
    line on top of every row after the first."""
    counts = [f"{row.count:,} 次" for row in rows]
    amounts = [_amount(row) for row in rows]
    count_width = max(text_width(value, 14) for value in counts) + CELL_PADDING + COUNT_RIGHT
    amount_width = max(text_width(value, 17, 700) for value in amounts) + 2 * CELL_PADDING
    lines = []
    for index, (row, count, amount) in enumerate(zip(rows, counts, amounts)):
        lines.append(ef.row(
            ef.text(row.label, 16, max_lines=2, grow=1, shrink=1, minWidth=0,
                    padding=[0, CELL_PADDING], margin=_raised(-NAME_DROP)),
            _cell(ef.text(count, 14, color="text3", wrap=False, shrink=0), count_width,
                  [0, COUNT_RIGHT, 0, CELL_PADDING]),
            _cell(ef.text(amount, 17, weight=700, color=color, wrap=False, shrink=0,
                          margin=_raised(NUMBER_LIFT)), amount_width,
                  [0, CELL_PADDING]),
            align="center", padding=[ROW_PADDING, 0],
            border={"top": {"width": 1, "color": "lineSoft"}} if index else None,
        ))
    return ef.column(*lines, gap=ROW_SPACING, padding=[ROW_SPACING, 0])


def _group(title: str, total: str, rows: Sequence[CurrencyReasonSummary], *, gain: bool, empty: str):
    """``.reason-group``: --block, radius 14; the head 16/700 (消耗 in --text-2) with the total 17/700 on the
    right (1 lower, baseline), 8 padding and a 1px --line under it, 8 margin; then the table."""
    color = GAIN if gain else CONSUME
    head = ef.row(
        ef.text(title, 16, weight=700, color="text" if gain else "text2", wrap=False, margin=[1, 0, 0, 0]),
        ef.spacer(),
        ef.text(total, 17, weight=700, color=color if rows else "text", wrap=False, margin=_raised(NUMBER_LIFT)),
        align="start", padding=[0, 0, 8, 0], margin=[0, 0, 8, 0],
        border={"bottom": {"width": 1, "color": "line"}},
    )
    body = _table(rows, color) if rows else ef.row(
        ef.text(empty, 14, color="text3"), padding=12, radius=10, background="block")
    return ef.column(head, body, background="block", radius=14, padding=GROUP_PADDING)


def _detail(summary: CurrencyLogSummary, change_type: int, width: float):
    gains = [row for row in summary.reasons if row.kind == "gain"]
    consumes = [row for row in summary.reasons if row.kind != "gain"]
    groups = [
        change_type != 2 and _group("获取类型", signed(summary.gain), gains, gain=True, empty="无获取记录"),
        change_type != 1 and _group("消耗类型", signed(-summary.consume), consumes, gain=False,
                                    empty="无消耗记录"),
    ]
    return ef.column(_detail_head(summary), ef.column(*groups, gap=14), width=width, shrink=0)


def _section_title(title: str, count: str):
    """shell.section_title (28/800 title, fading hairline, 17px count) with this card's measured shifts."""
    fade = b.stack(style={"grow": 1, "height": 1, "background": "transparent", "gap": 0},
                   background=[b.gradient_layer(["#e1e6ea", "rgba(225,230,234,0)"], angle=90)])
    return ef.row(ef.text(title, 28, weight=700, margin=_raised(TITLE_LIFT)), fade,
                  ef.text(count, 17, color="text3", margin=_raised(-COUNT_DROP)), gap=16)


def _divider():
    """``.currency-detail-panel + .currency-detail-panel::before``: 1px --line, 14 left of the column,
    4 in from its top and bottom."""
    half = DETAIL_GAP / 2
    return b.stack(style={"width": 1, "background": "line", "gap": 0, "shrink": 0,
                          "margin": [4, half - 1, 4, half]})


def _detail_panel(summaries: Sequence[CurrencyLogSummary], change_type: int, total: int):
    title = _section_title("流水类型明细", "按获取 / 消耗原因合计")
    if not total:
        return _panel(title, ef.empty_block("所选时间段内没有流水记录"), gap=SECTION_GAP)
    width = (PANEL_INNER - DETAIL_GAP * (len(summaries) - 1)) / len(summaries)
    columns = []
    for index, summary in enumerate(summaries):
        column = _detail(summary, change_type, width)
        # The line runs as tall as the column it precedes (``align-items: start``: columns keep their height).
        columns.append(ef.row(_divider(), column, align="stretch") if index else column)
    return _panel(title, ef.row(*columns, align="start"), gap=SECTION_GAP)


# --- document -------------------------------------------------------------------------------------------------------


def currency_log_document(
    summaries: Sequence[CurrencyLogSummary],
    *,
    role_label: str,
    start: date,
    end: date,
    change_type: int,
    period_label: str = "",
    quota_start: date | None = None,
    international: bool = False,
):
    total = sum(len(summary.records) for summary in summaries)
    period = period_label or f"{start.isoformat()} ~ {end.isoformat()}"
    header = ef.header("资源流水汇总", source="OFFICIAL", watermark="LEDGER",
                       subtitle=subtitle(role_label, period, change_type), side=_total(total))
    note = INTERNATIONAL_RANGE_NOTE if international else RANGE_NOTE
    if international and not total:
        note = "Gryphline 近 90 天的记录可能有延迟，余额请在游戏内核对"
    if quota_start:
        note = f"武库配额最早 {quota_start.isoformat()}，{note}"
    if summaries:
        panels = (
            _summary_panel(summaries),
            _distribution_panel(summaries, change_type) if total else None,
            _detail_panel(summaries, change_type, total),
        )
    else:
        panels = (ef.empty_block("没有选择资源类型"),)
    return ef.page(*panels, header=header, grid_src=donut.grid_src(),
                   footer_left=SOURCE_NOTE, footer_right=note, title="资源流水汇总")


async def draw_currency_log_cards(
    summaries: Sequence[CurrencyLogSummary],
    *,
    role_label: str,
    start: date,
    end: date,
    change_type: int,
    period_label: str = "",
    quota_start: date | None = None,
    international: bool = False,
) -> tuple[bytes, ...]:
    """One PNG: every column is bounded by the reason codes, so the card never needs a second page."""
    # Measures the table columns and bakes the header watermark the first time (cached afterwards).
    document = await asyncio.to_thread(
        currency_log_document, summaries, role_label=role_label, start=start, end=end, change_type=change_type,
        period_label=period_label, quota_start=quota_start, international=international,
    )
    return (await ef.render(document, label="currency-log"),)


__all__ = ["currency_log_document", "draw_currency_log_cards", "signed", "subtitle", "text_width"]
