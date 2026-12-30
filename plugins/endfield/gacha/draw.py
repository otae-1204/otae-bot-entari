"""终末地抽卡分析图 v3 的版面模型：分栏与排序、保底格、记录行、总览格与分页（纯函数，不出图）。

    right（默认）：特许寻访 | 武器申领 | 重构寻访 + 其他寻访
    left：         重构寻访 + 其他寻访 | 特许寻访 | 武器申领
    无重构记录：   特许寻访 + 其他寻访 | 武器申领

每个池、每条记录（六星、赠礼、免费十连）都完整列出；长度只靠分页。出图在
``rendering/gacha_analysis.py``（Afterglow）：它按文档模型算出每块的高度（:class:`GachaMeasure`），
本模块按栏装箱——池卡片只在两行记录之间拆分，续段标「（续）」；先求最少页数，再二分求统一栏高，
让各页高度均衡。后端字段约定与新增池类型的步骤见 docs/features/endfield_gacha_card_v3.md。
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field, replace

from loguru import logger

from ..config import endfield_settings
from .models import (
    FreePullBatch,
    GachaAnalysis,
    KeepsakeGift,
    PoolAnalysis,
    SixStarEvent,
    SixStarExpectation,
)
from .pools import KINDS_BY_KEY, PoolKind, resolve_pool_kind
from .service import calculate_group_expectation, format_timestamp

GACHA_PAGE_MAX_HEIGHT = 4096          # 单页上限（逻辑 px）
GACHA_RERUN_SIDES = ("right", "left")
GACHA_RERUN_SIDE_DEFAULT = "right"    # 主栏位置不随“有没有重构记录”变化（见 docs/features/endfield_gacha_card_v3.md）
SIDE_COLUMN_SHARE = 0.86              # 重构侧栏相对主栏（特许 / 武器）的宽度比例
GACHA_PAGE_SAFETY = 16                # 预测误差余量
GACHA_LEVEL_FLOOR = 400               # 二分统一栏高的下界
SPLIT_MIN_ROWS = 4                    # 记录行 ≥ 4 的池卡片才允许跨页拆分
SPLIT_KEEP_ROWS = 2                   # 拆分后每一段至少保留 2 行
# 当期卡（CURRENT 标签、当前累计行、保底格）只给有共享保底链或累计奖励的类型；
# 其他寻访、常驻申领即使是该类最新一期，也按历史池样式展示（垫抽数仍在池头）。
FEATURED_KINDS = frozenset({"special", "rerun", "weapon_limited", "weapon_rerun"})
#: 免费十连与加急招募都是不计保底的十连，定稿统一写「免费十连」。
FREE_LABEL = "免费十连"


@dataclass(frozen=True)
class SectionSpec:
    kinds: tuple[str, ...]
    empty: str                  # 本组无卡池时的占位；空串 = 整组省略
    divider: str = ""           # 栏内分组标题；空 = 直接接在栏头下
    divider_kicker: str = ""
    show_kind: bool = True      # 池头副标题是否写池类型（特许、重构组不写）


@dataclass(frozen=True)
class ColumnSpec:
    key: str                    # special | rerun | weapon：总览格的顺序跟随栏序
    title: str
    kicker: str
    sections: tuple[SectionSpec, ...]
    share: float = 1.0          # 栏宽比例（fr）


SPECIAL_SECTION = SectionSpec(("special",), "暂无特许寻访记录", show_kind=False)
# 特许 / 重构组的池头不写类型：栏标题已经写了（定稿删掉了这类重复信息）。
RERUN_SECTION = SectionSpec(("rerun",), "暂无重构寻访记录", show_kind=False)
OTHER_SECTION = SectionSpec(("joint", "standard", "beginner", "unknown_char"), "",
                            divider="其他寻访", divider_kicker="角色池 · 各池独立保底")
WEAPON_SECTION = SectionSpec(("weapon_limited", "weapon_rerun", "weapon_constant", "unknown_weapon"), "暂无武器申领记录")
SPECIAL_COLUMN = ColumnSpec("special", "特许寻访", "角色池 · 特许间共享 80 抽保底", (SPECIAL_SECTION,))
RERUN_COLUMN = ColumnSpec("rerun", "重构寻访", "角色池 · 重构间共享 80 抽保底", (RERUN_SECTION, OTHER_SECTION),
                          share=SIDE_COLUMN_SHARE)
WEAPON_COLUMN = ColumnSpec("weapon", "武器申领", "武器池 · 限时 / 重构 / 常驻", (WEAPON_SECTION,))
GACHA_LAYOUTS = {
    "right": (SPECIAL_COLUMN, WEAPON_COLUMN, RERUN_COLUMN),
    "left": (RERUN_COLUMN, SPECIAL_COLUMN, WEAPON_COLUMN),
    # 没有重构池：两栏、不留空列；「其他寻访」同为角色池，接在特许寻访下方（与 v1 的角色 | 武器两栏一致）
    "two": (replace(SPECIAL_COLUMN, sections=(SPECIAL_SECTION, OTHER_SECTION)), WEAPON_COLUMN),
}
# 注册表新增池类型时必须在这里指定栏位，否则导入即失败（见 docs/features/endfield_gacha_card_v3.md）。
assert all(
    {kind for column in columns for section in column.sections for kind in section.kinds}
    == set(KINDS_BY_KEY) - ({"rerun"} if name == "two" else set())
    for name, columns in GACHA_LAYOUTS.items()
), "GACHA_LAYOUTS 的每种排法都必须覆盖 gacha/pools.py 注册表里的每一种 kind_key（两栏只在没有重构池时使用）"


# ============================================================ 布局模型：栏 → 分组 → 卡片

@dataclass(frozen=True, eq=False)
class GachaCard:
    key: str                    # 唯一卡片键（card_key）；跨页续段、记录行编号都用它
    pool: PoolAnalysis
    kind: PoolKind
    featured: bool
    server_id: str = ""


@dataclass(eq=False)
class GachaSection:
    spec: SectionSpec
    cards: list[GachaCard]      # 当期卡在前，其余按系列最近抽取时间倒序（同系列各期相邻、新期在前）
    hidden: list[GachaCard] = field(default_factory=list)   # 按 gacha_show_standard 隐藏的基础寻访


@dataclass(eq=False)
class GachaColumn:
    index: int
    spec: ColumnSpec
    sections: list[GachaSection]


def pool_kind(pool: PoolAnalysis) -> PoolKind:
    """以 kind_key 为准；为空（旧夹具）时交给注册表的识别函数兜底，前端不另写子串判断。"""
    return KINDS_BY_KEY.get(pool.kind_key) or resolve_pool_kind(
        pool_id=pool.pool_id, pool_name=pool.name, item_type=pool.item_type,
    )


def gacha_rerun_side() -> str:
    """重构侧栏放在哪一边：plugins.endfield.gacha_rerun_side = right（默认）| left；无法识别时按默认处理。"""
    raw = endfield_settings().gacha_rerun_side.strip().casefold()
    if raw in GACHA_RERUN_SIDES:
        return raw
    if raw:
        logger.warning(f"[endfield-gacha] invalid plugins.endfield.gacha_rerun_side={raw!r}, using {GACHA_RERUN_SIDE_DEFAULT}")
    return GACHA_RERUN_SIDE_DEFAULT


def build_gacha_columns(
    view: GachaAnalysis,
    *,
    show_standard: bool | None = None,
    rerun_side: str | None = None,
) -> list[GachaColumn]:
    """把全部池分栏：有重构池时三栏（``rerun_side`` 默认读 gacha_rerun_side），没有时两栏。

    ``show_standard`` 默认取 ``view.show_standard_pools``（gacha_show_standard）。
    """
    if show_standard is None:
        show_standard = bool(getattr(view, "show_standard_pools", True))
    side = rerun_side or gacha_rerun_side()
    if side not in GACHA_RERUN_SIDES:
        raise ValueError(f"rerun_side must be one of {GACHA_RERUN_SIDES}, got {side!r}")
    cards = _gacha_cards(view.pools, view.role.server_id)
    layout = GACHA_LAYOUTS[side if any(card.kind.key == "rerun" for card in cards) else "two"]
    series_latest: dict[str, int] = {}
    for card in cards:
        series = _series_of(card)
        series_latest[series] = max(series_latest.get(series, 0), card.pool.latest_ts)

    def history_order(card: GachaCard):
        series = _series_of(card)
        return (series_latest[series], series, card.pool.series_index, card.pool.latest_ts, card.pool.name)

    columns: list[GachaColumn] = []
    for index, spec in enumerate(layout):
        sections = []
        for section in spec.sections:
            members = [card for card in cards if card.kind.key in section.kinds]
            hidden = [card for card in members if card.kind.key == "standard" and not show_standard]
            visible = [card for card in members if card not in hidden]
            pinned = sorted(
                (card for card in visible if card.featured),
                key=lambda card: (card.kind.sort_rank, -card.pool.latest_ts),
            )
            rest = sorted((card for card in visible if not card.featured), key=history_order, reverse=True)
            sections.append(GachaSection(section, pinned + rest, hidden))
        columns.append(GachaColumn(index, spec, sections))
    return columns


def _gacha_cards(pools: Sequence[PoolAnalysis], server_id: str = "") -> list[GachaCard]:
    cards: list[GachaCard] = []
    used: set[str] = set()
    for pool in pools:
        kind = pool_kind(pool)
        base = pool.card_key or f"{pool.pool_id}#{pool.pool_version}"
        key, suffix = base, 1
        while key in used:
            suffix += 1
            key = f"{base}@{suffix}"
        used.add(key)
        cards.append(GachaCard(key, pool, kind, bool(pool.is_current and kind.key in FEATURED_KINDS), server_id))
    return cards


def _series_of(card: GachaCard) -> str:
    return card.pool.series_key or f"card:{card.key}"


# ============================================================ 记录行

@dataclass(frozen=True)
class GachaRow:
    """池卡片里的一行。``kind``：current（当前累计）| six | gift | free | empty。

    ``title`` / ``detail`` 是左侧两行字；``value`` 是条内文字（free 行为右侧小标签）；``fraction`` 是条长
    （0–1，下限 8%，与旧版一致；卡片另有最小宽度）。``miss`` 在名字后加「歪」。
    """

    key: str                    # "<card_key>:<序号>"：跨页时检查每条记录恰好出现一次
    kind: str
    title: str = ""
    detail: str = ""
    value: str = ""
    fraction: float = 0.0
    icon_path: str = ""
    fallback: str = ""          # 没有图标时框里写的字
    miss: bool = False


def render_pool_rows(card: GachaCard) -> list[GachaRow]:
    """一个池的全部记录行：当前累计 → 六星与赠礼（池内位置新→旧）→ 免费十连 → 空态。"""
    pool = card.pool
    scale = 40 if card.kind.item_type == "武器" else 80
    rows: list[GachaRow] = []

    def key() -> str:
        return f"{card.key}:{len(rows)}"

    if card.featured:
        rows.append(GachaRow(key(), "current", "当前累计", "距最近六星", f"{pool.since_six_star} 抽",
                             _fraction(pool.since_six_star, scale), fallback="至今"))
    timeline = [(item.pool_position, item.gacha_ts, 0, "six", item) for item in pool.six_stars]
    timeline.extend((item.pool_position, item.gacha_ts, 1, "gift", item) for item in pool.keepsake_gifts)
    timeline.sort(key=lambda entry: entry[:3], reverse=True)
    for *_order, kind, item in timeline:
        rows.append(_gift_row(card, item, key()) if kind == "gift" else _six_row(item, scale, key(), card.server_id))
    for batch in pool.free_batches:
        rows.append(_free_row(card, batch, key()))
    if not (pool.six_stars or pool.keepsake_gifts or pool.free_batches):
        rows.append(GachaRow(key(), "empty", "本池记录中尚无六星"))
    return rows


def _fraction(pulls: int, scale: int) -> float:
    return max(0.08, min(1.0, pulls / scale if scale else 0.0))


def _six_row(item: SixStarEvent, scale: int, key: str, server_id: str) -> GachaRow:
    position = f"第{item.pool_position}抽 · " if item.pool_position else ""
    return GachaRow(key, "six", item.name, position + _date(item.gacha_ts, server_id), f"{item.interval} 抽",
                    _fraction(item.interval, scale), item.icon_path, "6★", "歪" in item.pity_labels)


GIFT_LABELS = {"keepsake": "信物", "weapon_box": "武库赠礼"}
GIFT_THUMBS = {"信物": "信物", "武库赠礼": "武库", "点绘赠礼": "点绘", "UP武器": "赠送"}
_LEGACY_GIFT_KINDS = {"信物": "keepsake", "武器": "up_weapon", "武库箱": "weapon_box"}


def gift_label(kind: PoolKind, gift: KeepsakeGift) -> str:
    """赠礼显示名由 (kind_key, gift_kind) 决定：点绘申领的 UP 武器叫「点绘赠礼」，其他武器池叫「UP武器」。"""
    gift_kind = gift.gift_kind or _LEGACY_GIFT_KINDS.get(gift.gift_type, "keepsake")
    if gift_kind == "up_weapon":
        return "点绘赠礼" if kind.key == "weapon_rerun" else "UP武器"
    return GIFT_LABELS.get(gift_kind, "信物")


def _gift_row(card: GachaCard, gift: KeepsakeGift, key: str) -> GachaRow:
    label = gift_label(card.kind, gift)
    if card.kind.item_type == "武器" and gift.claim_count:
        position = f"第{gift.claim_count}次申领"
        detail = f"累计{position}赠送{label}"
    elif card.kind.cumulative_scope == "series":
        position = f"第{gift.series_position or gift.pool_position}抽"
        detail = f"累计{position}赠送{label}"
    else:
        position = f"第{gift.pool_position}抽"
        detail = f"{position}赠送{label}"
    if gift.estimated:
        detail += " · 按统计推算"
    return GachaRow(key, "gift", gift.name, detail, position, 1.0, gift.icon_path, GIFT_THUMBS.get(label, "赠送"))


def _free_row(card: GachaCard, batch: FreePullBatch, key: str) -> GachaRow:
    names = "、".join(item.name for item in batch.six_stars)
    if batch.source == "rush":
        note = f"累计 {batch.threshold} 抽获得 · 不计保底" if batch.threshold else "不计保底"
    elif batch.source == "free_ten" and card.kind.free_ten_unlock:
        note = f"累计 {card.kind.free_ten_unlock} 抽解锁 · 不计保底"
    else:
        note = "不受且不影响任何保底"
    icon = batch.six_stars[0].icon_path if batch.six_stars else ""
    return GachaRow(
        key, "free", f"{FREE_LABEL} · {names or '未出六星'}", f"{_date(batch.gacha_ts, card.server_id)} · {note}",
        FREE_LABEL if batch.pull_count == 10 else f"免费 {batch.pull_count} 抽",
        icon_path=icon, fallback="6★" if batch.six_stars else f"×{batch.pull_count}",
    )


# ============================================================ 保底格

@dataclass(frozen=True)
class PityCell:
    """当期卡的一格：标签、数值、一行说明（定稿只留一行；固定的规则说明不重复写）。"""

    label: str
    value: str
    note: str = ""


def build_pity_cells(card: GachaCard) -> list[PityCell]:
    """当期卡的保底格：特许 3 格；重构 2×2；限时申领 2 格；点绘申领 2×2；其余不显示。"""
    if not card.featured:
        return []
    pool, key = card.pool, card.kind.key
    if key == "special":
        return [_small_cell(pool, "距小保底"), _large_cell(pool), _keepsake_cell(pool, card.kind, series=False)]
    if key == "rerun":
        return [_small_cell(pool, "距六星保底"), _large_cell(pool), _rush_cell(pool),
                _keepsake_cell(pool, card.kind, series=True)]
    if key == "weapon_limited":
        return [_weapon_small_cell(pool), _weapon_large_cell(pool)]
    if key == "weapon_rerun":
        return [
            _weapon_small_cell(pool),
            _weapon_large_cell(pool),
            _reward_cell(pool, "weapon_box", "距武库赠礼"),
            _reward_cell(pool, "up_weapon", "距点绘赠礼"),
        ]
    return []


def _small_cell(pool: PoolAnalysis, label: str) -> PityCell:
    limit, progress = pool.small_pity_limit, pool.small_pity_progress
    if not limit:
        return PityCell(label, "--", "规则待识别")
    note = f"进度 {progress}/{limit}"
    if pool.soft_pity_active:
        note += f" · 第 {pool.soft_pity_start} 抽起软保底"
    return PityCell(label, f"{max(0, limit - progress)} 抽", note)


def _large_cell(pool: PoolAnalysis) -> PityCell:
    limit = pool.large_pity_limit
    if not limit:
        return PityCell("距大保底", "无", "本池无大保底")
    if pool.large_pity_consumed:
        return PityCell("距大保底", "已消耗",
                        f"第{pool.large_pity_consumed_at}抽获得{pool.large_pity_up_name or 'UP'}")
    if not pool.large_pity_known:
        return PityCell("距大保底", "待识别", "未取得当期UP配置")
    progress = pool.large_pity_progress
    return PityCell("距大保底", f"{max(0, limit - progress)} 抽", f"进度 {progress}/{limit}")


def _keepsake_cell(pool: PoolAnalysis, kind: PoolKind, *, series: bool) -> PityCell:
    cycle = kind.keepsake_cycle or 240
    cumulative = pool.keepsake_claims * cycle + pool.keepsake_progress
    next_at = (pool.keepsake_claims + 1) * cycle
    if series:
        inherited = pool.series_inherited_total
        note = f"累计 {cumulative}/{next_at}" + (f" · 含继承 {inherited} 抽" if inherited else "")
    else:
        note = f"进度 {cumulative}/{next_at}" + (f" · 已赠 {pool.keepsake_claims} 次" if pool.keepsake_claims else "")
    return PityCell("距下次信物", f"{next_at - cumulative} 抽", note)


def _rush_cell(pool: PoolAnalysis) -> PityCell:
    """加急招募（重构系列累计 30 / 60 / 90 抽送的十连），定稿写作「免费十连」。"""
    thresholds = pool.rush_thresholds
    if not thresholds:
        return PityCell(f"距下次{FREE_LABEL}", "--", "累计奖励待同步")
    unused = max(0, pool.rush_claimed - pool.rush_used)
    claimed = f"已获 {pool.rush_claimed}/{len(thresholds)} 次" + (f" · 未用 {unused}" if unused else "")
    if pool.rush_next_threshold:
        return PityCell(f"距下次{FREE_LABEL}", f"{pool.rush_next_remaining} 抽",
                        f"累计 {pool.series_total}/{pool.rush_next_threshold} · {claimed}")
    return PityCell(FREE_LABEL, "已领完", claimed)


def _weapon_small_cell(pool: PoolAnalysis) -> PityCell:
    limit, progress = pool.small_pity_limit, pool.small_pity_progress
    if not limit:
        return PityCell("距小保底", "--", "规则待识别")
    return PityCell("距小保底", f"{max(0, limit - progress)} 次十连", f"进度 {progress}/{limit}")


def _weapon_large_cell(pool: PoolAnalysis) -> PityCell:
    limit = pool.large_pity_limit
    if not limit:
        return PityCell("距大保底", "无", "本池无大保底")
    first_up = min((item.pool_position for item in pool.six_stars if item.up_status == "up"), default=0)
    if first_up and first_up <= limit:
        return PityCell("距大保底", "已触发", f"第{first_up}抽获得UP")
    if not pool.large_pity_known:
        return PityCell("距大保底", "待识别", "未取得当期UP配置")
    remaining = max(0, limit - pool.large_pity_progress)
    if not remaining:
        return PityCell("距大保底", "已触发", f"进度 {pool.large_pity_progress}/{limit}")
    return PityCell("距大保底", f"{remaining} 抽", f"进度 {pool.large_pity_progress}/{limit}")


def _reward_cell(pool: PoolAnalysis, reward_kind: str, label: str) -> PityCell:
    reward = next((item for item in pool.next_rewards if item.kind == reward_kind), None)
    if reward is None:
        return PityCell(label, "--", "累计奖励待同步")
    inherited = pool.series_inherited_claims
    return PityCell(label, f"{reward.remaining} {reward.unit}", f"累计 {pool.series_claims}/{reward.at_position}"
                    + (f" · 含继承 {inherited} 次" if inherited else ""))


# ============================================================ 池头文字

@dataclass(frozen=True)
class PoolHead:
    title: str
    meta: str                   # 副标题（各段以「 · 」连接）
    total: str
    lines: tuple[str, ...]      # 总数下的小字
    current: bool = False       # CURRENT 标记
    cont: bool = False          # 续页池头「（续）」


def pool_head(card: GachaCard, *, show_kind: bool, rows: int = 0, start: int = 0, end: int = 0,
              cont: bool = False, prev_page: int = 0) -> PoolHead:
    """池头：``cont`` 为续页池头（「接第 n 页 · 第 a–b / N 条」，右侧全池合计）。"""
    pool = card.pool
    multi_run = pool.series_run_count > 1
    name = (pool.series_name or pool.name) if multi_run else pool.name
    if cont:
        title = f"{name} · 第 {pool.series_index} 期" if multi_run else name
        return PoolHead(title, " · ".join((f"接第 {prev_page} 页", f"第 {start + 1}–{end} / {rows} 条")),
                        str(pool.total), ("全池合计",), cont=True)
    kind_label = "类型待识别" if card.kind.is_unknown else (
        card.kind.label if show_kind and card.kind.label not in name else ""
    )
    meta = " · ".join(part for part in (
        kind_label,
        f"第 {pool.series_index} 期" if multi_run else "",
        _date(pool.latest_ts, card.server_id),
        f"累计已继承至第 {pool.series_inherited_to} 期" if pool.series_inherited_to else "",
        f"逐抽 {pool.recorded_total} · 统计补齐 {pool.history_missing_count}" if pool.history_missing_count else "",
        "本池同步失败" if pool.sync_error else "",
    ) if part)
    return PoolHead(name, meta, str(pool.total),
                    (f"付费 {paid_total(pool)} · 免费 {pool.free_pull_count}", f"垫抽 {pool.since_six_star}"),
                    current=card.featured)


# ============================================================ 栏头、总览格

def stat_lines(cards: Sequence[GachaCard]) -> tuple[str, str]:
    paid = sum(paid_total(card.pool) for card in cards)
    free = sum(card.pool.free_pull_count for card in cards)
    six = sum(six_star_count(card.pool) for card in cards)
    return f"付费 {paid} 抽 · 免费 {free} 抽", f"{six} 个六星 · {len(cards)} 个卡池"


def column_lines(column: GachaColumn, units: Sequence[GachaUnit], page_no: int) -> tuple[str, str]:
    """栏头右侧两行：首页是本栏第一组的统计，续页是「接第 n 页 / 本页 n 个卡池」。"""
    if page_no > 1:
        pieces = sum(1 for unit in units if unit.kind == "card")
        return (f"接第 {page_no - 1} 页", f"本页 {pieces} 个卡池") if pieces else ("", "")
    return stat_lines(column.sections[0].cards)


def divider_lines(unit: GachaUnit, page_units: Sequence[GachaUnit], page_no: int) -> tuple[str, str]:
    if unit.cont:
        here = sum(1 for item in page_units if item.kind == "card" and item.section is unit.section)
        return f"接第 {page_no - 1} 页", f"本页 {here} 个卡池"
    return stat_lines(unit.section.cards)


@dataclass(frozen=True)
class ExpectationRow:
    label: str
    scope: str
    values: tuple[tuple[str, str, str], ...]     # (名称, 数值, 单位)；数值为「待确认」「暂无」时不带单位


@dataclass(frozen=True)
class SummaryTile:
    kicker: str
    title: str
    total: int
    caption: str
    rows: tuple[ExpectationRow, ...]


PENDING_VALUES = ("待确认", "暂无")


def _expectation_values(
    before: float, after: float | None, combined_before: float | None, combined_after: float | None,
    actual: float | None, *, known: bool = True,
) -> tuple[tuple[str, str, str], ...]:
    theory = f"{before:.1f}" if after is None else f"{before:.1f} → {after:.1f}"
    if combined_before is None:
        expectation = theory
    elif combined_after is None:
        expectation = f"{combined_before:.1f}"
    else:
        expectation = f"{combined_before:.1f} → {combined_after:.1f}"
    return (
        ("综合期望", expectation if known else "待确认", "抽"),
        ("账号当前", f"{actual:.1f}" if actual is not None else "暂无", "抽"),
    )


def _expectation_rows(expectation: SixStarExpectation, item_type: str) -> tuple[ExpectationRow, ...]:
    up_scope = "含120抽保底" if item_type == "角色" else "首个UP前 → 后"
    return (
        ExpectationRow(f"UP{item_type}", up_scope, _expectation_values(
            expectation.up_before, expectation.up_after, expectation.up_combined_before,
            expectation.up_combined_after, expectation.actual_up, known=expectation.up_known,
        )),
        ExpectationRow(f"6星{item_type}", "首个UP前 → 后", _expectation_values(
            expectation.before_up, expectation.after_up, expectation.combined_before_up,
            expectation.combined_after_up, expectation.actual,
        )),
    )


def _expectation(view: GachaAnalysis, group: str) -> SixStarExpectation:
    expectations = getattr(view, "expectations", None) or {}
    return expectations.get(group) or calculate_group_expectation(view.pools, group)


def summary_tiles(view: GachaAnalysis, columns: Sequence[GachaColumn]) -> list[SummaryTile]:
    """总数格 + 每栏一格，顺序与下方栏一致；两栏（无重构）时不出重构寻访格。
    总数格与池格同构：标题行右侧放总数，下面一行付费 / 免费，再下面是角色 / 武器两个分项块（累计抽数 + 六星数）。"""
    pools = [(pool, pool_kind(pool)) for pool in view.pools]
    special = [pool for pool, kind in pools if kind.key == "special"]
    rerun = [pool for pool, kind in pools if kind.key == "rerun"]
    weapon = [pool for pool, kind in pools if kind.item_type == "武器"]
    character = [pool for pool, kind in pools if kind.item_type == "角色"]
    constant = sum(pool.total for pool, kind in pools if kind.key == "weapon_constant")

    free_pull_count = getattr(view, "free_pull_count", 0)
    paid = getattr(view, "paid_total", 0) or max(0, view.total - free_pull_count)
    recorded_total = getattr(view, "recorded_total", 0)
    if not getattr(view, "xhh_imported_at", 0) and not recorded_total:
        recorded_total = view.total
    missing = getattr(view, "history_missing_count", 0)
    # 小字只放两段：小黑盒补齐时写逐抽 / 补齐，否则付费 / 免费。
    caption = f"逐抽明细 {recorded_total} · 统计补齐 {missing}" if missing else f"付费 {paid} · 免费 {free_pull_count}"
    # 六星数按角色 / 武器拆进分项块（口径同栏头 stat_lines），两项之和即六星总数。
    type_rows = tuple(
        ExpectationRow(label, scope, (
            ("累计", str(sum(pool.total for pool in group)), "抽"),
            ("六星", str(sum(six_star_count(pool) for pool in group)), "个"),
        ))
        for label, scope, group in (("角色寻访", "全部角色池", character), ("武器申领", "全部武器池", weapon))
    )

    def group_paid(group: list[PoolAnalysis]) -> int:
        return sum(paid_total(pool) for pool in group)

    def group_free(group: list[PoolAnalysis]) -> int:
        return sum(pool.free_pull_count for pool in group)

    tiles = {
        "special": lambda: SummaryTile("角色池 · 累计抽数", "特许寻访", sum(pool.total for pool in special),
                                       f"付费 {group_paid(special)} · 免费 {group_free(special)}",
                                       _expectation_rows(_expectation(view, "special"), "角色")),
        "rerun": lambda: SummaryTile("角色池 · 累计抽数", "重构寻访", sum(pool.total for pool in rerun),
                                     f"付费 {group_paid(rerun)} · 免费 {group_free(rerun)}",
                                     _expectation_rows(_expectation(view, "rerun"), "角色")),
        "weapon": lambda: SummaryTile("武器池 · 累计抽数", "武器申领", sum(pool.total for pool in weapon),
                                      f"付费 {group_paid(weapon)} · 含常驻 {constant}",
                                      _expectation_rows(_expectation(view, "weapon"), "武器")),
    }
    return [SummaryTile("全部卡池 · 累计抽数", "卡池总数", view.total, caption, type_rows),
            *(tiles[column.spec.key]() for column in columns)]


# ============================================================ 分页：单元、高度、装箱

@dataclass(frozen=True)
class GachaUnit:
    kind: str                   # card | divider | note | empty | hint | done
    card: GachaCard | None = None
    section: GachaSection | None = None
    start: int = 0              # card：本段记录行 [start, end)
    end: int = 0
    cont: bool = False          # card：续页池头；divider：续页分组标题
    open_end: bool = False      # card：本段之后还有续段
    text: str = ""


@dataclass(frozen=True)
class PoolMeasure:
    head: float                 # 完整池头 + 保底格
    head_cont: float            # 续页池头
    base: float                 # 卡片内记录区上下内边距
    prefix: tuple[float, ...]   # 记录行高度前缀和


@dataclass(frozen=True)
class GachaMeasure:
    """每块的高度（逻辑 px），出图模块按文档模型算出。``heads[(栏序号, 是否续页)]`` 是栏头连同它与第一块之间的
    间距；``stack_gap`` 是栏内块与块之间的间距；``overhead_*`` 是一页除栏以外的高度（表头、总览、页脚、页边距）。"""

    pools: dict[str, PoolMeasure]
    row_gap: float
    stack_gap: float
    divider: float
    divider_cont: float
    note: float
    empty: float
    hint: float
    done: float
    heads: dict[tuple[int, bool], float]
    overhead_first: float
    overhead_cont: float

    def piece(self, key: str, start: int, end: int, cont: bool) -> float:
        pool = self.pools[key]
        return (pool.base + (pool.head_cont if cont else pool.head) + pool.prefix[end] - pool.prefix[start]
                + self.row_gap * max(end - start - 1, 0))


def hidden_note(section: GachaSection) -> str:
    pulls = sum(card.pool.total for card in section.hidden)
    six = sum(six_star_count(card.pool) for card in section.hidden)
    return f"基础寻访已按设置隐藏：{pulls} 抽 · {six} 个六星，仍计入总数与角色寻访"


def column_units(column: GachaColumn, row_counts: dict[str, int]) -> list[GachaUnit]:
    units: list[GachaUnit] = []
    for section in column.sections:
        if section.spec.divider:
            if not section.cards and not section.hidden:
                continue
            units.append(GachaUnit("divider", section=section))
        elif not section.cards:
            units.append(GachaUnit("empty", section=section, text=section.spec.empty))
            continue
        units.extend(
            GachaUnit("card", card=card, section=section, end=row_counts[card.key]) for card in section.cards
        )
        if section.hidden:
            units.append(GachaUnit("note", section=section, text=hidden_note(section)))
    return units


def _unit_height(unit: GachaUnit, measure: GachaMeasure) -> float:
    if unit.kind == "card":
        return measure.piece(unit.card.key, unit.start, unit.end, unit.cont)
    if unit.kind == "divider":
        return measure.divider_cont if unit.cont else measure.divider
    return {"note": measure.note, "empty": measure.empty, "hint": measure.hint, "done": measure.done}[unit.kind]


def _stack_height(units: Sequence[GachaUnit], measure: GachaMeasure) -> float:
    return sum(_unit_height(unit, measure) for unit in units) + measure.stack_gap * max(len(units) - 1, 0)


def column_height(units: Sequence[GachaUnit], head: float, measure: GachaMeasure) -> float:
    return head + _stack_height(units, measure)


def _min_lead_height(unit: GachaUnit, measure: GachaMeasure) -> float:
    """分组标题必须和下一块的“最小首段”同页：卡片 = 池头 + 2 行（不可拆的卡片 = 整张）。"""
    if unit.kind != "card":
        return _unit_height(unit, measure)
    rows = unit.end - unit.start
    keep = SPLIT_KEEP_ROWS if rows >= SPLIT_MIN_ROWS else rows
    return measure.piece(unit.card.key, unit.start, unit.start + keep, unit.cont)


def _best_split(unit: GachaUnit, room: float, measure: GachaMeasure, *, force: bool = False) -> int:
    """本页还剩 room 高度时这张卡片最多放几行；0 = 不拆（整张移到下一页）。绝不切断一行。"""
    rows = unit.end - unit.start
    if force:
        low, high = 1, rows - 1
    elif rows < SPLIT_MIN_ROWS:
        return 0
    else:
        low, high = SPLIT_KEEP_ROWS, rows - SPLIT_KEEP_ROWS
    for keep in range(high, low - 1, -1):
        if measure.piece(unit.card.key, unit.start, unit.start + keep, unit.cont) <= room:
            return keep
    return 0


def _pack_column(
    column: GachaColumn,
    units: Sequence[GachaUnit],
    measure: GachaMeasure,
    cap_for: Callable[[int], float],
    max_pages: int,
) -> list[list[GachaUnit]] | None:
    """按栏贪心装页。

    * 剩余内容整栏放得下 → 本页即末页，不留「续见」提示；
    * 否则底部预留「续见第 n 页」提示的高度，逐块放入；放不下的卡片在两行之间拆分
      （≥4 行才拆，每段 ≥2 行），续段换成「（续）」池头放到下一页最前面；
    * 分组标题不落单；续页如果从分组中间开始，先补一个「其他寻访（续）」。
    """
    queue = list(units)
    pages: list[list[GachaUnit]] = []
    divided: set[int] = set()
    gap_between = measure.stack_gap
    while queue:
        if len(pages) >= max_pages:
            return None
        page_index = len(pages)
        cap = cap_for(page_index)
        fixed = measure.heads[(column.index, page_index > 0)]
        page: list[GachaUnit] = []
        lead = queue[0]
        if (page_index and lead.kind in ("card", "note") and lead.section is not None
                and lead.section.spec.divider and id(lead.section) in divided):
            page.append(GachaUnit("divider", section=lead.section, cont=True))
        if fixed + _stack_height(page + queue, measure) <= cap:
            pages.append(page + queue)
            break
        limit = cap - gap_between - measure.hint
        used = fixed + _stack_height(page, measure)
        placed = 0
        while queue:
            unit = queue[0]
            gap = gap_between if page else 0
            need = gap + _unit_height(unit, measure)
            if unit.kind == "divider" and len(queue) > 1:
                need += gap_between + _min_lead_height(queue[1], measure)
            if used + need <= limit:
                page.append(queue.pop(0))
                used += gap + _unit_height(unit, measure)
                placed += 1
                if unit.kind == "divider":
                    divided.add(id(unit.section))
                continue
            if unit.kind == "card":
                keep = _best_split(unit, limit - used - gap, measure)
                if keep:
                    page.append(replace(unit, end=unit.start + keep, open_end=True))
                    queue[0] = replace(unit, start=unit.start + keep, cont=True)
                    placed += 1
            break
        if not placed:                  # 空页也放不下首块：强制在行间拆分，或整块硬放
            unit = queue[0]
            gap = gap_between if page else 0
            keep = _best_split(unit, limit - used - gap, measure, force=True) if unit.kind == "card" else 0
            if keep:
                page.append(replace(unit, end=unit.start + keep, open_end=True))
                queue[0] = replace(unit, start=unit.start + keep, cont=True)
            else:
                page.append(queue.pop(0))
                if unit.kind == "divider":
                    divided.add(id(unit.section))
        pages.append(page)
    return pages


def paginate_gacha(
    columns: Sequence[GachaColumn],
    unit_lists: Sequence[Sequence[GachaUnit]],
    measure: GachaMeasure,
    *,
    max_height: int | None = None,
    safety: float = GACHA_PAGE_SAFETY,
) -> tuple[list[list[list[GachaUnit]]], dict]:
    """返回 ``pages[page][column] = units`` 与分页过程信息（纯函数）。``max_height`` 默认 GACHA_PAGE_MAX_HEIGHT。

    1. 单页放得下（首页开销 + 最高一栏 ≤ 上限 − 余量）→ 1 页；
    2. 否则在统一栏高 L 下逐栏装箱：首页栏高上限 L，续页 L + (首页开销 − 续页开销)，
       每页总高度都约等于「首页开销 + L」；
    3. 先用最宽松的 L 装一次得到最少页数 N，再二分求能装进 N 页的最小 L —— 各页高度均衡；
       其他栏在同一 L 下从第 1 页起填满，内容不够的栏在后续页显示「已展示完毕」。
    """
    if max_height is None:
        max_height = GACHA_PAGE_MAX_HEIGHT
    budget_first = max_height - measure.overhead_first - safety
    budget_cont = max_height - measure.overhead_cont - safety
    delta = measure.overhead_first - measure.overhead_cont
    single = [column_height(units, measure.heads[(index, False)], measure) for index, units in enumerate(unit_lists)]
    info: dict = {
        "single_page_column_heights": [round(value, 1) for value in single],
        "budget_first": round(budget_first, 1),
        "budget_cont": round(budget_cont, 1),
    }
    if max(single) <= budget_first:
        info.update(level=round(max(single), 1), tries=0, column_pages=[1] * len(unit_lists))
        return [[list(units) for units in unit_lists]], info

    def cap_for(level: float) -> Callable[[int], float]:
        return lambda page: min(level + (delta if page else 0), budget_first if page == 0 else budget_cont)

    def try_pack(level: float, max_pages: int):
        packed = [
            _pack_column(column, units, measure, cap_for(level), max_pages)
            for column, units in zip(columns, unit_lists)
        ]
        return None if any(item is None for item in packed) else packed

    best = try_pack(budget_first, 999)
    if best is None:
        raise RuntimeError("抽卡分析分页失败：超过 999 页")
    page_count = max(len(item) for item in best)
    low, high, tries = GACHA_LEVEL_FLOOR, int(budget_first), 1
    while low < high:
        middle = (low + high) // 2
        packed = try_pack(middle, page_count)
        tries += 1
        if packed is None:
            low = middle + 1
        else:
            best, high = packed, middle
    info.update(level=high, tries=tries, column_pages=[len(item) for item in best])
    pages: list[list[list[GachaUnit]]] = []
    for page_index in range(page_count):
        page = []
        for column_pages in best:
            if page_index < len(column_pages):
                units = list(column_pages[page_index])
                if page_index + 1 < len(column_pages):
                    text = (f"本池未完 · 续见第 {page_index + 2} 页" if units[-1].open_end
                            else f"本栏续见第 {page_index + 2} 页")
                    units.append(GachaUnit("hint", text=text))
            else:
                units = [GachaUnit("done", text=f"本栏已在第 {len(column_pages)} 页展示完毕")]
            page.append(units)
        pages.append(page)
    return pages, info


# ============================================================ 页面文字

def header_state(view: GachaAnalysis) -> str:
    if getattr(view, "xhh_imported_at", 0) and view.complete:
        return "统计已补齐"
    return "同步正常" if view.complete else "部分数据"


def source_note(view: GachaAnalysis) -> str:
    imported = getattr(view, "xhh_imported_at", 0)
    if imported:
        return f"小黑盒历史统计已补齐 · 导入 {format_timestamp(imported)} · 官方逐抽明细单独保留"
    return "官方接口仅提供近 90 天记录 · 本地同步会持续累积保留"


FREE_NOTE = f"{FREE_LABEL}单列展示，不计入任何保底"


# ============================================================ 小工具

def paid_total(pool: PoolAnalysis) -> int:
    if pool.paid_total or pool.free_pull_count:
        return pool.paid_total
    return pool.total


def six_star_count(pool: PoolAnalysis) -> int:
    return len(pool.six_stars) + sum(len(batch.six_stars) for batch in pool.free_batches)


def _date(timestamp: int, server_id: str) -> str:
    return format_timestamp(timestamp, server_id).split(" ", 1)[0]
