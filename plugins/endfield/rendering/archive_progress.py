"""档案库进度卡（/ef 档案 收集）：Afterglow 版，定稿 /home/otae/style_audit/out/restyle_A/A_archive_progress_real_r3.png。

标准表头（小标 SKLAND，水印 ARCHIVE，副标题为昵称 · 区服 · UID），右侧「完成率」与 56px 百分数。
第一块面板：已获得 / 全库总数 / 尚缺三格统计块，下面一条「收集进度」横条（标签、深灰进度条、
已获得 / 总数）。第二块面板：「全库分类」小节标题（右侧全库条数）与页签概览三格（archive_common.overview）。
森空岛只给 docNum 总数、没有逐条明细，内容量固定，所以总是一张图。
"""

from __future__ import annotations

import asyncio

from afterglow_frame import builders as b

from ..account.i18n import server_label
from ..catalog.models import ArchiveProgressView
from . import archive_common as ac
from . import shell as ef

SOURCE_NOTE = "已获得：{source} · 全库参考：AKEData"
#: 口径说明（§6a 放页脚）：docNum 超过快照总数时，进度封顶 100%。
OVER_TOTAL_NOTE = "{source}档案数超过快照总数，进度仅供参考"
#: ``.x-panel`` 子元素间距：统计块与进度条之间 ``.ap-meter`` 的 14，小节标题下 ``.x-sect`` 的 18。
METER_GAP = 14
SECTION_GAP = 18
#: Card-side glyph lifts on top of shell.GLYPH_DROP, measured in context against the approved r3 HTML in
#: Chromium (ink centroid relative to its container, same data): the first panel's texts and the header's
#: 88 % sat 0.25–0.6px low, the section title 1.0 low and its count 0.5 high. The archive statistics and
#: medal cards share those GLYPH_DROP pairs and measure differently, so the correction stays on this card.
LIFT = 0.5
TITLE_LIFT = 1.0
COUNT_DROP = 0.5


def _raised(by: float, top: float = 0, right: float = 0, bottom: float = 0, left: float = 0) -> list[float]:
    """A text margin that moves its glyphs up by ``by`` and keeps its box where it was."""
    return [top - by, right, bottom + by, left]


def percent(view: ArchiveProgressView) -> int:
    """整数完成率，向下取整（只有真正收齐才是 100%），超过总数时封顶。"""
    if view.total_count <= 0:
        return 0
    return min(view.collected * 100 // view.total_count, 100)


# --- header ---------------------------------------------------------------------------------------------------------


def _side(value: int):
    """``.x-head-side.col``：15px「完成率」（白 60%），6 下 56/700 行高 1 的百分数，
    ``%`` 24px Regular 白 60%、隔 3，按基线对齐；整列靠右。"""
    return ef.column(
        ef.text("完成率", 15, color="headText2"),
        ef.row(
            ef.text(str(value), 56, weight=700, color="headText", line=1.0, wrap=False),
            ef.text("%", 24, color="headText2", line=1.0, wrap=False, margin=[0, 0, 0, 3]),
            # A lift on one text of a baseline row moves its box, not its glyphs: raise the row.
            align="baseline", margin=_raised(LIFT),
        ),
        gap=6, align="end",
    )


def _subtitle(view: ArchiveProgressView) -> str | None:
    server = server_label(view.server_name) or "默认服务器"
    return " · ".join(part for part in (view.nickname, server, view.uid) if part) or None


# --- progress panel -------------------------------------------------------------------------------------------------


def _stats(view: ArchiveProgressView):
    """``.x-stats``：--block 底圆角 14，三格等宽、1px --line 竖线隔开；格 18/22 内边距，
    标签 16/600（Bold）--text-2，6 下数值 42/700 行高 1.05。"""
    items = (("已获得", view.collected), ("全库总数", view.total_count), ("尚缺", view.missing))
    width = (ac.PANEL_INNER - (len(items) - 1)) / len(items)
    cells = []
    for index, (label, value) in enumerate(items):
        if index:
            cells.append(ef.vline())
        cells.append(ef.column(
            ef.text(label, 16, weight=700, color="text2", margin=_raised(LIFT)),
            ef.text(f"{value:,}", 42, weight=700, line=1.05, margin=_raised(LIFT, top=6)),
            width=width, shrink=0, padding=[18, 22],
        ))
    return ef.row(*cells, align="stretch", background="block", radius=14)


def _meter(view: ArchiveProgressView, value: int):
    """``.ap-meter``：--block 底圆角 14，12/22 内边距，间距 20：16/600「收集进度」--text-2，
    10px 深灰进度条占满，右侧 18/700「已获得」与 15px Regular --text-3「/ 总数」（隔 3，基线对齐）。"""
    count = ef.row(
        ef.text(f"{view.collected:,}", 18, weight=700, wrap=False),
        ef.text(f"/ {view.total_count:,}", 15, color="text3", wrap=False, margin=[0, 0, 0, 3]),
        align="baseline", shrink=0, margin=_raised(LIFT),
    )
    return ef.row(
        ef.text("收集进度", 16, weight=700, color="text2", wrap=False, shrink=0, margin=_raised(LIFT)),
        ef.column(ef.bar(value / 100), grow=1, minWidth=0),
        count,
        gap=20, padding=[12, 22], background="block", radius=14,
    )


# --- library panel --------------------------------------------------------------------------------------------------


def _section_title(title: str, count: str):
    """shell.section_title (28/800 title, fading hairline, 17px count) with this card's measured lifts."""
    fade = b.stack(style={"grow": 1, "height": 1, "background": "transparent", "gap": 0},
                   background=[b.gradient_layer(["#e1e6ea", "rgba(225,230,234,0)"], angle=90)])
    return ef.row(ef.text(title, 28, weight=700, margin=_raised(TITLE_LIFT)), fade,
                  ef.text(count, 17, color="text3", margin=_raised(-COUNT_DROP)), gap=16)


# --- document -------------------------------------------------------------------------------------------------------


def archive_progress_document(view: ArchiveProgressView, *, page_icons: dict[str, str] | None = None):
    value = percent(view)
    header = ef.header("档案收集进度", source=ef.community_tag(view.server_name), watermark="ARCHIVE", subtitle=_subtitle(view),
                       side=_side(value))
    source = ef.community_source(view.server_name)
    footer_left = SOURCE_NOTE.format(source=source)
    if view.over_total:
        footer_left += " · " + OVER_TOTAL_NOTE.format(source=source)
    return ef.page(
        ac.panel(_stats(view), _meter(view, value), gap=METER_GAP),
        ac.panel(
            _section_title("全库分类", f"共 {view.total_count:,} 条"),
            ac.overview(view.page_counts, view.category_counts, page_icons or {}),
            gap=SECTION_GAP,
        ),
        header=header, title="档案收集进度",
        footer_left=footer_left,
        footer_right=f"快照版本 {view.snapshot_version}" if view.snapshot_version else "",
    )


def _build(view: ArchiveProgressView, downloaded: dict[str, str]):
    return archive_progress_document(view, page_icons=ac.page_icons(downloaded, ef.PIXEL_RATIO))


async def draw_archive_progress_card(view: ArchiveProgressView) -> tuple[bytes, ...]:
    """已获得 / 全库总数 + 页签参考；内容量固定，总是一张图。"""
    downloaded = await ac.download(ac.page_icon_urls())
    # Scales the page icons and bakes the header watermark the first time (cached afterwards).
    document = await asyncio.to_thread(_build, view, downloaded)
    return (await ef.render(document, label="archive-progress"),)


__all__ = ["archive_progress_document", "draw_archive_progress_card", "percent"]
