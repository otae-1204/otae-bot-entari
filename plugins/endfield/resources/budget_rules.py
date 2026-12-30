"""随公开快照保存当期可领取时间、任务档位和探索换算，不保存用户数据。"""
from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass, field

from ..rendering.resource_models import Resources, VersionResources
from .akedata_extractor import Grant
from .models import Release, Tables
from .periodic import (
    DIAMOND,
    ORIGINIUM,
    PassTrack,
    bundles,
    pass_track,
    resources,
    task_groups,
)

BUDGET_TABLES = ("ActivityWeeklyTaskMileStoneTable", "EtherSubmitInfoTable", "GachaCharPoolTable")


@dataclass(frozen=True, slots=True)
class Milestone:
    score: int
    diamond: int
    xp: int = 0


@dataclass(frozen=True, slots=True)
class BudgetRules:
    release: Release
    grants: tuple[Grant, ...]
    daily: tuple[Milestone, ...]
    weekly: tuple[Milestone, ...]
    free: PassTrack
    paid: PassTrack
    tasks: dict[str, int]
    monthly: int
    monthly_purchase: int
    credit: int
    ether: dict[str, tuple[tuple[int, Resources], ...]]
    chest_count: int
    chest_sum: Resources
    up_ids: dict[str, tuple[str, ...]]
    checkins: dict[str, tuple[Resources, ...]] = field(default_factory=dict)


def checkin_days(release: Release, tables: Tables) -> dict[str, tuple[Resources, ...]]:
    """保留每次签到的奖励，以便在自定义截止日截取可领部分。"""
    end_id = "activity_checkin_v" + release.version.replace(".", "d") + "_end"
    result = {}
    ticket_suffix = "_single_lt_" + release.version.replace(".", "_") + "_"
    for key, entry in tables["CheckInRewardTable"].items():
        stages = sorted(entry["stageList"], key=lambda stage: stage["day"])
        items = [bundles(tables["RewardTable"].get(stage["rewardId"], {})) for stage in stages]
        if key == end_id:
            result["end"] = tuple(map(resources, items))
            continue
        ticket = next((item for row in items for item in row if ticket_suffix in item), "")
        if ticket and ticket.rsplit("_", 1)[-1].isdigit():
            result[ticket.rsplit("_", 1)[-1]] = tuple(map(resources, items))
    if "end" not in result:
        result["end"] = (Resources(standard_ticket=1), Resources(standard_ticket=1), Resources(diamond=500))
    return result


def budget_rules(release: Release, version: VersionResources, grants: tuple[Grant, ...],
                 tables: Tables, season: str) -> BudgetRules:
    rewards = tables["RewardTable"]
    xp_item = tables["BattlePassConst"]["bpExpItem"]

    def threshold(row, key):
        items = bundles(rewards[row["rewardId"]])
        return Milestone(row[key], items[DIAMOND], items[xp_item])

    daily = tuple(threshold(row, "activation") for row in tables["DailyActivationRewardTable"].values())
    weekly = tuple(
        threshold(row, "score") for group in tables["ActivityWeeklyTaskMileStoneTable"].values()
        for row in group["mileStones"].values() if row["rewardId"].startswith("reward_weekly_mission_")
    )
    if not weekly:
        # 档位表不可用时仍能统计未来完整周，不猜本周进度。
        weekly = (Milestone(0, sum(bundles(rewards[f"reward_weekly_mission_{i}"])[DIAMOND]
                                   for i in range(1, 5))),)
    costs = Counter()
    ether = defaultdict(list)
    for row in sorted(tables["EtherSubmitInfoTable"].values(), key=lambda r: r["level"]):
        region = row["domainId"]
        costs[region] += row["count"]
        ether[region].append((costs[region], resources(bundles(rewards[row["rewardID"]]))))
    # 森空岛仅给出未开箱总量，按客户端有奖励的储藏箱加权估计。
    chest_count = 0
    chest_sum = Counter()
    for rid, row in rewards.items():
        if rid.startswith("reward_eco_"):
            items = bundles(row)
            if items[DIAMOND] in {15, 30, 60, 100, 150} or items[ORIGINIUM]:
                chest_count += 1
                chest_sum.update(items)
    return BudgetRules(
        release, tuple(sorted(grants, key=lambda g: (g.available, g.reward.label, g.event.name if g.event else ""))),
        daily, weekly,
        pass_track(tables, rewards, season, paid=False),
        pass_track(tables, rewards, season, paid=True),
        task_groups(tables, season),
        version.paid_extras[0].diamond // release.days,
        bundles(rewards["reward_monthlycard_immediately"])[ORIGINIUM],
        version.extra_periodic.credit_shop_diamond // release.days,
        {key: tuple(values) for key, values in ether.items()}, chest_count, resources(chest_sum),
        {key: tuple(row["upCharIds"]) for key, row in tables["GachaCharPoolTable"].items()
         if row.get("type") == 0 and row.get("upCharIds")},
        checkin_days(release, tables),
    )
