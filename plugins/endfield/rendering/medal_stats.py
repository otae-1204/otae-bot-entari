"""蚀刻章统计卡（/ef 奖章）：Afterglow 版，定稿 /home/otae/style_audit/out/restyle_A/A_medal_stats_real_r3.png。

标准表头（古铜强调色 #b39a5e 底线，水印 MEDALS，副标题为游戏版本），一块统计面板（总数 + 金 / 银 / 铁
三档、可镀层 / 可升级 / 本版本新增），一块「新增蚀刻章」面板：≥ 6 枚时两列等宽网格，同一行两格等高。
奖章图是素材通道取回的 AKEData 原图（400px 方形画布），和档位徽记一起在 Pillow 里缩到显示尺寸后内联。
新增太多时按枚数分页，每页都带统计面板，页码写在页脚右侧（§6 分页）。
"""

from __future__ import annotations

import asyncio
import base64
import io
import math
from collections.abc import Iterable
from functools import lru_cache
from pathlib import Path

from afterglow_frame import builders as b
from loguru import logger

from otae_bot.infrastructure.rendering.afterglow import data_uri, svg_uri

from ..catalog.models import MedalDiffView, MedalItemView
from ..paths import IMAGE_DIR
from . import shell as ef

#: §3 蚀刻章古铜，替换 --accent：表头底线；「可镀层」标签是它 16% 的底、加深的字。
ACCENT = "#b39a5e"
PLATE_TAG = {"background": "rgba(179,154,94,0.16)", "color": "#7d6a3c"}
SOURCE_NOTE = "数据来源 AKEData"

#: 面板 26/28 内边距，列表两列间距 12：(1280 - 60 - 56 - 12) / 2。
LIST_GAP = 12
COLUMN = (ef.WIDTH - 60 - 56 - LIST_GAP) / 2
DOUBLE_COLUMN_MIN = 6
ICON_BOX, ICON = 96, 88
ICON_PIXELS = ICON * ef.PIXEL_RATIO
GRADE_FILES = {3: "medal_gold.png", 2: "medal_silver.png", 1: "medal_iron.png"}
GRADE_BOX = (56, 66)
#: 每页最多几枚；一页 20 行双列约 3.6k 逻辑像素高，远低于 takumi 的画布上限。
PAGE_SIZE = 40
#: ``.medal-next-tag::before``：6×8 的实心右三角。
NEXT_MARK_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" width="6" height="8" viewBox="0 0 6 8">'
    '<path d="M0 0L6 4L0 8Z" fill="#6f777d"/></svg>'
)


# --- stats ----------------------------------------------------------------------------------------------------------


def _stat_value(value: int):
    return ef.text(f"{value:,}", 42, weight=700, line=1.05, wrap=False)


#: ``.x-stat``：``flex: 1`` 格，18/22 内边距，后面的格带 1px 左线。
STAT_PADDING = [18, 22]
STATS_INNER = ef.WIDTH - 60 - 48


def _cell_widths(cells: int) -> list[float]:
    """``flex: 1``（basis 0，border-box）：每格先占内边距与左线，剩下的平分。"""
    share = (STATS_INNER - cells * 2 * STAT_PADDING[1] - (cells - 1)) / cells
    return [2 * STAT_PADDING[1] + (1 if index else 0) + share for index in range(cells)]


def _cell(*children, width: float, border: bool, **style):
    return ef.column(*children, width=width, shrink=0, padding=STAT_PADDING,
                     border=border and {"left": {"width": 1, "color": "line"}}, **style)


def _labelled(label: str, value: int, *, width: float, border: bool):
    """``.x-stat``：16/600 标签，6px 后 42/700 数值。"""
    return _cell(ef.text(label, 16, weight=700, color="text2"), _stat_value(value),
                 gap=6, width=width, border=border)


def _grade(level: int, value: int, icons: dict[int, str], *, width: float):
    """``.x-stat.lv``：档位徽记 56×66 与数值并排、居中。"""
    src = icons.get(level)
    badge = src and b.image(src, alt=f"{level}级蚀刻章", fit="contain",
                            style={"width": GRADE_BOX[0], "height": GRADE_BOX[1], "shrink": 0})
    return _cell(ef.row(badge, _stat_value(value), gap=16, justify="center"),
                 width=width, border=True, justify="center")


def _stats(view: MedalDiffView, grades: dict[int, str]):
    current = view.current
    counts = current.level_counts

    def count(level: int) -> int:
        return int(counts.get(level, counts.get(str(level), 0)) or 0)  # type: ignore[call-overload]

    widths = _cell_widths(4)
    first = ef.row(
        _labelled("蚀刻章总数", current.total_count, width=widths[0], border=False),
        *(_grade(level, count(level), grades, width=width) for level, width in zip((3, 2, 1), widths[1:])),
        align="stretch", background="block", radius=14,
    )
    widths = _cell_widths(3)
    second = ef.row(
        *(_labelled(label, value, width=width, border=bool(index)) for index, (label, value, width) in enumerate(zip(
            ("可镀层", "可升级", "本版本新增"),
            (current.platable_count, current.upgradable_count, len(view.new_medals)),
            widths,
        ))),
        align="stretch", background="block", radius=14,
    )
    return b.stack(first, second, style={"background": "panel", "radius": 18, "shadow": "panel",
                                         "padding": [20, 24], "gap": 12})


# --- medal list -----------------------------------------------------------------------------------------------------


def _tag(content: str, look: dict[str, str]):
    """``.medal-meta .tag``：14/600，行高 1.5，1/8 内边距，圆角 6。"""
    return b.stack(ef.text(content, 14, weight=700, color=look["color"], line=1.5),
                   style={"padding": look.get("padding", [1, 8]), "radius": 6, "gap": 0, "shrink": 0,
                          "background": look["background"], **({"border": look["border"]} if "border" in look else {})})


#: 「可升级」：--block-2 底、--text-2 字、1px --line 内描边（描边占 1px，内边距相应减 1）。
UPGRADE_TAG = {"background": "block2", "color": "text2", "padding": [0, 7],
               "border": {"width": 1, "color": "line"}}


def _copy(description: str, condition: str, *, first_margin: float):
    return [
        description and ef.text(description, 17, line=1.55, margin=[first_margin, 0, 0, 0]),
        condition and ef.text(condition, 15, color="text2", line=1.55,
                              margin=[2 if description else first_margin, 0, 0, 0]),
    ]


def _next(medal: MedalItemView):
    if not (medal.next_description or medal.next_condition):
        return None
    mark = b.image(svg_uri(NEXT_MARK_SVG), alt="", style={"width": 6, "height": 8, "shrink": 0})
    return ef.column(
        ef.row(mark, ef.text("升级后", 14, weight=700, color="text2", letterSpacing=0.56), gap=6),
        *_copy(medal.next_description, medal.next_condition, first_margin=6),
        margin=[10, 0, 0, 0],
    )


def _medal(medal: MedalItemView, icons: dict[str, str], *, width: float | None):
    src = icons.get(medal.icon_url)
    art = (b.image(src, alt=medal.name, fit="contain", style={"width": ICON, "height": ICON}) if src
           else ef.text("无图", 14, color="text3", letterSpacing=1.4))
    icon = b.stack(art, style={"width": ICON_BOX, "height": ICON_BOX, "align": "center", "justify": "center",
                               "gap": 0, "shrink": 0})
    tags = [
        medal.can_be_upgraded and _tag("可升级", UPGRADE_TAG),
        medal.can_be_plated and _tag("可镀层", PLATE_TAG),
    ]
    meta = (medal.category_name or any(tags)) and b.stack(
        medal.category_name and ef.text(medal.category_name, 15, color="text2"),
        *tags, direction="row", wrap=True, style={"gap": 8, "align": "center", "margin": [4, 0, 0, 0]},
    )
    info = ef.column(
        ef.text(medal.name, 20, weight=700, line=1.4),
        meta,
        *_copy(medal.description, medal.condition, first_margin=6),
        _next(medal),
        grow=1, shrink=1, minWidth=0,
    )
    return ef.row(icon, info, gap=18, align="start", padding=[16, 20, 16, 16], background="block", radius=14,
                  **({"width": width, "shrink": 0} if width else {"grow": 1}))


def _medal_list(medals: list[MedalItemView], icons: dict[str, str]):
    if len(medals) < DOUBLE_COLUMN_MIN:
        return ef.column(*(_medal(medal, icons, width=None) for medal in medals), gap=LIST_GAP)
    # ``grid-template-columns: repeat(2, minmax(0, 1fr))``：同一行两格拉到等高。
    rows = [
        ef.row(*(_medal(medal, icons, width=COLUMN) for medal in medals[index:index + 2]),
               gap=LIST_GAP, align="stretch")
        for index in range(0, len(medals), 2)
    ]
    return ef.column(*rows, gap=LIST_GAP)


def _empty(view: MedalDiffView):
    message = "本版本没有新增蚀刻章" if view.previous_version else "暂无更早版本可对比"
    # ``.medal-main .empty``：--block 底，圆角 14，28/20 内边距，15/1.6 居中弱文字。
    return ef.row(ef.text(message, 15, color="text3", line=1.6), justify="center", background="block",
                  radius=14, padding=[28, 20])


def _new_medals(view: MedalDiffView, medals: list[MedalItemView], icons: dict[str, str]):
    count = f"本页 {len(medals)} 枚" if medals else None
    return ef.panel(ef.section_title("新增蚀刻章", count), _medal_list(medals, icons) if medals else _empty(view))


# --- document -------------------------------------------------------------------------------------------------------


def _footer(page: int, pages: int):
    # The approved card's footer sits 16px under the last panel (margins collapse), not the shell's 12.
    return ef.row(
        ef.text(SOURCE_NOTE, 14, color="text3"), ef.spacer(),
        pages > 1 and ef.text(f"{page} / {pages}", 14, color="text3"),
        padding=[0, 6],
    )


def medal_stats_document(view: MedalDiffView, medals: list[MedalItemView] | None = None, *,
                         page: int = 1, pages: int = 1, icons: dict[str, str] | None = None,
                         grades: dict[int, str] | None = None):
    """One page: ``medals`` defaults to every new medal."""
    medals = view.new_medals if medals is None else medals
    version = view.current.version
    header = ef.header("蚀刻章统计", source="AKEDATA", watermark="MEDALS",
                       subtitle=f"版本 {version}" if version else None, accent=ACCENT)
    return ef.page(
        _stats(view, grades or {}),
        _new_medals(view, medals, icons or {}),
        _footer(page, pages),
        header=header, title="蚀刻章统计",
    )


def paginate(medals: list[MedalItemView], size: int = PAGE_SIZE) -> list[list[MedalItemView]]:
    """Even pages of at most ``size`` (an even number per page but the last, so the two columns stay
    filled); one empty page when there is nothing new."""
    if len(medals) <= size:
        return [list(medals)]
    count = math.ceil(len(medals) / size)
    per_page = math.ceil(len(medals) / count)
    per_page += per_page % 2
    return [list(medals[index:index + per_page]) for index in range(0, len(medals), per_page)]


# --- images ---------------------------------------------------------------------------------------------------------


def _contained(image, width: int, height: int) -> str:
    """``object-fit: contain`` into a ``width`` × ``height`` box (device pixels), as a PNG data URI."""
    from PIL import Image

    image = image.convert("RGBA")
    scale = min(width / image.width, height / image.height)
    size = (max(1, round(image.width * scale)), max(1, round(image.height * scale)))
    image = image.resize(size, Image.LANCZOS)
    canvas = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    canvas.paste(image, ((width - size[0]) // 2, (height - size[1]) // 2), image)
    buffer = io.BytesIO()
    canvas.save(buffer, "PNG", optimize=True)
    return data_uri(buffer.getvalue(), "image/png")


def _fitted_icon(data_url: str) -> str | None:
    """A downloaded medal (data URI) scaled into the 88px square; ``None`` when it cannot be decoded."""
    from PIL import Image

    head, sep, payload = data_url.partition(",")
    if not sep or not head.strip().endswith(";base64"):
        return None
    try:
        with Image.open(io.BytesIO(base64.b64decode(payload))) as source:
            return _contained(source, ICON_PIXELS, ICON_PIXELS)
    except (OSError, ValueError, Image.DecompressionBombError):  # binascii.Error is a ValueError
        logger.debug("[endfield] medal icon skipped", exc_info=True)
        return None


def fitted_icons(downloaded: dict[str, str]) -> dict[str, str]:
    """Blocking (Pillow): run it in a thread."""
    fitted = {url: _fitted_icon(data_url) for url, data_url in downloaded.items() if data_url}
    return {url: src for url, src in fitted.items() if src}


@lru_cache(maxsize=8)
def _grade_icon(path: str, mtime_ns: int) -> str:
    from PIL import Image

    with Image.open(path) as source:
        return _contained(source, GRADE_BOX[0] * ef.PIXEL_RATIO, GRADE_BOX[1] * ef.PIXEL_RATIO)


def grade_icons() -> dict[int, str]:
    """金 / 银 / 铁档位徽记（随插件打包），缺图的档位只显示数值。Blocking: run it in a thread."""
    icons: dict[int, str] = {}
    for level, name in GRADE_FILES.items():
        path = Path(IMAGE_DIR / name)
        try:
            icons[level] = _grade_icon(str(path), path.stat().st_mtime_ns)
        except OSError:
            logger.warning("[endfield] medal grade icon missing: {}", path)
    return icons


async def medal_icons(urls: Iterable[str]) -> dict[str, str]:
    """Medal art by AKEData URL, inline and display-sized; missing ones are left out (the tile says 无图)."""
    from ..cold_start import note_remote_assets
    from .cards import REMOTE_ASSET_NAMESPACE, _image_data_urls

    urls = tuple(dict.fromkeys(url for url in urls if url))
    if not urls:
        return {}
    await note_remote_assets(urls, namespace=REMOTE_ASSET_NAMESPACE)
    downloaded = await _image_data_urls(urls)
    return await asyncio.to_thread(fitted_icons, downloaded)


def _build_pages(view: MedalDiffView, icons: dict[str, str]):
    grades = grade_icons()
    chunks = paginate(view.new_medals)
    return [medal_stats_document(view, chunk, page=index, pages=len(chunks), icons=icons, grades=grades)
            for index, chunk in enumerate(chunks, 1)]


async def draw_medal_stats_card(view: MedalDiffView) -> tuple[bytes, ...]:
    icons = await medal_icons(medal.icon_url for medal in view.new_medals)
    # Reads the grade badges and bakes the header watermark the first time (cached afterwards).
    documents = await asyncio.to_thread(_build_pages, view, icons)
    pages = []
    for index, document in enumerate(documents, 1):
        pages.append(await ef.render(document, label=f"medal-stats p{index}"))
    return tuple(pages)


__all__ = ["draw_medal_stats_card", "fitted_icons", "grade_icons", "medal_icons", "medal_stats_document", "paginate"]
