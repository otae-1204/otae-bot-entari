"""图鉴目录（/ef 物品｜道具｜敌人｜词条 [分组]）as an Afterglow document: style_audit C·20 ``after_*_r1``.

1280 wide. The header (§5, watermark DATABASE, the kind's accent line) carries two figures on the right: 分类 /
总条目 for an overview, 总条目 / the opened group for a group query. An opened group is one panel: real icons in
a 4-column grid (48px dark frame, a 3px rarity line under the card), or plain text cells when the catalog has no
icons (词条); the other groups go into a «其他分组» panel of count + share + bar cells (全部分组 on an overview).
Filtered item lists show just the selected group and its count in the header. Long groups continue on further pages.
"""

from __future__ import annotations

import asyncio
import itertools
import math
from collections.abc import Sequence
from dataclasses import dataclass, replace
from functools import lru_cache
from time import perf_counter
from typing import Any

from afterglow_frame import PortableDocument
from afterglow_frame import builders as b
from loguru import logger

from ..encyclopedia.models import CatalogGroup, CatalogItem, EncyclopediaCatalogView
from . import challenge_common as cc
from . import shell as ef
from . import stage_common as sc
from .stage_common import MEDIUM, text

WIDTH = 1280
#: A large card (paginated lists, up to 3200 tall with an icon per item): rendered and its icons baked at 1.5x.
PIXEL_RATIO = ef.LARGE_PIXEL_RATIO
WATERMARK = "DATABASE"
CONTENT = WIDTH - 2 * sc.PADDING                # 1220
PANEL_PAD = (24, 26)                             # .x-panel
INNER = CONTENT - 2 * PANEL_PAD[1]               # 1168
PANEL_GAP = 18
GRID_GAP = 10
COLUMNS = 4

#: kind → (header line, figure on the dark header, 中文名)
KIND_ACCENTS: dict[str, tuple[str, str, str]] = {
    "item": ("#f8d52e", "#f8d52e", "物品"),
    "prop": ("#21c6d0", "#38d8e2", "道具"),
    "enemy": ("#ff623d", "#ff7a59", "敌人"),
    "term": ("#8a56d6", "#b58ef5", "词条"),
    "archive_entry": ("#286cd6", "#5c9bff", "档案"),
    "catalog": ("#f8d52e", "#f8d52e", "目录"),
}
KIND_COMMANDS = {"item": "/ef 物品", "prop": "/ef 道具", "enemy": "/ef 敌人", "term": "/ef 词条", "archive_entry": "/ef 档案"}
RARITY_COLORS = {6: "#e07b1a", 5: "#d49b1a", 4: "#7b56b3", 3: "#3b7dd4", 2: "#4f9a52", 1: "#cfd6dc"}
RARITY_NONE = "#cfd6dc"
TEXT_KINDS = frozenset({"term", "archive_entry"})
#: Panel titles for the named groupings (the labels themselves stay short in the header figures and footer).
GROUPING_TITLES = {"强度": "强度分级", "阵营": "所属阵营"}
ICON_GROUND = (0x2B, 0x2F, 0x35, 255)
HEAD_LABEL = "rgba(255,255,255,0.62)"
BAR_TRACK = "#e1e6ea"

ICON_CARD = 9 + 48 + 9 + 3                       # .it-card: padded 9 / 12, the 48px frame, a 3px line under it
TEXT_CARD = 50                                   # .tx-card min-height (a name alone)
TEXT_CARD_SUB = 11 + ef.lh(16, 1.25) * 16 + 3 + ef.normal_px(14) + 11
GROUP_CARD = 13 + 22 + 10 + 6 + 14               # .grp-card: the name / figures row, 10, the 6px bar
#: Expanded-grid rows a page holds: 36 icon rows (144 items) keep a page under ~3600 logical px.
PAGE_ROWS = 36
#: A sub-section heading (17/700, 10 above its grid, 18 between sections) as a share of a grid row.
SECTION_ROWS = 0.5


def lift(name: str) -> float:
    return 0


# --- data ---------------------------------------------------------------------------------------------------------


def share_text(count: int, total: int) -> str:
    """``count`` of ``total`` as a whole percent; a non-zero share under 0.5 % is 「<1%」, not 「0%」."""
    if count <= 0:
        return "0%"
    percent = round(count * 100 / max(1, total))
    return "<1%" if percent == 0 else f"{percent}%"


def group_columns(count: int) -> int:
    """Columns of the group cells: 2 → 2, 4 / 7 / 8 / multiples of 4 → 4, otherwise 3 (9 → 3 × 3)."""
    if count <= 2:
        return max(1, count)
    if count in (4, 7, 8) or (count >= 8 and count % 4 == 0):
        return 4
    return 3


def sorted_items(items: Sequence[CatalogItem]) -> list[CatalogItem]:
    """Sub-sections in the order given, then rarity (6★ → 1★), then the name: the design's order."""
    order: dict[str, int] = {}
    for item in items:
        order.setdefault(item.section, len(order))
    return sorted(items, key=lambda item: (order[item.section], -(item.rarity or 0), item.name))


def shows_subtitles(group: CatalogGroup) -> bool:
    """A subtitle line only when it tells the items apart: not when every item repeats the same one (39 张
    「生产工具」) or the group's own name."""
    return len({item.subtitle for item in group.items if item.subtitle and item.subtitle != group.name}) > 1


def item_meta(item: CatalogItem, show_subtitle: bool) -> str:
    parts = [f"{item.rarity}★"] if item.rarity else []
    if show_subtitle and item.subtitle and item.subtitle != item.section:
        parts.append(item.subtitle)
    return " · ".join(parts)


@dataclass(frozen=True, slots=True)
class Page:
    """One card: the opened groups' slices it shows and whether the group cells close it."""

    expanded: tuple[CatalogGroup, ...]
    collapsed: bool
    number: int = 1
    count: int = 1


def paginate(view: EncyclopediaCatalogView, rows: int = PAGE_ROWS) -> list[Page]:
    """Opened groups fill pages ``rows`` grid rows at a time (a continued group keeps its title, 「（续）」 added);
    the other groups' panel ends the last page."""
    pages: list[list[CatalogGroup]] = [[]]
    used = 0.0
    for group in (g for g in view.groups if g.items):
        taken: list[CatalogItem] = []
        continued = False
        for section, members in itertools.groupby(sorted_items(group.items), key=lambda item: item.section):
            members = list(members)
            while members:
                head = SECTION_ROWS if section else 0
                free = math.floor(rows - used - head)
                if free < 1:
                    if taken:
                        pages[-1].append(_slice(group, taken, continued))
                        taken, continued = [], True
                    pages.append([])
                    used = 0.0
                    continue
                chunk, members = members[: free * COLUMNS], members[free * COLUMNS:]
                taken += chunk
                used += head + math.ceil(len(chunk) / COLUMNS)
        if taken:
            pages[-1].append(_slice(group, taken, continued))
    count = len(pages)
    return [Page(tuple(groups), number == count, number, count) for number, groups in enumerate(pages, start=1)]


def _slice(group: CatalogGroup, items: Sequence[CatalogItem], continued: bool) -> CatalogGroup:
    return replace(group, name=f"{group.name}（续）" if continued else group.name, items=tuple(items))


def original(view: EncyclopediaCatalogView, group: CatalogGroup) -> CatalogGroup:
    """The view's group a page slice came from (subtitles are judged on the whole group)."""
    return next((g for g in view.groups if g.key == group.key), group)


# --- art ----------------------------------------------------------------------------------------------------------


def image_urls(view: EncyclopediaCatalogView) -> list[str]:
    if view.kind in TEXT_KINDS:
        return []
    return [item.icon_url for group in view.groups for item in group.items if item.icon_url]


@lru_cache(maxsize=512)
def _icon(content: bytes) -> str:
    """``.it-ico``: 48 square, radius 10, #2b2f35, padded 3, the icon contained in the 42px inside."""
    from PIL import Image

    k = ef.PIXEL_RATIO  # drawn on the 2x grid, resampled to the card's PIXEL_RATIO
    side = 48 * k
    result = Image.new("RGBA", (side, side), ICON_GROUND)
    result.putalpha(cc._rounded_mask((side, side), 10 * k))
    inner = 42 * k
    result.alpha_composite(cc._contain(cc._open(content), inner, inner), (3 * k, 3 * k))
    return cc._encode(ef.rescaled(result, PIXEL_RATIO))


def icon_src(art: cc.ChallengeArt, url: str) -> str | None:
    content = art.get(url)
    if content is None:
        return None
    try:
        return _icon(content)
    except cc._art_errors():
        logger.debug("[endfield-ency] catalog icon skipped: {}", url, exc_info=True)
        return None


# --- parts --------------------------------------------------------------------------------------------------------


def kpi(value: str, label: str, color: str):
    """``.kpi``: the figure 40/700 at line height 1, 4 above the label 14/500 white 62 %; right-aligned."""
    return ef.column(text(value, 40, weight=700, color=color, line=1, wrap=False, lift=lift("kpi")),
                     text(label, 14, weight=MEDIUM, color=HEAD_LABEL, wrap=False, lift=lift("kpi_label")),
                     gap=4, align="end")


def _single_item_group(view: EncyclopediaCatalogView) -> bool:
    return view.kind == "item" and len(view.groups) == 1 and bool(view.groups[0].items)


def head_side(view: EncyclopediaCatalogView, highlight: str):
    """Two figures, a 1 × 44 white-16 % rule between them: 总条目 / the opened group, or 分类 / 总条目."""
    opened = [group for group in view.groups if group.items]
    if _single_item_group(view):
        figures = [(str(view.total), "本类条目")]
    elif len(opened) == 1:
        figures = [(str(view.total), "总条目"), (str(opened[0].count), opened[0].name)]
    elif view.facet_groups:
        figures = [(str(len(view.groups)), view.group_label or "分类"),
                   (str(len(view.facet_groups)), view.facet_label or "分类"), (str(view.total), "总条目")]
    else:
        figures = [(str(len(view.groups)), "分类"), (str(view.total), "总条目")]
    parts: list[Any] = []
    for index, (value, label) in enumerate(figures):
        if index:
            parts.append(b.stack(style={"width": 1, "height": 44, "background": "rgba(255,255,255,0.16)",
                                        "shrink": 0}))
        parts.append(kpi(value, label, highlight if index == len(figures) - 1 else "#ffffff"))
    return ef.row(*parts, gap=24)


def subtitle(view: EncyclopediaCatalogView, page: Page) -> str | None:
    parts = [f"{KIND_ACCENTS.get(view.kind, KIND_ACCENTS['catalog'])[2]}图鉴索引"]
    if _single_item_group(view):
        return f"第 {page.number} / {page.count} 张" if page.count > 1 else None
    if sum(1 for group in view.groups if group.items) == 1:
        parts.append(f"按{view.group_label} · 共 {len(view.groups)} 个分组" if view.group_label
                     else f"共 {len(view.groups)} 个分类")
    if page.count > 1:
        parts.append(f"第 {page.number} / {page.count} 张")
    return " · ".join(parts)


def header(view: EncyclopediaCatalogView, page: Page):
    line, highlight, _name = KIND_ACCENTS.get(view.kind, KIND_ACCENTS["catalog"])
    return ef.header(view.title, source=sc.SOURCE, watermark=WATERMARK, subtitle=subtitle(view, page),
                     side=head_side(view, highlight), accent=line, width=WIDTH, align="center")


def panel(*children: Any):
    return ef.panel(*children, padding=PANEL_PAD, gap=PANEL_GAP)


def section_head(title: str, count: str):
    """``.sec-head``: 24/700, the fading hairline, the count 15/500 --text-3."""
    return sc.section_head(title, count, count_size=15, title_lift=lift("sec_title"), count_lift=lift("sec_count"))


def grid(cells: Sequence[Any], columns: int, *, row_height: float | None = None):
    """``display: grid`` with ``columns`` equal columns and a 10px gap; the last row is not stretched."""
    width = (INNER - GRID_GAP * (columns - 1)) / columns
    rows = []
    for start in range(0, len(cells), columns):
        chunk = list(cells[start:start + columns])
        rows.append(ef.row(*(b.stack(cell, style={"width": width, "shrink": 0, "gap": 0}) for cell in chunk),
                           gap=GRID_GAP, align="stretch"))
    return ef.column(*rows, gap=GRID_GAP)


def icon_card(item: CatalogItem, art: cc.ChallengeArt, show_subtitle: bool):
    """``.it-card``: --block, radius 12, padded 9 / 12, a 3px rarity line along the bottom; the frame, 11, then
    the name 15/700 at 1.25 (one line, ellipsis) 3 above the meta 14/500 at 1.15 --text-3."""
    src = icon_src(art, item.icon_url)
    frame = (b.image(src, alt="", fit="fill", style={"width": 48, "height": 48, "shrink": 0}) if src else
             b.stack(text(item.name[:1], 20, weight=700, color="rgba(255,255,255,0.65)", line=1, wrap=False),
                     style={"width": 48, "height": 48, "radius": 10, "background": "#2b2f35", "shrink": 0,
                            "align": "center", "justify": "center", "gap": 0}))
    meta = item_meta(item, show_subtitle)
    return ef.row(
        frame,
        ef.column(text(item.name, 15, weight=700, line=1.25, max_lines=1, lift=lift("it_name")),
                  text(meta, 14, weight=MEDIUM, color="text3", line=1.15, max_lines=1, lift=lift("it_meta"))
                  if meta else None,
                  gap=3, grow=1, minWidth=0),
        gap=11, padding=[9, 12], radius=12, background="block",
        border={"bottom": {"width": 3, "color": RARITY_COLORS.get(item.rarity, RARITY_NONE)}},
    )


def text_card(item: CatalogItem, show_subtitle: bool):
    """``.tx-card``: --block, radius 11, padded 11 / 15, at least 50 high, centred; the name 16/700 at 1.25,
    3 above an optional subtitle 14/500 --text-3."""
    return ef.column(
        text(item.name, 16, weight=700, line=1.25, max_lines=1, lift=lift("tx_name")),
        text(item.subtitle, 14, weight=MEDIUM, color="text3", max_lines=1, lift=lift("tx_sub"))
        if show_subtitle and item.subtitle else None,
        gap=3, padding=[11, 15], radius=11, background="block", minHeight=TEXT_CARD, justify="center",
    )


def group_card(group: CatalogGroup, total: int):
    """``.grp-card``: --block, radius 12, padded 13 / 16 / 14; the name 16/700 and, baseline-aligned on the
    right, the count 17/700 with 「条 · 57%」 14/500 --text-3; 10 under them the 6px bar (#e1e6ea, --fill)."""
    percent = max(2, round(group.count * 100 / max(1, total))) if group.count > 0 else 0
    figures = b.text(spans=[b.span(str(group.count), font_size=17, font_weight=700, color="text"),
                            b.span(f" 条 · {share_text(group.count, total)}", font_size=14, font_weight=MEDIUM,
                                   color="text3")],
                     style=ef.lifted(17, None, {"fontSize": 17, "lineHeight": ef.lh(17), "wrap": False,
                                                "shrink": 0}))
    bar = b.stack(b.stack(style={"width": f"{percent}%", "height": 6, "radius": 3, "background": "fill"}),
                  style={"height": 6, "radius": 3, "background": BAR_TRACK, "gap": 0})
    return ef.column(
        ef.row(text(group.name, 16, weight=700, max_lines=1, shrink=1, minWidth=0, lift=lift("grp_name")),
               ef.spacer(), figures, gap=8, align="baseline"),
        bar, gap=10, padding=[13, 16, 14, 16], radius=12, background="block",
    )


def uses_icons(view: EncyclopediaCatalogView, group: CatalogGroup, art: cc.ChallengeArt) -> bool:
    """Icon cells when the group has art to show; 词条 / 档案 always get text cells (their few term icons would
    leave most cells on a placeholder), and so does a group none of whose icons could be fetched."""
    return view.kind not in TEXT_KINDS and any(art.get(item.icon_url) for item in group.items if item.icon_url)


def group_panel(view: EncyclopediaCatalogView, group: CatalogGroup, art: cc.ChallengeArt):
    whole = original(view, group)
    show_subtitle = shows_subtitles(whole)
    multi = len(view.groups) > 1
    count = f"{whole.count} 条 · 占 {share_text(whole.count, view.total)}" if multi else f"{whole.count} 条"
    icons = uses_icons(view, whole, art)

    def cells(items: Sequence[CatalogItem]) -> list[Any]:
        return [icon_card(item, art, show_subtitle) if icons else text_card(item, show_subtitle) for item in items]

    items = sorted_items(group.items)
    if _single_item_group(view):
        return panel(grid(cells(items), COLUMNS))
    if not any(item.section for item in items):
        return panel(section_head(group.name, count), grid(cells(items), COLUMNS))
    totals: dict[str, int] = {}
    for item in whole.items:
        totals[item.section] = totals.get(item.section, 0) + 1
    blocks = [ef.column(sub_head(section or "其他", totals.get(section, 0)), grid(cells(list(members)), COLUMNS),
                        gap=10)
              for section, members in itertools.groupby(items, key=lambda item: item.section)]
    return panel(section_head(group.name, count), ef.column(*blocks, gap=18))


def sub_head(title: str, count: int):
    """A sub-section inside an opened group (the other grouping): the name 17/700, its count 14/500 --text-3."""
    return ef.row(text(title, 17, weight=700, wrap=False, lift=lift("sub_title")),
                  text(f"{count} 条", 14, weight=MEDIUM, color="text3", wrap=False, lift=lift("sub_count")),
                  gap=10, align="baseline")


def others_panel(view: EncyclopediaCatalogView):
    rest = [g for g in view.groups if not g.items]
    if not view.group_label:  # named groupings (强度 / 阵营) keep their own order; plain ones go by size
        rest.sort(key=lambda g: (-g.count, g.name))
    if not rest:
        return None
    opened = any(group.items for group in view.groups)
    if view.group_label:  # 「强度」 / 「阵营」: the opened group sits in its own panel above
        title = GROUPING_TITLES.get(view.group_label, view.group_label)
    else:
        title = "其他分组" if opened else "全部分组"
    count = f"{len(rest)} 个分组 · 共 {sum(g.count for g in rest)} 条" if opened else f"{len(rest)} 个分组"
    return panel(section_head(title, count), grid([group_card(g, view.total) for g in rest], group_columns(len(rest))))


def facet_panel(view: EncyclopediaCatalogView):
    """The other grouping (敌人: 阵营 next to 强度) as count cells, in its own order."""
    if not view.facet_groups:
        return None
    return panel(section_head(GROUPING_TITLES.get(view.facet_label, view.facet_label),
                              f"{len(view.facet_groups)} 个分组"),
                 grid([group_card(g, view.total) for g in view.facet_groups], group_columns(len(view.facet_groups))))


def footer(view: EncyclopediaCatalogView):
    command = KIND_COMMANDS.get(view.kind, "/ef 图鉴")
    revision = str(view.revision or "").split("|", 1)[0]
    if _single_item_group(view):
        return sc.footer(["数据来源 AKEData · 发送 ", (command, "code"), " 查看全部分类"], revision,
                         size=14, lift=lift("footer"))
    target = (f"<{view.group_label}或{view.facet_label}>" if view.group_label and view.facet_label else "<分组名>")
    return sc.footer(["数据来源 AKEData · 发送 ", (f"{command} {target}", "code"), " 查看该分组条目"], revision,
                     size=14, lift=lift("footer"))


def catalog_document(view: EncyclopediaCatalogView, art: cc.ChallengeArt, page: Page | None = None
                     ) -> PortableDocument:
    page = page or paginate(view)[0]
    return sc.page(
        *(group_panel(view, group, art) for group in page.expanded),
        others_panel(view) if page.collapsed else None,
        facet_panel(view) if page.collapsed else None,
        footer(view),
        header=header(view, page),
        title=view.title,
    )


def catalog_documents(view: EncyclopediaCatalogView, art: cc.ChallengeArt) -> list[PortableDocument]:
    return [catalog_document(view, art, page) for page in paginate(view)]


async def draw_catalog_cards(view: EncyclopediaCatalogView) -> tuple[bytes, ...]:
    """One card, or several when an opened group is long (材料 315 条: 3)."""
    started = perf_counter()
    art = await cc.load_art(image_urls(view))
    documents = await asyncio.to_thread(catalog_documents, view, art)
    images = []
    for index, document in enumerate(documents, start=1):
        images.append(await sc.render(document, width=WIDTH, pixel_ratio=PIXEL_RATIO,
                                       label=f"ency-catalog-{view.kind}-{index}"))
    logger.info(f"[endfield] draw kind={view.kind}_catalog pages={len(images)} "
                f"total={perf_counter() - started:.3f}s")
    return tuple(images)


__all__ = [
    "WIDTH",
    "catalog_document",
    "catalog_documents",
    "draw_catalog_cards",
    "group_columns",
    "image_urls",
    "paginate",
    "share_text",
    "shows_subtitles",
    "sorted_items",
]
