"""抽卡记录卡（/ef 抽卡记录）：Afterglow 版，定稿 /home/otae/style_audit/out/restyle_A/A_gacha_history_r3.png。

一张白面板里是一页（20 条）记录的表格：列头 14px 弱文字，每条一行圆角行（隔行 --row-alt），
六星行用 --hl-row 底和 6px 强调色左条，五星行 6px --fill 左条，四星及以下不加（星级混排，§4）。
干员 / 武器图标是抽卡素材通道缓存的 AKEData 原图，在 Pillow 里缩到显示尺寸后内联。
"""

from __future__ import annotations

import asyncio
import io
from functools import lru_cache
from pathlib import Path

from afterglow_frame import builders as b
from loguru import logger

from otae_bot.infrastructure.rendering.afterglow import data_uri

from ..account.i18n import server_label
from ..catalog.models import GachaHistoryItemView, GachaHistoryView
from . import shell as ef

PAGE_PADDING = 30
#: Mobile QQ crops chat thumbnails wider than ~3:1: a page with one or two records stays 430px high.
CARD_MIN_HEIGHT = 430
PANEL_PADDING = [20, 24, 22, 24]
#: ``grid-template-columns: 68px 172px 215px minmax(260px,1fr) 70px 70px``.
ICON_COLUMN, TIME_COLUMN, POOL_COLUMN, NAME_MIN, STAR_COLUMN, TYPE_COLUMN = 68, 172, 215, 260, 70, 70
ROW_HEIGHT = 68
ROW_GAP = 6
#: Rows carry a 6px left border (transparent below 5★) before their 20px padding; the column head has none.
ROW_BAR = 6
ROW_PADDING = [6, 16, 6, 20]
HEAD_PADDING = [0, 16, 4, 20]
ICON = 56
ICON_PIXELS = ICON * ef.PIXEL_RATIO
SOURCE_NOTE = "公开资料 AKEData 优先（含备用源）"
COLUMNS = ("图", "时间", "卡池", "名称", "星级", "类型")


def _bar_color(rarity: int) -> str | None:
    return {6: "accent", 5: "fill"}.get(rarity)


def _icon(item: GachaHistoryItemView, src: str | None):
    if src:
        content = b.image(src, alt=item.item_name, fit="contain", style={"width": ICON, "height": ICON})
    else:
        content = ef.text(f"{item.rarity}★", 14, weight=700)
    box = b.stack(content, style={
        "width": ICON, "height": ICON, "radius": 12, "background": "panel", "gap": 0, "shrink": 0,
        "align": "center", "justify": "center", "border": {"width": 1, "color": "frameLine"},
    })
    return ef.row(box, width=ICON_COLUMN, shrink=0)


def _cell(child, width: float, **style):
    return ef.column(child, width=width, shrink=0, **style)


def _row(item: GachaHistoryItemView, index: int, src: str | None):
    six = item.rarity >= 6
    bar = _bar_color(item.rarity)
    name = ef.column(
        ef.text(item.item_name, 18, weight=700, max_lines=2),
        ef.text(item.detail or item.item_type, 14, color="text2" if six else "text3", max_lines=1,
                margin=[2, 0, 0, 0]),
        grow=1, shrink=1, minWidth=NAME_MIN,
    )
    left = ROW_PADDING[3] + (0 if bar else ROW_BAR)
    return ef.row(
        _icon(item, src),
        _cell(ef.text(item.time, 15, color="text2", max_lines=1), TIME_COLUMN),
        _cell(ef.text(item.pool_name, 17, max_lines=2), POOL_COLUMN, padding=[0, 15, 0, 0]),
        name,
        _cell(ef.text(f"{item.rarity}★", 19, weight=700, max_lines=1), STAR_COLUMN),
        _cell(ef.text(item.item_type, 16, color="text2", max_lines=1), TYPE_COLUMN),
        align="center", minHeight=ROW_HEIGHT, radius=10,
        padding=[ROW_PADDING[0], ROW_PADDING[1], ROW_PADDING[2], left],
        background="hlRow" if six else ("rowAlt" if index % 2 else "block"),
        border=bar and {"left": {"width": ROW_BAR, "color": bar}},
    )


def _column_head():
    widths = (ICON_COLUMN, TIME_COLUMN, POOL_COLUMN, None, STAR_COLUMN, TYPE_COLUMN)
    cells = [
        ef.text(label, 14, weight=700, color="text3", **({"width": width, "shrink": 0} if width else
                                                           {"grow": 1, "minWidth": NAME_MIN}))
        for label, width in zip(COLUMNS, widths)
    ]
    return ef.row(*cells, align="start", padding=HEAD_PADDING)


def _total(total: int):
    return ef.row(
        ef.text(str(total), 56, weight=700, color="headText", line=1.0, wrap=False),
        ef.text("条", 18, color="headText2", wrap=False),
        gap=6, align="baseline",
    )


def gacha_history_document(view: GachaHistoryView, icons: dict[str, str] | None = None):
    icons = icons or {}
    server = server_label(view.server_name) or "默认服务器"
    subtitle = f"{server} · {view.uid}" + (f" · 池：{view.pool_filter}" if view.pool_filter else "")
    header = ef.header(f"{view.nickname} · 抽卡记录", source="OFFICIAL", watermark="HEADHUNT",
                       subtitle=subtitle, side=_total(view.total))
    if view.items:
        rows = [_row(item, index, icons.get(item.icon_path)) for index, item in enumerate(view.items)]
        body = b.stack(
            _column_head(),
            ef.column(*rows, gap=ROW_GAP),
            style={"background": "panel", "radius": 18, "shadow": "panel", "padding": PANEL_PADDING,
                   "gap": 0, "grow": 1},
        )
    else:
        # shell.empty_block, stretched like the panel down to the minimum card height.
        body = ef.row(ef.text("这一页没有抽卡记录", 17, color="text3"), justify="center", background="block",
                      radius=14, padding=[44, 24], grow=1)
    return ef.page(body, header=header, footer_left=SOURCE_NOTE, footer_right=f"{view.page} / {view.total_pages}",
                   title="抽卡记录", min_height=CARD_MIN_HEIGHT - 2 * PAGE_PADDING)


@lru_cache(maxsize=256)
def _fitted_icon(path: str, mtime_ns: int, size: int) -> str:
    """The cached AKEData icon (operators 200px, weapons 256px), contained in a 112px square (56 at 2x)."""
    from PIL import Image

    with Image.open(path) as source:
        image = source.convert("RGBA")
    image.thumbnail((ICON_PIXELS, ICON_PIXELS), Image.LANCZOS)
    canvas = Image.new("RGBA", (ICON_PIXELS, ICON_PIXELS), (0, 0, 0, 0))
    canvas.paste(image, ((ICON_PIXELS - image.width) // 2, (ICON_PIXELS - image.height) // 2), image)
    buffer = io.BytesIO()
    canvas.save(buffer, "PNG", compress_level=1)
    return data_uri(buffer.getvalue(), "image/png")


def history_icons(view: GachaHistoryView) -> dict[str, str]:
    """Icons by their cache path, display-sized and inline; unreadable ones are left out (the row shows its
    rarity instead). Blocking: run it in a thread."""
    from PIL import Image

    icons: dict[str, str] = {}
    for path in dict.fromkeys(item.icon_path for item in view.items if item.icon_path):
        try:
            stat = Path(path).stat()
            icons[path] = _fitted_icon(path, stat.st_mtime_ns, stat.st_size)
        except (OSError, ValueError, Image.DecompressionBombError):
            logger.debug("[endfield] gacha history icon skipped: {}", path, exc_info=True)
    return icons


def _build(view: GachaHistoryView):
    return gacha_history_document(view, history_icons(view))


async def draw_gacha_history_card(view: GachaHistoryView) -> bytes:
    # Reads and scales the icons, and bakes the header watermark the first time (cached afterwards).
    document = await asyncio.to_thread(_build, view)
    return await ef.render(document, label="gacha-history")


__all__ = ["draw_gacha_history_card", "gacha_history_document", "history_icons"]
