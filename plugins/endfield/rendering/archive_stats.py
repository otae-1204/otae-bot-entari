"""情报档案库统计卡（/ef 档案）：Afterglow 版，定稿 /home/otae/style_audit/out/restyle_A/A_archive_stats_real_r2.png。

标准表头（水印 ARCHIVE，副标题为游戏版本与对比版本），右侧并排两个大数：档案总数与本版本新增（黄色），
中间 1px 竖线。下面一块页签概览面板（archive_common.overview），一块「新增档案」面板：按页签分节，
条目多的页签占满一行、6 列图格；条目少的页签并排在同一行（各占与条目数相当的列数，之间一条竖线）。
每格是档案物品图 + 名称，同一行的格等高。物品图是 AKEData 原图，在 Pillow 里按定稿的取景缩放、
加上投影后内联。图片预览限 24 条（跨分类轮流选取），其余在面板末尾注明条数；所以总是一页。
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from functools import lru_cache

from afterglow_frame import builders as b

from ..catalog.models import ArchiveDiffView, ArchiveItemView
from ..catalog.views.medals import plain_medal_text
from . import archive_common as ac
from . import shell as ef

SOURCE_NOTE = "数据来源 AKEData"
#: A large card (up to 24 item arts on the page): rendered and its art baked at 1.5x.
PIXEL_RATIO = ef.LARGE_PIXEL_RATIO
#: 仅限制图片预览，不影响全库计数或版本差集。跨分类轮流选取，避免小分类被截掉。
PREVIEW_LIMIT = 24
GRID_COLUMNS = 6
#: ``.archive-list`` 格间距；``.archive-sections`` 行间距与列间距。
LIST_GAP = 12
SECTION_GAP = 28
#: ``.archive-art``：148 高；物品图 ``width/height: 94%``（见 ``_art_box``）。
ART_HEIGHT = 148
ART_SCALE = 0.94
ART_GRADIENT = ("#e6eaed", "#f4f6f8")
TILE_RADIUS = 14
#: ``filter: drop-shadow(2px 5px 3px #0003)``。
SHADOW_OFFSET = (2, 5)
SHADOW_BLUR = 3
SHADOW_ALPHA = 0.2
UNFILED = "未归属"


# --- preview selection ----------------------------------------------------------------------------------------------


def preview_items(items: list[ArchiveItemView], limit: int | None = None) -> list[ArchiveItemView]:
    """按分类分配预算（默认 ``PREVIEW_LIMIT``）；被截取的大页签只展示整行，完整页签保留全部条目。"""
    limit = PREVIEW_LIMIT if limit is None else limit
    groups: dict[tuple[str, str], list[int]] = {}
    for index, item in enumerate(items):
        groups.setdefault((item.page_id or item.page_name, item.category_id or item.category_name), []).append(index)
    chosen = _sample_indices(list(groups.values()), max(0, min(limit, len(items))))
    pages: dict[str, list[list[int]]] = {}
    for (page, _category), indices in groups.items():
        pages.setdefault(page, []).append(indices)
    columns = max(1, GRID_COLUMNS)
    for category_groups in pages.values():
        page_indices = {index for indices in category_groups for index in indices}
        shown = len(chosen & page_indices)
        if columns <= shown < len(page_indices) and shown % columns:
            # 重新按子分类抽取，不能直接删掉尾部，否则电子档案/藏品等小分类会消失。
            chosen.difference_update(page_indices)
            chosen.update(_sample_indices(category_groups, shown // columns * columns))
    # 整行裁减腾出的预算优先补齐其他页签的短行，例如 1.2 的音像 5/6 可补至 6/6。
    remaining = max(0, min(limit, len(items))) - len(chosen)
    while remaining:
        candidates = []
        for order, category_groups in enumerate(pages.values()):
            page_indices = {index for indices in category_groups for index in indices}
            shown = len(chosen & page_indices)
            needed = min(columns - shown % columns, len(page_indices) - shown)
            if 0 < needed <= remaining:
                candidates.append((needed, order, shown, category_groups))
        if not candidates:
            break
        needed, _order, shown, category_groups = min(candidates, key=lambda row: (row[0], row[1]))
        chosen.update(_sample_indices(category_groups, shown + needed))
        remaining -= needed
    return [item for index, item in enumerate(items) if index in chosen]


def _sample_indices(groups: list[list[int]], limit: int) -> set[int]:
    """在已知容量内按分类轮流取条目。"""
    chosen: set[int] = set()
    depth = 0
    while len(chosen) < limit:
        for indices in groups:
            if depth < len(indices):
                chosen.add(indices[depth])
                if len(chosen) == limit:
                    break
        depth += 1
    return chosen


def display_name(item: ArchiveItemView) -> str:
    """档案名去掉游戏行内标记与零宽空格：AKEData 里「■■■文明■■■保护协定」写作
    ``<@nar.mark>\u200b■\u200b■…</>文明<@nar.mark>…</>保护协定``，卡上只印涂黑块与文字。"""
    return plain_medal_text(item.name).replace("\u200b", "") or item.item_id


# --- layout ---------------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Section:
    """One page's previewed items: ``span`` grid columns of the 6, a list of ``columns`` equal cells."""

    name: str
    items: tuple[ArchiveItemView, ...]
    total: int
    span: int
    columns: int
    width: float
    item_width: float


def _page_name(item: ArchiveItemView) -> str:
    return item.page_name or UNFILED


def sections(items: list[ArchiveItemView], all_items: list[ArchiveItemView]) -> list[list[Section]]:
    """``.archive-sections``：6 列网格按顺序放各页签；≥ 6 条的占满一行（6 列图格），
    不足 6 条的占 max(2, 条数) 列（``.archive-section--compact``），放得下就和前一节并排。"""
    by_page: dict[str, list[ArchiveItemView]] = {}
    for item in items:
        by_page.setdefault(_page_name(item), []).append(item)
    order = [name for name in ac.PAGE_NAMES if name in by_page]
    order.extend(name for name in by_page if name not in order)
    track = (ac.PANEL_INNER - (GRID_COLUMNS - 1) * SECTION_GAP) / GRID_COLUMNS
    rows: list[list[Section]] = []
    used = GRID_COLUMNS
    for name in order:
        page_items = by_page[name]
        columns = max(2, len(page_items))
        total = sum(1 for item in all_items if _page_name(item) == name)
        if columns >= GRID_COLUMNS:
            span, columns, width = GRID_COLUMNS, GRID_COLUMNS, float(ac.PANEL_INNER)
        else:
            span = columns
            width = span * track + (span - 1) * SECTION_GAP
        item_width = (width - (columns - 1) * LIST_GAP) / columns
        section = Section(name, tuple(page_items), total, span, columns, width, item_width)
        # 网格按顺序放置，不回填：放不下就另起一行。
        if span == GRID_COLUMNS or used + span > GRID_COLUMNS:
            rows.append([section])
            used = span
        else:
            rows[-1].append(section)
            used += span
    return rows


# --- images ---------------------------------------------------------------------------------------------------------


def _art_box(width: float, image_width: int, image_height: int) -> tuple[float, float, float, float]:
    """Where the browser drew the item art in its ``width`` × 148 box (x, y, w, h, logical px).

    ``.archive-art`` is a one-cell grid 148 high; the ``img`` is 94% × 94%. Its height percentage has no
    definite base while the auto row is sized, so the row grows to the image's auto height (94% of the
    width at the image's ratio, at least 148), and the 94% height then resolves against that row. The
    image is contained in that box, centred in the row, and whatever falls below 148 is clipped.
    """
    ratio = image_height / image_width
    row = max(ART_HEIGHT, ART_SCALE * width * ratio)
    scale = min(ART_SCALE * width / image_width, ART_SCALE * row / image_height)
    drawn_width, drawn_height = image_width * scale, image_height * scale
    return (width - drawn_width) / 2, (row - drawn_height) / 2, drawn_width, drawn_height


@lru_cache(maxsize=16)
def _rounded_top_mask(size: tuple[int, int], radius: int):
    """The tile's ``border-radius: 14`` + ``overflow: hidden`` at the art's top corners, anti-aliased."""
    from PIL import Image, ImageDraw

    scale = 4
    big = Image.new("L", (size[0] * scale, (size[1] + radius) * scale), 0)
    ImageDraw.Draw(big).rounded_rectangle((0, 0, big.width - 1, big.height - 1), radius=radius * scale, fill=255)
    return big.resize((size[0], size[1] + radius), Image.LANCZOS).crop((0, 0, *size))


def _art(image, width: float) -> str:
    """The item art as drawn in the design: placed by ``_art_box``, with its drop shadow, clipped to the
    art box and its rounded top corners; a ``width`` × 148 PNG at device resolution."""
    from PIL import Image, ImageChops, ImageFilter

    ratio = PIXEL_RATIO
    size = (ef.device_px(width, ratio), ef.device_px(ART_HEIGHT, ratio))
    x, y, drawn_width, drawn_height = (value * ratio for value in _art_box(width, image.width, image.height))
    scaled = image.resize((max(1, round(drawn_width)), max(1, round(drawn_height))), Image.LANCZOS)
    origin = (round(x), round(y))
    canvas = Image.new("RGBA", size, (0, 0, 0, 0))
    shadow_alpha = Image.new("L", size, 0)
    shadow_alpha.paste(scaled.getchannel("A").point(lambda value: round(value * SHADOW_ALPHA)),
                       (origin[0] + round(SHADOW_OFFSET[0] * ratio), origin[1] + round(SHADOW_OFFSET[1] * ratio)))
    # CSS blur radius 3px is a Gaussian of standard deviation 1.5px.
    shadow_alpha = shadow_alpha.filter(ImageFilter.GaussianBlur(SHADOW_BLUR * ratio / 2))
    shadow = Image.new("RGBA", size, (0, 0, 0, 0))
    shadow.putalpha(shadow_alpha)
    canvas.alpha_composite(shadow)
    layer = Image.new("RGBA", size, (0, 0, 0, 0))
    layer.paste(scaled, origin)
    canvas.alpha_composite(layer)
    canvas.putalpha(ImageChops.multiply(canvas.getchannel("A"), _rounded_top_mask(size, round(TILE_RADIUS * ratio))))
    return ac.png_uri(canvas)


@lru_cache(maxsize=128)
def _cached_art(data_url: str, width: float) -> str | None:
    image = ac.decode(data_url)
    return None if image is None else _art(image, width)


def item_arts(downloaded: dict[str, str], rows: list[list[Section]]) -> dict[tuple[str, float], str]:
    """Item art by (AKEData URL, cell width); missing or undecodable images are left out (the cell says
    「暂无图像」). Blocking (Pillow): run it in a thread."""
    arts: dict[tuple[str, float], str] = {}
    for section in (section for row in rows for section in row):
        for item in section.items:
            key = (item.icon_url, section.item_width)
            if item.icon_url and key not in arts and downloaded.get(item.icon_url):
                art = _cached_art(downloaded[item.icon_url], section.item_width)
                if art:
                    arts[key] = art
    return arts


# --- header ---------------------------------------------------------------------------------------------------------


def _head_count(label: str, value: str, *, first: bool, highlight: bool = False):
    """``.as-num``：14px 标签（白 46%，字距 .06em），4px 下 56/700 数字与 18px「条」（白 60%）；
    后一个隔 28、带 1px 白 14% 左线，左内边距 28。"""
    return ef.column(
        ef.text(label, 14, color="headText3", letterSpacing=0.84),
        ef.row(
            ef.text(value, 56, weight=700, color="accent" if highlight else "headText", line=1.0, wrap=False),
            ef.text("条", 18, color="headText2", wrap=False),
            gap=4, align="baseline",
        ),
        gap=4, padding=[0, 0, 0, 28], shrink=0,
        margin=None if first else [0, 0, 0, 28],
        border=not first and {"left": {"width": 1, "color": "rgba(255,255,255,0.14)"}},
    )


def _side(view: ArchiveDiffView):
    total = _head_count("档案总数", f"{view.current.total_count:,}", first=True)
    if not view.previous_version:
        return total
    return ef.row(total, _head_count("本版本新增", f"{len(view.new_items):,}", first=False, highlight=True),
                  align="end")


# --- new items ------------------------------------------------------------------------------------------------------


def _fade():
    return b.stack(style={"grow": 1, "height": 1, "background": "transparent", "gap": 0},
                   background=[b.gradient_layer(["#e1e6ea", "rgba(225,230,234,0)"], angle=90)])


def _section_head(section: Section):
    """``.archive-section h3``：21/800（Bold），细线淡出，右侧 14px 计数 --text-3，间距 12。"""
    return ef.row(
        ef.text(section.name, 21, weight=700, wrap=False),
        _fade(),
        ef.text(f"新增 {section.total} 条 · 展示 {len(section.items)} 条", 14, color="text3", wrap=False),
        gap=12,
    )


def _no_art():
    """``.no-icon``：14px --text-3，1px --line 框，14 内边距。"""
    return ef.column(ef.text("暂无图像", 14, color="text3"), padding=13, border={"width": 1, "color": "line"})


def _tile(item: ArchiveItemView, art: str | None, width: float):
    """``.archive-item``：--block 底，圆角 14；上面 148 高的图（浅灰渐变底），下面名称 15/700 行高 1.4，
    8/10/10 内边距、至少 44 高，居中。同一行的格等高，名称留在图下（不随格拉高而下移）。"""
    picture = (b.image(art, alt=display_name(item), fit="fill", style={"width": width, "height": ART_HEIGHT})
               if art else _no_art())
    box = b.stack(
        picture,
        background=[b.gradient_layer(list(ART_GRADIENT), angle=180)],
        style={"width": width, "height": ART_HEIGHT, "radius": TILE_RADIUS, "align": "center",
               "justify": "center", "gap": 0, "shrink": 0},
    )
    name = ef.column(
        ef.text(display_name(item), 15, weight=700, line=1.4, textAlign="center", max_lines=3),
        padding=[8, 10, 10, 10], minHeight=44, align="center", justify="center",
    )
    return ef.column(box, name, width=width, shrink=0, background="block", radius=TILE_RADIUS)


def _section(section: Section, arts: dict[tuple[str, float], str]):
    tiles = [_tile(item, arts.get((item.icon_url, section.item_width)), section.item_width)
             for item in section.items]
    rows = [ef.row(*tiles[index:index + section.columns], gap=LIST_GAP, align="stretch")
            for index in range(0, len(tiles), section.columns)]
    return ef.column(_section_head(section), ef.column(*rows, gap=LIST_GAP), gap=12, width=section.width,
                     shrink=0)


def _divider():
    """``.archive-section--compact + .archive-section--compact::before``：前一节右侧 14、上 4 起的 1px 竖线。"""
    half = SECTION_GAP / 2
    return b.stack(style={"width": 1, "background": "line", "gap": 0, "shrink": 0,
                          "margin": [4, half - 1, 0, half]})


def _section_row(row: list[Section], arts: dict[tuple[str, float], str]):
    if len(row) == 1:
        return _section(row[0], arts)
    children = []
    for index, section in enumerate(row):
        if index:
            children.append(_divider())
        children.append(_section(section, arts))
    return ef.row(*children, align="stretch")


def _empty(view: ArchiveDiffView):
    if not view.previous_version:
        message = "暂无版本对比基线，暂不能判断新增档案。"
    elif view.new_items:
        message = "已关闭新增档案预览。"
    else:
        message = "本版本暂无新增档案。"
    return ef.row(ef.text(message, 17, color="text3"), justify="center", background="block", radius=14,
                  padding=[44, 24], margin=[18, 0, 0, 0])


def _new_items(view: ArchiveDiffView, items: list[ArchiveItemView], arts: dict[tuple[str, float], str]):
    total = len(view.new_items)
    count = f"展示 {len(items)} / {total} 条" if view.previous_version and total else None
    if not items:
        return ac.panel(ef.section_title("新增档案", count), _empty(view))
    rows = sections(items, view.new_items)
    note = len(items) < total and ef.text(
        f"本版本共新增 {total} 条，选取 {len(items)} 条预览；其余 {total - len(items)} 条未展示，已计入上方总数。",
        14, color="text3", margin=[20, 0, 0, 0],
    )
    return ac.panel(
        ef.section_title("新增档案", count),
        ef.column(*(_section_row(row, arts) for row in rows), gap=SECTION_GAP, margin=[18, 0, 0, 0]),
        note,
    )


# --- document -------------------------------------------------------------------------------------------------------


def archive_stats_document(view: ArchiveDiffView, items: list[ArchiveItemView] | None = None, *,
                           page_icons: dict[str, str] | None = None,
                           arts: dict[tuple[str, float], str] | None = None):
    """The card; ``items`` are the previewed new items (default: ``preview_items``)."""
    current = view.current
    items = preview_items(view.new_items) if items is None else items
    subtitle = f"游戏版本 {current.version}" if current.version else ""
    if view.previous_version:
        subtitle = f"{subtitle} · 相较 {view.previous_version} 版本" if subtitle else f"相较 {view.previous_version} 版本"
    header = ef.header("情报档案库", source="AKEDATA", watermark="ARCHIVE", subtitle=subtitle or None,
                       side=_side(view))
    return ef.page(
        ac.panel(ac.overview(current.page_counts, current.category_counts, page_icons or {})),
        _new_items(view, items, arts or {}),
        header=header, title="情报档案库",
        footer_left=SOURCE_NOTE,
        footer_right=f"档案组 {current.group_count:,}" if current.group_count else "",
    )


def _build(view: ArchiveDiffView, items: list[ArchiveItemView], downloaded: dict[str, str]):
    return archive_stats_document(view, items, page_icons=ac.page_icons(downloaded, PIXEL_RATIO),
                                  arts=item_arts(downloaded, sections(items, view.new_items)))


async def draw_archive_stats_card(view: ArchiveDiffView) -> tuple[bytes, ...]:
    """档案库总数 + 页签概览 + 限量的新增档案图格；预览有上限，所以总是一张图。"""
    items = preview_items(view.new_items)
    downloaded = await ac.download([*(item.icon_url for item in items if item.icon_url), *ac.page_icon_urls()])
    # Scales the images and bakes the header watermark the first time (cached afterwards).
    document = await asyncio.to_thread(_build, view, items, downloaded)
    return (await ef.render(document, pixel_ratio=PIXEL_RATIO, label="archive-stats"),)


__all__ = [
    "PREVIEW_LIMIT",
    "Section",
    "archive_stats_document",
    "draw_archive_stats_card",
    "item_arts",
    "preview_items",
    "sections",
]
