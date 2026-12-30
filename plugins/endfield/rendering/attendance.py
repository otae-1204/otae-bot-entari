"""签到结果卡（/ef 签到）：Afterglow 版，定稿 /home/otae/style_audit/out/restyle_v04/A_attendance_r4.png。

一个账号一块列表面板（8px 左条，不分状态），上半左侧昵称 / 服务器 · UID，右侧状态、奖励与当月累签；
下半是嵌晶玉里程碑轨道（每天一格，已签深色，已领的里程碑黄色，下一档描边，上方图标与数量，下方天数）。
奖励图标是森空岛原图：经素材通道取回，裁掉透明边、放回正方形中心并缩到显示尺寸后内联。
"""

from __future__ import annotations

import asyncio
import base64
import io
from collections.abc import Iterable

from afterglow_frame import builders as b
from loguru import logger

from ..account.i18n import server_label
from ..catalog.models import AttendanceCardView, AttendanceMilestoneView, AttendanceRoleView
from . import shell as ef

#: Mobile QQ crops chat thumbnails wider than ~3:1; a single account stays at least 430px high (2560×860).
CARD_MIN_HEIGHT = 430
PAGE_PADDING = 30
PANEL_BAR = 8
#: ``grid-template-columns: .8fr 1.2fr`` of the panel's inner width; the role column carries the divider.
INNER_WIDTH = ef.WIDTH - 2 * PAGE_PADDING - PANEL_BAR
ROLE_WIDTH = INNER_WIDTH * 0.4
STRIP_PADDING = 26
SUMMARY_WIDTH = 140
NEXT_WIDTH = 190
STRIP_GAP = 22
TRACK_WIDTH = INNER_WIDTH - 2 * STRIP_PADDING - SUMMARY_WIDTH - NEXT_WIDTH - 2 * STRIP_GAP
CELL_GAP = 3
CELL_HEIGHT = 10
NODE_ICON_MAX = 26
#: Day / count labels are wider than a day column ("100"); their boxes overhang it evenly.
LABEL_OVERHANG = 12
REWARD_ICON = 40
#: Reward icons are drawn at 40 px (milestones at ~23); 2x device pixels.
ICON_PIXELS = REWARD_ICON * ef.PIXEL_RATIO


def _identity(role: AttendanceRoleView):
    server = server_label(role.server_name) or "默认服务器"
    return ef.column(
        ef.text(role.nickname or "未命名角色", 27, weight=700, line=1.4, max_lines=2),
        ef.text(f"{server} · {role.uid}", 16, color="text2", line=1.5, max_lines=2),
        gap=5, justify="center", padding=[20, 26], width=ROLE_WIDTH - 1, shrink=0,
    )


def _reward(name: str, count: int, icon: str | None):
    label = ef.row(
        ef.text(name, 16, color="text2", line=1.4, shrink=1, minWidth=0),
        ef.text(f"× {count}", 16, weight=700, line=1.4, wrap=False, shrink=0),
        gap=7, align="baseline", shrink=1, minWidth=0,
    )
    image = icon and b.image(icon, alt=name, fit="contain",
                             style={"width": REWARD_ICON, "height": REWARD_ICON, "shrink": 0})
    return ef.row(image, label, gap=8, padding=[5, 9], radius=10, background="block2", shrink=1, minWidth=0)


def _detail(role: AttendanceRoleView, icons: dict[str, str]):
    # Same three-way copy as the Arknights card: the headline is a fixed status label and the second line
    # carries the detail, so an expired credential never renders as "<raw API error> / 无奖励明细".
    if role.status == "success" and role.rewards:
        chips = [_reward(item.name, item.count, icons.get(item.icon_url)) for item in role.rewards]
        return b.stack(*chips, direction="row", wrap=True,
                       style={"gap": 8, "align": "center", "margin": [7, 0, 0, 0]})
    if role.status == "success":
        copy = "无奖励明细"
    elif role.status == "already":
        copy = "今日已签到，无需重复签到"
    else:
        copy = role.message or "签到失败，请稍后重试"
    return ef.text(copy, 16, color="text2", line=1.5, margin=[7, 0, 0, 0])


def _status(role: AttendanceRoleView, icons: dict[str, str]):
    color = {"success": "text", "already": "text2"}.get(role.status, "bad")
    copy = ef.column(
        ef.text(role.status_label, 21, weight=700, color=color, line=1.5),
        _detail(role, icons),
        grow=1, shrink=1, minWidth=0, justify="center",
    )
    meta = role.monthly_count is not None and ef.column(
        ef.text("当月累签", 14, weight=700, color="text2", line=1.5),
        ef.text(f"{role.monthly_count} 天", 26, weight=700, line=1.25, margin=[3, 0, 0, 0]),
        padding=[10, 14], radius=14, background="block", width=118, shrink=0,
    )
    return ef.row(copy, meta, gap=14, align="center", padding=[18, 20], grow=1, shrink=1, minWidth=0)


def _label(content: str, size: float, *, weight: int = 400, color: str, width: float):
    """A label centred on a day column, its box overhanging the column so wider numbers stay on one line."""
    return ef.text(content, size, weight=weight, color=color, line=1.2, wrap=False, textAlign="center",
                   width=width + 2 * LABEL_OVERHANG, margin=[0, -LABEL_OVERHANG])


def _track(days: int, signed: int, milestones: list[AttendanceMilestoneView], icons: dict[str, str]):
    cell = (TRACK_WIDTH - CELL_GAP * (days - 1)) / days
    icon_size = min(cell, NODE_ICON_MAX)
    by_day = {item.day: item for item in milestones}
    has_icon = any(icons.get(item.icon_url) for item in milestones)
    node_height = (icon_size if has_icon else 0) + 14 * 1.2
    columns = []
    for day in range(1, days + 1):
        item = by_day.get(day)
        done = day <= signed
        node = None
        if item is not None:
            icon = icons.get(item.icon_url)
            node = ef.column(
                icon and b.image(icon, alt="嵌晶玉", fit="contain", style={"width": icon_size, "height": icon_size}),
                _label(str(item.count), 14, weight=700, color="text" if done else "text3", width=cell),
                align="center",
            )
        if item is None:
            look = {"background": "fill" if done else "track"}
        elif done:
            look = {"background": "accent"}
        else:
            look = {"background": "track", "border": {"width": 2, "color": "neutral"}}
        columns.append(ef.column(
            ef.column(node, height=node_height, justify="end", align="center"),
            b.stack(style={"width": cell, "height": CELL_HEIGHT, "radius": 3, "gap": 0, **look}),
            ef.column(item and _label(str(day), 14, color="text3", width=cell), height=14 * 1.2, align="center"),
            gap=5, width=cell, shrink=0,
        ))
    return ef.row(*columns, gap=CELL_GAP, align="start", width=TRACK_WIDTH, shrink=0)


def _milestones(role: AttendanceRoleView, icons: dict[str, str]):
    days = role.calendar_days or 0
    if role.status == "failed" or role.monthly_count is None or days <= 0:
        return None
    milestones = sorted((item for item in role.milestones if 1 <= item.day <= days), key=lambda item: item.day)
    if not milestones:
        return None
    signed = max(0, min(role.monthly_count, days))
    claimed = sum(item.count for item in milestones if item.day <= signed)
    total = sum(item.count for item in milestones)
    upcoming = next((item for item in milestones if item.day > signed), None)
    if upcoming is None:
        hint, value = "本月嵌晶玉", "已全部领取"
    else:
        hint, value = f"下一档 第 {upcoming.day} 天 × {upcoming.count}", f"还需签到 {upcoming.day - signed} 天"
    summary = ef.column(
        ef.text("嵌晶玉里程碑", 14, color="text2", line=1.5),
        ef.row(
            ef.text(str(claimed), 20, weight=700, line=1.3),
            ef.text(f"/ {total}", 14, color="text3", line=1.3),
            gap=3, align="baseline", margin=[2, 0, 0, 0],
        ),
        width=SUMMARY_WIDTH, shrink=0,
    )
    upcoming_copy = ef.column(
        ef.text(hint, 14, color="text2", line=1.5, textAlign="end"),
        ef.text(value, 20, weight=700, line=1.3, textAlign="end", margin=[2, 0, 0, 0]),
        width=NEXT_WIDTH, shrink=0, align="end",
    )
    return ef.row(summary, _track(days, signed, milestones, icons), upcoming_copy,
                  gap=STRIP_GAP, align="center", padding=[14, STRIP_PADDING, 16, STRIP_PADDING])


def _role(role: AttendanceRoleView, icons: dict[str, str]):
    strip = _milestones(role, icons)
    return ef.list_panel(
        ef.row(_identity(role), ef.vline("lineSoft"), _status(role, icons), align="stretch", minHeight=112),
        strip and ef.hline(),
        strip,
    )


def attendance_document(view: AttendanceCardView, icons: dict[str, str] | None = None):
    icons = icons or {}
    header = ef.header(
        "签到结果", source=ef.community_tag(*(role.server_name for role in view.roles)), watermark="SIGN-IN", slim=True,
        # Not ``generated_at and …``: an empty time would hand the header an empty-string child.
        side=ef.text(view.generated_at, 15, color="headText2") if view.generated_at else None,
    )
    panels = [_role(role, icons) for role in view.roles]
    return ef.page(*panels or [ef.empty_block("没有可签到的角色")], header=header, title="签到结果",
                   min_height=CARD_MIN_HEIGHT - 2 * PAGE_PADDING)


def _icon_urls(view: AttendanceCardView) -> tuple[str, ...]:
    return tuple(dict.fromkeys(
        item.icon_url for role in view.roles for item in (*role.rewards, *role.milestones) if item.icon_url
    ))


def _fitted_icon(data_url: str) -> str:
    """Skland reward art sits high on its canvas, so centring the canvas left icons riding above the text
    (issue #16): trim the transparent margin, put the art back in the middle of a square and scale it to
    display size. The original data URI when it cannot be decoded."""
    from PIL import Image

    head, sep, payload = data_url.partition(",")
    if not sep or not head.strip().endswith(";base64"):
        return data_url
    try:
        with Image.open(io.BytesIO(base64.b64decode(payload))) as source:
            image = source.convert("RGBA")
        box = image.getchannel("A").point(lambda value: 255 if value > 16 else 0).getbbox()
        if box is None:
            return data_url
        art = image.crop(box)
        side = max(art.size)
        canvas = Image.new("RGBA", (side, side), (0, 0, 0, 0))
        canvas.paste(art, ((side - art.width) // 2, (side - art.height) // 2), art)
        if side > ICON_PIXELS:
            canvas = canvas.resize((ICON_PIXELS, ICON_PIXELS), Image.LANCZOS)
        buffer = io.BytesIO()
        canvas.save(buffer, "PNG", compress_level=1)
    except (OSError, ValueError, Image.DecompressionBombError):  # binascii.Error is a ValueError
        logger.debug("[endfield] reward icon trim skipped", exc_info=True)
        return data_url
    return "data:image/png;base64," + base64.b64encode(buffer.getvalue()).decode("ascii")


def _fitted_icons(downloaded: dict[str, str]) -> dict[str, str]:
    return {url: _fitted_icon(data_url) for url, data_url in downloaded.items()}


async def reward_icons(urls: Iterable[str]) -> dict[str, str]:
    """Reward / milestone icons by their Skland URL, inline and display-sized; missing ones are left out."""
    from .cards import _image_data_urls

    urls = tuple(urls)
    if not urls:
        return {}
    downloaded = await _image_data_urls(urls)
    return await asyncio.to_thread(_fitted_icons, downloaded)


async def draw_attendance_card(view: AttendanceCardView) -> bytes:
    icons = await reward_icons(_icon_urls(view))
    # The first build bakes the header watermark with Pillow (cached afterwards).
    document = await asyncio.to_thread(attendance_document, view, icons)
    return await ef.render(document, label="attendance")


__all__ = ["attendance_document", "draw_attendance_card", "reward_icons"]
