"""情报档案库卡共用的部件（档案库统计 archive_stats.py；档案库进度卡迁移时接着用）。

游戏的三大页签（见闻辑录 / 音像存档 / 中枢档案）与其下分类、页签图标的取图与压暗，以及两张定稿
（A_archive_stats_real_r2、A_archive_progress_real_r3）一模一样的「页签概览」三格：
图标 + 页签名 + 条数，分隔线下列各分类条数。
"""

from __future__ import annotations

import base64
import io
from collections.abc import Iterable
from typing import Any

from afterglow_frame import builders as b
from loguru import logger

from otae_bot.infrastructure.rendering.afterglow import data_uri

from ..providers.akedata import AKEDATA_PRTS_ICON_BASE
from . import shell as ef

#: (页签, 页签图标, 下属分类)：概览格与新增清单都按这个顺序排。
PAGE_LAYOUT: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    ("见闻辑录", "icon_entrance_knowledge", ("纸质记录", "电子档案", "藏品")),
    ("音像存档", "icon_entrance_audio", ("多媒体",)),
    ("中枢档案", "icon_entrance_pivot", ("中枢档案", "调查报告")),
)
PAGE_NAMES = tuple(name for name, _, _ in PAGE_LAYOUT)
PAGE_ICON_BASE = AKEDATA_PRTS_ICON_BASE.rsplit("/", 1)[0]

#: 面板 26/28 内边距：(1280 - 60 - 56)。
PANEL_INNER = ef.WIDTH - 60 - 56
OVERVIEW_GAP = 12
#: ``.archive-page-tile``：18/22/16 内边距，--block 底，圆角 14。
TILE_PADDING = [18, 22, 16, 22]
#: ``.archive-page-icon``：78×76 ``object-fit: contain``，``filter: brightness(.3)``。
PAGE_ICON = (78, 76)
PAGE_ICON_BRIGHTNESS = 0.3


def page_icon_url(icon: str) -> str:
    return f"{PAGE_ICON_BASE}/{icon}.png"


def page_icon_urls() -> list[str]:
    return [page_icon_url(icon) for _, icon, _ in PAGE_LAYOUT]


# --- images ---------------------------------------------------------------------------------------------------------


async def download(urls: Iterable[str]) -> dict[str, str]:
    """AKEData 图片按 URL 取回为 data URI（取不到的为 ``""``），记入冷启动预取清单。"""
    from ..cold_start import note_remote_assets
    from .cards import REMOTE_ASSET_NAMESPACE, _image_data_urls

    urls = tuple(dict.fromkeys(url for url in urls if url))
    if not urls:
        return {}
    await note_remote_assets(urls, namespace=REMOTE_ASSET_NAMESPACE)
    return await _image_data_urls(urls)


def decode(data_url: str):
    """A downloaded data URI as an RGBA Pillow image; ``None`` when it is empty or cannot be decoded."""
    from PIL import Image

    head, sep, payload = (data_url or "").partition(",")
    if not sep or not head.strip().endswith(";base64"):
        return None
    try:
        with Image.open(io.BytesIO(base64.b64decode(payload))) as source:
            return source.convert("RGBA")
    except (OSError, ValueError, Image.DecompressionBombError):  # binascii.Error is a ValueError
        logger.debug("[endfield] archive image skipped", exc_info=True)
        return None


def png_uri(image) -> str:
    buffer = io.BytesIO()
    image.save(buffer, "PNG", compress_level=1)
    return data_uri(buffer.getvalue(), "image/png")


def _page_icon(image, pixel_ratio: float) -> str:
    """``object-fit: contain`` into 78×76 and ``brightness(.3)``, at the card's ``pixel_ratio``."""
    from PIL import Image

    width, height = (ef.device_px(side, pixel_ratio) for side in PAGE_ICON)
    scale = min(width / image.width, height / image.height)
    size = (max(1, round(image.width * scale)), max(1, round(image.height * scale)))
    image = image.resize(size, Image.LANCZOS)
    red, green, blue, alpha = image.split()
    dim = [channel.point(lambda value: round(value * PAGE_ICON_BRIGHTNESS)) for channel in (red, green, blue)]
    image = Image.merge("RGBA", (*dim, alpha))
    canvas = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    canvas.paste(image, ((width - size[0]) // 2, (height - size[1]) // 2), image)
    return png_uri(canvas)


def page_icons(downloaded: dict[str, str], pixel_ratio: float) -> dict[str, str]:
    """页签图标按页签名，压暗并缩到显示尺寸；缺图的页签不放图标。Blocking (Pillow): run it in a thread."""
    icons: dict[str, str] = {}
    for name, icon, _ in PAGE_LAYOUT:
        image = decode(downloaded.get(page_icon_url(icon), ""))
        if image is not None:
            icons[name] = _page_icon(image, pixel_ratio)
    return icons


# --- overview -------------------------------------------------------------------------------------------------------


def _count(name: str, value: int):
    """``.archive-cat-list span``：分类 15 --text-2，6px 后条数 15/700 --text。"""
    return ef.row(ef.text(name, 15, color="text2"), ef.text(f"{value:,}", 15, weight=700), gap=6,
                  align="baseline", shrink=0)


def _tile(name: str, total: int, categories: Iterable[tuple[str, int]], icon: str | None, width: float):
    art = icon and b.image(icon, alt=name, fit="fill", style={"width": PAGE_ICON[0], "height": PAGE_ICON[1],
                                                               "shrink": 0})
    heading = ef.column(
        # h2 16/600（Bold）--text-2；条数 42/700 行高 1.05，6px 在上，18px「条」--text-3 隔 4。
        ef.text(name, 16, weight=700, color="text2"),
        ef.row(ef.text(f"{total:,}", 42, weight=700, line=1.05, wrap=False),
               ef.text("条", 18, color="text3", wrap=False),
               gap=4, align="baseline", margin=[6, 0, 0, 0]),
        grow=1, minWidth=0,
    )
    # ``.archive-cat-list``：14 在上，1px --line 上边线，12 内边距；分类间 18（每个页签至多三类，不会折行）。
    counts = ef.row(*(_count(category, value) for category, value in categories), gap=18, align="baseline",
                    margin=[14, 0, 0, 0], padding=[12, 0, 0, 0], border={"top": {"width": 1, "color": "line"}})
    return ef.column(ef.row(art, heading, gap=12), counts, width=width, shrink=0, padding=TILE_PADDING,
                     background="block", radius=14)


def overview(page_counts: dict[str, int], category_counts: dict[str, int], icons: dict[str, str]):
    """``.archive-overview``：三个页签格等宽并排，间距 12。"""
    width = (PANEL_INNER - OVERVIEW_GAP * (len(PAGE_LAYOUT) - 1)) / len(PAGE_LAYOUT)
    return ef.row(
        *(_tile(name, int(page_counts.get(name, 0) or 0),
                ((category, int(category_counts.get(category, 0) or 0)) for category in categories),
                icons.get(name), width)
          for name, _, categories in PAGE_LAYOUT),
        gap=OVERVIEW_GAP, align="stretch",
    )


def panel(*children: Any, gap: float = 0):
    """``.x-panel``：白面板，26/28 内边距，子元素间距由各自外边距决定。"""
    return ef.panel(*children, gap=gap)


__all__ = [
    "PAGE_ICON_BASE",
    "PAGE_LAYOUT",
    "PAGE_NAMES",
    "PANEL_INNER",
    "decode",
    "download",
    "overview",
    "page_icon_url",
    "page_icon_urls",
    "page_icons",
    "panel",
    "png_uri",
]
