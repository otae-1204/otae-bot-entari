"""更新日志的卡片视图：只读数据 → Afterglow 节点（面板内容）。

这里不碰网络、不读文件。文本一律作为纯文本节点进入文档，没有 HTML，
也就没有转义问题。

``ChangelogPage`` 的 ``title`` / ``subtitle`` 是横幅上的文字；``body`` 是面板节点，
由 ``rendering.to_card`` 放进插画外框。
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from afterglow_frame import builders as b

from otae_bot.infrastructure.changelog import (
    KIND_LABELS,
    KIND_ORDER,
    Changelog,
    Release,
)
from otae_bot.infrastructure.rendering import art_panel as p
from otae_bot.infrastructure.rendering.afterglow import svg_uri


@dataclass(frozen=True)
class ChangelogPage:
    """一张待渲染的卡片。``body`` 是面板内容（Afterglow 节点）。"""

    title: str
    subtitle: str
    body: Any
    section: str
    number: int = 1
    total: int = 1


class ChangelogReply(list[str]):
    """兼容纯文本的回复：文本用于降级，``pages`` 用于出图。"""

    def __init__(self, lines: list[str], pages: Sequence[ChangelogPage]):
        super().__init__(lines)
        self.pages = tuple(pages)


def text(value: object) -> str:
    return str(value) if value is not None else "—"


#: 版本页有这么多条更新时，正文分两栏排。
TWO_COLUMN_MIN_ITEMS = 3
#: 面板内宽与两栏宽度（外框 1325 宽减去卡片、面板内边距与立牌窗）。
PANEL_WIDTH = 894
COLUMN_GAP = 28
COLUMN_WIDTH = (PANEL_WIDTH - COLUMN_GAP) / 2
RULE = "rgba(82,127,190,0.16)"
KIND_COLORS = {"feat": p.ACCENT, "fix": "#d0505f", "perf": "#4f9a6a", "refactor": "#7d8796"}
OTHER_KIND_COLOR = "#a0a0a0"


def kind_color(kind: str) -> str:
    return KIND_COLORS.get(kind, OTHER_KIND_COLOR)


def _dot(color: str, size: float):
    return b.stack(style={"width": size, "height": size, "radius": size / 2, "background": color, "shrink": 0})


@dataclass(frozen=True)
class _Cell:
    """顶部概览条里的一格：小标签、大数字、单位、一行注脚。"""

    label: str
    value: object
    unit: str = ""
    note: str = ""


def _cell(label: str, value: object, unit: str = "", note: str = "") -> _Cell:
    return _Cell(label, value, unit, note)


def _cell_node(cell: _Cell, *, value_size: float = 32, **style: Any):
    return p.column(
        p.text(cell.label, 15, line_height=20),
        b.text(
            spans=[
                b.span(text(cell.value), font_size=value_size, font_weight=700, color=p.ACCENT),
                *([b.span(" " + cell.unit, font_size=16, font_weight=500, color=p.BODY)] if cell.unit else []),
            ],
            max_lines=1,
            style={"lineHeight": p.line_height(40, value_size), "tabularNumbers": True},
        ),
        p.text(cell.note, 14, color=p.MUTED, line_height=18, max_lines=1) if cell.note else None,
        minWidth=0,
        padding=[0, 22],
        **style,
    )


def _divided(index: int) -> dict[str, Any]:
    return {"border": {"left": {"width": 2, "color": p.TINT}}} if index else {}


def _strip_box(*cells: Any, align: str = "stretch"):
    return p.row(*cells, align=align, padding=[14, 0, 12, 0], radius=16, background="rgba(255,255,255,0.62)",
                 margin=[0, 0, 22, 0])


def _strip(*cells: _Cell, query: bool = False):
    """等宽概览条；``query`` 时首格（关键词）占两份、数字略小。"""
    return _strip_box(*(
        _cell_node(cell, value_size=28 if query and index == 0 else 32, grow=2 if query and index == 0 else 1,
                   width=0, **_divided(index))
        for index, cell in enumerate(cells)
    ))


def _heading(title: str, note: str = "", *, dot: str | None = None):
    title_node = p.heading(title, note, bottom=0)
    if dot is None:
        return b.stack(title_node, style={"margin": [0, 0, 6, 0]})
    return p.row(_dot(dot, 10), title_node, gap=8, margin=[0, 0, 6, 0])


def _summary(message: str, *, bottom: float = 18):
    return p.text(message, 18, color=p.HEADING, line_height=28, padding=[0, 0, 0, 12], margin=[0, 0, bottom, 0],
                  border={"left": {"width": 3, "color": p.ACCENT}})


def _note(message: str, label: str = "", *, top: float = 8):
    """一条说明（左侧淡色竖线），``label`` 加粗在前。"""
    return b.text(
        spans=[*([b.span(label + " ", font_weight=700, color=p.ACCENT)] if label else []), message],
        style={
            "fontSize": 17,
            "fontWeight": 500,
            "color": "#6b6b6b",
            "lineHeight": p.line_height(25, 17),
            "padding": [0, 0, 0, 10],
            "margin": [top, 0, 0, 0],
            "border": {"left": {"width": 3, "color": p.ACCENT_SOFT}},
        },
    )


def _kind_counts(release: Release):
    counts = release.counts()
    return p.row(
        *(
            p.row(_dot(kind_color(kind), 8), p.text(f"{KIND_LABELS[kind]} {counts[kind]}", 13, color=p.MUTED, line_height=18), gap=5)
            for kind in KIND_ORDER
            if kind in counts
        ),
        gap=12,
        wrap=True,
        margin=[4, 0, 0, 0],
    ) if counts else None


def _item(number: int, color: str, body: Any, *, number_line: float = 25):
    return p.row(
        p.text(f"{number:02}", 17, weight=700, color=color, line_height=number_line, width=32, shrink=0),
        p.column(body, grow=1, minWidth=0),
        align="start",
        padding=[4, 0, 10, 0],
    )


def _estimate_lines(content: str, size: float, width: float) -> int:
    """按字宽粗估一段文字在 ``width`` 内折成几行（中文按 1 字宽，ASCII 按 0.55）。"""
    units = sum(1.0 if ord(char) > 0x2E80 else 0.55 for char in content)
    return max(1, -(-int(units * size) // max(1, int(width))))


def _items(release: Release):
    """按类型分组的更新条目；条目多时像 CSS column-count 那样平衡成两栏。"""
    two = len(release.highlights) >= TWO_COLUMN_MIN_ITEMS
    width = COLUMN_WIDTH if two else PANEL_WIDTH
    blocks: list[tuple[Any, float, bool]] = []  # (节点, 估计高度, 是否小节标题)
    number = 0
    first_group = True
    for kind in KIND_ORDER:
        items = [item for item in release.highlights if item.kind == kind]
        if not items:
            continue
        color = kind_color(kind)
        heading = _heading(KIND_LABELS[kind], f"{len(items)} 条", dot=color)
        top = 0 if first_group else 12
        blocks.append((b.stack(heading, style={"margin": [top, 0, 0, 0]}), 36 + top, True))
        first_group = False
        for item in items:
            number += 1
            stamp = f"{item.date} · " if item.date else ""
            body = p.column(
                p.text(text(item.text), 16, line_height=25),
                p.text(f"{stamp}{len(item.commits)} 个提交", 13, color=p.MUTED, line_height=18, margin=[2, 0, 0, 0])
                if item.commits else None,
            )
            height = _estimate_lines(item.text, 16, width - 32) * 25 + (20 if item.commits else 0) + 14
            blocks.append((_item(number, color, body), height, False))
    if not two:
        return p.column(*(node for node, _, _ in blocks))
    total = sum(height for _, height, _ in blocks)
    best, best_split, running = None, len(blocks), 0.0
    for split in range(1, len(blocks)):
        running += blocks[split - 1][1]
        if blocks[split - 1][2]:
            continue  # 小节标题不留在栏底
        worst = max(running, total - running)
        if best is None or worst < best:
            best, best_split = worst, split
    left = [node for node, _, _ in blocks[:best_split]]
    right = [node for node, _, _ in blocks[best_split:]]
    if right and blocks[best_split][2]:
        right[0] = b.stack(right[0].children[0], style={"margin": [0, 0, 0, 0]}) if hasattr(right[0], "children") else right[0]
    return p.row(
        p.column(*left, width=COLUMN_WIDTH, shrink=0),
        p.column(*right, width=COLUMN_WIDTH, shrink=0),
        gap=COLUMN_GAP,
        align="start",
    )


def release_pages(
    release: Release, *, number: int, total: int
) -> tuple[ChangelogPage, ...]:
    """单个版本的详情卡。"""
    pills = [p.text(release.version, 15, color="#ffffff", line_height=24, background=p.ACCENT, radius=8, padding=[0, 9])]
    pills += [
        p.text(tag, 15, color=p.HEADING, line_height=24, background="rgba(255,255,255,0.85)", radius=8, padding=[0, 9])
        for tag in release.tags
    ]
    head = p.column(
        p.text(text(release.title), 28, weight=700, color=p.HEADING, line_height=38),
        p.row(*pills, p.text(text(release.date_range), 16, color=p.MUTED, line_height=22), gap=8, wrap=True,
              margin=[4, 0, 0, 0]),
        grow=1,
        minWidth=0,
        padding=[0, 22],
    )
    cells = [_cell("更新", release.highlight_count, "条")]
    if release.commit_count:
        cells.append(_cell("提交", release.commit_count, "个"))
        cells.append(_cell("提交日", len(release.dates) or 1, "天"))
    strip = _strip_box(head, *(_cell_node(cell, shrink=0, **_divided(1)) for cell in cells), align="center")
    body = p.column(
        strip,
        _summary(release.summary) if release.summary else None,
        _items(release) if release.highlights else None,
    )
    return (
        ChangelogPage(
            "更新日志",
            f"第 {number} / {total} 个版本 · /更新日志 列表 查看全部",
            body,
            "版本",
            number,
            total,
        ),
    )


def latest_pages(changelog: Changelog) -> tuple[ChangelogPage, ...]:
    return release_pages(changelog.latest, number=1, total=len(changelog.releases))


def _row(release: Release, number: int | None = None, *, first: bool = False):
    """目录与检索共用的一行。检索结果没有目录序号，不留序号列。"""
    meta = " · ".join((release.date_range, *release.tags))
    main = p.column(
        p.row(
            p.text(text(release.version), 16, weight=700, color=p.ACCENT, line_height=21, shrink=0),
            p.text(meta, 14, color=p.MUTED, line_height=21, max_lines=1, minWidth=0, shrink=1),
            gap=10,
            align="baseline",
        ),
        p.text(text(release.title), 19, weight=700, color=p.HEADING, line_height=27),
        p.text(release.summary, 15, line_height=22, max_lines=2) if release.summary else None,
        _kind_counts(release),
        grow=1,
        minWidth=0,
    )
    index = (
        p.text(f"{number:02}", 18, weight=700, color=p.ACCENT if number == 1 else p.MUTED, line_height=26, width=36, shrink=0)
        if number is not None
        else None
    )
    return p.row(
        index,
        main,
        align="start",
        width=COLUMN_WIDTH,
        shrink=0,
        padding=[2, 0, 11, 0] if first else [10, 0, 11, 0],
        border=None if first else {"top": {"width": 1, "color": RULE}},
    )


def _rows(rows: Sequence[tuple[Release, int | None]]):
    """两栏网格，按行排：同一行左右两格等高，分隔线对齐。"""
    pairs = [rows[index : index + 2] for index in range(0, len(rows), 2)]
    return p.column(*(
        p.row(*(_row(release, number, first=row_index == 0) for release, number in pair), gap=COLUMN_GAP, align="stretch")
        for row_index, pair in enumerate(pairs)
    ))


def index_pages(
    changelog: Changelog, *, page: int = 1, page_size: int = 12
) -> tuple[ChangelogPage, ...]:
    """版本目录卡，按页切分。"""
    total_releases = len(changelog.releases)
    pages = max(1, -(-total_releases // page_size))
    page = min(max(1, page), pages)
    start = (page - 1) * page_size
    window = changelog.releases[start : start + page_size]
    tip = (
        f"/更新日志 <版本号>，例如 /更新日志 {changelog.latest.version}；"
        "也可用 /更新日志 2026-09 或关键词检索。"
    )
    if pages > 1:
        tip += f"翻页：/更新日志 列表 {min(page + 1, pages)}。"
    body = p.column(
        _strip(
            _cell("版本", total_releases, "个", f"{changelog.first_date} 至今"),
            _cell("更新", changelog.highlight_count, "条", "全部版本合计"),
            _cell("本页", page, f"/ {pages}", f"每页 {page_size} 个，序号 1 为最新"),
        ),
        _rows([(release, offset) for offset, release in enumerate(window, start + 1)]),
        _note(tip, "查看", top=14),
    )
    return (
        ChangelogPage(
            "更新日志目录",
            "全部版本，最新在前",
            body,
            "目录",
            page,
            pages,
        ),
    )


def search_pages(
    results: tuple[Release, ...], query: str, *, limit: int = 6
) -> tuple[ChangelogPage, ...]:
    if not results:
        body = p.column(
            _strip(_cell("关键词", query, note="没有命中任何版本"), query=True),
            _note(f"没有找到与“{query}”相关的更新。"),
            _note("试试 /更新日志 列表 看全部版本，或换一个更短的关键词。"),
        )
    else:
        body = p.column(
            _strip(
                _cell("关键词", query, note="版本号、标题、概括、标签与正文"),
                _cell("命中版本", len(results), "个", "按版本号倒序"),
                query=True,
            ),
            _rows([(release, None) for release in results[:limit]]),
            len(results) > limit
            and _note(f"只显示前 {limit} 个，共 {len(results)} 个版本。换个更具体的关键词，或直接查版本号。", top=14),
        )
    return (
        ChangelogPage(
            "更新检索",
            f"关键词：{query}",
            body,
            "检索",
        ),
    )


STATS_LEFT_WIDTH = round((PANEL_WIDTH - COLUMN_GAP) * 1.35 / 2.35)
STATS_RIGHT_WIDTH = PANEL_WIDTH - COLUMN_GAP - STATS_LEFT_WIDTH
CHART_HEIGHT = 150


def _chart_svg(values: Sequence[int], peak_index: int | None, *, width: float, height: float) -> str:
    """各版本更新条数的柱状图：底部对齐、顶部圆角，最高的一根用主色，底边一条淡色线。"""
    count = max(1, len(values))
    tallest = max(values, default=0) or 1
    gap, inset = 3.0, 4.0
    bar = (width - 2 * inset - gap * (count - 1)) / count
    base = height - 2
    shapes = []
    for index, value in enumerate(values):
        h = max(3.0, value / tallest * base)
        x = inset + index * (bar + gap)
        r = min(3.0, bar / 2, h)
        fill = p.ACCENT if index == peak_index else p.ACCENT_SOFT
        shapes.append(
            f'<path d="M{x:.2f},{base:.2f}V{base - h + r:.2f}Q{x:.2f},{base - h:.2f} {x + r:.2f},{base - h:.2f}'
            f'H{x + bar - r:.2f}Q{x + bar:.2f},{base - h:.2f} {x + bar:.2f},{base - h + r:.2f}V{base:.2f}Z" fill="{fill}"/>'
        )
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width:.0f}" height="{height:.0f}" viewBox="0 0 {width:.0f} {height:.0f}">'
        + "".join(shapes)
        + f'<rect x="0" y="{base:.2f}" width="{width:.0f}" height="2" fill="{p.ACCENT_SOFT}"/></svg>'
    )


def stats_pages(changelog: Changelog) -> tuple[ChangelogPage, ...]:
    counted: dict[str, int] = {}
    for release in changelog.releases:
        for kind, value in release.counts().items():
            counted[kind] = counted.get(kind, 0) + value
    busiest = max(counted.values(), default=1)
    tallies = [
        p.row(
            p.text(KIND_LABELS.get(kind, kind), 17, color=p.HEADING, line_height=32, width=70, shrink=0),
            p.track(count / busiest, color=kind_color(kind), height=10),
            p.text(f"{count} 条", 17, line_height=32, width=64, shrink=0, textAlign="end"),
            gap=12,
        )
        for kind, count in ((kind, counted[kind]) for kind in KIND_ORDER if kind in counted)
    ]
    releases = tuple(reversed(changelog.releases))
    tallest = max((release.highlight_count for release in releases), default=1)
    peak = next((release for release in releases if release.highlight_count == tallest), None)
    peak_index = releases.index(peak) if peak is not None else None
    chart = b.image(
        svg_uri(_chart_svg([release.highlight_count for release in releases], peak_index,
                           width=STATS_LEFT_WIDTH, height=CHART_HEIGHT), pixel_ratio=p.PIXEL_RATIO),
        alt="",
        style={"width": STATS_LEFT_WIDTH, "height": CHART_HEIGHT},
    )
    # 横轴只标首、三分点与尾，51 个版本号挤在一起读不出来。
    ticks = sorted({0, len(releases) // 3, 2 * len(releases) // 3, len(releases) - 1}) if releases else []
    axis = p.row(*(p.text(text(releases[index].version), 13, color=p.MUTED, line_height=18) for index in ticks),
                 justify="between", padding=[4, 2, 0, 2])
    count = len(changelog.releases)
    average = f"平均每版 {changelog.highlight_count / count:.1f} 条" if count else ""
    peak_note = f"从早到晚 · 最多的是 {peak.version}（{tallest} 条）" if peak else "从早到晚"
    body = p.column(
        _strip(
            _cell("版本", count, "个", f"{changelog.first_date} ~ {changelog.last_date}"),
            _cell("更新条数", changelog.highlight_count, "条", average),
            _cell("历史提交", changelog.commit_count, "个", f"截至 {changelog.archive_version}"),
        ),
        p.row(
            p.column(_heading("各版本更新条数", peak_note), chart, axis, width=STATS_LEFT_WIDTH, shrink=0),
            p.column(_heading("按类型", "全部版本合计"), *tallies, width=STATS_RIGHT_WIDTH, shrink=0),
            gap=COLUMN_GAP,
            align="start",
        ),
    )
    return (
        ChangelogPage(
            "更新统计",
            "版本数、更新条数和历史提交数",
            body,
            "统计",
        ),
    )


def help_pages() -> tuple[ChangelogPage, ...]:
    commands = (
        ("/更新日志", "看最近一次版本更新（默认命令）"),
        ("/更新日志 列表 [页码]", "全部版本目录，每页 12 个"),
        ("/更新日志 <版本号>", "例如 /更新日志 v1.13.0"),
        ("/更新日志 <序号>", "按序号查看，1 为最新版本"),
        ("/更新日志 <日期>", "例如 /更新日志 2026-09-05，也支持 /更新日志 2026-09"),
        ("/更新日志 <关键词>", "在版本号、标题、概括、标签与正文里检索"),
        ("/更新日志 统计", "版本数、更新条数和历史提交数"),
        ("/更新日志 帮助", "显示本帮助"),
    )
    rows = [
        _item(
            index,
            p.ACCENT,
            p.column(p.text(command, 19, weight=700, color=p.HEADING, line_height=27), p.text(hint, 16, line_height=24)),
            number_line=27,
        )
        for index, (command, hint) in enumerate(commands, 1)
    ]
    half = -(-len(rows) // 2)
    body = p.column(
        _summary("让群里的每个人都能查到我们每个版本改了什么。"),
        p.row(
            p.column(*rows[:half], width=COLUMN_WIDTH, shrink=0),
            p.column(*rows[half:], width=COLUMN_WIDTH, shrink=0),
            gap=COLUMN_GAP,
            align="start",
        ),
        _note("/更新、/changelog、/版本", "别名"),
    )
    return (
        ChangelogPage(
            "更新日志用法",
            "命令一览",
            body,
            "帮助",
        ),
    )


__all__ = [
    "ChangelogPage",
    "ChangelogReply",
    "help_pages",
    "index_pages",
    "latest_pages",
    "release_pages",
    "search_pages",
    "stats_pages",
    "text",
]
