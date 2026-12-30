"""每条通用奖励只归属一次。关卡、签到和限购商品按实际触发次数核算。"""
from __future__ import annotations

import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date, timedelta

from ..rendering.resource_models import Resources, Reward, total
from .checkins import (
    CHECKIN_TABLES,
    FreePass,
    checkin_stages,
    checkin_window,
    free_passes,
)
from .models import Period, Release, Tables
from .periodic import DIAMOND, bundles, pass_purchase_reward_id, resources, reward

VERSION_TABLES = (
    *CHECKIN_TABLES,
    "RewardTable", "ActivityTable", "ActivityConditionalMultiStageTable",
    "CheckInRewardTable", "ShopGoodsTable", "DungeonTable", "PrtsInvestigate",
    "FactoryManualCraftFormulaUnlockTable", "DomainDataTable", "WeekRaidBattlePassTable",
)
DUNGEON_REWARDS = ("firstPassRewardId", "rewardId", "extraRewardId")
EXCLUDED = (
    "originium_recharge_", "hint_purchase_", "seasonal_giftpack_", "newbie_giftpack_",
    "reward_giftpack_", "reward_payshop_", "payshop_", "reward_bp_", "reward_case_bp_",
    "reward_activation_", "reward_weekly_mission", "reward_happy_birthday", "reward_returnback_",
    "reward_ps_plus", "reward_ps_giftpack_", "characterguide_", "reward_characterguide_",
    "reward_recharge", "reward_cash", "reward_monthly", "reward_shop_pay", "reward_first_pay",
    "reward_web_activity_", "reward_activity_skip_", "reward_creditshop_", "reward_prts_research_",
    "reward_activity_reissue_test", "reward_spaceship_taiyuan_", "reward_ticketgacha_standard_",
    "reward_domain_dev_level_", "reward_weekraid_mission_tier_", "reward_domainshop_",
)


def eligible(rid: str) -> bool:
    key = rid.lower()
    return not (
        key.startswith(EXCLUDED) or "overview" in key
        or (key.startswith("reward_mission_") and key.endswith("_new"))
    )


def referenced_rewards(builds: tuple[Tables, ...]) -> set[str]:
    """部分奖励在关卡或商品开放前已经进入表，跨版本预留给专表。"""
    ids = set()
    for tables in builds:
        ids.add(pass_purchase_reward_id(tables))
        for dungeon in tables["DungeonTable"].values():
            ids.update(dungeon.get(field) for field in DUNGEON_REWARDS)
        ids.update(g["rewardId"] for g in tables["ShopGoodsTable"].values())
        for row in tables["CheckInRewardTable"].values():
            ids.update(stage["rewardId"] for stage in row["stageList"])
        for row in tables["ActivityConditionalMultiStageTable"].values():
            ids.update(stage["rewardId"] for stage in row["stageList"].values())
    return {rid for rid in ids if rid}


def _category(rid: str) -> tuple[str, bool, str]:
    if rid.startswith("reward_eco_"):
        return "地图探索", True, ""
    if rid.startswith(("reward_ether_", "reward_stm_")):
        return "地区建设与醚质", True, ""
    if rid.startswith("reward_blackbox_"):
        return "模拟空间", True, ""
    if re.fullmatch(r"reward_mission_c\d+m\d+", rid):
        return "干员剧情与试用", True, ""
    if "chartrial" in rid:
        return "干员剧情与试用", False, ""
    if rid.startswith(("reward_mission_", "reward_world_energy_", "reward_adventure_", "reward_manualCollection_", "reward_dung_train")) or "chartrain" in rid:
        return "任务与教学", True, ""
    if rid.startswith("reward_activity_gacha_beginner_"):
        return "新手寻访（仅新手池）", True, ""
    if rid.startswith(("reward_newplayer_", "reward_activity_level_")):
        return "新手与等阶奖励", True, ""
    if rid.startswith("reward_weekraid_"):
        return "蚀像寻遗", True, ""
    if "takestwo" in rid:
        return "版本活动与玩法", False, "挑战活动"
    if re.match(r"reward_dung\d+_puzzle", rid):
        return "版本活动与玩法", True, "密境行者"
    if rid.startswith(("reward_wonder_construct_stage", "reward_inn_milestone_")):
        return "版本活动与玩法", True, ""
    return "版本活动与玩法", False, ""


def _pool_index(items: Counter[str]) -> int | None:
    for key in items:
        if key.startswith(("ticketgacha_special_single_lt_", "ticketgacha_joint_single_lt_")):
            return int(key.rsplit("_", 1)[1]) - 1
    return None


@dataclass(frozen=True, slots=True)
class Grant:
    reward: Reward
    available: date
    permanent: bool = False
    event: Period | None = None
    free_pass: FreePass | None = None

    def before(self, end: date) -> Resources:
        if self.free_pass is not None:
            return total(self.free_pass.between(self.available, end))
        return self.reward


class Extractor:
    def __init__(self, builds: tuple[Tables, ...]):
        self.reserved = referenced_rewards(builds)
        self.free_passes = free_passes(builds)
        self.permanent_ticket_sources: Counter[str] = Counter()
        self.seen: dict[str, set[str | tuple[str, str]]] = defaultdict(set)

    def new(self, group: str, key: str | tuple[str, str]) -> bool:
        if key in self.seen[group]:
            return False
        self.seen[group].add(key)
        return True

    def extract(self, release: Release, tables: Tables, *, latest: bool, robots: int) -> tuple[Grant, ...]:
        ledger = _VersionLedger(self, release, tables)
        ledger.permanent_and_dungeons(robots)
        ledger.shops()
        ledger.signins(latest)
        ledger.activities()
        ledger.remaining()
        grants = list(ledger.grants())
        for card in self.free_passes.values():
            days = card.between(release.start, release.end)
            if days:
                row = reward("免费月卡", total(days), note=f"全勤 {len(days)} 天", source="akedata")
                grants.append(Grant(row, max(release.start, card.window.start), free_pass=card))
        return tuple(grants)


class _VersionLedger:
    def __init__(self, extractor: Extractor, release: Release, tables: Tables):
        self.extractor = extractor
        self.release = release
        self.tables = tables
        self.rewards = tables["RewardTable"]
        self.groups: dict[tuple[str, date, bool, bool, Period | None], list[Resources]] = defaultdict(list)

    def add(self, label: str, amount: Resources, permanent: bool = False, *,
            available: date | None = None, estimated: bool = False, event: Period | None = None,
            ticket_source: str = "") -> None:
        if amount != Resources():
            key = (label, available or (event or self.release).start, permanent, estimated, event)
            self.groups[key].append(amount)
            if permanent and amount.special_ticket:
                self.extractor.permanent_ticket_sources[ticket_source or label] += amount.special_ticket

    def record(self, rid: str | None) -> None:
        if not rid:
            return
        amount = resources(bundles(self.rewards.get(rid, {})))
        if amount == Resources():
            return
        label, permanent, keyword = _category(rid)
        event = self.release.event(keyword) if keyword else None
        if rid.startswith("reward_wonder_construct_task"):
            event = self.release.event("建设活动")
        if "chartrial" in rid and self.release.pools:
            prefix = "special_" + self.release.version.replace(".", "_") + "_"
            for key, pool in self.tables.get("GachaCharPoolTable", {}).items():
                if key.startswith(prefix) and key.removeprefix(prefix).isdigit() and any(
                    f"_{uid.rsplit('_', 1)[-1]}_" in rid for uid in pool.get("upCharIds") or ()
                ):
                    event = self.pool(int(key.rsplit("_", 1)[-1]) - 1)
                    break
            if event is None:
                event = self.release.pools[0]
        ticket_source = "新手特许赠礼" if rid.startswith("reward_newplayer_mission_reward_") else ""
        self.add(label, amount, permanent, event=event, ticket_source=ticket_source)

    def pool(self, index: int) -> Period:
        if 0 <= index < len(self.release.pools):
            return self.release.pools[index]
        return Period("", self.release.start, self.release.end)

    def grants(self) -> tuple[Grant, ...]:
        return tuple(
            Grant(reward(label, total(amounts), estimated=estimated, source="akedata"), day, permanent, event)
            for (label, day, permanent, estimated, event), amounts in self.groups.items()
        )

    def permanent_and_dungeons(self, robots: int) -> None:
        manual = sum(
            row[f"rewardItemCount{i}"]
            for key, row in self.tables["FactoryManualCraftFormulaUnlockTable"].items()
            if self.extractor.new("manual", key)
            for i in (1, 2, 3) if row.get(f"rewardItemId{i}") == DIAMOND
        )
        self.add("简制手册", Resources(diamond=manual), True)
        research = sum(self.extractor.new("prts", key) for key in self.tables["PrtsInvestigate"])
        self.add("档案调查", Resources(diamond=research * 200), True)
        self.add("地图探索", Resources(diamond=robots * 20), True)

        for domain in self.tables["DomainDataTable"].values():
            for level in domain["domainDevelopmentLevel"]:
                rid = level["rewardId"]
                if rid and self.extractor.new("domain", rid):
                    self.add("地区建设与醚质", resources(bundles(self.rewards[rid])), True)
        for tier in self.tables["WeekRaidBattlePassTable"].values():
            rid = tier["rewardId"]
            if self.extractor.new("raid", rid):
                self.add("蚀像寻遗", resources(bundles(self.rewards[rid])), True)

        for key, dungeon in self.tables["DungeonTable"].items():
            if self.extractor.new("dungeon", key):
                for field in DUNGEON_REWARDS:
                    self.record(dungeon.get(field))

    def shops(self) -> None:
        for key, good in self.tables["ShopGoodsTable"].items():
            shop = good["shopId"]
            if not self.extractor.new("goods", key) or shop in {"shop_spaceship_1", "shop_pay_yellow_1"}:
                continue
            items = bundles(self.rewards.get(good["rewardId"], {}))
            count = good.get("limitCount") or 1
            if shop.startswith("domainshop_"):
                self.add("地区建设与醚质", Resources(standard_ticket=resources(items).standard_ticket * count), True)
            elif shop == "shop_pay_green_1":
                index = _pool_index(items)
                if index is not None:
                    self.add("签到与配额商店", Resources(limited_ticket=resources(items).limited_ticket * count),
                        event=self.pool(index))
            elif shop.startswith(("shop_activity_", "shop_inn_")):
                event = self.release.event("趣味活动" if "card" in shop else "危机合约")
                self.add("活动商店", Resources(diamond=items[DIAMOND] * count), event=event)

    def signins(self, latest: bool) -> None:
        end_id = "activity_checkin_v" + self.release.version.replace(".", "d") + "_end"
        last_signin = self.release.end - timedelta(days=3)
        for key in self.tables["CheckInRewardTable"]:
            if key in self.extractor.free_passes or "returnback" in key or not self.extractor.new("checkin", key):
                continue
            items = Counter()
            for stage in checkin_stages(self.tables, key):
                rid = stage["rewardId"]
                if eligible(rid):
                    items.update(bundles(self.rewards[rid]))
            amount = resources(items)
            index = _pool_index(items)
            if index is not None:
                self.add("签到与配额商店", amount, event=self.pool(index))
            elif key == end_id:
                event = checkin_window(self.tables, key)
                self.add("版本末签到", amount, available=event.start if event else last_signin, event=event)
            elif key == "activity_checkin_1":
                self.add("新手与等阶奖励", amount, True, ticket_source="唤醒签到")
            else:
                self.add("活动签到", amount)
        if latest and end_id not in self.tables["CheckInRewardTable"]:
            self.add("版本末签到", Resources(diamond=500, standard_ticket=2), available=last_signin, estimated=True)

    def activities(self) -> None:
        for key, row in self.tables["ActivityConditionalMultiStageTable"].items():
            for stage_id, stage in row["stageList"].items():
                rid = stage["rewardId"]
                if rid and self.extractor.new("stage", (key, stage_id)) and eligible(rid):
                    keyword = "影拓丰碑" if "high_difficulty" in key else "引入活动"
                    event = self.release.event(keyword)
                    if keyword == "影拓丰碑":
                        event = min((p for p in self.release.events if keyword in p.name),
                                    key=lambda p: (p.end, p.start), default=event)
                    self.add("版本活动与玩法", resources(bundles(self.rewards.get(rid, {}))), event=event)
        for key, row in self.tables["ActivityTable"].items():
            if not self.extractor.new("activity", key) or row.get("panelId") not in {
                "ActivityWEBCommon", "ActivityWEBFool", "ActivityWEBMergeGame",
            }:
                continue
            amount = resources(bundles(self.rewards.get(row.get("rewardId"), {})))
            if amount.diamond:
                events = [event for event in self.release.events if "趣味活动" in event.name]
                event = events[-1] if events else None
                estimate = amount.diamond == 1
                self.add("网页活动", Resources(diamond=300 if estimate else amount.diamond),
                    event=event, estimated=estimate)

    def remaining(self) -> None:
        season_rewards = []
        for rid in self.rewards:
            if self.extractor.new("reward", rid) and rid not in self.extractor.reserved and eligible(rid):
                if rid.startswith("reward_season_tower_achievement_"):
                    season_rewards.append(rid)
                else:
                    self.record(rid)
        seasons = [period for period in self.release.events if period.name == "战争回响赛季"]
        if season_rewards and seasons and len(season_rewards) % len(seasons) == 0:
            for index, rid in enumerate(sorted(season_rewards)):
                season = seasons[index * len(seasons) // len(season_rewards)]
                self.add("版本活动与玩法", resources(bundles(self.rewards[rid])), True, event=season)
        else:
            for rid in season_rewards:
                self.add("版本活动与玩法", resources(bundles(self.rewards[rid])), True)
