"""终末地攒抽估算、版本资源和历史总览的 Afterglow 卡片。"""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
from math import floor

from afterglow_frame import PortableDocument
from afterglow_frame import builders as b

from ..gacha.pools import SPECIAL
from . import shell as ef
from .currency import CURRENCY_COLORS, PANEL_INNER, text_width
from .donut import grid_src
from .resource_distribution import chart_panel
from .resource_models import (
    Exploration,
    PeriodicRewards,
    PermanentResources,
    PersonalBudget,
    PoolPeriod,
    ResourceHistory,
    Resources,
    Reward,
    UnboundBudget,
    VersionResources,
    total,
)
from .stage_common import fade_line

DIAMOND = CURRENCY_COLORS[2]
ORIGINIUM = CURRENCY_COLORS[1]
LIMITED_COLOR = "#bd430f"
STANDARD_COLOR = "info"
STAT_PADDING_X = 22
STAT_UNIT_SIZE = 16
STAT_UNIT_GAP = 4
PUBLIC_SOURCE = "数据来源  AKEData · 官网公告"
MAIL_NOTE = "仅统计有官网公告的补偿邮件"
ResourceView = PersonalBudget | VersionResources | ResourceHistory | PermanentResources | UnboundBudget


def _pulls(value: float) -> str:
    # 499 玉显示为 0.998 抽，避免一位小数进位后与保底缺口矛盾。
    if floor(round(value, 1)) != floor(value):
        return f"{value:,.3f}".rstrip("0")
    return f"{value:,.1f}"


def _range(low: float, high: float) -> str:
    first = f"{low:,}" if isinstance(low, int) else _pulls(low)
    last = f"{high:,}" if isinstance(high, int) else _pulls(high)
    return first if first == last else f"{first}～{last}"


def _amounts(amount: Resources, size: int, **style):
    values = (
        (amount.diamond, "", "玉", DIAMOND), (amount.originium, "", "源石", ORIGINIUM),
        (amount.special_ticket, "特许券 ", "张", LIMITED_COLOR),
        (amount.limited_ticket, "限时券 ", "张", LIMITED_COLOR),
        (amount.standard_ticket, "普池 ", "抽", STANDARD_COLOR),
    )
    spans = []
    for n, prefix, unit, color in values:
        if not n:
            continue
        if spans:
            spans.append(" · ")
        spans.append(b.span(f"{prefix}{n:,} {unit}", color=color, wrap=False))
    if not spans:
        return ef.text("0 玉", size, color=DIAMOND, **style)
    return b.text(spans=spans, style=ef.lifted(size, None, {
        "fontSize": size, "fontWeight": 700, "lineHeight": ef.lh(size), "color": "text3", **style,
    }))


def _headline(value: str):
    size = min(56, int(560 * 56 / text_width(value, 56, 700)))
    return ef.row(
        ef.text(value, size, weight=700, color="accent", line=1, wrap=False),
        ef.text("抽", 19, color="headText2", wrap=False),
        # 底对齐后补偿大数字与副标题的字形底部留白差。
        gap=8, align="baseline", margin=[0, 0, -4, 0],
    )


def _stat(label: str, value: str, color: str = "text", *, note: Resources | None = None, size: int = 36,
          unit: str = ""):
    number = ef.text(value, size, weight=700, color=color, line=1.05, wrap=False if unit else None)
    if unit:
        number = ef.row(number, ef.text(unit, STAT_UNIT_SIZE, color="text2", wrap=False),
                        gap=STAT_UNIT_GAP, align="baseline")
    return ef.column(
        ef.text(label, 16, weight=700, color="text2"),
        number,
        _amounts(note, 14) if note is not None else None,
        gap=6, padding=[18, STAT_PADDING_X], width=0, grow=1, minWidth=0,
    )


def _stats(cells):
    children = []
    for cell in cells:
        if children:
            children.append(ef.vline())
        children.append(cell)
    return ef.row(*children, align="stretch", background="block", radius=14)


def _reward_row(item: Reward, index: int):
    notes = [item.note, f"截至 {item.end_at}" if item.end_at else ""]
    if item.estimated or item.source == "estimated":
        notes.append("预估")
    label = " · ".join(filter(None, notes))
    return ef.row(
        ef.column(
            ef.text(item.label, 19, weight=500),
            ef.text(label, 14, color="text2") if label else None, gap=4, grow=1, minWidth=0,
        ),
        _amounts(item, 17, maxWidth=240),
        gap=12, padding=[12, 8], radius=10, background="panel" if index % 2 else None,
    )


def _group(title: str, items: Sequence[Reward]):
    if not items:
        return None
    return ef.column(
        ef.row(
            ef.text(title, 19, weight=700, wrap=False, shrink=0),
            ef.spacer(),
            _amounts(total(items), 16, shrink=1, minWidth=0),
            gap=8, padding=[0, 8, 12, 8], border={"bottom": {"width": 1, "color": "line"}},
        ),
        *(_reward_row(item, i) for i, item in enumerate(items)),
        width=0, grow=1, minWidth=0, radius=14, padding=16, background="block", gap=4,
    )


def _pity(target: int, label: str, pulled: int, low: Resources, high: Resources):
    # 先将玉和源石合并，再取能完成的整抽数。表头的一位小数仅用于展示。
    first = pulled + floor(low.limited_pulls_with_ori)
    last = pulled + floor(high.limited_pulls_with_ori)
    missing = max(0, target - last), max(0, target - first)
    if not missing[1]:
        status = "已够保底"
    else:
        status = f"还差 {_range(*missing)} 抽"
    base = min(first, target)
    extra = min(last, target) - base
    bar = ef.row(
        ef.column(background="fill", width=f"{100 * base / target:.3f}%", height=10) if base else None,
        ef.column(background="accent", width=f"{100 * extra / target:.3f}%", height=10) if extra else None,
        background="track", height=10, radius=5,
    )
    return ef.column(
        ef.row(ef.text(f"{target} 抽{label}", 19, weight=700), ef.spacer(),
               ef.text(status, 17, weight=700)),
        bar,
        ef.row(ef.text(f"已垫 {pulled:,} 抽", 15, color="text2"), ef.spacer(),
               ef.text(f"预计累计 {_range(first, last)} 抽", 15, color="text2")),
        gap=12, width=0, grow=1, minWidth=0, padding=16, radius=14, background="block",
    )


def _asset(label: str, value: str, unit: str, color: str):
    size = min(30, max(16, int(216 * 30 / text_width(value, 30, 700))))
    return ef.column(
        ef.text(label, 16, weight=700, color="text2"),
        ef.row(ef.text(value, size, weight=700, color=color, line=1.1, wrap=False),
               ef.text(unit, 16, color="text2"), gap=4, align="baseline"),
        width=0, grow=1, minWidth=0, gap=8, padding=[16, 12], background="block", radius=14,
        border={"left": {"width": 6, "color": color}},
    )


def _budget_summary(view: PersonalBudget, low: Resources, high: Resources):
    def stat(label: str, items: Sequence[Resources]):
        amount = total(items, cross_pool=view.new_pool)
        return _stat(label, f"{_pulls(amount.limited_pulls_with_ori)} 抽", note=amount)

    stats = [stat("当前库存", [view.stock])] if view.stock is not None else []
    stats.append(stat("确定剩余", view.remaining_guaranteed))
    if view.ongoing:
        stats.append(stat("进行中待自核", view.ongoing))
    pity = []
    if view.stock is not None:
        for target, label, pulls in (
            (SPECIAL.small_pity, "小保底", view.small_pity_pulls),
            (SPECIAL.hard_guarantee_default, "新池大保底" if view.new_pool else "当期 UP 保底",
             0 if view.new_pool else view.up_pity_pulls),
        ):
            if pulls is not None:
                pity.append(_pity(target, label, pulls, low, high))
    tickets = None
    if high.special_ticket or high.limited_ticket:
        tickets = _asset("特许券 / 单池限时券",
                         f"{_range(low.special_ticket, high.special_ticket)} / "
                         f"{_range(low.limited_ticket, high.limited_ticket)}", "张", LIMITED_COLOR)
    without_stones = _range(low.limited_pulls_no_ori, high.limited_pulls_no_ori)
    note = " · ".join(filter(None, (f"不含源石 {without_stones} 抽" if high.originium else "", view.target)))
    return ef.panel(
        ef.section_title("预计可用资源" if view.stock is not None else "剩余可获取资源", note or None),
        _stats(stats) if len(stats) > 1 else None,
        ef.row(*pity, gap=12, align="stretch") if pity else None,
        ef.row(
            _asset("嵌晶玉", _range(low.diamond, high.diamond), "玉", DIAMOND),
            _asset("衍质源石", _range(low.originium, high.originium), "颗", ORIGINIUM),
            tickets,
            _asset("普池", _range(low.standard_ticket, high.standard_ticket), "抽", STANDARD_COLOR),
            gap=12, align="stretch",
        ),
    )


def _exploration(view: Exploration):
    stats = [_stat(item.label, f"{item.count:,}", note=item.estimate, size=32) for item in view.items]
    estimate = view.estimate
    stats.append(_stat("探索奖励预估", f"约 {estimate.limited_pulls_with_ori:,.1f} 抽",
                       note=estimate, size=32))
    return ef.panel(ef.section_title("大世界探索"), _stats(stats))


def _periodic_panel(values: Sequence[PeriodicRewards]):
    rewards = PeriodicRewards(
        credit_shop_diamond=sum(item.credit_shop_diamond for item in values),
        skland_signin_diamond=sum(item.skland_signin_diamond for item in values),
    ).rows()
    if not rewards:
        return None
    return ef.panel(ef.row(
        ef.text("合计外奖励", 19, weight=700), ef.spacer(),
        *(ef.row(ef.text(item.label, 16, color="text2"), _amounts(item, 17), gap=8) for item in rewards),
        gap=24,
    ))


def personal_budget_document(view: PersonalBudget, *, reveal_uid: bool = False,
                             include_periodic: bool = False) -> PortableDocument:
    low, high = view.projected_range
    uid = view.uid if reveal_uid else f"****{view.uid[-4:]}"
    identity = " · ".join(filter(None, (view.nickname, view.server, f"UID {uid}" if view.uid else "", view.tier)))
    has_stock = view.stock is not None
    stock_source = (view.stock_source or "official") if has_stock else None
    has_official_stock = stock_source in ("official", "mixed")
    has_pity = view.new_pool or view.small_pity_pulls is not None or view.up_pity_pulls is not None
    header = ef.header(
        f"攒抽估算 · {view.version}", source="OFFICIAL" if has_official_stock else "SKLAND", watermark="BUDGET",
        subtitle=identity, align="end",
        side=_headline(_range(low.limited_pulls_with_ori, high.limited_pulls_with_ori)),
    )
    notices = []
    if not has_stock:
        notices.append(f"{view.server}暂无余额数据，仅统计剩余收益。")
    elif stock_source == "manual":
        notices.append("本次估算使用手动输入的库存。")
    if view.detail_unavailable:
        notices.append("档案暂不可用，未计今日活跃、本周事务和通行证余量。")
    if view.new_pool and any(
        item.limited_ticket and not (isinstance(item, Reward) and item.for_target_pool)
        for item in (view.stock, *view.remaining_guaranteed, *view.ongoing) if item
    ):
        notices.append("没有当期 UP 池，已排除往期限时券。" if view.no_active_pool else "当前池限时券无法跨池使用。")
    if view.cleared_ongoing:
        note = "进行中活动已清"
    elif view.ongoing:
        note = "活动已领完可加 --已清"
    else:
        note = ""
    details = ef.row(
        _group("确定剩余", view.remaining_guaranteed),
        _group("进行中待自核", view.ongoing), gap=16, align="stretch",
    ) if view.remaining_guaranteed or view.ongoing else ef.empty_block("目标日期前暂无剩余奖励")
    sources = ["官方资源流水"] if has_official_stock else []
    if stock_source == "manual":
        sources.append("手动输入库存")
    elif stock_source == "mixed":
        sources.append("手动补充库存")
    sources.extend(["森空岛", "AKEData"])
    if view.exploration and view.exploration.items:
        sources.append("OEM")
    return ef.page(
        ef.row(ef.column(width=9, height=9, radius=5, background="accent"),
               ef.text("".join(notices), 17, color="text2"), gap=12, background="panel", radius=10,
               padding=[16, 24]) if notices else None,
        _budget_summary(view, low, high),
        ef.panel(ef.section_title("剩余奖励明细", note or None), details),
        _periodic_panel([view.extra_periodic]) if include_periodic else None,
        _exploration(view.exploration) if view.exploration and view.exploration.items else None,
        header=header, grid_src=grid_src(), title="终末地攒抽估算", footer_left="数据来源  " + " · ".join(sources),
        footer_right="保底按含源石的整抽数计算" if has_stock and has_pity else "",
    )


# 版本与历史表格共用同一组数值列。
_AMOUNT_TITLES = ("嵌晶玉", "衍质源石", "特许券 / 限时券", "限定（不含源石）", "限定（含源石）", "普池", "全池")
_AMOUNT_WIDTHS = (104, 76, 120, 124, 112, 84, 92)
_AMOUNT_COLORS = (DIAMOND, ORIGINIUM, LIMITED_COLOR, "text2", LIMITED_COLOR, STANDARD_COLOR, "text")


def _table_row(label: str, amount: Resources | None = None, *, current: bool = False, alt: bool = False,
               summary: bool = False):
    values = _AMOUNT_TITLES if amount is None else (
        f"{amount.diamond:,}", f"{amount.originium:,}", f"{amount.special_ticket:,} / {amount.limited_ticket:,}",
        f"{amount.limited_pulls_no_ori:,.1f}", f"{amount.limited_pulls_with_ori:,.1f}",
        f"{amount.standard_ticket:,}", f"{amount.all_pool_pulls_with_ori:,.1f}",
    )
    size = 14 if amount is None else 19
    if amount is None:
        bg = "block"
    elif current or summary:
        bg = "hlRow" if current else "block2"
    else:
        bg = "rowAlt" if alt else None
    cells = [
        ef.column(ef.text(value, size, color="text2" if amount is None else color, weight=700, wrap=False),
                  width=width, align="end", shrink=0)
        for width, value, color in zip(_AMOUNT_WIDTHS, values, _AMOUNT_COLORS, strict=True)
    ]
    return ef.row(
        ef.text(label, size, weight=700, color="text2" if amount is None else "text", grow=1, minWidth=0),
        *cells, gap=16, padding=[12, 16], background=bg, radius=10,
    )


def _tiers(view: VersionResources):
    tiers = ("零氪", *(item.label for item in view.paid_extras))
    return ef.panel(
        ef.section_title("版本资源对比"),
        ef.column(
            _table_row("档位"),
            *(_table_row(tier, view.for_tier(tier), current=tier == view.tier, alt=i % 2 == 0)
              for i, tier in enumerate(tiers)),
            gap=6,
        ),
    )


def _pool(period: PoolPeriod, view: VersionResources):
    badge = None
    current = False
    if view.as_of is not None:
        current = period.start <= view.as_of < period.end
        state = "进行中" if current else "已结束" if view.as_of >= period.end else "未开放"
        badge = ef.column(
            ef.text(state, 15, weight=700, color="accentInk" if current else "text2", line=1.4, wrap=False),
            width=72, shrink=0, align="center", padding=[4, 12], radius=6,
            background="accent" if current else "block2",
        )
    dates = f"{period.start:%m-%d}～{period.end:%m-%d}"
    cumulative = period.cumulative
    caption = "累计" if view.tier == "零氪" else f"{view.tier}累计"
    return ef.row(
        badge, ef.text(period.name, 19, weight=700, grow=1, minWidth=0),
        ef.text(dates, 16, color="text2"),
        ef.text(f"{caption} {cumulative.limited_pulls_with_ori:,.1f} 抽", 19, weight=700)
        if cumulative is not None else None,
        gap=16, padding=[12, 16], radius=10, background="hlRow" if current else "block",
    )


def version_resources_document(view: VersionResources, *, include_periodic: bool = False) -> PortableDocument:
    selected = view.for_tier(view.tier)
    header = ef.header(
        f"版本资源 · {view.version}", source="AKEDATA", watermark="RESOURCES", align="end",
        subtitle=f"{view.name} · {view.start}～{view.end} · {view.days} 天 · {view.tier}",
        side=_headline(f"{selected.limited_pulls_with_ori:,.1f}"),
    )
    fixed = (*view.fixed, *view.tier_extras)
    groups = ef.row(_group("周期奖励与公告", fixed), _group("活动与常驻", view.activities),
                    gap=16, align="stretch")
    return ef.page(
        _tiers(view),
        chart_panel((*fixed, *view.activities), tier=view.tier),
        ef.panel(ef.section_title(f"{view.tier}奖励明细"), groups)
        if fixed or view.activities else ef.empty_block("暂无版本奖励明细"),
        ef.panel(ef.section_title("卡池排期"), *(_pool(p, view) for p in view.pools), gap=12)
        if view.pools else None,
        _periodic_panel([view.extra_periodic]) if include_periodic else None,
        header=header, grid_src=grid_src(), title="终末地版本资源", footer_left=PUBLIC_SOURCE, footer_right=MAIL_NOTE,
    )


def permanent_resources_document(view: PermanentResources) -> PortableDocument:
    items = sorted(view.items, key=lambda row: (-row.diamond, -row.originium, row.label))
    amount = total(items)
    header = ef.header(
        "新账号常驻 · 资源分布", source="AKEDATA", watermark="RESOURCES", align="end",
        subtitle=f"{view.period} · 零氪 · 已计入开服累计",
        side=_headline(f"{amount.limited_pulls_with_ori:,.1f}"),
    )
    special = None
    if amount.special_ticket:
        sources = " · ".join(f"{label} {n:,} 张" for label, n in view.special_sources if n)
        special = ef.row(
            ef.text("通用特许券", 18, weight=700), ef.spacer(),
            ef.text(sources, 17, color="text2") if sources else None,
            ef.text(f"{amount.special_ticket:,} 张", 19, weight=700, color=LIMITED_COLOR),
            gap=24, padding=[12, 16], background="block", radius=10,
        )
    beginner = sum(row.standard_ticket for row in items if row.label.startswith("新手寻访"))
    return ef.page(
        chart_panel(items, permanent=True, extra=special),
        ef.panel(
            ef.section_title("常驻奖励明细"),
            ef.column(
                _table_row("来源"),
                *(_table_row(row.label, row, alt=i % 2 == 1) for i, row in enumerate(items)),
                _table_row("合计", amount, summary=True), gap=4,
            ),
        ),
        header=header, grid_src=grid_src(), title="新账号常驻资源分布", footer_left="数据来源  AKEData · OEM",
        footer_right=f"普池一栏含 {beginner:,} 抽新手池专用券" if beginner else "",
    )


def _trend(view: ResourceHistory, selected: Sequence[Resources]):
    amounts = [amount.limited_pulls_with_ori for amount in selected]
    peak = max(amounts) or 1
    columns = []
    for version, value in zip(view.versions, amounts, strict=True):
        height = 136 * value / peak
        color = "accent" if version.version == view.current_version else "fill"
        columns.append(ef.column(
            ef.column(
                ef.text(f"{value:,.1f}", 19, weight=700),
                ef.column(width=52, height=height, radius=6, background=color) if height else None,
                height=176, justify="end", align="center", gap=8,
            ),
            ef.text(version.version, 17, weight=700),
            ef.text(f"{version.days} 天", 14, color="text2"),
            align="center", gap=8, grow=1, width=0, minWidth=0,
        ))
    rows = [ef.row(*columns[i:i + 10], align="end") for i in range(0, len(columns), 10)]
    caption = "含源石" if view.tier == "零氪" else f"{view.tier} · 含源石"
    return ef.panel(ef.section_title("各版本限定抽数", caption), *rows)


def _history_summary(baseline: Resources, permanent: Resources | None):
    def values(amount: Resources):
        return (
            ("嵌晶玉", f"{amount.diamond:,}", "", DIAMOND),
            ("衍质源石", f"{amount.originium:,}", "颗", ORIGINIUM),
            ("特许券 / 单池限时券", f"{amount.special_ticket:,} / {amount.limited_ticket:,}", "张", LIMITED_COLOR),
            ("普池", f"{amount.standard_ticket:,}", "抽", STANDARD_COLOR),
            ("全池合计", f"{amount.all_pool_pulls_with_ori:,.1f}", "抽", "text"),
        )

    rows = [("开服累计", baseline.limited_pulls_with_ori, values(baseline))]
    if permanent is not None:
        rows.append(("新账号常驻", permanent.limited_pulls_with_ori, values(permanent)))

    # 两行共用列宽和字号，给分隔线和单位预留空间。
    columns = len(rows[0][2])
    column_width = (PANEL_INNER - columns + 1) // columns
    size = 36
    for _, _, items in rows:
        for _, value, unit, _ in items:
            available = column_width - 2 * STAT_PADDING_X - (STAT_UNIT_SIZE + STAT_UNIT_GAP if unit else 0)
            size = min(size, available * 36 // text_width(value, 36, 700))

    blocks = []
    for title, pulls, items in rows:
        figure = ef.row(
            ef.text("限定（含源石）", 16, weight=700, color="text2"),
            ef.text(f"{pulls:,.1f}", 22, weight=700, color=LIMITED_COLOR),
            ef.text("抽", 16, color="text2"),
            gap=8, align="baseline",
        )
        heading = ef.row(ef.text(title, 22, weight=700), fade_line(), figure, gap=16, padding=[0, 4])
        cells = [_stat(label, value, color, unit=unit, size=size) for label, value, unit, color in items]
        blocks.append(ef.column(heading, _stats(cells), gap=12))
    return ef.panel(*blocks, gap=24)


def resource_history_document(view: ResourceHistory, *, include_periodic: bool = False) -> PortableDocument:
    versions = view.versions
    if not versions:
        header = ef.header("版本资源", source="AKEDATA", watermark="HISTORY", slim=True)
        return ef.page(ef.empty_block("暂无历史版本数据"), header=header, grid_src=grid_src(), title="终末地版本资源")
    selected = tuple(v.for_tier(view.tier) for v in versions)
    cumulative = total(selected)
    period = f"{versions[0].version}～{versions[-1].version}" if len(versions) > 1 else versions[0].version
    header = ef.header(
        "版本资源 · 开服至今", source="AKEDATA", watermark="HISTORY", align="end",
        subtitle=f"{period} · {len(versions)} 个版本 · {sum(v.days for v in versions):,} 天 · {view.tier}",
        side=_headline(f"{cumulative.limited_pulls_with_ori:,.1f}"),
    )
    return ef.page(
        _history_summary(cumulative, view.permanent),
        _trend(view, selected) if len(versions) > 1 else None,
        ef.panel(
            ef.section_title("逐版本明细", view.tier if view.tier != "零氪" else None),
            ef.column(
                _table_row("版本"),
                *(_table_row(f"{v.version}  {v.name}", amount,
                             current=v.version == view.current_version, alt=i % 2 == 1)
                  for i, (v, amount) in enumerate(zip(versions, selected, strict=True))),
                _table_row("合计", cumulative, summary=True),
                gap=6,
            ),
        ),
        _periodic_panel([v.extra_periodic for v in versions]) if include_periodic else None,
        header=header, grid_src=grid_src(), title="终末地历史版本资源", footer_left=PUBLIC_SOURCE,
        footer_right=f"新账号常驻奖励已计入开服累计 · {MAIL_NOTE}" if view.permanent is not None else MAIL_NOTE,
    )


def unbound_budget_document(view: UnboundBudget, *, include_periodic: bool = False) -> PortableDocument:
    public = view.public
    header = ef.header(
        "攒抽估算", source="AKEDATA", watermark="BUDGET", slim=True,
        subtitle=f"{public.version} · {public.name}" if public else None,
    )
    return ef.page(
        ef.panel(ef.error_block("尚未绑定终末地账号，请私聊发送 /ef 绑定。")),
        _tiers(public) if public else None,
        _periodic_panel([public.extra_periodic]) if include_periodic and public else None,
        header=header, grid_src=grid_src(), title="终末地攒抽估算", footer_left=PUBLIC_SOURCE if public else "",
        min_height=430,
    )


def resource_document(view: ResourceView, *, reveal_uid: bool = False,
                      include_periodic: bool = False) -> PortableDocument:
    """信用商店、森空岛月签可按需显示，始终独立于抽数和保底。"""
    if isinstance(view, PersonalBudget):
        return personal_budget_document(view, reveal_uid=reveal_uid, include_periodic=include_periodic)
    if isinstance(view, VersionResources):
        return version_resources_document(view, include_periodic=include_periodic)
    if isinstance(view, PermanentResources):
        return permanent_resources_document(view)
    if isinstance(view, ResourceHistory):
        return resource_history_document(view, include_periodic=include_periodic)
    return unbound_budget_document(view, include_periodic=include_periodic)


async def draw_resource_cards(view: ResourceView, *, reveal_uid: bool = False,
                              include_periodic: bool = False) -> tuple[bytes, ...]:
    document = await asyncio.to_thread(resource_document, view, reveal_uid=reveal_uid, include_periodic=include_periodic)
    return (await ef.render(document, label="resources"),)
