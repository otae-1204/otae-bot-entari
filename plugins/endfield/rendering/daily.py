"""日常数据卡（/ef 日常）：Afterglow 版，定稿 /home/otae/style_audit/out/restyle_v04/C_daily_s5.png。

一个账号一块列表面板（8px 左条；理智已回满时左条与「已回满」标签用强调色），左侧理智块、
右侧活跃度 / 每周事务 / 通行证三行进度。图标是随插件打包的森空岛截图裁片，原 CSS 的灰度 +
正片叠底、理智图的压黑 + 旋转都在 Pillow 里预先做好（shell.baked_icon_src）。
"""

from __future__ import annotations

import asyncio

from afterglow_frame import builders as b

from ..account.i18n import server_label
from ..catalog.models import DailyAccountView, DailyDashboardView
from ..paths import IMAGE_DIR
from . import shell as ef

DAILY_ICONS = IMAGE_DIR / "daily"
FULL = "已回满"
#: Progress rows: 85 px apart like the approved card (its rows grow from baseline-aligned heads).
ROW_PAD = 15


def _value(value: int | None) -> str:
    return "--" if value is None else str(value)


def _icon(name: str) -> str:
    if name == "sanity":
        return ef.baked_icon_src(str(DAILY_ICONS / "sanity.png"), "silhouette", -8)
    return ef.baked_icon_src(str(DAILY_ICONS / f"{name}.png"), "gray-multiply")


def _avatar(account: DailyAccountView, avatars: dict[str, str]):
    src = avatars.get(account.avatar_url) if account.avatar_url else None
    if src:
        return ef.frame(b.image(src, alt="", fit="cover", style={"width": 48, "height": 48}), 48, outline=False)
    return ef.frame(ef.text(account.nickname[:1] or "?", 23, weight=700, color="text2", line=1), 48, outline=False)


def _id_block(account: DailyAccountView, index: int, avatars: dict[str, str], *, side):
    server = server_label(account.server_name) or "默认服务器"
    ident = ef.column(
        ef.text(account.nickname or "未命名账号", 24, weight=700, line=1.3, max_lines=2),
        ef.text(f"{server} · UID {account.uid}", 14, color="text2", margin=[5, 0, 0, 0]),
        grow=1, shrink=1, minWidth=0,
    )
    return ef.row(
        ef.text(f"{index:02d}", 15, weight=700, color="text3", letterSpacing=1.2, padding=[0, 15, 0, 0]),
        ef.vline(),
        _avatar(account, avatars),
        ident,
        side,
        gap=14, padding=[18, 26], align="center",
    )


def _level(account: DailyAccountView):
    if account.account_level is None:
        return None
    # .daily-level: the label sits on the value's baseline; the divider spans the row's height.
    return ef.row(
        ef.vline(),
        ef.row(
            ef.text("账号等级", 14, color="text2"),
            ef.text(f"Lv {account.account_level}", 24, weight=700, line=1.2),
            gap=10, align="baseline",
        ),
        gap=20, align="stretch", shrink=0,
    )


def _sanity(account: DailyAccountView):
    full = account.stamina_recover_text == FULL
    numbers = ef.row(
        ef.text(_value(account.stamina_current), 82, weight=700, line=1.05, letterSpacing=-4.5, wrap=False),
        ef.text(f"/ {_value(account.stamina_max)}", 27, color="text3", line=1.05, wrap=False),
        # Chrome's baseline row is 84.4px high (the 86.1px line box of the 82px number overhangs it).
        gap=8, align="baseline", margin=[10, 0, 0, 0], padding=[0, 0, 0 if full else 12, 0],
        height=84.5 + (0 if full else 12),
    )
    if full:
        state = ef.tag(FULL, "solid", 17)
    else:
        state = ef.row(
            b.stack(style={"width": 8, "height": 8, "radius": 4, "background": "neutral", "gap": 0, "shrink": 0}),
            ef.text(account.stamina_recover_text or "暂无数据", 17, weight=700, line=1.4),
            gap=9,
        )
    art = b.image_layer(_icon("sanity"), size=160, opacity=0.1,
                        position={"x": "end", "y": "start", "offsetX": 8, "offsetY": 28})
    return b.stack(
        ef.row(ef.text("理智", 21, weight=700), ef.text("SANITY", 14, color="text3", letterSpacing=1.8), gap=10),
        numbers,
        ef.spacer(),
        ef.text("理智状态" if full else "回满时间", 14, color="text2", margin=[18, 0, 7, 0]),
        ef.row(state),
        background=[art],
        style={"background": "block", "radius": 14, "padding": [20, 24], "width": 360, "shrink": 0, "gap": 0},
    )


def _metric(label: str, current: int | None, total: int | None, *, done_text: str, icon: str):
    known = current is not None and total is not None and total > 0
    complete = known and current >= total
    if complete:
        state = done_text
    elif known:
        state = "进行中"
    else:
        state = "暂无数据" if current is None and total is None else "数据不全"
    head = ef.row(
        ef.text(label, 20, weight=700),
        ef.row(complete and ef.check_icon(), ef.text(state, 14, color="text3"), gap=4),
        ef.spacer(),
        b.text(
            spans=[
                b.span(_value(current), font_size=32, font_weight=700, color="text"),
                b.span(f" / {_value(total)}", font_size=22, font_weight=400, color="text3"),
            ],
            max_lines=1,
            style=ef.lifted(32, 1.1, {"fontSize": 32, "lineHeight": ef.lh(32, 1.1)}),
        ),
        gap=12, align="baseline",
    )
    fraction = current / total if known else None
    return ef.row(
        ef.row(b.image(_icon(icon), alt="", fit="contain", style={"width": 44, "height": 44}), width=48, shrink=0),
        ef.column(head, ef.bar(fraction, height=8, track="barTrack"), gap=11, grow=1, shrink=1, minWidth=0),
        gap=16, align="center", padding=[ROW_PAD, 0],
    )


def _account(account: DailyAccountView, index: int, avatars: dict[str, str]):
    if account.status != "ok":
        return ef.list_panel(
            _id_block(account, index, avatars, side=ef.text("查询失败", 15, weight=400, color="text3")),
            ef.hline(),
            b.stack(ef.error_block(account.message or "查询失败，请稍后重试"),
                    style={"padding": [18, 26, 22, 26], "gap": 0}),
        )
    rows = [
        _metric("活跃度", account.daily_current, account.daily_max, done_text="已满", icon="activity"),
        _metric("每周事务", account.weekly_current, account.weekly_max, done_text="已完成", icon="weekly"),
        _metric("通行证等级", account.bp_level, account.bp_max, done_text="已满级", icon="pass"),
    ]
    metrics = ef.column(rows[0], ef.hline(), rows[1], ef.hline(), rows[2],
                        grow=1, shrink=1, minWidth=0, justify="center", margin=[-ROW_PAD, 0])
    return ef.list_panel(
        _id_block(account, index, avatars, side=_level(account)),
        ef.hline(),
        # The approved card's body is 235.2px high whatever the sanity state (its metric rows set it).
        ef.row(_sanity(account), metrics, gap=28, align="stretch", padding=[20, 26, 24, 26], minHeight=279),
        highlight=account.stamina_recover_text == FULL,
    )


def daily_document(view: DailyDashboardView, avatars: dict[str, str] | None = None):
    avatars = avatars or {}
    servers = [account.server_name for account in view.accounts]
    header = ef.header(
        "日常数据", source=ef.community_tag(*servers), watermark="DAILY",
        subtitle=f"数据更新 {view.generated_at}" if view.generated_at else None,
        side=ef.head_tag(f"{len(view.accounts):02d} 个账号"),
    )
    panels = [_account(account, index, avatars) for index, account in enumerate(view.accounts, 1)]
    return ef.page(*panels or [ef.empty_block("没有可展示的角色")], header=header,
                   footer_left=f"数据来源 · {ef.community_source(*servers)}", title="日常数据")


async def draw_daily_dashboard_card(view: DailyDashboardView) -> bytes:
    """出图；头像经素材通道取回后内联，取不到就用昵称首字。"""
    from .cards import _image_data_urls

    urls = tuple(account.avatar_url for account in view.accounts if account.avatar_url)
    avatars = await _image_data_urls(urls) if urls else {}
    # The first build reads and bakes icons and the watermark with Pillow (cached afterwards).
    document = await asyncio.to_thread(daily_document, view, avatars)
    return await ef.render(document, label="daily")


__all__ = ["daily_document", "draw_daily_dashboard_card"]
