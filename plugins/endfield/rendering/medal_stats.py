"""蚀刻章统计卡（/ef 奖章）：Afterglow 版，定稿 /home/otae/style_audit/out/restyle_A/A_medal_stats_real_r3.png。

标准表头（古铜强调色 #b39a5e 底线，水印 MEDALS，副标题为游戏版本），一块统计面板（总数 + 金 / 银 / 铁
三档、可镀层 / 可升级 / 本版本新增），一块「新增蚀刻章」面板：≥ 6 枚时两列等宽网格，同一行两格等高。
奖章图是素材通道取回的 AKEData 原图（400px 方形画布），和档位徽记一起在 Pillow 里缩到显示尺寸后内联。
新增太多时按枚数分页，每页都带统计面板，页码写在页脚右侧（§6 分页）。和缺章卡共用的部件在 medal_common.py。
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterable

from ..catalog.models import MedalDiffView, MedalItemView
from . import medal_common as mc
from . import shell as ef
from .medal_common import COLUMN, PAGE_SIZE, fitted_icons, grade_icons, paginate

SOURCE_NOTE = "数据来源 AKEData"
DOUBLE_COLUMN_MIN = 6
_cell_widths = mc.cell_widths


# --- stats ----------------------------------------------------------------------------------------------------------


def _stats(view: MedalDiffView, grades: dict[int, str]):
    current = view.current
    widths = mc.cell_widths(4)
    first = ef.row(
        mc.labelled("蚀刻章总数", current.total_count, width=widths[0], border=False),
        *(mc.grade(level, mc.level_count(current.level_counts, level), grades, width=width)
          for level, width in zip((3, 2, 1), widths[1:])),
        align="stretch", background="block", radius=14,
    )
    widths = mc.cell_widths(3)
    second = ef.row(
        *(mc.labelled(label, value, width=width, border=bool(index)) for index, (label, value, width) in enumerate(zip(
            ("可镀层", "可升级", "本版本新增"),
            (current.platable_count, current.upgradable_count, len(view.new_medals)),
            widths,
        ))),
        align="stretch", background="block", radius=14,
    )
    return mc.stats_panel(first, second)


# --- medal list -----------------------------------------------------------------------------------------------------


def _next(medal: MedalItemView):
    if not (medal.next_description or medal.next_condition):
        return None
    return ef.column(
        ef.row(mc.mark("#6f777d"), ef.text("升级后", 14, weight=700, color="text2", letterSpacing=0.56), gap=6),
        *mc.copy(medal.next_description, medal.next_condition, first_margin=6),
        margin=[10, 0, 0, 0],
    )


def _medal(medal: MedalItemView, icons: dict[str, str], *, width: float | None):
    info = mc.info(
        mc.name(medal),
        mc.meta(medal),
        *mc.copy(medal.description, medal.condition, first_margin=6),
        _next(medal),
    )
    return mc.tile(mc.icon_box(medal, icons), info, width=width)


def _medal_list(medals: list[MedalItemView], icons: dict[str, str]):
    if len(medals) < DOUBLE_COLUMN_MIN:
        return ef.column(*(_medal(medal, icons, width=None) for medal in medals), gap=mc.LIST_GAP)
    # ``grid-template-columns: repeat(2, minmax(0, 1fr))``：同一行两格拉到等高。
    rows = [
        ef.row(*(_medal(medal, icons, width=COLUMN) for medal in medals[index:index + 2]),
               gap=mc.LIST_GAP, align="stretch")
        for index in range(0, len(medals), 2)
    ]
    return ef.column(*rows, gap=mc.LIST_GAP)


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
                       subtitle=f"版本 {version}" if version else None, accent=mc.ACCENT)
    return ef.page(
        _stats(view, grades or {}),
        _new_medals(view, medals, icons or {}),
        _footer(page, pages),
        header=header, title="蚀刻章统计",
    )


# --- images ---------------------------------------------------------------------------------------------------------


async def medal_icons(urls: Iterable[str]) -> dict[str, str]:
    """Medal art by AKEData URL, inline and display-sized; missing ones are left out (the tile says 无图)."""
    downloaded = await mc.download_icons(urls)
    if not downloaded:
        return {}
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
        pages.append(await ef.render(document, pixel_ratio=mc.PIXEL_RATIO, label=f"medal-stats p{index}"))
    return tuple(pages)


__all__ = ["PAGE_SIZE", "draw_medal_stats_card", "fitted_icons", "grade_icons", "medal_icons",
           "medal_stats_document", "paginate"]
