"""明日方舟签到结果卡（/ak 签到，及 /ef 签到时一并签的明日方舟）on Afterglow.

The Endfield attendance card's layout (``plugins/endfield/rendering/attendance.py``, style_audit
``A_attendance_r4``) in the Arknights card's own colours (#655): the navy head with the sky-blue line, its pale
blue-grey kicker and time. One list panel per role: the nickname and 渠道 · UID on the left, the status, rewards and
当月累签 on the right; under it the 合成玉 milestone track — a cell per day from the server's own daily flags (dark
when signed), the reward days' 合成玉 icons and amounts above and day numbers below, a claimed milestone in the
accent, a claimable one outlined in it, a pending one outlined grey. Results without daily flags list the known
milestones instead of inventing a calendar.

Reward icons are the bundled artwork (``icons.reward_icon_url``); nothing remote is fetched, and every string the
card shows goes through ``cards.sanitize_text`` so no URL reaches the renderer.
"""

from __future__ import annotations

import asyncio
import base64
import io
from functools import lru_cache
from typing import Any

from afterglow_frame import builders as b
from loguru import logger

from otae_bot.infrastructure.rendering import card_shell as cs

from ..models import AttendanceCardView, AttendanceMilestoneView, daily_progress_value
from .icons import reward_icon_url

#: The Arknights card's palette on the shared card theme.
COLORS = {
    "head": "#142536",
    "accent": "#54b9ef",
    "accentInk": "#142536",
    "headText2": "#c7d5e2",
    "headText3": "#b8cbdc",
    "fill": "#787878",
}
SIGNED = "#3a3a3a"
CARD_MIN_HEIGHT = 430
PAGE_PADDING = 30
PANEL_BAR = 8
INNER_WIDTH = cs.WIDTH - 2 * PAGE_PADDING - PANEL_BAR
ROLE_WIDTH = INNER_WIDTH * 0.4
STRIP_PADDING = 26
SUMMARY_WIDTH = 140
NEXT_WIDTH = 190
STRIP_GAP = 22
TRACK_WIDTH = INNER_WIDTH - 2 * STRIP_PADDING - SUMMARY_WIDTH - NEXT_WIDTH - 2 * STRIP_GAP
CELL_GAP = 3
CELL_HEIGHT = 10
NODE_ICON_MAX = 26
LABEL_OVERHANG = 12
REWARD_ICON = 40
ICON_PIXELS = REWARD_ICON * cs.PIXEL_RATIO
#: Long or abnormal rosters are never cut into an unreadable image: the caller sends the text report instead.
MAX_CARD_ROWS = 60

_theme: Any = None


def theme():
    global _theme
    if _theme is None:
        _theme = cs.load_card_theme(COLORS)
    return _theme


def _clean(value: object) -> str:
    from .cards import sanitize_text

    return sanitize_text(value)


# --- icons ----------------------------------------------------------------------------------------------------------


@lru_cache(maxsize=32)
def _fitted_icon(data_url: str) -> str:
    """The artwork sits high on its canvas: trim the transparent margin, centre it in a square and scale it to
    display size (as the Endfield card does); the original data URI when it cannot be decoded."""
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
        canvas.save(buffer, "PNG", optimize=True)
    except (OSError, ValueError, Image.DecompressionBombError):
        logger.debug("[arknights] reward icon trim skipped", exc_info=True)
        return data_url
    return "data:image/png;base64," + base64.b64encode(buffer.getvalue()).decode("ascii")


def icon(name: str) -> str | None:
    url = reward_icon_url(name)
    return _fitted_icon(url) if url else None


# --- role panel -----------------------------------------------------------------------------------------------------


def _identity(role):
    return cs.column(
        cs.text(_clean(role.nickname) or "未命名角色", 27, weight=700, line=1.4, max_lines=2),
        cs.text(f"{_clean(role.server_label)} · {_clean(role.uid)}", 16, color="text2", line=1.5, max_lines=2),
        gap=5, justify="center", padding=[20, 26], width=ROLE_WIDTH - 1, shrink=0,
    )


def _reward(name: str, count: int):
    label = cs.row(
        cs.text(_clean(name), 16, color="text2", line=1.4, shrink=1, minWidth=0),
        cs.text(f"× {int(count)}", 16, weight=700, line=1.4, wrap=False, shrink=0),
        gap=7, align="baseline", shrink=1, minWidth=0,
    )
    src = icon(name)
    image = src and b.image(src, alt=_clean(name), fit="contain",
                            style={"width": REWARD_ICON, "height": REWARD_ICON, "shrink": 0})
    return cs.row(image, label, gap=8, padding=[5, 9], radius=10, background="block2", shrink=1, minWidth=0)


def _detail(role):
    if role.status == "success" and role.rewards:
        chips = [_reward(item.name, item.count) for item in role.rewards]
        return b.stack(*chips, direction="row", wrap=True,
                       style={"gap": 8, "align": "center", "margin": [7, 0, 0, 0]})
    if role.status == "success":
        copy = "无奖励明细"
    elif role.status == "already":
        copy = "今日已签到，无需重复签到"
    else:
        copy = _clean(role.message) or "签到失败，请稍后重试"
    return cs.text(copy, 16, color="text2", line=1.5, margin=[7, 0, 0, 0])


def _monthly(role) -> int | None:
    count = getattr(role, "monthly_count", None)
    return count if isinstance(count, int) and not isinstance(count, bool) and 0 <= count <= 31 else None


def _status(role):
    color = {"success": "text", "already": "text2"}.get(role.status, "bad")
    copy = cs.column(
        cs.text(role.status_label, 21, weight=700, color=color, line=1.5),
        _detail(role),
        grow=1, shrink=1, minWidth=0, justify="center",
    )
    monthly = _monthly(role)
    meta = monthly is not None and cs.column(
        cs.text("当月累签", 14, weight=700, color="text2", line=1.5),
        cs.text(f"{monthly} 天", 26, weight=700, line=1.25, margin=[3, 0, 0, 0]),
        padding=[10, 14], radius=14, background="block", width=118, shrink=0,
    )
    return cs.row(copy, meta, gap=14, align="center", padding=[18, 20], grow=1, shrink=1, minWidth=0)


def _label(content: str, size: float, *, weight: int = 400, color: str, width: float):
    return cs.text(content, size, weight=weight, color=color, line=1.2, wrap=False, textAlign="center",
                   width=width + 2 * LABEL_OVERHANG, margin=[0, -LABEL_OVERHANG])


def _cell_look(signed: bool, item: AttendanceMilestoneView | None) -> dict[str, Any]:
    if item is None:
        return {"background": SIGNED if signed else "track"}
    if item.done:
        return {"background": "accent"}
    if item.available:
        return {"background": "track", "border": {"width": 2, "color": "accent"}}
    return {"background": SIGNED if signed else "track", "border": {"width": 2, "color": "neutral"}}


def _track(progress: tuple[bool, ...], milestones: list[AttendanceMilestoneView]):
    days = len(progress)
    cell = (TRACK_WIDTH - CELL_GAP * (days - 1)) / days
    icon_size = min(cell, NODE_ICON_MAX)
    by_day = {item.day: item for item in milestones}
    has_icon = any(icon(item.name) for item in milestones)
    node_height = (icon_size if has_icon else 0) + 14 * 1.2
    columns = []
    for day, signed in enumerate(progress, 1):
        item = by_day.get(day)
        node = None
        if item is not None:
            src = icon(item.name)
            node = cs.column(
                src and b.image(src, alt=_clean(item.name), fit="contain",
                                style={"width": icon_size, "height": icon_size}),
                _label(str(int(item.count)), 14, weight=700, color="text" if item.done or item.available
                       else "text3", width=cell),
                align="center",
            )
        columns.append(cs.column(
            cs.column(node, height=node_height, justify="end", align="center"),
            b.stack(style={"width": cell, "height": CELL_HEIGHT, "radius": 3, "gap": 0, **_cell_look(signed, item)}),
            cs.column(item and _label(str(day), 14, color="text3", width=cell), height=14 * 1.2, align="center"),
            gap=5, width=cell, shrink=0,
        ))
    return cs.row(*columns, gap=CELL_GAP, align="start", width=TRACK_WIDTH, shrink=0)


def _next(milestones: list[AttendanceMilestoneView], signed: int | None) -> tuple[str, str]:
    unclaimed = [item for item in milestones if not item.done]
    available = next((item for item in unclaimed if item.available), None)
    upcoming = available or next(iter(unclaimed), None)
    if upcoming is None:
        return "本月合成玉", "已全部领取"
    hint = f"下一档 第 {upcoming.day} 天" + (f" × {int(upcoming.count)}" if upcoming.count > 0 else "")
    if available:
        return hint, "可领取"
    if signed is None:
        return hint, "未达成"
    remaining = upcoming.day - signed
    return hint, f"还需签到 {remaining} 天" if remaining > 0 else "领取状态待确认"


def _summary(milestones: list[AttendanceMilestoneView]):
    claimed = sum(int(item.count) for item in milestones if item.done)
    total = sum(int(item.count) for item in milestones)
    return cs.column(
        cs.text("合成玉里程碑", 14, color="text2", line=1.5),
        cs.row(cs.text(str(claimed), 20, weight=700, line=1.3), cs.text(f"/ {total}", 14, color="text3", line=1.3),
               gap=3, align="baseline", margin=[2, 0, 0, 0]),
        width=SUMMARY_WIDTH, shrink=0,
    )


def _upcoming(hint: str, value: str):
    return cs.column(
        cs.text(hint, 14, color="text2", line=1.5, textAlign="end"),
        cs.text(value, 20, weight=700, line=1.3, textAlign="end", margin=[2, 0, 0, 0]),
        width=NEXT_WIDTH, shrink=0, align="end",
    )


def _milestone_chips(milestones: list[AttendanceMilestoneView]):
    """Without daily flags: the known milestones as chips (累计第 N 天, the reward, its state)."""
    chips = []
    for item in milestones:
        src = icon(item.name)
        amount = f" × {int(item.count)}" if item.count > 0 else ""
        chips.append(cs.column(
            cs.text(f"累计第 {int(item.day)} 天", 13, color="text2", line=1.5),
            cs.row(src and b.image(src, alt="", fit="contain", style={"width": 22, "height": 22, "shrink": 0}),
                   cs.text(f"{_clean(item.name)}{amount}", 16, weight=700, line=1.4), gap=6),
            cs.text(item.state_label, 13, weight=700 if item.available else 400,
                    color="text" if item.available else "text2", line=1.5),
            gap=3, padding=[10, 14], radius=10, background="block" if not item.done else "block2",
            border={"width": 2 if item.available else 0, "color": "accent"} if item.available else None,
            grow=1, minWidth=150,
        ))
    return b.stack(*chips, direction="row", wrap=True, style={"gap": 10})


def _milestones(role):
    milestones = sorted(getattr(role, "milestones", ()) or (), key=lambda item: item.day)
    if not milestones or role.status not in {"success", "already"}:
        return None
    progress = daily_progress_value(getattr(role, "daily_progress", ()))
    if progress:
        on_track = [item for item in milestones if 1 <= item.day <= len(progress)]
        if not on_track:
            return None
        return cs.row(_summary(on_track), _track(progress, on_track), _upcoming(*_next(on_track, sum(progress))),
                      gap=STRIP_GAP, align="center", padding=[14, STRIP_PADDING, 16, STRIP_PADDING])
    # Older / incomplete results: the known milestones, no invented calendar.
    return cs.column(
        cs.row(_summary(milestones), cs.spacer(), _upcoming(*_next(milestones, _monthly(role))), gap=STRIP_GAP),
        _milestone_chips(milestones),
        gap=12, padding=[14, STRIP_PADDING, 16, STRIP_PADDING])


def _role(role):
    strip = _milestones(role)
    return cs.list_panel(
        cs.row(_identity(role), cs.vline("lineSoft"), _status(role), align="stretch", minHeight=112),
        strip and cs.hline(),
        strip,
    )


def attendance_document(view: AttendanceCardView):
    header = cs.header(
        "签到结果", kicker="ARKNIGHTS / SKLAND", watermark="SIGN-IN", slim=True,
        side=cs.text(_clean(view.generated_at), 15, color="headText2") if view.generated_at else None,
    )
    panels = [_role(role) for role in view.roles[:MAX_CARD_ROWS]]
    return cs.page(*panels or [cs.empty_block("没有可签到的角色")], header=header, title="签到结果",
                   min_height=CARD_MIN_HEIGHT - 2 * PAGE_PADDING)


async def draw_attendance_card(view: AttendanceCardView) -> bytes:
    if len(view.roles) > MAX_CARD_ROWS:
        raise ValueError("Too many roles for one image; use the complete text report")
    document = await asyncio.to_thread(attendance_document, view)
    return await cs.render(document, theme=theme(), label="arknights attendance")


__all__ = ["COLORS", "attendance_document", "draw_attendance_card"]
