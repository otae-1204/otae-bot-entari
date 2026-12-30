"""地区探索卡（/ef 探索）：Afterglow 版，定稿 /home/otae/style_audit/out/restyle_B/B_exploration_r4.png。

1280 宽。标准表头：小标 SKLAND、标题「地区探索」、「昵称 · 区服 · UID · 游戏版本」、EXPLORE 水印，右侧
「总体收集度」（分页时「本页收集度」）与 56px 百分数（只算每格都已知的地区）。

- 「探索总览」面板：六类收集要素的统计块（图标、名称、已收集合计与弱色总量；有未计入的格子时
  「?N」小标签）。
- 「地区明细」面板：每个大区一条浅灰标题栏，左边地区色竖条、大区名与「N 个地区」，右边六列列名（带图标）；
  下面每个地区一行圆角行（隔行 --block 底）：56px 地图缩略图与名称，六格「已收集 / 总量」，未收满蓝色、
  数据缺失弱色「?」、超出总量红色并带「!」，无此类收集物「—」。
- 有未计入合计或超出总量的格子时，面板下一条状态行说明「?」「!」；服务层的其他提示各占一条状态行。
- 页脚左「数据来源 森空岛」，右边分页时「2 / 3」，否则「档案更新 …」，没有存档时间时「共 N 个大区」。

分页沿用旧卡：每页 24 行地区（``paginate_exploration``），大区标题栏在每页重复。地区色条按地区 ID 取色
（``regions.region_theme_color``，四号谷地绿、武陵青，其他地区兜底中性灰），与定稿一样和 #1b2228 按 68 % 混合
（``account_base.region_color``）。

缩略图：打包的官方地图图（data URI）与 AKEData 地图分块（素材通道取回）在 Pillow 里拼好、缩到 50px 显示尺寸
后内联（放线程里跑）；分块不全的画成空框。收集物图标在 Pillow 里压成黑色剪影并带上定稿的透明度。
注释里的 ``.xxx`` 是定稿的 CSS 类。
"""

from __future__ import annotations

import asyncio
import base64
import io
from dataclasses import dataclass, field, replace
from functools import lru_cache
from typing import Any

from afterglow_frame import PortableDocument
from afterglow_frame import builders as b
from loguru import logger

from otae_bot.infrastructure.rendering.afterglow import data_uri
from otae_bot.infrastructure.rendering.pages import render_pages

from ..account.exploration.artwork import ARTWORK_DIR, artwork_manifest
from ..account.exploration.models import (
    COLLECTION_COLUMNS,
    CollectionProgress,
    ExplorationLevel,
    ExplorationRegion,
    ExplorationView,
)
from ..account.exploration.service import OVERCOLLECTED_WARNING
from ..account.exploration.thumbnails import (
    MapThumbnail,
    ThumbnailMap,
    fetch_exploration_thumbnails,
)
from . import shell as ef
from .account_base import region_color
from .currency import text_width

#: A large card (paginated, a map thumbnail per level): rendered and its images baked at 1.5x.
PIXEL_RATIO = ef.LARGE_PIXEL_RATIO
#: Rows (areas) per image, as the old card.
PAGE_ROWS = 24
#: ``.x-panel`` content width: 1280 - 2 × 30 page - 2 × 28 panel padding.
PANEL_INNER = ef.WIDTH - 60 - 56
#: ``.x-sect`` margin-bottom 18; ``.region-group`` 16 apart; ``.exp-rows`` 4 apart, 6 under the head bar.
SECTION_GAP, GROUP_GAP, ROW_GAP, HEAD_GAP = 18, 16, 4, 6
#: ``.region-head-bar`` / ``.exp-row``: ``280px repeat(6, 1fr)`` inside 14px side padding.
AREA_COLUMN = 280
DATA_COLUMN = (PANEL_INNER - 28 - AREA_COLUMN) / len(COLLECTION_COLUMNS)
#: ``.x-stat``: six equal cells, 1px --line between, 16 padding round.
STAT_CELL = (PANEL_INNER - (len(COLLECTION_COLUMNS) - 1)) / len(COLLECTION_COLUMNS)
STAT_PADDING = 16
#: ``.exp-thumb``: 56, radius 12, 3 inset (the 1px frame line plus 2), the map grid 50 square.
THUMB, THUMB_INNER = 56, 50
#: ``.collection-icon``: brightness(0) at .78 opacity in the stat block (20px), .82 in the head bars (19px).
STAT_ICON, STAT_ICON_OPACITY = 20, 0.78
HEAD_ICON, HEAD_ICON_OPACITY = 19, 0.82
#: ``.region-head-bar`` ground; ``.region-cnt`` ground; ``.exp-thumb.map-fallback`` ground.
HEAD_BAR = "#e9edf0"
COUNT_CHIP = "rgba(255,255,255,0.78)"
FALLBACK_THUMB = "#2c3238"
#: ``.exp-cell b`` colours by state.
CELL_COLOR = {"complete": "text", "pending": "info", "unknown": "text3", "anomaly": "bad"}
UNKNOWN_NOTE = "? 表示该项数据未提供（未计入对应合计）"
ANOMALY_NOTE = "! 表示已收集数超过当前总量"
EMPTY_MESSAGE = "森空岛暂未返回地区探索数据，可能尚未解锁或未公开。"
#: Card-side glyph shifts on top of shell.GLYPH_DROP (px, + raises), measured in context against the approved r4
#: HTML in Chromium (ink centroid of each text node, the card moved by a whole device pixel so both rasterise at
#: the same phase; same data). Other cards measured these pairs differently (archive progress, account base), so
#: they stay local like there.
BIG_LIFT = 0.5        # .x-head-big 56/700 line 1 with its %
TITLE_LIFT = 0.5      # .x-sect 28/800
COUNT_LIFT = -1.0     # .x-sect small 17
VALUE_LIFT = -0.5     # .x-stat b 30/700 line 1.1 with its total
HEAD_LIFT = -0.5      # .col-hdr 16/700 line 1.25 (the icon stays)
CHIP_LIFT = -0.5      # .region-cnt 14/600
AREA_LIFT = 0.5       # .area-title 18/700 line 1.25
CELL_LIFT = -0.5      # .exp-cell b 19/700 with its total, and the 16/600 dash


def _raised(by: float, top: float = 0, right: float = 0, bottom: float = 0, left: float = 0) -> list[float]:
    """A text margin that moves its glyphs up by ``by`` and keeps its box where it was."""
    return [top - by, right, bottom + by, left]


# --- data -----------------------------------------------------------------------------------------------------------


def paginate_exploration(view: ExplorationView, row_budget: int = PAGE_ROWS) -> tuple[ExplorationView, ...]:
    """Keep every row in source order and retain parent IDs for thumbnail matching; a region without rows still
    takes one row's room."""
    if row_budget < 1:
        raise ValueError("row_budget must be positive")
    pages: list[ExplorationView] = []
    regions: list[ExplorationRegion] = []
    used = 0
    for region in view.regions:
        offset = 0
        while offset < max(1, len(region.levels)):
            if used == row_budget:
                pages.append(replace(view, regions=tuple(regions)))
                regions, used = [], 0
            amount = min(row_budget - used, max(1, len(region.levels)) - offset)
            regions.append(replace(region, levels=region.levels[offset:offset + amount]))
            offset += amount
            used += amount
    if regions or not pages:
        pages.append(replace(view, regions=tuple(regions)))
    return tuple(pages)


def known(value: CollectionProgress) -> bool:
    return value.count is not None and value.total is not None and not value.inconsistent


def cell_state(value: CollectionProgress) -> str:
    if value.absent:
        return "absent"
    if value.inconsistent:
        return "anomaly"
    if value.count is None or value.total is None:
        return "unknown"
    return "complete" if value.complete else "pending"


@dataclass(frozen=True, slots=True)
class ColumnSum:
    """One stat cell: the sum of the known cells, how many present cells were left out."""

    present: int
    count: int
    total: int
    excluded: int


def column_sums(levels: list[ExplorationLevel]) -> list[ColumnSum]:
    sums = []
    for index in range(len(COLLECTION_COLUMNS)):
        present = [level.collections[index] for level in levels if not level.collections[index].absent]
        sure = [value for value in present if known(value)]
        sums.append(ColumnSum(len(present), sum(value.count or 0 for value in sure),
                              sum(value.total or 0 for value in sure), len(present) - len(sure)))
    return sums


def overall(levels: list[ExplorationLevel]) -> tuple[int | None, int]:
    """The collection percentage (rounded down) over the areas whose every cell is known, and how many areas
    were left out; ``None`` when nothing is known."""
    sure = [level for level in levels if all(value.absent or known(value) for value in level.collections)]
    cells = [value for level in sure for value in level.collections if not value.absent]
    count = sum(value.count or 0 for value in cells)
    total = sum(value.total or 0 for value in cells)
    return (count * 100 // total if total else None), len(levels) - len(sure)


def identity_line(view: ExplorationView) -> str:
    """``.x-sub``: nickname · server · UID · game version."""
    parts = (view.nickname, view.server_name, f"UID {view.uid}" if view.uid else "",
             f"游戏版本 V{view.version}" if view.version else "")
    return " · ".join(part for part in parts if part)


def footer_right(view: ExplorationView, page_number: int, page_count: int) -> str:
    if page_count > 1:
        return f"{page_number} / {page_count}"
    if view.saved_at:
        return f"档案更新 {ef.saved_at_text(view.saved_at, view.server_name)}"
    return f"共 {len(view.regions)} 个大区"


def notes(view: ExplorationView) -> list[str]:
    """The status lines: what ``?`` and ``!`` mean when they appear, then the service's other warnings (its
    over-collection warning says what the ``!`` line says)."""
    levels = [level for region in view.regions for level in region.levels]
    flagged = any(column.excluded for column in column_sums(levels)) or overall(levels)[1] > 0
    anomaly = any(value.inconsistent for level in levels for value in level.collections)
    lines = [" · ".join(note for note, shown in ((UNKNOWN_NOTE, flagged), (ANOMALY_NOTE, anomaly)) if shown)]
    lines += [warning for warning in view.warnings if not (anomaly and warning == OVERCOLLECTED_WARNING)]
    return [line for line in lines if line]


# --- images ---------------------------------------------------------------------------------------------------------


@dataclass(slots=True)
class ExplorationArt:
    """Map thumbnails as data URIs (50px at ``PIXEL_RATIO``) by (region ID, level ID), and which of them are
    official art."""

    thumbnails: dict[tuple[str, str], str] = field(default_factory=dict)
    official: set[tuple[str, str]] = field(default_factory=set)


def _open(content: bytes):
    from PIL import Image

    with Image.open(io.BytesIO(content)) as source:
        return source.convert("RGBA")


def _decode(url: str, contents: dict[str, bytes]) -> bytes | None:
    if url.startswith("data:"):
        head, _, payload = url.partition(",")
        return base64.b64decode(payload) if head.endswith(";base64") else None
    return contents.get(url)


def _png(image) -> str:
    buffer = io.BytesIO()
    image.save(buffer, format="PNG", compress_level=1)
    return data_uri(buffer.getvalue(), "image/png")


def compose_thumbnail(thumb: MapThumbnail, contents: dict[str, bytes]) -> str | None:
    """``.map-grid``: the tile grid fitted into the 50px square, centred, each tile stretched over its cell.
    ``None`` when a tile is missing or unreadable (never a partial map)."""
    from PIL import Image

    pixels = ef.device_px(THUMB_INNER, PIXEL_RATIO)
    ratio = max(thumb.columns, thumb.rows)
    width, height = round(pixels * thumb.columns / ratio), round(pixels * thumb.rows / ratio)
    canvas = Image.new("RGBA", (pixels, pixels), (0, 0, 0, 0))
    left, top = (pixels - width) // 2, (pixels - height) // 2
    for tile in thumb.tiles:
        content = _decode(tile.url, contents)
        if not content:
            return None
        x0, x1 = round(tile.column * width / thumb.columns), round((tile.column + 1) * width / thumb.columns)
        y0, y1 = round(tile.row * height / thumb.rows), round((tile.row + 1) * height / thumb.rows)
        image = _open(content).resize((max(1, x1 - x0), max(1, y1 - y0)), Image.LANCZOS)
        canvas.alpha_composite(image, (left + x0, top + y0))
    return _png(canvas)


def remote_urls(thumbnails: ThumbnailMap) -> list[str]:
    urls = (tile.url for thumb in thumbnails.values() for tile in thumb.tiles)
    return list(dict.fromkeys(url for url in urls if not url.startswith("data:")))


def prepare_art(thumbnails: ThumbnailMap, contents: dict[str, bytes]) -> ExplorationArt:
    """Pillow work: run it off the event loop."""
    art = ExplorationArt()
    for key, thumb in thumbnails.items():
        try:
            src = compose_thumbnail(thumb, contents)
        except (OSError, ValueError) as error:  # Pillow / base64: truncated or unreadable image
            logger.debug(f"[endfield] exploration thumbnail skipped: {error}")
            continue
        if src:
            art.thumbnails[key] = src
            if thumb.official:
                art.official.add(key)
    return art


@lru_cache(maxsize=16)
@lru_cache(maxsize=64)
def collection_icon(key: str, size: int, opacity: float) -> str | None:
    """``filter: brightness(0) saturate(100%)`` and ``opacity`` baked into the packaged icon, at ``PIXEL_RATIO``."""
    from PIL import Image

    filename = artwork_manifest()["collections"].get(key)
    path = ARTWORK_DIR / filename if filename else None
    if path is None or not path.is_file():
        return None
    with Image.open(path) as source:
        alpha = source.convert("RGBA").getchannel("A")
    pixels = ef.device_px(size, PIXEL_RATIO)
    alpha = alpha.resize((pixels, pixels), Image.LANCZOS).point(lambda value: round(value * opacity))
    ink = Image.new("RGBA", (pixels, pixels), (0, 0, 0, 0))
    ink.putalpha(alpha)
    return _png(ink)


# --- pieces ---------------------------------------------------------------------------------------------------------


def _icon(key: str, size: int, opacity: float):
    src = collection_icon(key, size, opacity)
    return src and b.image(src, alt="", fit="fill", style={"width": size, "height": size, "shrink": 0})


def _side(percent: int | None, paginated: bool):
    """``.x-head-side.exp-side``: 2 down, 15px「总体收集度」(white 60 %), 4, the 56/700 line-1 percentage and
    a 24px Regular white 60 % ``%`` 3 after it on its baseline; right-aligned."""
    label = "本页收集度" if paginated else "总体收集度"
    value = ef.row(
        ef.text("--" if percent is None else str(percent), 56, weight=700, color="headText", line=1.0, wrap=False),
        percent is not None and ef.text("%", 24, color="headText2", line=1.0, wrap=False, margin=[0, 0, 0, 3]),
        # A lift on one text of a baseline row moves its box, not its glyphs: move the row.
        align="baseline", margin=_raised(BIG_LIFT),
    )
    return ef.column(ef.text(label, 15, color="headText2", wrap=False), value, gap=4, align="end",
                     padding=[2, 0, 0, 0])


def _section(title: str, count: str | None):
    fade = b.stack(style={"grow": 1, "height": 1, "background": "transparent", "gap": 0},
                   background=[b.gradient_layer(["#e1e6ea", "rgba(225,230,234,0)"], angle=90)])
    return ef.row(ef.text(title, 28, weight=700, margin=_raised(TITLE_LIFT)), fade,
                  count and ef.text(count, 17, color="text3", margin=_raised(COUNT_LIFT)), gap=16)


def _flag(excluded: int):
    """``.stat-flag``: --block-2, radius 6, 1 / 6 padding, 14/700 --text-2, 6 after the figures."""
    return b.stack(ef.text(f"?{excluded}", 14, weight=700, color="text2", wrap=False),
                   style={"padding": [1, 6], "radius": 6, "background": "block2", "gap": 0, "shrink": 0,
                          "margin": [0, 0, 0, 6]})


def _stat_value(column: ColumnSum):
    """``.x-stat b``: 30/700 line 1.1, a 15px Regular --text-3 ``/ total`` 3 after it, then the flag; long sums
    step down to 24 / 14 so they stay on the cell's line."""
    flag = _flag(column.excluded) if column.excluded else None
    if not column.present:
        return ef.text("—", 30, weight=700, color="text3", line=1.1)
    if column.excluded == column.present:
        return ef.row(ef.text("--", 30, weight=700, color="text3", line=1.1), flag, align="center")
    count, total = f"{column.count:,}", f"/ {column.total:,}"
    room = STAT_CELL - 2 * STAT_PADDING - (6 + 12 + text_width(f"?{column.excluded}", 14, 700) if column.excluded else 0)
    size, small = (30, 15) if text_width(count, 30, 700) + 3 + text_width(total, 15) <= room else (24, 14)
    return ef.row(
        ef.text(count, size, weight=700, line=1.1, wrap=False),
        ef.text(total, small, color="text3", wrap=False, margin=[0, 0, 0, 3]),
        # ``inline-flex``: the flag sits on the figures' baseline by its own text.
        flag,
        align="baseline", margin=_raised(VALUE_LIFT),
    )


def _stats(levels: list[ExplorationLevel]):
    """``.x-stats.exp-stats``: --block, radius 14, six cells 1px --line apart; 16 padding; icon 20 and 16/700
    --text-2 label on a 20px line (24 in Chrome's line box), 8, the value."""
    cells: list[Any] = []
    for index, ((key, label), column) in enumerate(zip(COLLECTION_COLUMNS, column_sums(levels))):
        if index:
            cells.append(ef.vline())
        cells.append(ef.column(
            ef.row(_icon(key, STAT_ICON, STAT_ICON_OPACITY),
                   ef.text(label, 16, weight=700, color="text2", line=1.25, wrap=False), gap=8),
            _stat_value(column),
            gap=12, width=STAT_CELL, shrink=0, padding=[STAT_PADDING] * 4,
        ))
    return ef.row(*cells, align="stretch", background="block", radius=14)


def _column_heads():
    """``.col-hdr``: icon 19 (.82), 6, 16/700 label on a 20px line, centred in its column."""
    return [ef.row(_icon(key, HEAD_ICON, HEAD_ICON_OPACITY), ef.text(label, 16, weight=700, line=1.25, wrap=False,
                                                                     margin=_raised(HEAD_LIFT)),
                   gap=6, justify="center", width=DATA_COLUMN, shrink=0)
            for key, label in COLLECTION_COLUMNS]


def _head_bar(region: ExplorationRegion, paginated: bool):
    """``.region-head-bar``: #e9edf0, radius 10, 11 / 14 padding; the 6×20 region bar, 10, the 19/800 name, 10,
    the ``.region-cnt`` chip (white 78 %, radius 6, 2 / 8, 14/600 --text-2); then the six column heads."""
    bar = b.stack(style={"width": 6, "height": 20, "radius": 3, "background": region_color(region), "gap": 0,
                         "shrink": 0})
    count = len(region.levels)
    chip = None if not count else b.stack(
        ef.text(f"本页 {count} 个地区" if paginated else f"{count} 个地区", 14, weight=700, color="text2",
                wrap=False, margin=_raised(CHIP_LIFT)),
        style={"padding": [2, 8], "radius": 6, "background": COUNT_CHIP, "gap": 0, "shrink": 0})
    name = ef.row(bar, ef.text(region.name, 19, weight=700, max_lines=1, shrink=1, minWidth=0), chip, gap=10,
                  width=AREA_COLUMN, shrink=0)
    return ef.row(name, *_column_heads(), padding=[11, 14], radius=10, background=HEAD_BAR)


def _thumbnail(key: tuple[str, str], art: ExplorationArt, ground: str):
    """``.exp-thumb``: 56, radius 12, a 1px --frame-line inset; official art on the row's opposite ground,
    stitched AKEData tiles on #2c3238, nothing on --block-2 with a --line edge."""
    src = art.thumbnails.get(key)
    style: dict[str, Any] = {"width": THUMB, "height": THUMB, "radius": 12, "padding": 2, "gap": 0, "shrink": 0,
                             "align": "center", "justify": "center",
                             "border": {"width": 1, "color": "frameLine"}}
    if src is None:
        return b.stack(style={**style, "background": "block2", "border": {"width": 1, "color": "line"}})
    style["background"] = ground if key in art.official else FALLBACK_THUMB
    image = b.image(src, alt="", fit="fill", style={"width": THUMB_INNER, "height": THUMB_INNER, "shrink": 0})
    return b.stack(image, style=style)


def _cell(value: CollectionProgress):
    """``.exp-cell``: centred; 19/700 count (blue when short, --text-3 when unknown, red with a 14/800 ``!``
    when over the total), a 14px Regular --text-3 ``/ total`` 3 after it; ``—`` 16/600 --text-3 when the area
    has none."""
    state = cell_state(value)
    if state == "absent":
        content = ef.text("—", 16, weight=700, color="text3", wrap=False, margin=_raised(CELL_LIFT))
    else:
        count = ef.text("?" if value.count is None else str(value.count), 19, weight=700,
                        color=CELL_COLOR[state], wrap=False)
        if state == "anomaly":
            # ``sup``: the mark's box sits at the top of the count's line, as Chrome raises it.
            count = ef.row(count, ef.text("!", 14, weight=700, color="bad", wrap=False, margin=[0, 0, 0, 2]),
                           align="start")
        content = ef.row(
            count,
            ef.text(f"/ {'?' if value.total is None else value.total}", 14, color="text3", wrap=False,
                    margin=[0, 0, 0, 3]),
            align="baseline", margin=_raised(CELL_LIFT),
        )
    return ef.row(content, justify="center", width=DATA_COLUMN, shrink=0)


def _area_row(region: ExplorationRegion, level: ExplorationLevel, art: ExplorationArt, alt: bool):
    """``.exp-row``: radius 10, 8 / 14 padding, --panel or --block (every second row); the thumbnail, 12, the
    18/700 name (line 1.25, two lines at most), then the six cells."""
    ground, opposite = ("block", "panel") if alt else ("panel", "block")
    area = ef.row(
        _thumbnail((region.region_id, level.level_id), art, opposite),
        ef.text(level.name, 18, weight=700, line=1.25, max_lines=2, shrink=1, minWidth=0, margin=_raised(AREA_LIFT)),
        gap=12, width=AREA_COLUMN, shrink=0,
    )
    return ef.row(area, *(_cell(value) for value in level.collections), padding=[8, 14], radius=10,
                  background=ground)


def _empty_row(region: ExplorationRegion):
    return ef.row(ef.text(f"{region.name}暂无地区明细，可能尚未解锁或未公开。", 17, color="text3", shrink=1,
                          minWidth=0),
                  padding=[8, 14], minHeight=THUMB + 16, radius=10, background="block")


def _region(region: ExplorationRegion, art: ExplorationArt, paginated: bool):
    rows = [_area_row(region, level, art, index % 2 == 1) for index, level in enumerate(region.levels)]
    return ef.column(_head_bar(region, paginated), ef.column(*rows, gap=ROW_GAP) if rows else _empty_row(region),
                     gap=HEAD_GAP)


def _panel(*children: Any):
    return ef.panel(*children, gap=SECTION_GAP)


def _status(message: str):
    """``.x-status``: white, radius 10, panel shadow, 12 / 20 padding; a 9px --accent dot, 10, 17px --text-2."""
    dot = b.stack(style={"width": 9, "height": 9, "radius": 4.5, "background": "accent", "gap": 0, "shrink": 0})
    return ef.row(dot, ef.text(message, 17, color="text2", shrink=1, minWidth=0), gap=10, padding=[12, 20],
                  radius=10, background="panel", shadow="panel")


# --- document -------------------------------------------------------------------------------------------------------


def exploration_document(view: ExplorationView, art: ExplorationArt | None = None, *, page_number: int = 1,
                         page_count: int = 1) -> PortableDocument:
    art = art or ExplorationArt()
    paginated = page_count > 1
    levels = [level for region in view.regions for level in region.levels]
    percent, _ = overall(levels)
    if view.regions:
        count = f"本页 {len(levels)} 个地区" if paginated else f"共 {len(levels)} 个地区"
        panels = [
            levels and _panel(_section("探索总览", f"{len(COLLECTION_COLUMNS)} 类收集要素"), _stats(levels)),
            _panel(_section("地区明细", count),
                   ef.column(*(_region(region, art, paginated) for region in view.regions), gap=GROUP_GAP)),
        ]
    else:
        panels = [_panel(_section("地区明细", None), ef.empty_block(EMPTY_MESSAGE.replace("森空岛", ef.community_source(view.server_name))))]
    lines = notes(view)
    status = lines and ef.column(*(_status(line) for line in lines), gap=8)
    return ef.page(
        *panels, status,
        header=ef.header("地区探索", source=ef.community_tag(view.server_name), watermark="EXPLORE", subtitle=identity_line(view) or None,
                         side=_side(percent, paginated)),
        footer_left=f"数据来源 {ef.community_source(view.server_name)}",
        footer_right=footer_right(view, page_number, page_count),
        title="地区探索",
    )


async def load_art(view: ExplorationView) -> ExplorationArt:
    """Official artwork is packaged; AKEData tiles for other areas come through the asset lane (inline bytes).
    A miss leaves an empty frame and marks the render incomplete (``rendering.health``), so it is not cached."""
    from ..cold_start import REMOTE_ASSET_NAMESPACE, note_remote_assets
    from .cards import _prepare_assets

    thumbnails = await fetch_exploration_thumbnails(view)
    urls = remote_urls(thumbnails)
    contents: dict[str, bytes] = {}
    if urls:
        await note_remote_assets(urls, namespace=REMOTE_ASSET_NAMESPACE, min_missing=1)
        contents = (await _prepare_assets(urls, inline=True)).contents
    return await asyncio.to_thread(prepare_art, thumbnails, contents)


async def render_exploration_pages(view: ExplorationView, art: ExplorationArt) -> tuple[bytes, ...]:
    pages = paginate_exploration(view)
    # The first build bakes the header watermark and the icons with Pillow (cached afterwards).
    documents = [
        await asyncio.to_thread(exploration_document, page, art, page_number=index, page_count=len(pages))
        for index, page in enumerate(pages, 1)
    ]
    return await render_pages([
        lambda document=document: ef.render(document, pixel_ratio=PIXEL_RATIO, label="exploration")
        for document in documents
    ])


async def draw_exploration_cards(view: ExplorationView) -> tuple[bytes, ...]:
    """24 areas per image, as the old card."""
    return await render_exploration_pages(view, await load_art(view))


__all__ = [
    "PAGE_ROWS",
    "ExplorationArt",
    "collection_icon",
    "column_sums",
    "compose_thumbnail",
    "draw_exploration_cards",
    "exploration_document",
    "load_art",
    "notes",
    "overall",
    "paginate_exploration",
    "prepare_art",
    "render_exploration_pages",
]
