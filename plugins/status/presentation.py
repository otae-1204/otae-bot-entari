"""运行状态卡的面板与文字降级：公开版（群聊）只放常规运行与服务器状态，详细版（超管私聊）加内部信息。"""

from __future__ import annotations

from afterglow_frame import builders as b

from otae_bot.groups.features import PLUGIN_NAMES, plugin_label
from otae_bot.infrastructure.rendering import art_panel as p
from otae_bot.infrastructure.rendering.art_card import ArtCard

from .collect import ADMIN_PLUGINS, StatusSnapshot

#: 渲染排队超过这么多张算偏忙；事件循环延迟超过这么多秒算偏慢。
BUSY_QUEUE = 3
SLOW_LAG = 0.2


def _delta(today: int, yesterday: int) -> str:
    if not yesterday:
        return "昨日同时段没有记录"
    change = round((today - yesterday) / yesterday * 100)
    return f"较昨日同时段 {'+' if change > 0 else ''}{change}%"


def _feature_plugins(snapshot: StatusSnapshot) -> list[tuple[str, bool]]:
    """公开版只列登记过中文名的功能插件；管理插件和废弃的空包（如 eft_helper）不列。"""
    return [(name, loaded) for name, loaded in snapshot.plugins if name in PLUGIN_NAMES and name not in ADMIN_PLUGINS]


def _interval(seconds: float) -> str:
    if seconds >= 3600:
        return f"每 {seconds / 3600:g} 小时"
    if seconds >= 60:
        return f"每 {seconds / 60:g} 分钟"
    return f"每 {seconds:g} 秒"


def _ago(snapshot: StatusSnapshot, moment) -> str:
    seconds = int((snapshot.now - moment).total_seconds())
    if seconds < 60:
        return "刚刚"
    if seconds < 3600:
        return f"{seconds // 60} 分钟前"
    if seconds < 86400:
        return f"{seconds // 3600} 小时前"
    return moment.strftime("%m-%d %H:%M")


#: 面板内宽（外框 1325 宽减去卡片、面板内边距与立牌窗），两栏各占一半。
PANEL_WIDTH = 894
COLUMN_GAP = 28
COLUMN_WIDTH = (PANEL_WIDTH - COLUMN_GAP) // 2


def _row(name: str, desc: str, badge: str | None = None, kind: p.Tone = "ok"):
    return p.row(
        p.text(name, 18, color=p.HEADING, line_height=28, shrink=0),
        p.text(desc, 18, line_height=28, max_lines=1, grow=1, minWidth=0),
        badge is not None and p.badge(badge, kind),
        gap=8,
    )


def _section(*children):
    return p.column(*children)


def _strip(snapshot: StatusSnapshot):
    today, timing = snapshot.today, snapshot.render_timing
    features = _feature_plugins(snapshot)
    loaded = sum(1 for _, ok in features if ok)
    rate = (today.total - today.failures) / today.total * 100 if today.total else 100.0
    mean = f"{timing['mean']:.1f}" if timing["mean"] is not None else "—"
    p95 = f"P95 {timing['p95']:.1f} 秒" if timing["p95"] is not None else "今天还没有出图"
    missing = len(features) - loaded
    cells = (
        ("今日指令", f"{today.total:,}", "条", _delta(today.total, today.yesterday)),
        ("平均出图", mean, "秒", p95),
        ("今日成功率", f"{rate:.1f}", "%", f"失败 {today.failures} 次"),
        ("功能插件", str(loaded), f"/ {len(features)}", f"{missing} 个未加载" if missing else "全部已加载"),
    )
    return p.row(
        *(
            p.column(
                p.text(label, 15, line_height=20),
                b.text(
                    spans=[
                        b.span(value, font_size=32, font_weight=700, color=p.ACCENT),
                        b.span(" " + unit, font_size=16, font_weight=500, color=p.BODY),
                    ],
                    max_lines=1,
                    style={"lineHeight": 1.25, "tabularNumbers": True},
                ),
                p.text(note, 14, color=p.MUTED, line_height=18, max_lines=1, margin=[4, 0, 0, 0]),
                grow=1,
                minWidth=0,
                padding=[0, 22],
                border={"left": {"width": 2, "color": p.TINT}} if index else None,
            )
            for index, (label, value, unit, note) in enumerate(cells)
        ),
        align="stretch",
        padding=[14, 0, 12, 0],
        radius=16,
        background="rgba(255,255,255,0.62)",
        margin=[0, 0, 22, 0],
    )


def _render_row(snapshot: StatusSnapshot, detail: bool):
    render = snapshot.render
    waiting = sum((render.get("waiting") or {}).values())
    desc = f"使用 {render['inflight']} / {render['concurrency']} · 排队 {waiting} · 上下文 {render['contexts']}" if detail else f"排队 {waiting}"
    busy = waiting >= BUSY_QUEUE
    return _row("图片渲染" if not detail else "渲染浏览器", desc, "偏忙" if busy else "正常", "warn" if busy else "ok")


def _lag_row(snapshot: StatusSnapshot):
    lag = snapshot.loop_lag
    if lag["last"] is None:
        return _row("响应延迟", "启动中", "—", "idle")
    worst = lag["max"] or 0
    return _row(
        "响应延迟",
        f"{lag['last'] * 1000:.0f} ms · 近 1 分钟最高 {worst * 1000:.0f} ms",
        "偏慢" if worst >= SLOW_LAG else "正常",
        "warn" if worst >= SLOW_LAG else "ok",
    )


def _connection(snapshot: StatusSnapshot, detail: bool):
    accounts = snapshot.accounts
    if detail:
        rows = [
            _row(f"{platform.upper() or '账号'} {self_id}", f"{groups} 个群" if groups is not None else "群列表未取到", "在线")
            for platform, self_id, groups in accounts
        ] or [_row("QQ 账号", "没有在线账号", "离线", "bad")]
        head = p.heading("连接", "OneBot · " + "、".join(snapshot.endpoints))
    else:
        rows = [_row("QQ 连接", f"{len(accounts)} 个账号在线", "正常") if accounts else _row("QQ 连接", "没有在线账号", "离线", "bad")]
        head = p.heading("运行状态")
    return _section(head, *rows, _render_row(snapshot, detail), _lag_row(snapshot))


def _server(snapshot: StatusSnapshot):
    rows = [
        p.row(
            p.text(meter.label, 18, color=p.HEADING, line_height=28, width=80, shrink=0),
            p.track(None if meter.ratio is None else max(0.02, meter.ratio), color="#c58a2c" if meter.warn else p.ACCENT),
            p.text(meter.value, 18, line_height=28, width=170, shrink=0, textAlign="end", max_lines=1),
            gap=10,
        )
        for meter in snapshot.meters
    ]
    return _section(p.heading("服务器", "本机"), *rows)


def _hours(snapshot: StatusSnapshot):
    today = snapshot.today
    axis = p.row(*(p.text(label, 13, color=p.MUTED, line_height=18) for label in ("00", "06", "12", "18", "23")), justify="between")
    top = (
        b.stack(
            *(
                b.text(
                    spans=[b.span(label, color=p.HEADING), b.span(f" {count:,}", color=p.ACCENT)],
                    style={"fontSize": 17, "fontWeight": 500, "lineHeight": round(25 / 17, 4)},
                )
                for label, count in today.top
            ),
            direction="row",
            wrap=True,
            style={"gap": 14, "margin": [6, 0, 0, 0]},
        )
        if today.top
        else p.empty("今天还没有人用过指令。")
    )
    return _section(
        p.heading("今日指令", f"按小时 · {today.total:,} 条"),
        p.bars(today.hours, width=COLUMN_WIDTH, height=76, highlight=snapshot.now.hour),
        axis,
        top,
    )


def _plugins(snapshot: StatusSnapshot, detail: bool):
    items = snapshot.plugins if detail else _feature_plugins(snapshot)
    loaded = sum(1 for _, ok in items if ok)
    chips = []
    for name, ok in items:
        if not ok:
            chips.append(p.chip(plugin_label(name), color="#9a9a9a", background="rgba(0,0,0,0.04)", strikethrough=True))
        elif name in ADMIN_PLUGINS:
            chips.append(p.chip(plugin_label(name), color="#8a5a00", background="#f8ecd6"))
        else:
            chips.append(p.chip(plugin_label(name)))
    note = f"已加载 {loaded} / {len(items)}" + (" · 黄色为管理插件" if detail else "")
    return _section(p.heading("插件" if detail else "功能插件", note), p.chips(chips))


def _jobs(snapshot: StatusSnapshot):
    if not snapshot.jobs:
        return _section(p.heading("后台任务"), p.empty("没有注册的定时任务。"))
    rows = []
    for job in snapshot.jobs[:8]:
        if job.running:
            badge, kind = "运行中", "ok"
        elif job.last_finished is None:
            badge, kind = "还没跑过", "idle"
        else:
            badge, kind = _ago(snapshot, job.last_finished), "ok" if job.last_ok else "bad"
        desc = _interval(job.interval_seconds)
        if job.last_ok is False:
            desc = job.last_error or "上次失败"
        elif job.failures:
            desc += f" · 累计失败 {job.failures} 次"
        rows.append(_row(job.label, desc, badge, kind))
    more = f"共 {len(snapshot.jobs)} 个，失败的排前面" if len(snapshot.jobs) > 8 else f"共 {len(snapshot.jobs)} 个"
    return _section(p.heading("后台任务", more), *rows)


def _alerts(snapshot: StatusSnapshot):
    if not snapshot.alerts:
        return _section(p.heading("最近告警", "WARNING 及以上"), p.empty("启动以来没有告警。"))
    rows = [
        p.note(alert.message, error=alert.level in {"ERROR", "CRITICAL"}, prefix=f"{alert.at:%m-%d %H:%M}")
        for alert in snapshot.alerts
    ]
    return _section(p.heading("最近告警", f"WARNING 及以上 · 最近 {len(snapshot.alerts)} 条"), *rows)


def _runtime(snapshot: StatusSnapshot):
    rows = [("版本", f"{snapshot.version or '未知'} · 启动于 {snapshot.started_at:%m-%d %H:%M}"), *snapshot.runtime_info]
    return _section(p.heading("运行环境"), *(_row(k, v) for k, v in rows))


def panel(snapshot: StatusSnapshot, *, detail: bool):
    if detail:
        left = [_connection(snapshot, True), _server(snapshot), _plugins(snapshot, True), _hours(snapshot)]
        right = [_jobs(snapshot), _alerts(snapshot), _runtime(snapshot)]
        foot = f"仅超管私聊可见 · 生成于 {snapshot.now:%m-%d %H:%M}"
    else:
        left = [_connection(snapshot, False), _server(snapshot)]
        right = [_hours(snapshot), _plugins(snapshot, False)]
        foot = f"生成于 {snapshot.now:%m-%d %H:%M}"
    return p.column(
        _strip(snapshot),
        p.row(
            p.column(*left, gap=20, width=COLUMN_WIDTH, shrink=0),
            p.column(*right, gap=20, width=COLUMN_WIDTH, shrink=0),
            gap=COLUMN_GAP,
            align="start",
        ),
        p.spacer(),
        p.foot(foot),
        grow=1,
    )


def subtitle(snapshot: StatusSnapshot, *, detail: bool) -> str:
    parts = ["超管私聊" if detail else "在线"]
    if snapshot.version:
        parts.append(snapshot.version)
    parts.append(f"已连续运行 {snapshot.uptime}")
    return " · ".join(parts)


def build_card(snapshot: StatusSnapshot, *, detail: bool) -> ArtCard:
    return ArtCard(
        title="otaebot 运行状态 · 详细" if detail else "otaebot 运行状态",
        subtitle=subtitle(snapshot, detail=detail),
        panel=panel(snapshot, detail=detail),
    )


def format_text(snapshot: StatusSnapshot, *, detail: bool) -> list[str]:
    """出图失败时的文字版。"""
    today = snapshot.today
    lines = [
        f"otaebot 运行状态 · {subtitle(snapshot, detail=detail)}",
        f"今日指令 {today.total} 条，失败 {today.failures} 次",
        f"QQ 连接：{len(snapshot.accounts)} 个账号在线",
        *(f"{meter.label}：{meter.value}" for meter in snapshot.meters),
    ]
    if detail:
        failing = [job for job in snapshot.jobs if job.last_ok is False]
        lines.append(f"后台任务 {len(snapshot.jobs)} 个，上次失败 {len(failing)} 个")
        lines += [f"[{alert.at:%H:%M}] {alert.message}" for alert in snapshot.alerts]
    return lines
