"""资源统计卡的输入。调用方提供目标时段内的奖励明细，所有合计在展示前统一折算。"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from typing import Literal

DIAMOND_PER_PULL = 500
DIAMOND_PER_ORIGINIUM = 75


@dataclass(frozen=True, slots=True, kw_only=True)
class Resources:
    diamond: int = 0
    originium: int = 0
    special_ticket: int = 0
    limited_ticket: int = 0
    standard_ticket: int = 0

    @property
    def limited_pulls_no_ori(self) -> float:
        return self.diamond / DIAMOND_PER_PULL + self.special_ticket + self.limited_ticket

    @property
    def limited_pulls_with_ori(self) -> float:
        equivalent = self.diamond + self.originium * DIAMOND_PER_ORIGINIUM
        return equivalent / DIAMOND_PER_PULL + self.special_ticket + self.limited_ticket

    @property
    def all_pool_pulls_with_ori(self) -> float:
        return self.limited_pulls_with_ori + self.standard_ticket


def total(items: Iterable[Resources], *, cross_pool: bool = False) -> Resources:
    diamond = originium = special = limited = standard = 0
    for item in items:
        diamond += item.diamond
        originium += item.originium
        special += item.special_ticket
        if not cross_pool or (isinstance(item, Reward) and item.for_target_pool):
            limited += item.limited_ticket
        standard += item.standard_ticket
    return Resources(diamond=diamond, originium=originium, special_ticket=special,
                     limited_ticket=limited, standard_ticket=standard)


@dataclass(frozen=True, slots=True, kw_only=True)
class Reward(Resources):
    label: str
    note: str = ""
    source: Literal["akedata", "skland", "official", "estimated"] | None = None
    end_at: str = ""
    estimated: bool = False
    for_target_pool: bool = False


def incremental_reward(label: str, amount: Resources, base: Resources) -> Reward:
    """仅取相邻档位之间的差额，包含通行证箱子的期望收益。"""
    return Reward(
        label=label, estimated=True,
        diamond=amount.diamond - base.diamond,
        originium=amount.originium - base.originium,
        standard_ticket=amount.standard_ticket - base.standard_ticket,
        special_ticket=amount.special_ticket - base.special_ticket,
        limited_ticket=amount.limited_ticket - base.limited_ticket,
    )


def _tier_extra(extras: tuple[Reward, ...], tier: str) -> Reward:
    for extra in extras:
        if extra.label == tier:
            return extra
    raise ValueError(f"缺少{tier}档奖励")


@dataclass(frozen=True, slots=True)
class PeriodicRewards:
    credit_shop_diamond: int = 0
    skland_signin_diamond: int = 0

    def rows(self) -> tuple[Reward, ...]:
        return tuple(Reward(label=label, diamond=amount) for label, amount in (
            ("信用商店", self.credit_shop_diamond), ("森空岛月签", self.skland_signin_diamond),
        ) if amount)


@dataclass(frozen=True, slots=True)
class ExplorationItem:
    label: str
    count: int
    estimate: Resources


@dataclass(frozen=True, slots=True)
class Exploration:
    items: tuple[ExplorationItem, ...]

    @property
    def estimate(self) -> Resources:
        return total(item.estimate for item in self.items)


@dataclass(frozen=True, slots=True, kw_only=True)
class PersonalBudget:
    """余额缺失时只展示剩余收益。两种保底各用自己的垫抽数，缺失或已失效时传 None。"""

    version: str
    nickname: str
    server: str
    uid: str
    target: str
    remaining_guaranteed: tuple[Reward, ...]
    remaining_ongoing_unverified: tuple[Reward, ...] = ()
    stock: Resources | None = None
    stock_source: Literal["official", "manual", "mixed"] | None = None
    small_pity_pulls: int | None = None
    up_pity_pulls: int | None = None
    tier: str = "零氪"
    detail_unavailable: bool = False
    cleared_ongoing: bool = False
    cross_pool: bool = False
    no_active_pool: bool = False
    exploration: Exploration | None = None
    extra_periodic: PeriodicRewards = PeriodicRewards()

    @property
    def ongoing(self) -> tuple[Reward, ...]:
        return () if self.cleared_ongoing else self.remaining_ongoing_unverified

    @property
    def new_pool(self) -> bool:
        return self.cross_pool or self.no_active_pool

    @property
    def projected_range(self) -> tuple[Resources, Resources]:
        guaranteed = (self.stock or Resources(), *self.remaining_guaranteed)
        low = total(guaranteed, cross_pool=self.new_pool)
        high = total((*guaranteed, *self.ongoing), cross_pool=self.new_pool)
        return low, high


@dataclass(frozen=True, slots=True)
class PoolPeriod:
    name: str
    start: date
    end: date
    cumulative: Resources | None = None
    paid_extras: tuple[Reward, ...] = ()

    def for_tier(self, tier: str) -> Resources | None:
        if tier == "零氪" or self.cumulative is None:
            return self.cumulative
        return total((self.cumulative, _tier_extra(self.paid_extras, tier)))


@dataclass(frozen=True, slots=True, kw_only=True)
class VersionResources:
    """各来源互斥，零氪包含源石配给。付费档传入相对零氪的增量。"""

    version: str
    name: str
    start: date
    end: date
    fixed: tuple[Reward, ...]
    activities: tuple[Reward, ...]
    paid_extras: tuple[Reward, ...] = ()
    pools: tuple[PoolPeriod, ...] = ()
    as_of: date | None = None
    extra_periodic: PeriodicRewards = PeriodicRewards()
    tier: str = "零氪"

    @property
    def days(self) -> int:
        return (self.end - self.start).days

    @property
    def baseline(self) -> Resources:
        return total((*self.fixed, *self.activities))

    def for_tier(self, tier: str) -> Resources:
        """每个付费档只叠加自己相对零氪的增量。"""
        if tier == "零氪":
            return self.baseline
        return total((self.baseline, _tier_extra(self.paid_extras, tier)))

    @property
    def tier_extras(self) -> tuple[Reward, ...]:
        """所选档位的独立明细，可与 fixed、activities 直接相加。"""
        if self.tier == "零氪":
            return ()
        small = _tier_extra(self.paid_extras, "小月卡")
        if self.tier == "小月卡":
            return (small,)
        combined = _tier_extra(self.paid_extras, self.tier)
        return small, incremental_reward("协议定制", combined, small)


@dataclass(frozen=True, slots=True)
class ResourceHistory:
    versions: tuple[VersionResources, ...]
    current_version: str = ""
    permanent: Resources | None = None
    tier: str = "零氪"


@dataclass(frozen=True, slots=True)
class PermanentResources:
    period: str
    items: tuple[Reward, ...]
    special_sources: tuple[tuple[str, int], ...] = ()


@dataclass(frozen=True, slots=True)
class UnboundBudget:
    public: VersionResources | None = None
