"""关卡资料目录卡（/ef 副本）：Afterglow 版，定稿 /home/otae/style_audit/out/restyle_C/stage_catalog/after_catalog_r2.png。

- 1600 宽，表头按 1600 / 1280 = 1.25 等比放大（§5）；右侧「可查询关卡」大数字（有待完善条目时并排一个灰色数，
  中间细竖线）。副标题「8 个玩法 · 数据版本 …」，小标 AKEDATA，水印 STAGES；指令用法收进页脚。
- 两块面板：核心玩法（危境再现 … 挑战活动）一块，「其他玩法」单独一块。每个玩法一个 24px 小节标题，右侧计数
  「7 关 · 推荐 Lv.90」（整组同一推荐等级时写在这里，格子里就不再逐个写）。
- 单系列玩法铺 6 列格子（战争回响按官方编号排）；影拓丰碑按期分行（最新一期在上），其他玩法按官方系列分行
  （协议空间 · 高阶培养 / 探索等级、密境初显 … 干员教学，没有系列名的活动与剧情关卡收在最后一行）：左侧 164 宽
  系列名与关数，右侧 6 列格子，行间 1px 细线。
- 推荐等级只在大于 0 时写；资料待完善的条目虚线框、灰字「待完善」。
- 分页：整张目录在一张图里放得下（逻辑高 ``PAGE_MAX_HEIGHT`` = 4000 以内，现有目录约 2930；渲染器 64 MP
  上限约 10000，但光栅化耗时增长快于面积，近 6000 高的一页要 30 s）就只出一张；
  放不下时按算出来的高度在玩法 / 行之间拆页，续页的玩法标题加「（续）」，页码写在页脚右侧「2 / 3」。

注释里的 ``.xxx`` 是定稿的 CSS 类。
"""

from __future__ import annotations

import asyncio
import math
import re
from collections.abc import Sequence
from dataclasses import dataclass
from time import perf_counter

from afterglow_frame import PortableDocument
from afterglow_frame import builders as b
from loguru import logger

from otae_bot.infrastructure.rendering.pages import render_pages

from ..stages.models import StageCatalogGroup, StageCatalogItem, StageCatalogView
from . import shell as ef
from . import stage_common as sc
from .stage_common import MEDIUM, text

WIDTH = 1600
#: A page's logical height before the catalog is split: 3200 × 8000 device px, today's catalog (~2930) plus some
#: 25 rows. The renderer's 64 MP cap would allow ~10000, but rasterising grows faster than the area: measured on the
#: dev box 3873 device px 1.2 s, 5966 2.5 s, 7928 7.3 s, 9964 8.8 s, 11906 30 s.
PAGE_MAX_HEIGHT = 4000
MONUMENT = "monument"
WAR_ECHO = "war_echo"
OTHER = "other"
#: 「其他玩法」 rows in this order (the design's); categories not listed follow, the catch-all row is last.
ROW_CATEGORIES = ("dungeon_ss", "dungeon_worldlevel", "dungeon_challenge", "dungeon_train", "dungeon_chartutorial")
#: Rows whose stages keep the source's ID order (协议空间 I…VI) instead of name order.
ID_ORDER_CATEGORIES = frozenset({"dungeon_ss", "dungeon_worldlevel"})
#: The row for stages without a series of their own (events, story, races…).
MISC_LABEL = "活动与剧情"
#: A 影拓丰碑 stage without a period.
NO_PERIOD = "其他主题"
FOOTER_LEFT: tuple[str | tuple[str, str], ...] = (
    "数据来源 AKEData · 发送 ", ("/ef 副本 关卡名", "code"), " 查详情，加 ", ("总览", "code"), " 对比全部变体")
#: ``.cat-item.is-pending``.
PENDING_GROUND = "#f8f9fa"
PENDING_LINE = "#cfd6dc"
#: ``.cat-item{border:1px solid rgba(23,27,31,.055)}``.
TILE_LINE = "rgba(23,27,31,0.055)"

# --- geometry (the design's CSS) ----------------------------------------------------------------------------------

CONTENT = WIDTH - 2 * sc.PADDING           # 1540
PANEL_PAD = (26, 28)                       # .x-panel
INNER = CONTENT - 2 * PANEL_PAD[1]         # 1484
COLUMNS = 6
FAMILY_GAP = 22                            # .x-panel gap
HEAD_GAP = 12                              # .fam-block gap
SEC_HEAD = ef.normal_px(24)                # .sec-head h2: 24px, line normal
TILE = 42                                  # .cat-item min-height
GRID_GAP = (9, 10)                         # .cat-grid row / column gap
SUB_GAP = (8, 9)                           # .sub-grid
LABEL_WIDTH, LABEL_GAP = 164, 14           # .sub-row grid-template-columns / gap
#: ``.sub-label``: 6 padding, 16 × 1.25, 3, 14 × 1.1 (Chromium keeps the fraction).
LABEL_HEIGHT = 6 + 20 + 3 + 14 * 1.1
ROW_PAD, EDGE_PAD = 10, 2                  # .sub-row padding; first / last row
FOOTER = ef.normal_px(15)


# --- glyph lifts (px, + raises), measured in context against after_catalog_r2.html in Chromium ---------------------

LIFTS: dict[str, float] = {
    "tile_name": -1.5,   # .ci-name 16/700 at 1.2 with transform: translateY(.5px)
    "tile_meta": 0,      # .ci-meta 14/500 at line height 1, translateY(.5px) (Medium sits lower than Bold)
    "sec_title": -0.5,   # .sec-head h2 24/700, line normal
    "sec_count": -0.5,   # .sec-count 16/500, line normal
}


def lift(name: str) -> float:
    return LIFTS.get(name, 0.0)


# --- layout model -------------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class SeriesRow:
    """One row of a series-grouped family: the series label, its stages, whether the tiles write their level."""

    label: str
    items: tuple[StageCatalogItem, ...]
    show_level: bool


@dataclass(frozen=True, slots=True)
class Section:
    """One family on the card. ``rows`` are rows of ≤ 6 tiles (flat) or ``SeriesRow``s (grouped)."""

    key: str
    name: str
    meta: str
    grouped: bool
    rows: tuple
    show_level: bool = True

    @property
    def other(self) -> bool:
        """Drawn in the second panel (「其他玩法」)."""
        return self.key == OTHER


def uniform_level(items: Sequence[StageCatalogItem]) -> int | None:
    """The recommended level every queryable stage shares, when they all have the same positive one."""
    queryable = [item for item in items if item.queryable]
    levels = {item.recommended_level for item in queryable}
    if len(levels) != 1:
        return None
    level = next(iter(levels))
    return level if level and level > 0 else None


def _meta(parts: list[str], items: Sequence[StageCatalogItem], level: int | None) -> str:
    if level:
        parts.append(f"推荐 Lv.{level}")
    pending = sum(not item.queryable for item in items)
    if pending:
        parts.append(f"{pending} 待完善")
    return " · ".join(parts)


_NUMERAL = re.compile(r"\s*[ⅠⅡⅢⅣⅤⅥⅦⅧⅨⅩⅪⅫIVX]+$")
_NUMBERED = re.compile(r"(?: \d+|（[^（）]*）)$")


def series_label(item: StageCatalogItem) -> str:
    """The 「其他玩法」 row a stage goes in: its series' name without a trailing numeral (协议空间·高阶培养Ⅰ…VI
    share a row), written 「协议空间 · 高阶培养」; ``MISC_LABEL`` when the series has no name or is just the stage
    itself (one-stage series named after it: 登楼阁, 根脉奇境, 谷地像差)."""
    name = _NUMERAL.sub("", item.series_name.strip())
    if not name or name == _NUMBERED.sub("", item.name):
        return MISC_LABEL
    return re.sub(r"\s*[·・]\s*", " · ", name)


def _monument_rows(items: Sequence[StageCatalogItem], show_level: bool) -> list[SeriesRow]:
    """One row per period, newest first (h08 → h01); stages in ID order inside a period. Stages without a period
    id group by their region name after the others, 「其他主题」 last."""
    buckets: dict[tuple[str, str], list[StageCatalogItem]] = {}
    for item in items:
        name = item.region or item.series_name or NO_PERIOD
        buckets.setdefault((item.series_id, "" if item.series_id else name), []).append(item)
    names = {key: stages[0].region or stages[0].series_name or NO_PERIOD for key, stages in buckets.items()}
    periods = sorted((key for key in buckets if key[0]), reverse=True)
    loose = sorted((key for key in buckets if not key[0]), key=lambda key: key[1] == NO_PERIOD)
    return [SeriesRow(names[key], tuple(sorted(buckets[key], key=lambda item: item.title)), show_level)
            for key in [*periods, *loose]]


def _other_rows(items: Sequence[StageCatalogItem]) -> list[SeriesRow]:
    """One row per series label, in ``ROW_CATEGORIES`` order (then the series' ID); the catch-all row last."""
    buckets: dict[str, list[StageCatalogItem]] = {}
    for item in items:
        buckets.setdefault(series_label(item), []).append(item)

    def rank(entry: tuple[str, list[StageCatalogItem]]):
        label, stages = entry
        if label == MISC_LABEL:
            return (len(ROW_CATEGORIES) + 1, "")
        category = stages[0].category
        index = ROW_CATEGORIES.index(category) if category in ROW_CATEGORIES else len(ROW_CATEGORIES)
        return (index, min(item.series_id for item in stages))

    rows = []
    for label, stages in sorted(buckets.items(), key=rank):
        if stages[0].category in ID_ORDER_CATEGORIES and label != MISC_LABEL:
            stages = sorted(stages, key=lambda item: item.title)
        rows.append(SeriesRow(label, tuple(stages), True))
    return rows


def _chunks(items: Sequence[StageCatalogItem]) -> tuple[tuple[StageCatalogItem, ...], ...]:
    return tuple(tuple(items[start:start + COLUMNS]) for start in range(0, len(items), COLUMNS))


def build_sections(view: StageCatalogView) -> list[Section]:
    sections = []
    for group in view.groups:
        items = list(group.items)
        if not items:
            continue
        level = uniform_level(items)
        if group.key == MONUMENT:
            rows = _monument_rows(items, show_level=level is None)
            meta = _meta([f"{len(items)} 关", f"{len(rows)} 期"], items, level)
            sections.append(Section(group.key, group.name, meta, True, tuple(rows)))
        elif group.key == OTHER:
            rows = _other_rows(items)
            meta = _meta([f"{len(items)} 关", f"{len(rows)} 个系列"], items, None)
            sections.append(Section(group.key, group.name, meta, True, tuple(rows)))
        else:
            if group.key == WAR_ECHO:
                items.sort(key=lambda item: item.title)
            meta = _meta([f"{len(items)} 关"], items, level)
            sections.append(Section(group.key, group.name, meta, False, _chunks(items), show_level=level is None))
    return sections


# --- heights (logical px; the layout the document draws) ----------------------------------------------------------


def _grid_height(rows: int, gap: float) -> float:
    return rows * TILE + (rows - 1) * gap if rows else 0


def series_row_height(row: SeriesRow, *, first: bool, last: bool) -> float:
    grid = _grid_height(math.ceil(len(row.items) / COLUMNS), SUB_GAP[0])
    return ((EDGE_PAD if first else ROW_PAD + 1) + max(LABEL_HEIGHT, grid) + (EDGE_PAD if last else ROW_PAD))


def section_height(section: Section) -> float:
    if section.grouped:
        count = len(section.rows)
        body = sum(series_row_height(row, first=index == 0, last=index == count - 1)
                   for index, row in enumerate(section.rows))
    else:
        body = _grid_height(len(section.rows), GRID_GAP[0])
    return SEC_HEAD + HEAD_GAP + body


def panel_height(sections: Sequence[Section]) -> float:
    return 2 * PANEL_PAD[0] + sum(map(section_height, sections)) + FAMILY_GAP * (len(sections) - 1)


def header_height() -> float:
    """The shell header at 1600 (§5 ×1.25): paddings, accent line, kicker, title, subtitle (the right side's
    68 + 6 + 20 is shorter)."""
    s = ef.header_scale(WIDTH)
    half = ef._half
    pad = half(30 * s) + half(28 * s) + half(7 * s)
    return (pad + ef.lh(15 * s) * 15 * s + half(8 * s) + ef.lh(44 * s, 1.1) * 44 * s + half(8 * s)
            + ef.lh(19 * s) * 19 * s)


def _panels(sections: Sequence[Section]) -> list[list[Section]]:
    panels: list[list[Section]] = []
    for section in sections:
        if panels and panels[-1][0].other == section.other:
            panels[-1].append(section)
        else:
            panels.append([section])
    return panels


def page_height(sections: Sequence[Section]) -> float:
    panels = _panels(sections)
    body = sum(sc.PAGE_GAP + panel_height(panel) for panel in panels) if panels else sc.PAGE_GAP + EMPTY_HEIGHT
    return 2 * sc.PADDING + header_height() + body + sc.PAGE_GAP + FOOTER


#: ``ef.empty_block`` in its panel.
EMPTY_HEIGHT = 2 * PANEL_PAD[0] + 2 * 44 + ef.normal_px(17)


# --- pagination ---------------------------------------------------------------------------------------------------


def _split(section: Section, count: int) -> tuple[Section, Section]:
    """The first ``count`` rows, and the rest as a continued family (「（续）」)."""
    head = Section(section.key, section.name, section.meta, section.grouped, section.rows[:count],
                   section.show_level)
    name = section.name if section.name.endswith("（续）") else f"{section.name}（续）"
    tail = Section(section.key, name, section.meta, section.grouped, section.rows[count:], section.show_level)
    return head, tail


def paginate(sections: Sequence[Section], limit: float = PAGE_MAX_HEIGHT) -> list[list[Section]]:
    """Everything on one page while it fits; otherwise fill each page up to ``limit``, splitting a family between
    its rows when it does not fit whole (at least one row per page)."""
    if page_height(sections) <= limit:
        return [list(sections)]
    pages: list[list[Section]] = []
    current: list[Section] = []
    queue = list(sections)
    while queue:
        section = queue.pop(0)
        if page_height([*current, section]) <= limit:
            current.append(section)
            continue
        fit = 0
        for count in range(1, len(section.rows)):
            if page_height([*current, _split(section, count)[0]]) > limit:
                break
            fit = count
        if fit == 0 and current:
            pages.append(current)
            current = []
            queue.insert(0, section)
            continue
        head, tail = _split(section, max(fit, 1))
        if not tail.rows:
            current.append(head)
            continue
        current.append(head)
        pages.append(current)
        current = []
        queue.insert(0, tail)
    if current:
        pages.append(current)
    return pages


# --- drawing ------------------------------------------------------------------------------------------------------


def _tile(item: StageCatalogItem, show_level: bool, width: float):
    """``.cat-item``: --block, radius 10, 1px faint line, 42 high, padded 0 / 13; the name 16/700 at line height 1.2
    (ellipsis) and, on the right, the level 14/500 --text-3 at line height 1. Pending: #f8f9fa, a dashed #cfd6dc
    line, the name 500 --text-2 and 「待完善」."""
    pending = not item.queryable
    level = item.recommended_level
    meta = "待完善" if pending else (f"Lv.{level}" if show_level and level and level > 0 else "")
    return ef.row(
        text(item.name, 16, weight=MEDIUM if pending else 700, color="text2" if pending else "text", line=1.2,
             max_lines=1, shrink=1, minWidth=0, lift=lift("tile_name")),
        text(meta, 14, weight=MEDIUM, color="text3", line=1, wrap=False, shrink=0, lift=lift("tile_meta"))
        if meta else None,
        gap=8, justify="between", width=width, shrink=0, minWidth=0, minHeight=TILE, padding=[0, 13], radius=10,
        background=PENDING_GROUND if pending else "block",
        border={"width": 1, "color": PENDING_LINE, "stroke": "dashed"} if pending
        else {"width": 1, "color": TILE_LINE},
    )


def _grid(rows: Sequence[Sequence[StageCatalogItem]], gap: tuple[float, float], show_level: bool, width: float):
    """``grid-template-columns: repeat(6, minmax(0, 1fr))``: every column (width − 5 gaps) / 6, a short row left
    aligned."""
    column = (width - (COLUMNS - 1) * gap[1]) / COLUMNS
    return ef.column(*(ef.row(*(_tile(item, show_level, column) for item in row), gap=gap[1], align="stretch")
                       for row in rows), gap=gap[0])


def _series_row(row: SeriesRow, *, first: bool, last: bool):
    """``.sub-row``: the label column (164: the name 16/700 at 1.25 over 「4 关」 14/500 --text-3 at 1.1, 3 apart,
    6 down), 14, the 6-column grid; padded 10 / 0 with a 1px --line-soft line above (the first row 2 above and no
    line, the last 2 below)."""
    label = ef.column(
        text(row.label, 16, weight=700, line=1.25, max_lines=1, lift=lift("sub_name")),
        text(f"{len(row.items)} 关", 14, weight=MEDIUM, color="text3", line=1.1, wrap=False, lift=lift("sub_count")),
        gap=3, padding=[6, 0, 0, 0], width=LABEL_WIDTH, height=LABEL_HEIGHT, shrink=0, minWidth=0,
    )
    style = {"padding": [EDGE_PAD if first else ROW_PAD, 0, EDGE_PAD if last else ROW_PAD, 0]}
    if not first:
        style["border"] = {"top": {"width": 1, "color": "lineSoft"}}
    grid = _grid(_chunks(row.items), SUB_GAP, row.show_level, INNER - LABEL_WIDTH - LABEL_GAP)
    return ef.row(label, ef.column(grid, grow=1, minWidth=0),
                  gap=LABEL_GAP, align="start", **style)


def _section(section: Section):
    head = sc.section_head(section.name, section.meta, title_lift=lift("sec_title"), count_lift=lift("sec_count"))
    if section.grouped:
        count = len(section.rows)
        body = ef.column(*(_series_row(row, first=index == 0, last=index == count - 1)
                           for index, row in enumerate(section.rows)))
    else:
        body = _grid(section.rows, GRID_GAP, section.show_level, INNER)
    return ef.column(head, body, gap=HEAD_GAP)


def _panel(sections: Sequence[Section]):
    return b.stack(*(_section(section) for section in sections),
                   style={"background": "panel", "radius": 18, "shadow": "panel", "padding": list(PANEL_PAD),
                          "gap": FAMILY_GAP})


def _side(view: StageCatalogView):
    count = sc.head_count(str(view.queryable_count), "可查询关卡", value_lift=lift("head_value"),
                          label_lift=lift("head_label"))
    if not view.pending_count:
        return count
    return ef.row(count, b.stack(style={"width": 1, "height": 64, "background": "rgba(255,255,255,0.18)", "gap": 0}),
                  sc.head_count(str(view.pending_count), "待完善", muted=True, value_lift=lift("head_value"),
                                label_lift=lift("head_label")),
                  gap=26)


def subtitle(view: StageCatalogView) -> str:
    parts = [f"{view.family_count} 个玩法"]
    if view.revision:
        parts.append(f"数据版本 {view.revision}")
    return " · ".join(parts)


def footer_right(view: StageCatalogView, page: int, page_count: int) -> str:
    parts = [f"{page} / {page_count}"] if page_count > 1 else []
    updated = sc.updated_text(view.updated_at)
    if updated:
        parts.append(updated)
    return " · ".join(parts)


def catalog_document(view: StageCatalogView, sections: Sequence[Section] | None = None, *, page: int = 1,
                     page_count: int = 1) -> PortableDocument:
    """One page of the catalog: ``sections`` (all of them by default)."""
    if sections is None:
        sections = build_sections(view)
    panels = [_panel(panel) for panel in _panels(sections)]
    if not panels:
        panels = [ef.panel(ef.empty_block("数据源暂未提供关卡资料目录"), padding=PANEL_PAD)]
    return sc.page(
        *panels,
        sc.footer(FOOTER_LEFT, footer_right(view, page, page_count), lift=lift("footer")),
        header=sc.header("关卡资料目录", subtitle(view), width=WIDTH, side=_side(view)),
        title="关卡资料目录",
    )


def catalog_documents(view: StageCatalogView) -> list[PortableDocument]:
    pages = paginate(build_sections(view))
    return [catalog_document(view, sections, page=index, page_count=len(pages))
            for index, sections in enumerate(pages, 1)]


async def draw_stage_catalog_cards(view: StageCatalogView) -> tuple[bytes, ...]:
    """The whole catalog: one image while it fits, else as few computed pages as needed (rendered concurrently)."""
    started = perf_counter()
    documents = await asyncio.to_thread(catalog_documents, view)
    count = len(documents)

    def factory(index: int, document: PortableDocument):
        async def run() -> bytes:
            return await sc.render(document, width=WIDTH, label=f"stage-catalog-{index}")
        return run

    images = await render_pages([factory(index, document) for index, document in enumerate(documents, 1)])
    logger.info(f"[endfield] draw kind=stage_catalog pages={count} total={perf_counter() - started:.3f}s")
    return tuple(images)


async def draw_stage_catalog_card(view: StageCatalogView) -> bytes:
    """The first page only (a catalog that fits is one page)."""
    documents = await asyncio.to_thread(catalog_documents, view)
    return await sc.render(documents[0], width=WIDTH, label="stage-catalog-1")


def _groups(sections: Sequence[Section]) -> tuple[StageCatalogGroup, ...]:
    """The stages a page shows, as catalog groups (tests and previews)."""
    groups = []
    for section in sections:
        items = [item for row in section.rows for item in (row.items if section.grouped else row)]
        groups.append(StageCatalogGroup(section.key, section.name, tuple(items)))
    return tuple(groups)


__all__ = [
    "PAGE_MAX_HEIGHT",
    "WIDTH",
    "Section",
    "SeriesRow",
    "build_sections",
    "catalog_document",
    "catalog_documents",
    "draw_stage_catalog_card",
    "draw_stage_catalog_cards",
    "page_height",
    "paginate",
    "series_label",
    "uniform_level",
]
