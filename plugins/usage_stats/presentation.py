"""指令统计的卡片面板（Afterglow 节点）与文本降级。"""

from __future__ import annotations

from datetime import datetime

from afterglow_frame import builders as b

from otae_bot.command_usage.store import UsageReport
from otae_bot.groups.features import plugin_label
from otae_bot.infrastructure.rendering import art_panel as p
from otae_bot.infrastructure.rendering.afterglow import svg_uri
from otae_bot.infrastructure.rendering.art_card import ArtCard

#: 插件占比条最多分几段，其余合成「其他」。
PLUGIN_SLICES = 5
PLUGIN_COLORS = ("#527fbe", "#7aa0d4", "#a5bcde", "#4f9a6a", "#c58a2c")
OTHER_COLOR = "#b8bcc4"
WEEKDAYS = "一二三四五六日"


def scope_label(report: UsageReport, days: int) -> str:
    where = "全局" if report.scope.is_global else "本群"
    if report.scope.plugin:
        where += f" · {plugin_label(report.scope.plugin)}"
    if days == 1:
        return f"{where} · 今天（{report.end:%m-%d}）"
    return f"{where} · 近 {days} 天（{report.start:%m-%d} ~ {report.end:%m-%d}）"


def _delta(current: int, previous: int) -> tuple[str, str]:
    if previous == 0:
        return ("新", "up") if current else ("持平", "flat")
    change = round((current - previous) / previous * 100)
    if change == 0:
        return "持平", "flat"
    return (f"+{change}%", "up") if change > 0 else (f"{change}%", "down")


#: 面板内宽；左栏（排行）与右栏按 1.08 : 1 分。
PANEL_WIDTH = 894
COLUMN_GAP = 28
LEFT_WIDTH = round((PANEL_WIDTH - COLUMN_GAP) * 1.08 / 2.08)
RIGHT_WIDTH = PANEL_WIDTH - COLUMN_GAP - LEFT_WIDTH
RULE = "rgba(82,127,190,0.14)"
DELTA_COLORS = {"up": "#4f9a6a", "down": "#d0505f", "flat": p.MUTED}
DAY_CHART_HEIGHT = 96


def _strip(report: UsageReport, days: int):
    sign, _ = _delta(report.total, report.previous_total)
    trend = "上期没有记录" if sign == "新" else f"较上期 {sign}"
    peak_day, peak = max(report.days, key=lambda item: item[1], default=("", 0))
    peak_text = f"峰值 {peak_day[5:]} · {peak:,} 次" if peak else "还没有调用"
    return p.stat_strip((
        ("总调用", f"{report.total:,}", "次", trend),
        ("活跃用户", f"{report.users:,}", "人", f"新面孔 {report.new_users} 人"),
        ("日均", f"{report.total / max(1, days):,.0f}", "次", peak_text),
        ("成功率", f"{report.success_rate:.1f}", "%", f"失败 {report.failures} 次 · 均耗时 {report.avg_ms / 1000:.1f} 秒"),
    ))


def _heading(title: str, note: str, *, first: bool = True):
    return b.stack(p.heading(title, note, bottom=6), style={"margin": [0 if first else 18, 0, 0, 0]})


def _ranking(report: UsageReport):
    if not report.commands:
        return [p.empty("这段时间还没有人用过指令。")]
    top = report.commands[0].count
    rows = []
    for index, row in enumerate(report.commands, 1):
        sign, kind = _delta(row.count, row.previous)
        share = row.count / report.total * 100 if report.total else 0
        lead = index <= 3
        rows.append(p.row(
            p.text(f"{index:02d}", 16, weight=700, color=p.ACCENT if lead else p.MUTED, width=28, shrink=0),
            p.column(
                b.text(
                    spans=[
                        b.span(row.label, font_size=17, font_weight=700, color=p.HEADING),
                        b.span(f"  {plugin_label(row.plugin)} · 均 {row.avg_ms / 1000:.1f}s", font_size=12, color=p.MUTED),
                    ],
                    style={"lineHeight": p.line_height(22, 17)},
                ),
                p.track(row.count / top, color=p.ACCENT if lead else p.ACCENT_SOFT, height=6),
                gap=4,
                grow=1,
                minWidth=0,
            ),
            p.column(
                p.text(f"{row.count:,}", 17, weight=700, color=p.HEADING, line_height=20, textAlign="end", tabularNumbers=True),
                p.text(f"{share:.1f}%", 12, color=p.MUTED, line_height=15, textAlign="end"),
                width=64,
                shrink=0,
            ),
            p.text(sign, 14, weight=700, color=DELTA_COLORS[kind], width=64, shrink=0, textAlign="end"),
            gap=10,
            padding=[5, 0],
            border={"top": {"width": 1, "color": RULE}} if index > 1 else None,
        ))
    return rows


def _share_svg(slices: list[tuple[str, int, str]], total: int, width: int, height: int = 16) -> str:
    x, rects = 0.0, []
    for _, count, color in slices:
        w = count / total * width
        rects.append(f'<rect x="{x:.2f}" y="0" width="{w + 0.5:.2f}" height="{height}" fill="{color}"/>')
        x += w
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">'
        f'<clipPath id="c"><rect width="{width}" height="{height}" rx="{height / 2}"/></clipPath>'
        f'<g clip-path="url(#c)">{"".join(rects)}</g></svg>'
    )


def _plugin_share(report: UsageReport):
    total = sum(count for _, count in report.plugins)
    if not total:
        return []
    slices = [(plugin_label(plugin), count, color) for (plugin, count), color in zip(report.plugins, PLUGIN_COLORS)]
    rest = sum(count for _, count in report.plugins[PLUGIN_SLICES:])
    if rest:
        slices.append(("其他", rest, OTHER_COLOR))
    legend = [
        p.row(
            b.stack(style={"width": 10, "height": 10, "radius": 3, "background": color, "shrink": 0}),
            p.text(name, 15, line_height=24, max_lines=1, grow=1, minWidth=0),
            p.text(f"{count / total * 100:.0f}%", 15, weight=700, color=p.HEADING, line_height=24),
            gap=8,
        )
        for name, count, color in slices
    ]
    src = svg_uri(_share_svg(slices, total, RIGHT_WIDTH), pixel_ratio=p.PIXEL_RATIO)
    return [
        b.image(src, alt="", style={"width": RIGHT_WIDTH, "height": 16, "margin": [4, 0, 10, 0]}),
        p.two_columns(legend, width=RIGHT_WIDTH, column_gap=18, row_gap=2),
    ]


def _bar_svg(width: float, height: float, color: str) -> str:
    r = min(4.0, width / 2, height)
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width:.2f}" height="{height:.2f}" viewBox="0 0 {width:.2f} {height:.2f}">'
        f'<path d="M0,{height:.2f}V{r:.2f}Q0,0 {r:.2f},0H{width - r:.2f}Q{width:.2f},0 {width:.2f},{r:.2f}V{height:.2f}Z" fill="{color}"/></svg>'
    )


def _day_bars(days: list[tuple[str, int]], today: str, bar_width: float, gap: int):
    # Long ranges have no per-day counts. Draw their bars as one image.
    if len(days) > 10:
        highlight = next((i for i, (day, _) in enumerate(days) if day == today), None)
        return p.bars([value for _, value in days], width=RIGHT_WIDTH, height=DAY_CHART_HEIGHT,
                      highlight=highlight, gap=gap)

    peak = max((count for _, count in days), default=0) or 1
    columns = []
    for day, value in days:
        height = max(2, round(value / peak * DAY_CHART_HEIGHT * 0.78))
        color = p.ACCENT if day == today else p.ACCENT_SOFT
        src = svg_uri(_bar_svg(bar_width, height, color), pixel_ratio=p.PIXEL_RATIO)
        columns.append(p.column(
            p.text(f"{value:,}", 12, weight=700, color=p.ACCENT if day == today else p.MUTED, textAlign="center"),
            b.image(src, alt="", fit="fill", style={"width": bar_width, "height": height}),
            width=bar_width,
            shrink=0,
            justify="end",
            align="center",
        ))
    return p.row(*columns, gap=gap, align="end", height=DAY_CHART_HEIGHT, padding=[0, 4],
                 border={"bottom": {"width": 2, "color": p.ACCENT_SOFT}})

def _days(report: UsageReport, today: str):
    inset, gap = (2, 3) if len(report.days) > 10 else (4, 10)
    count = max(1, len(report.days))
    bar_width = (RIGHT_WIDTH - 2 * inset - gap * (count - 1)) / count
    step = max(1, len(report.days) // 5)
    # 标签居中对齐各自的柱子，可以比柱子宽（30 天时只标 6 个左右）：按柱子中心排出每个标签的左边距。
    label_width = 56
    labels, cursor = [], 0.0
    for index, (day, _) in enumerate(report.days):
        if not (day == today or index % step == 0 or index == len(report.days) - 1):
            continue
        center = inset + index * (bar_width + gap) + bar_width / 2
        start = min(max(center - label_width / 2, cursor), RIGHT_WIDTH - label_width)
        labels.append(p.text("今天" if day == today else day[5:], 13, color=p.MUTED, width=label_width, shrink=0,
                             textAlign="center", margin=[0, 0, 0, start - cursor]))
        cursor = start + label_width
    return [
        _day_bars(report.days, today, bar_width, gap),
        p.row(*labels, padding=[4, 0, 0, 0]),
    ]


def _heat_svg(heat, width: float) -> str:
    peak = max((count for row in heat for count in row), default=0) or 1
    cell_width = (width - 2 * 23) / 24
    rects = []
    for weekday, row in enumerate(heat):
        for hour, value in enumerate(row):
            rects.append(
                f'<rect x="{hour * (cell_width + 2):.2f}" y="{weekday * 15}" width="{cell_width:.2f}" height="13" rx="2" '
                f'fill="#527fbe" fill-opacity="{0.07 + value / peak * 0.93:.2f}"/>'
            )
    height = len(heat) * 15 - 2
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width:.0f}" height="{height}" viewBox="0 0 {width:.0f} {height}">'
        + "".join(rects) + "</svg>"
    )


def _heat(report: UsageReport):
    width = RIGHT_WIDTH - 32
    days = p.column(*(p.text(f"周{WEEKDAYS[weekday]}", 11, color=p.MUTED, line_height=13) for weekday in range(len(report.heat))), gap=2, width=30, shrink=0)
    axis = p.row(
        b.stack(style={"width": 32, "shrink": 0}),
        *(p.text(label, 11, color=p.MUTED, width=(RIGHT_WIDTH - 32) / 4, shrink=0) for label in ("00", "06", "12", "18")),
        margin=[3, 0, 0, 0],
    )
    src = svg_uri(_heat_svg(report.heat, width), pixel_ratio=p.PIXEL_RATIO)
    heat = b.image(src, alt="", style={"width": width, "height": len(report.heat) * 15 - 2})
    return [
        p.row(days, heat, gap=2, align="start"),
        axis,
    ]


def _users(report: UsageReport):
    if not report.top_users:
        return None
    title = "使用量最高的用户" if report.scope.is_global else "最常用的群友"
    note = "全部群合计" if report.scope.is_global else "本群"
    rows = [
        p.row(
            p.text(str(index), 16, weight=700, color=p.ACCENT, width=18, shrink=0, line_height=26),
            p.text(user.name, 16, color=p.HEADING, line_height=26, max_lines=1, grow=1, minWidth=0),
            p.text(f"{user.count:,} 次", 13, color=p.MUTED, line_height=26),
            gap=8,
            align="baseline",
        )
        for index, user in enumerate(report.top_users, 1)
    ]
    return p.column(p.heading(title, note, bottom=6), p.two_columns(rows, width=PANEL_WIDTH, column_gap=18, row_gap=4), margin=[16, 0, 0, 0])


def panel(report: UsageReport, days: int, now: datetime):
    foot = p.foot(f"生成于 {now:%m-%d %H:%M}")
    if not report.total:
        return p.column(_strip(report, days), p.text("这段时间还没有人用过指令。", 17, color=p.MUTED, line_height=26), p.spacer(), foot, grow=1)
    right = []
    if not report.scope.plugin:
        right += [_heading("按插件", "调用占比"), *_plugin_share(report)]
    right += [_heading("每日调用", "今天" if days == 1 else f"近 {days} 天", first=not right), *_days(report, now.strftime("%Y-%m-%d"))]
    right += [_heading("活跃时段", "星期 × 小时，颜色越深越忙", first=False), *_heat(report)]
    return p.column(
        _strip(report, days),
        p.row(
            p.column(_heading("指令排行", f"前 {len(report.commands)} · 次数与占比 · 较上期"), *_ranking(report), width=LEFT_WIDTH, shrink=0),
            p.column(*right, width=RIGHT_WIDTH, shrink=0),
            gap=COLUMN_GAP,
            align="start",
        ),
        _users(report),
        p.spacer(),
        foot,
        grow=1,
    )


def build_card(report: UsageReport, days: int, now: datetime) -> ArtCard:
    return ArtCard(title="指令统计", subtitle=scope_label(report, days), panel=panel(report, days, now))


def format_text(report: UsageReport, days: int) -> list[str]:
    """出图失败时的文字版。"""
    lines = [
        f"指令统计 · {scope_label(report, days)}",
        f"总调用 {report.total} 次 · 活跃用户 {report.users} 人 · 成功率 {report.success_rate:.1f}%",
    ]
    if report.commands:
        lines.append("指令排行：")
        lines += [f"{index}. {row.label}  {row.count} 次" for index, row in enumerate(report.commands, 1)]
    else:
        lines.append("这段时间还没有人用过指令。")
    if report.top_users:
        lines.append("使用量最高的用户：" if report.scope.is_global else "最常用的群友：")
        lines += [f"{index}. {user.name}  {user.count} 次" for index, user in enumerate(report.top_users, 1)]
    return lines
