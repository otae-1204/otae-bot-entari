"""核算全勤周期奖励，通行证箱子按期望值合并后取整。"""
from __future__ import annotations

import re
from collections import Counter
from dataclasses import asdict, dataclass
from datetime import date

from ..rendering.resource_models import PeriodicRewards, Resources, Reward, total
from .models import Release, Table, Tables, dates

PURCHASE_TABLES = ("BattlePassConst", "CashShopGoodsTable")
PASS_TABLES = (
    *PURCHASE_TABLES,
    "BattlePassSeasonTable", "BattlePassLevelTable", "BattlePassTaskTable",
    "BattlePassTrackTable", "DailyActivationRewardTable",
    "ShopMonthlyPassRewardTable",
)
SIGN_IN = {4: 80, 12: 80, 20: 100}
DIAMOND = "item_diamond"
ORIGINIUM = "item_originium_recharge"


def reward(label: str, amount: Resources, **options) -> Reward:
    return Reward(label=label, **asdict(amount), **options)


def bundles(row: dict) -> Counter[str]:
    items = Counter()
    for item in row.get("itemBundles") or ():
        items[item["id"]] += item["count"]
    return items


def resources(items: Counter[str]) -> Resources:
    return Resources(
        diamond=items[DIAMOND], originium=items[ORIGINIUM],
        special_ticket=items["item_ticketgacha_special_single"],
        limited_ticket=sum(n for k, n in items.items() if k.startswith(
            ("ticketgacha_special_single_lt_", "ticketgacha_joint_single_lt_")
        )),
        standard_ticket=items["item_ticketgacha_standard_single"] + 10 * items["item_ticketgacha_beginner_ten"],
    )


def pass_purchase_reward_id(config: Tables) -> str:
    goods = config["BattlePassConst"]["buyPayTrackCashGoodsId"]
    return config["CashShopGoodsTable"][goods]["rewardId"]


def weekly_resets(start: date, end: date, *, launch: bool = False) -> int:
    """按游戏日计，每周一 04:00 刷新，首服开放当周也能领取。"""
    return sum(day.weekday() == 0 for day in dates(start, end)) + int(launch and start < end)


def _box_value(items: Counter[str]) -> int:
    # 中箱 20/15/10、大箱 30/25/20，概率依次为 5%、35%、60%。
    quarters = 0
    for key, count in items.items():
        if re.fullmatch(r"item_case_bp_random_(?:new_)?[23]", key):
            quarters += count * (49 if key.endswith("_2") else 89)
    return round(quarters / 4)


@dataclass(frozen=True, slots=True)
class PassResult:
    amount: Resources
    overflow: int


@dataclass(frozen=True, slots=True)
class PassLevel:
    xp: int
    recurring: bool
    items: dict[str, int]


@dataclass(frozen=True, slots=True)
class PassTrack:
    bonus: int
    levels: tuple[PassLevel, ...]

    def earn(self, xp: int, *, current: int = 0, purchase: int = 0, instant_xp: int = 0) -> PassResult:
        xp = xp * (1000 + self.bonus) // 1000 + instant_xp
        items = Counter()
        overflow = 0
        for index, level in enumerate(self.levels, 1):
            if not level.recurring and index <= current:
                continue
            if xp < level.xp:
                break
            count = 1
            if level.recurring:
                overflow = count = xp // level.xp
            xp -= level.xp * count
            for item, qty in level.items.items():
                items[item] += qty * count
        items[DIAMOND] += _box_value(items)
        items[ORIGINIUM] -= purchase
        return PassResult(resources(items), overflow)


def pass_track(config: Tables, rewards: Table, season: str, *, paid: bool) -> PassTrack:
    group = config["BattlePassSeasonTable"][season]["levelGroupId"]
    levels = config["BattlePassLevelTable"][group]["levelInfos"].values()
    tracks = ("free", "originium", "pay") if paid else ("free", "originium")
    bonus = sum(config["BattlePassTrackTable"]["bp_track_" + track]["bpExpUpRatio"] for track in tracks)
    result = []
    for level in sorted(levels, key=lambda row: row["level"]):
        items = Counter()
        for track in tracks:
            if rid := level[track + "RewardId"]:
                items.update(bundles(rewards[rid]))
        result.append(PassLevel(level["levelExp"], level["isRecurring"], dict(items)))
    return PassTrack(bonus, tuple(result))


def task_groups(config: Tables, season: str) -> dict[str, int]:
    xp = Counter()
    for key, row in config["BattlePassTaskTable"].items():
        if key.startswith(season + "_") and "catchup" not in row["groupId"]:
            xp[row["groupId"]] += row["addexp"]
    return dict(xp)


def pass_rewards(config: Tables, rewards: Table, season: str, days: int,
                 daily_xp: int, *, paid: bool = False, elapsed: int | None = None) -> PassResult:
    # 单池截止时，未指定开放时间的周期任务按已过天数估计进度。
    done = days if elapsed is None else elapsed
    xp = sum(task_groups(config, season).values()) * done // days + daily_xp * done
    track = pass_track(config, rewards, season, paid=paid)
    const = config["BattlePassConst"]
    # 购买奖励按期发放一次。个人估算直接用当前等级和库存，不再次计入。
    instant = bundles(rewards[pass_purchase_reward_id(config)]) if paid else Counter()
    result = track.earn(xp, purchase=const["buyOriginiumTrackMoneyCnt"], instant_xp=instant[const["bpExpItem"]])
    if paid:
        return PassResult(total((result.amount, resources(instant))), result.overflow)
    return result


def fixed_rewards(release: Release, config: Tables, rewards: Table, season: str,
                  *, until: date | None = None) -> tuple[tuple[Reward, ...], tuple[Reward, ...]]:
    end = until or release.end
    days = (end - release.start).days
    weeks = weekly_resets(release.start, end, launch=release.version == "1.0")
    daily = Counter()
    for row in config["DailyActivationRewardTable"].values():
        daily.update(bundles(rewards[row["rewardId"]]))
    weekly = sum(bundles(rewards[f"reward_weekly_mission_{n}"])[DIAMOND] for n in range(1, 5))
    daily_xp = daily[config["BattlePassConst"]["bpExpItem"]]
    free = pass_rewards(config, rewards, season, release.days, daily_xp, elapsed=days)
    fixed = (
        Reward(label="日常活跃", note=f"{days} 天", diamond=days * daily[DIAMOND], source="akedata"),
        Reward(label="周常事务", note=f"{weeks} 周", diamond=weeks * weekly, source="akedata"),
        reward("协议通行证", free.amount, note=f"溢出 {free.overflow} 级", estimated=True),
        Reward(label="版本问卷", diamond=300),
    )
    if until is not None:
        return fixed, ()
    monthly = config["ShopMonthlyPassRewardTable"]["payshop_giftpack_monthlycard"]
    per_day = sum(monthly[f"rewardCount{i}"] for i in range(1, 4) if monthly.get(f"rewardId{i}") == DIAMOND)
    purchase = bundles(rewards["reward_monthlycard_immediately"])[ORIGINIUM]
    small = Resources(diamond=days * per_day, originium=round(purchase * days / 30))
    paid = pass_rewards(config, rewards, season, days, daily_xp, paid=True).amount
    extra = Resources(
        diamond=paid.diamond - free.amount.diamond,
        originium=paid.originium - free.amount.originium,
        standard_ticket=paid.standard_ticket - free.amount.standard_ticket,
        special_ticket=paid.special_ticket - free.amount.special_ticket,
        limited_ticket=paid.limited_ticket - free.amount.limited_ticket,
    )
    return fixed, (
        reward("小月卡", small, note=f"按 {days} 天折算", estimated=True),
        reward("大小月卡", total((small, extra)), estimated=True),
    )


def periodic_rewards(release: Release, tables: Tables) -> PeriodicRewards:
    credit = max((
        bundles(tables["RewardTable"].get(row["rewardId"], {}))[DIAMOND]
        for row in tables["ShopGoodsTable"].values() if row["shopId"] == "shop_spaceship_1"
    ), default=0)
    signin = sum(SIGN_IN.get(day.day, 0) for day in dates(release.start, release.end))
    return PeriodicRewards(credit * release.days, signin)
