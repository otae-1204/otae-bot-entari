"""蚀刻章卡共用的部件（蚀刻章统计 medal_stats.py、缺章 medal_missing.py）。

古铜强调色、统计格、奖章块（96px 图框 + 名称 / 分类与标签 / 描述 / 条件）、分页，以及奖章图与档位徽记的
取图、缩放和内联。两张定稿（A_medal_stats_real_r3、A_medal_missing_real_r5）的这些部分是同一份 CSS。
"""

from __future__ import annotations

import base64
import io
import math
from collections.abc import Iterable
from functools import lru_cache
from pathlib import Path
from typing import Any

from afterglow_frame import builders as b
from loguru import logger

from otae_bot.infrastructure.rendering.afterglow import data_uri, svg_uri

from ..catalog.models import MedalItemView
from ..paths import IMAGE_DIR
from . import shell as ef

#: Both medal cards are large (paginated, up to ~4600 tall, a medal per tile): rendered and their art baked at 1.5x.
PIXEL_RATIO = ef.LARGE_PIXEL_RATIO
#: §3 蚀刻章古铜，替换 --accent：表头底线；「可镀层」标签是它 16% 的底、加深的字。
ACCENT = "#b39a5e"
PLATE_TAG = {"background": "rgba(179,154,94,0.16)", "color": "#7d6a3c"}
#: 「可升级」：--block-2 底、--text-2 字、1px --line 内描边（描边占 1px，内边距相应减 1）。
UPGRADE_TAG = {"background": "block2", "color": "text2", "padding": [0, 7],
               "border": {"width": 1, "color": "line"}}

#: 面板 26/28 内边距，列表两列间距 12：(1280 - 60 - 56 - 12) / 2。
LIST_GAP = 12
PANEL_INNER = ef.WIDTH - 60 - 56
COLUMN = (PANEL_INNER - LIST_GAP) / 2
ICON_BOX, ICON = 96, 88
#: ``.medal-item``：16/20/16/16 内边距，图框与文字间 18。
TILE_PADDING = [16, 20, 16, 16]
GRADE_FILES = {3: "medal_gold.png", 2: "medal_silver.png", 1: "medal_iron.png"}
GRADE_BOX = (56, 66)
#: 每页最多几枚；一页 20 行双列约 3.6k 逻辑像素高，远低于 takumi 的画布上限。
PAGE_SIZE = 40


def mark_svg(color: str) -> str:
    """``.medal-next-tag::before`` / ``.medal-stage::before``：6×8 的实心右三角。"""
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" width="6" height="8" viewBox="0 0 6 8">'
        f'<path d="M0 0L6 4L0 8Z" fill="{color}"/></svg>'
    )


def mark(color: str):
    return b.image(svg_uri(mark_svg(color), pixel_ratio=PIXEL_RATIO), alt="",
                   style={"width": 6, "height": 8, "shrink": 0})


# --- stats ----------------------------------------------------------------------------------------------------------


def stat_value(value: int):
    return ef.text(f"{value:,}", 42, weight=700, line=1.05, wrap=False)


#: ``.x-stat``：``flex: 1`` 格，18/22 内边距，后面的格带 1px 左线。
STAT_PADDING = [18, 22]
#: 统计面板 20/24 内边距。
STATS_INNER = ef.WIDTH - 60 - 48


def cell_widths(cells: int) -> list[float]:
    """``flex: 1``（basis 0，border-box）：每格先占内边距与左线，剩下的平分。"""
    share = (STATS_INNER - cells * 2 * STAT_PADDING[1] - (cells - 1)) / cells
    return [2 * STAT_PADDING[1] + (1 if index else 0) + share for index in range(cells)]


def cell(*children, width: float, border: bool, **style):
    return ef.column(*children, width=width, shrink=0, padding=STAT_PADDING,
                     border=border and {"left": {"width": 1, "color": "line"}}, **style)


def stat_label(label: str):
    """``.x-stat span``：16/600（Bold）--text-2。"""
    return ef.text(label, 16, weight=700, color="text2")


def labelled(label: str, value: int, *, width: float, border: bool):
    """``.x-stat``：16/600 标签，6px 后 42/700 数值。"""
    return cell(stat_label(label), stat_value(value), gap=6, width=width, border=border)


def grade(level: int, value: int, icons: dict[int, str], *, width: float):
    """``.x-stat.lv``：档位徽记 56×66 与数值并排、居中。"""
    src = icons.get(level)
    badge = src and b.image(src, alt=f"{level}级蚀刻章", fit="contain",
                            style={"width": GRADE_BOX[0], "height": GRADE_BOX[1], "shrink": 0})
    return cell(ef.row(badge, stat_value(value), gap=16, justify="center"),
                width=width, border=True, justify="center")


def level_count(counts: dict[Any, int], level: int) -> int:
    return int(counts.get(level, counts.get(str(level), 0)) or 0)


def stats_panel(*rows):
    """``.medal-stats``：白面板，20/24 内边距，块组间 12。"""
    return b.stack(*rows, style={"background": "panel", "radius": 18, "shadow": "panel",
                                 "padding": [20, 24], "gap": 12})


# --- medal tiles ----------------------------------------------------------------------------------------------------


def tag(content: str, look: dict[str, Any]):
    """``.medal-meta .tag``：14/600，行高 1.5，1/8 内边距，圆角 6。"""
    return b.stack(ef.text(content, 14, weight=700, color=look["color"], line=1.5),
                   style={"padding": look.get("padding", [1, 8]), "radius": 6, "gap": 0, "shrink": 0,
                          "background": look["background"], **({"border": look["border"]} if "border" in look else {})})


def paragraph(content: str, size: float, *, line: float, margin: list[float], **style: Any):
    """``white-space: pre-wrap`` text: the game's copy breaks lines with ``\\n``, one text per line."""
    if "\n" not in content:
        return ef.text(content, size, line=line, margin=margin, **style)
    height = ef.lh(size, line) * size
    lines = [ef.text(part, size, line=line, **style) if part.strip()
             else b.stack(style={"height": height, "gap": 0}) for part in content.split("\n")]
    return ef.column(*lines, margin=margin)


def copy(description: str, condition: str, *, first_margin: float):
    """``.medal-desc`` 17/1.55，``.medal-cond`` 15/1.55 --text-2（上一段之后 2px）。"""
    return [
        paragraph(description, 17, line=1.55, margin=[first_margin, 0, 0, 0]) if description else None,
        paragraph(condition, 15, color="text2", line=1.55,
                  margin=[2 if description else first_margin, 0, 0, 0]) if condition else None,
    ]


def icon_box(medal: MedalItemView, icons: dict[str, str], src_url: str | None = None):
    """``.medal-icon``：96px 框，88px 图居中；没有图写「无图」。"""
    src = icons.get(medal.icon_url if src_url is None else src_url)
    art = (b.image(src, alt=medal.name, fit="contain", style={"width": ICON, "height": ICON}) if src
           else ef.text("无图", 14, color="text3", letterSpacing=1.4))
    return b.stack(art, style={"width": ICON_BOX, "height": ICON_BOX, "align": "center", "justify": "center",
                               "gap": 0, "shrink": 0})


def meta(medal: MedalItemView, *, tags: bool = True):
    """``.medal-meta``：分类 15 --text-2，后接「可升级」「可镀层」标签，间距 8。"""
    shown = [
        tags and medal.can_be_upgraded and tag("可升级", UPGRADE_TAG),
        tags and medal.can_be_plated and tag("可镀层", PLATE_TAG),
    ]
    return (medal.category_name or any(shown)) and b.stack(
        ef.text(medal.category_name, 15, color="text2") if medal.category_name else None,
        *shown, direction="row", wrap=True, style={"gap": 8, "align": "center", "margin": [4, 0, 0, 0]},
    )


def name(medal: MedalItemView):
    """``.medal-info > strong``：20/800（Bold），行高 1.4。"""
    return ef.text(medal.name, 20, weight=700, line=1.4)


def tile(icon, info, *, width: float | None, padding: list[float] = TILE_PADDING, **style):
    """``.medal-item``：--block 底，圆角 14；``width`` 为两列格宽，``None`` 占满一行。"""
    return ef.row(icon, info, gap=18, align="start", padding=padding, background="block", radius=14,
                  **({"width": width, "shrink": 0} if width else {"grow": 1}), **style)


def info(*children):
    return ef.column(*children, grow=1, shrink=1, minWidth=0)


def paginate(items: list, size: int = PAGE_SIZE) -> list[list]:
    """Even pages of at most ``size`` (an even number per page but the last, so the two columns stay
    filled); one empty page when there is nothing."""
    if len(items) <= size:
        return [list(items)]
    count = math.ceil(len(items) / size)
    per_page = math.ceil(len(items) / count)
    per_page += per_page % 2
    return [list(items[index:index + per_page]) for index in range(0, len(items), per_page)]


# --- images ---------------------------------------------------------------------------------------------------------


def contained(image, width: int, height: int) -> str:
    """``object-fit: contain`` into a ``width`` × ``height`` box (device pixels), as a PNG data URI."""
    from PIL import Image

    image = image.convert("RGBA")
    scale = min(width / image.width, height / image.height)
    size = (max(1, round(image.width * scale)), max(1, round(image.height * scale)))
    image = image.resize(size, Image.LANCZOS)
    canvas = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    canvas.paste(image, ((width - size[0]) // 2, (height - size[1]) // 2), image)
    buffer = io.BytesIO()
    canvas.save(buffer, "PNG", compress_level=1)
    return data_uri(buffer.getvalue(), "image/png")


def _fitted_icon(data_url: str, pixels: int) -> str | None:
    """A downloaded medal (data URI) scaled into a ``pixels`` square; ``None`` when it cannot be decoded."""
    from PIL import Image

    head, sep, payload = data_url.partition(",")
    if not sep or not head.strip().endswith(";base64"):
        return None
    try:
        with Image.open(io.BytesIO(base64.b64decode(payload))) as source:
            return contained(source, pixels, pixels)
    except (OSError, ValueError, Image.DecompressionBombError):  # binascii.Error is a ValueError
        logger.debug("[endfield] medal icon skipped", exc_info=True)
        return None


def fitted_icons(downloaded: dict[str, str], size: float = ICON) -> dict[str, str]:
    """Downloaded medals scaled into a ``size`` (logical px) square. Blocking (Pillow): run it in a thread."""
    pixels = ef.device_px(size, PIXEL_RATIO)
    fitted = {url: _fitted_icon(data_url, pixels) for url, data_url in downloaded.items() if data_url}
    return {url: src for url, src in fitted.items() if src}


@lru_cache(maxsize=8)
def _grade_icon(path: str, mtime_ns: int) -> str:
    from PIL import Image

    with Image.open(path) as source:
        return contained(source, ef.device_px(GRADE_BOX[0], PIXEL_RATIO), ef.device_px(GRADE_BOX[1], PIXEL_RATIO))


def grade_icons() -> dict[int, str]:
    """金 / 银 / 铁档位徽记（随插件打包），缺图的档位只显示数值。Blocking: run it in a thread."""
    icons: dict[int, str] = {}
    for level, file_name in GRADE_FILES.items():
        path = Path(IMAGE_DIR / file_name)
        try:
            icons[level] = _grade_icon(str(path), path.stat().st_mtime_ns)
        except OSError:
            logger.warning("[endfield] medal grade icon missing: {}", path)
    return icons


async def download_icons(urls: Iterable[str]) -> dict[str, str]:
    """Medal art by AKEData URL as downloaded data URIs (``""`` for a failed one)."""
    from ..cold_start import note_remote_assets
    from .cards import REMOTE_ASSET_NAMESPACE, _image_data_urls

    urls = tuple(dict.fromkeys(url for url in urls if url))
    if not urls:
        return {}
    await note_remote_assets(urls, namespace=REMOTE_ASSET_NAMESPACE)
    return await _image_data_urls(urls)


__all__ = [
    "ACCENT",
    "COLUMN",
    "LIST_GAP",
    "PAGE_SIZE",
    "PLATE_TAG",
    "UPGRADE_TAG",
    "cell",
    "cell_widths",
    "contained",
    "copy",
    "download_icons",
    "fitted_icons",
    "grade",
    "grade_icons",
    "icon_box",
    "info",
    "labelled",
    "level_count",
    "mark",
    "meta",
    "name",
    "paginate",
    "stat_value",
    "stats_panel",
    "tag",
    "tile",
]
