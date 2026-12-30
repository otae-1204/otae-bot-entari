"""公开资源统计的核算口径、命令和离线回退。"""
from __future__ import annotations

import asyncio
import json
import time
from dataclasses import replace
from datetime import date, datetime, timedelta
from unittest.mock import patch

import pytest

from plugins.endfield.announcements.models import BEIJING
from plugins.endfield.announcements.source import parse_article
from plugins.endfield.catalog.commands import parse_command, usage_subcommand_labels
from plugins.endfield.rendering.resource_models import PeriodicRewards, Resources, total
from plugins.endfield.resources.akedata_extractor import VERSION_TABLES
from plugins.endfield.resources.budget import event_rewards, resolve_goal
from plugins.endfield.resources.budget_options import BudgetOptions
from plugins.endfield.resources.budget_rules import BUDGET_TABLES
from plugins.endfield.resources.bulletin_extractor import releases
from plugins.endfield.resources.cache import Snapshot, save_snapshot
from plugins.endfield.resources.calculator import (
    UnknownVersion,
    calculate,
    calculate_with_rules,
    select_view,
)
from plugins.endfield.resources.models import Mail, Period, Release
from plugins.endfield.resources.oem_client import robot_deltas
from plugins.endfield.resources.service import ResourceService


def bundle(**items):
    return {"itemBundles": [{"id": key, "count": count} for key, count in items.items()]}


def build():
    """将相同种类的奖励合并为一条，保留实际的触发次数、限购及等级门槛。"""
    tables = {key: {} for key in VERSION_TABLES}
    rewards = tables["RewardTable"]
    rewards.update({
        "reward_activation_1": bundle(item_diamond=200, item_cbp_exp=2000),
        "reward_monthlycard_immediately": bundle(item_originium_recharge=12),
        "reward_bp_free": bundle(item_diamond=600, item_case_bp_random_2=26, item_ticketgacha_standard_single=2),
        "reward_bp_ori": bundle(item_originium_recharge=32, item_ticketgacha_standard_single=4),
        "reward_bp_pay": bundle(item_originium_recharge=20, item_cbp_exp=12500),
        "reward_bp_level_pay": bundle(item_originium_recharge=16),
        "reward_bp_medium": bundle(item_case_bp_random_new_2=1),
        "reward_bp_large": bundle(item_case_bp_random_new_3=1),
    })
    for index, count in enumerate((100, 100, 150, 150), 1):
        rewards[f"reward_weekly_mission_{index}"] = bundle(item_diamond=count)
    tables.update({
        "DailyActivationRewardTable": {"1": {"rewardId": "reward_activation_1"}},
        "ShopMonthlyPassRewardTable": {"payshop_giftpack_monthlycard": {
            "rewardId1": "item_diamond", "rewardCount1": 200,
        }},
        "BattlePassConst": {
            "bpExpItem": "item_cbp_exp", "buyOriginiumTrackMoneyCnt": 29,
            "buyPayTrackCashGoodsId": "bp_pay_track",
        },
        "CashShopGoodsTable": {"bp_pay_track": {"rewardId": "reward_bp_pay"}},
        "BattlePassSeasonTable": {"bp_01": {"levelGroupId": "regular"}},
        "BattlePassLevelTable": {"regular": {"levelInfos": {
            "60": {"level": 60, "levelExp": 157900, "isRecurring": False,
                   "freeRewardId": "reward_bp_free", "originiumRewardId": "reward_bp_ori",
                   "payRewardId": "reward_bp_level_pay"},
            "61": {"level": 61, "levelExp": 6500, "isRecurring": True,
                   "freeRewardId": "", "originiumRewardId": "reward_bp_medium",
                   "payRewardId": "reward_bp_large"},
        }}},
        "BattlePassTrackTable": {
            "bp_track_" + key: {"bpExpUpRatio": ratio}
            for key, ratio in (("free", 0), ("originium", 30), ("pay", 30))
        },
        "BattlePassTaskTable": {
            "bp_01_normal": {"groupId": "normal", "addexp": 174250},
            "bp_01_catchup": {"groupId": "bp_catchup", "addexp": 50000},
        },
    })
    return tables


def current_period():
    start, end = date(2026, 11, 25), date(2027, 1, 7)
    return Release(
        "1.7", "穿越甚大蘑境与你相逢", start, end,
        (Period("锻砧、行囊与蜜糖", start, date(2026, 12, 23)),),
        (Mail("维护补偿", 900, start), Mail("修复补偿", 900, start),
         Mail("版本导览", 1000, start), Mail("制作组谢礼", 3000, date(2026, 12, 12))), (),
    )


def test_current_version_separates_repeatable_rewards_pass_tiers_and_ticket_types():
    tables = build()
    tables["RewardTable"].update({
        "reward_eco_map": bundle(item_diamond=1640, item_originium_recharge=3),
        "reward_domain_dev_level_2_31": bundle(item_diamond=600, item_ticketgacha_standard_single=3),
        "reward_domain_dev_level_3_2": bundle(item_diamond=200, item_ticketgacha_standard_single=1),
        "reward_ether_wuling": bundle(item_originium_recharge=6),
        "reward_blackbox": bundle(item_diamond=25),
        "reward_blackbox_extra": bundle(item_diamond=15),
        "reward_mission_side": bundle(item_diamond=425),
        "reward_world_energy_point": bundle(item_diamond=25),
        "reward_dung_chartrain": bundle(item_diamond=40),
        "reward_mission_c40m3": bundle(item_diamond=600),
        "reward_activity_dung_chartrial": bundle(item_diamond=100),
        "reward_activity_guide": bundle(item_diamond=1200),
        "reward_activity_guide_overview": bundle(item_diamond=1200),
        "reward_activity_misc": bundle(item_diamond=4600),
        "reward_activity_card": bundle(item_diamond=100),
        "reward_checkin": bundle(ticketgacha_special_single_lt_1_7_1=5),
        "reward_payshop_pool": bundle(ticketgacha_special_single_lt_1_7_1=1),
        "reward_domainshop": bundle(item_ticketgacha_standard_single=1),
        "reward_creditshop": bundle(item_diamond=25),
        "reward_web_activity_test": bundle(item_diamond=1),
        "reward_giftpack_1": bundle(item_ticketgacha_special_single=10),
        "reward_activity_reissue_test": bundle(ticketgacha_special_single_lt_1_0_1=1),
    })
    tables["DomainDataTable"]["domain_2"] = {
        "domainDevelopmentLevel": [{"rewardId": "reward_domain_dev_level_2_31"}],
    }
    for i in range(5):
        tables["DungeonTable"][str(i)] = {
            "firstPassRewardId": "reward_blackbox",
            "extraRewardId": "reward_blackbox_extra" if i < 4 else "",
        }
    tables["ShopGoodsTable"] = {
        shop: {"shopId": shop, "rewardId": rid, "limitCount": count}
        for shop, rid, count in (
            ("shop_activity_card", "reward_activity_card", 10),
            ("shop_pay_green_1", "reward_payshop_pool", 5),
            ("shop_pay_yellow_1", "reward_payshop_pool", 0),
            ("domainshop_page_com_map02", "reward_domainshop", 0),
            ("shop_spaceship_1", "reward_creditshop", 1),
        )
    }
    tables["PrtsInvestigate"]["entry"] = {}
    tables["FactoryManualCraftFormulaUnlockTable"]["recipe"] = {"rewardItemId1": "item_diamond", "rewardItemCount1": 305}
    tables["ActivityConditionalMultiStageTable"]["guide"] = {"stageList": {"stage": {"rewardId": "reward_activity_guide"}}}
    tables["ActivityTable"]["web"] = {"panelId": "ActivityWEBCommon", "rewardId": "reward_web_activity_test"}
    tables["CheckInRewardTable"]["pool"] = {"stageList": [{"rewardId": "reward_checkin"}]}

    period = current_period()
    history = calculate((period,), (tables,), {})
    view, = history.versions
    assert view.baseline == Resources(diamond=30534, originium=12, limited_ticket=10, standard_ticket=12)
    assert view.extra_periodic == PeriodicRewards(1075, 340)
    assert [(row.diamond, row.originium) for row in view.paid_extras] == [(8600, 17), (9094, 53)]
    assert history.permanent.originium == 9
    assert history.permanent.limited_ticket == 0
    assert view.pools[0].cumulative.standard_ticket == 10
    assert {row.label for row in view.activities if row.estimated} == {"版本末签到", "网页活动"}

    # 热更新使用实际签到奖励，不能同时再发一次预估奖励。
    tables["RewardTable"]["reward_checkin_end"] = bundle(item_diamond=600, item_ticketgacha_standard_single=3)
    tables["CheckInRewardTable"]["activity_checkin_v1d7_end"] = {"stageList": [{"rewardId": "reward_checkin_end"}]}
    updated, = calculate((period,), (tables,), {}).versions
    assert updated.baseline == replace(view.baseline, diamond=30634, standard_ticket=13)
    assert updated.pools == view.pools
    assert not any(row.estimated and row.label == "版本末签到" for row in updated.activities)


def test_history_counts_each_unlock_once_in_its_release_even_when_preloaded():
    periods, builds = [], []
    start = date(2026, 1, 22)
    # 分项按各版本的地图、醚质、任务归属。通行证源石必须在每期独立扣费。
    for i, (days, world, ether, missions) in enumerate((
        (49, 29, 60, 70), (36, 2, 3, 18), (49, 5, 12, 22), (41, 2, 6, 0),
        (48, 3, 9, 19), (43, 2, 3, 0), (41, 3, 9, 16), (43, 3, 6, 0),
    )):
        end = start + timedelta(days=days)
        periods.append(Release(f"1.{i}", "测试", start, end, (), (), ()))
        start = end
        tables = build()
        if builds:
            tables["RewardTable"].update(builds[-1]["RewardTable"])
        tables["RewardTable"].update({
            f"reward_eco_{i}": bundle(item_originium_recharge=world),
            f"reward_ether_{i}": bundle(item_originium_recharge=ether),
            f"reward_mission_{i}": bundle(item_originium_recharge=missions),
            f"reward_mission_{i}_new": bundle(item_originium_recharge=missions),
            "preloaded": bundle(item_diamond=15),
        })
        if i >= 2:
            tables["DungeonTable"]["new_room"] = {"firstPassRewardId": "preloaded"}
        builds.append(tables)
    config = builds[-1]
    config["BattlePassSeasonTable"] = {f"bp_{n:02}": {"levelGroupId": "regular"} for n in range(1, 9)}
    config["BattlePassTaskTable"] = {f"bp_{n:02}_task": {"groupId": "normal", "addexp": 170000} for n in range(1, 9)}
    history = calculate(tuple(periods), tuple(builds), {})
    assert [v.baseline.originium for v in history.versions] == [162, 26, 42, 11, 34, 8, 31, 12]
    assert total(v.baseline for v in history.versions).originium == 326
    assert [total(v.activities).diamond for v in history.versions] == [0, 0, 15, 0, 0, 0, 0, 500]
    assert [next(r.diamond for r in v.fixed if r.label == "周常事务") for v in history.versions] == [
        4000, 2500, 3500, 3000, 3500, 3000, 3000, 3000,
    ]
    assert robot_deltas(("1.5", "1.6", "1.7"), {"1.5": "a", "1.6": "b", "1.7": "c"},
                        {"a": 85, "b": 91, "c": 91}) == {"1.6": 6, "1.7": 0}


def test_bulletin_attribution_prefers_release_notes_and_uses_gift_distribution_date():
    def article(cid, title, body):
        return parse_article({"code": 0, "data": {
            "cid": cid, "title": title, "data": body,
            "displayTime": datetime(2026, 3, 9, tzinfo=BEIJING).timestamp(),
        }})

    launch, upcoming = releases(("1.0", "1.1"), [
        article("a", "「新章」版本更新说明", """
            <p>更新维护时间 2026/03/12 06:00</p><p>更新维护补偿内容：【嵌晶玉】×900</p>
            <p>「新旅程」特许寻访</p><p>· 开放时间：版本更新后 - 2026/04/02 11:59</p>
            <p>· 活动时间：2026/04/17 04:00</p>
            <p>「密境行者」空间组更新</p><p>· 更新时间：2026/04/09 12:00</p>"""),
        article("b", "「新章」版本更新预告", "更新维护补偿内容：嵌晶玉×500"),
        article("c", "「新章」新版本导览", "浏览即可领取【嵌晶玉】×1000"),
        article("d", "管理员谢礼", "谢礼内容：总计【嵌晶玉】×3000 · 发放时间：2026/03/14 12:00"),
        article("e", "「新章」抽奖", "浏览即可领取【嵌晶玉】×2000"),
    ])
    assert launch.end == upcoming.start == date(2026, 3, 12)
    assert not launch.mail
    assert upcoming.end == date(2026, 4, 17)
    assert upcoming.pools == (Period("新旅程", upcoming.start, date(2026, 4, 2)),)
    assert sorted(row.diamond for row in upcoming.mail) == [900, 1000, 3000]
    tables = build()
    without, = calculate((upcoming,), (tables,), {}).versions
    tables["RewardTable"]["reward_dung02_puzzle19"] = bundle(item_diamond=200)
    tables["DungeonTable"]["puzzle"] = {"firstPassRewardId": "reward_dung02_puzzle19"}
    with_puzzle, = calculate((upcoming,), (tables,), {}).versions
    assert with_puzzle.baseline.diamond == without.baseline.diamond + 200
    assert with_puzzle.pools == without.pools


def test_public_queries_share_one_refresh_and_isolate_optional_rewards(tmp_path):
    tables = build()
    tables["RewardTable"]["reward_creditshop_diamond"] = bundle(item_diamond=25)
    tables["ShopGoodsTable"]["credit"] = {
        "shopId": "shop_spaceship_1", "rewardId": "reward_creditshop_diamond", "limitCount": 1,
    }
    history = calculate((current_period(),), (tables,), {})
    path = tmp_path / "resources.json"
    snapshot = Snapshot("release", time.time(), history, {})
    for alias in ("版本资源", "版本玉", "资源统计", "resources"):
        assert usage_subcommand_labels()[alias] == "版本资源"
        assert parse_command(alias).action == "resources"
    assert parse_command("版本资源 1.7 --含其他").error
    assert parse_command("版本资源 1.7 1.6").error
    assert parse_command("资源流水").action == "currency_log"

    async def query(service, text):
        cmd = parse_command(text)
        return await service.query(cmd.query, cmd.args, tier=cmd.resource_tier)

    async def exercise():
        with patch("plugins.endfield.resources.service.refresh_snapshot", return_value=snapshot) as refresh:
            service = ResourceService(path)
            first, second = await asyncio.gather(
                query(service, "资源统计 1.7 --含月签"), query(service, "resources ALL --含额外")
            )
            assert first.extra_periodic == PeriodicRewards(0, 340)
            assert second.versions[0].extra_periodic == PeriodicRewards(1075, 340)
            credit = await query(service, "版本玉 --含信用")
            assert credit.extra_periodic == PeriodicRewards(1075, 0)
            assert first.baseline == second.versions[0].baseline == credit.baseline
            assert (await query(ResourceService(path), "版本玉")).extra_periodic == PeriodicRewards()
            original = await query(service, "版本资源 全部")
            combined, monthly = await asyncio.gather(
                query(service, "版本资源 全部 大小月卡"), query(service, "版本玉 --含信用 1.7 小月卡"),
            )
            assert combined.tier == "大小月卡"
            assert combined.permanent == history.permanent
            assert combined.versions[0].for_tier(combined.tier) == total((first.baseline, first.paid_extras[1]))
            assert combined.versions[0].extra_periodic == PeriodicRewards()
            assert monthly.tier == "小月卡" and monthly.extra_periodic == PeriodicRewards(1075, 0)
            assert monthly.for_tier(monthly.tier) == total((first.baseline, first.paid_extras[0]))
            assert original.tier == "零氪"
            assert await query(service, "版本资源 全部") == original
            refresh.assert_awaited_once()
        with pytest.raises(UnknownVersion):
            await query(service, "版本资源 9.8")
        save_snapshot(path, replace(snapshot, checked_at=0))
        with patch("plugins.endfield.resources.service.refresh_snapshot", side_effect=TimeoutError) as offline:
            service = ResourceService(path)
            assert await service.history() == history
            await asyncio.sleep(0)
            assert await service.history() == history
            offline.assert_awaited_once()
            await service.close()

    asyncio.run(exercise())
    assert select_view(history, "", date(2026, 12, 3), credit=False, signin=False).as_of == date(2026, 12, 3)

def test_permanent_breakdown_counts_only_once_and_upgrades_summary_cache(tmp_path):
    first = Release("1.0", "首期", date(2026, 1, 22), date(2026, 3, 12), (), (), ())
    second = Release("1.1", "次期", first.end, date(2026, 4, 17), (), (), ())
    old, new = build(), build()
    for tables in (old, new):
        tables["RewardTable"].update({
            "reward_newplayer_checkin_1": bundle(item_ticketgacha_special_single=2),
            "reward_activity_gacha_beginner_1": bundle(item_ticketgacha_beginner_ten=1),
            "reward_mission_c1m1": bundle(item_diamond=600),
            "reward_activity_dung_trial_chartrial": bundle(item_diamond=100),
            "reward_activity_bonus": bundle(item_diamond=800),
        })
        tables["CheckInRewardTable"]["activity_checkin_1"] = {"stageList": [{"rewardId": "reward_newplayer_checkin_1"}]}
    new["BattlePassSeasonTable"]["bp_02"] = {"levelGroupId": "regular"}
    new["RewardTable"].update({
        "reward_newplayer_mission_reward_1": bundle(item_ticketgacha_special_single=3),
        "reward_mission_c2m2": bundle(item_diamond=100),
    })
    history, rules, details = calculate_with_rules((first, second), (old, new), {})
    path = tmp_path / "resources.json"
    legacy = Snapshot("old", time.time(), history, {})
    save_snapshot(path, legacy)

    async def exercise():
        service = ResourceService(path)
        query = parse_command("版本资源 常驻")
        assert query.action == "resources" and query.query == "常驻"
        updated = Snapshot("new", time.time(), history, {}, rules, details)
        with patch("plugins.endfield.resources.service.refresh_snapshot", return_value=updated) as refresh:
            assert (await service.query("全部", ())).permanent == history.permanent
            refresh.assert_not_awaited()
            first_view, other = await asyncio.gather(
                service.query(query.query, query.args), service.query("常驻", ("--含额外",))
            )
            assert first_view == other == await ResourceService(path).query("常驻", ())
            refresh.assert_awaited_once()
        return first_view

    view = asyncio.run(exercise())
    assert view.period == "1.0～1.1"
    assert total(view.items) == history.permanent == Resources(diamond=700, special_ticket=5, standard_ticket=10)
    assert dict(view.special_sources) == {"唤醒签到": 2, "新手特许赠礼": 3}
    assert {r.label: r.standard_ticket for r in view.items if r.standard_ticket} == {"新手寻访（仅新手池）": 10}


def test_paid_pass_uses_each_seasons_shop_reward_only_on_public_paid_tier():
    old, new = build(), build()
    old["BattlePassConst"]["buyPayTrackCashGoodsId"] = "old_pass"
    old["CashShopGoodsTable"] = {"old_pass": {"rewardId": "instant_purchase"}}
    old["RewardTable"]["instant_purchase"] = bundle(item_originium_recharge=7)
    new["BattlePassSeasonTable"]["bp_02"] = {"levelGroupId": "regular"}
    new["BattlePassTaskTable"]["bp_02_normal"] = {"groupId": "normal", "addexp": 174250}
    previous = replace(current_period(), version="1.6")
    history = calculate((previous, current_period()), (old, new), {})
    first, second = history.versions
    assert first.baseline.originium == second.baseline.originium == 3
    assert first.paid_extras[0] == second.paid_extras[0]
    # 两期等级奖励相同，商品立得源石和经验分别按当期商品核算。
    assert first.paid_extras[1].originium - first.paid_extras[0].originium == 16 + 7
    assert second.paid_extras[1].originium - second.paid_extras[0].originium == 16 + 20
    assert second.paid_extras[1].diamond - first.paid_extras[1].diamond == 68
    assert history.permanent == Resources()


def test_old_paid_tier_is_recalculated_before_first_reply_even_with_recent_cache(tmp_path):
    path = tmp_path / "resources.json"
    history = calculate((current_period(),), (build(),), {})
    version, = history.versions
    small, paid = version.paid_extras
    old = replace(version, paid_extras=(small, replace(paid, originium=33, diamond=9026)))
    current = Snapshot("same-upstream", time.time(), history, {})
    save_snapshot(path, replace(current, history=replace(history, versions=(old,))))
    # 旧格式没有核算版本号，上游构建号和时间仍与新快照相同。
    payload = json.loads(path.read_text(encoding="utf-8"))
    path.write_text(json.dumps({"snapshot": payload["snapshot"]}), encoding="utf-8")

    async def exercise():
        with patch("plugins.endfield.resources.service.refresh_snapshot", return_value=current) as refresh:
            service = ResourceService(path)
            assert (await service.query("1.7", ())).paid_extras == (small, paid)
            assert (await ResourceService(path).query("1.7", ())).paid_extras == (small, paid)
            refresh.assert_awaited_once_with(None)

    asyncio.run(exercise())

def test_public_tier_selection_keeps_periodic_flags_separate():
    for text, version, tier, flags in (
        ("版本资源 全部 大小月卡", "全部", "大小月卡", ()),
        ("资源统计 历史 --含额外 小月卡", "历史", "小月卡", ("--含额外",)),
        ("resources ALL 零氪", "all", "零氪", ()),
        ("版本玉 小月卡", "", "小月卡", ()),
        ("版本资源 1.7", "1.7", "零氪", ()),
        ("版本资源 大小月卡 1.7 --含月签", "1.7", "大小月卡", ("--含月签",)),
    ):
        cmd = parse_command(text)
        assert (cmd.action, cmd.query, cmd.resource_tier, cmd.args) == ("resources", version, tier, flags)
    for params in ("全部 小月卡 大小月卡", "1.7 1.6 零氪", "全部 大月卡", "零氪 零氪"):
        assert parse_command("版本资源 " + params).error
    assert "不区分" in parse_command("版本资源 常驻 大小月卡").error


def test_selected_tier_reconciles_detail_and_recomputes_each_pool_at_its_cutoff(tmp_path):
    period = current_period()
    cutoff = period.start + timedelta(days=14)
    period = replace(period, pools=(Period("首期", period.start, cutoff), Period("末期", cutoff, period.end)))
    history = calculate((period,), (build(),), {})
    path = tmp_path / "resources.json"
    save_snapshot(path, Snapshot("sample", time.time(), history, {}))

    async def query():
        service = ResourceService(path)
        return await asyncio.gather(*(
            service.query(period.version, (), tier=tier) for tier in ("大小月卡", "小月卡", "零氪")
        ))

    paid, monthly, free = asyncio.run(query())
    assert free.tier_extras == ()
    assert [item.label for item in monthly.tier_extras] == ["小月卡"]
    assert [(item.label, item.diamond, item.originium) for item in paid.tier_extras] == [
        ("小月卡", 8600, 17), ("协议定制", 494, 36),
    ]
    for row in (free, monthly, paid):
        assert row.baseline == free.baseline
        assert row.paid_extras == free.paid_extras
        selected = row.for_tier(row.tier)
        assert total((*row.fixed, *row.tier_extras, *row.activities)) == selected
        assert row.pools[-1].cumulative == selected
    # 首池只开 14 天，测试通行证还未达到领奖等级，购买立得 20 颗源石已可用。
    first = free.pools[0].cumulative
    assert monthly.pools[0].cumulative == total((first, Resources(diamond=2800, originium=6)))
    assert paid.pools[0].cumulative == total((first, Resources(diamond=2800, originium=26)))


def add_free_pass(tables, key, start, end, *, stages, limit, daily=200):
    tables["ActivityTable"][key] = {"panelId": "ActivityFreeMonthlyPass", "timeId": "time_gift"}
    tables["TimeRangeTable"]["time_gift"] = {
        "timeRangeList": [{"openTime": start, "closeTime": end}] * 3,
    }
    tables["CheckInInfoTable"][key] = {"maxRewardCnt": limit}
    tables["CheckInRewardTable"][key] = {
        "stageList": [{"day": day, "rewardId": f"gift_{day}"} for day in range(1, stages + 1)],
    }
    for day in range(1, stages + 1):
        tables["RewardTable"][f"gift_{day}"] = bundle(item_diamond=daily)


def test_free_pass_uses_claim_limit_and_legacy_time_key_without_changing_paid_rewards():
    period = Release("1.2", "春晓时", date(2026, 4, 17), date(2026, 6, 5), (), (), ())
    tables = build()
    before, = calculate((period,), (tables,), {}).versions
    key = "activity_pristine_access_v1d2"
    add_free_pass(tables, key, "2026/4/17 7:00:00", "2026/5/18 4:00:00", stages=32, limit=30)
    # 早期 ActivityTable 只提供说明 ID，关联时间表时需沿用活动名。
    tables["ActivityTable"][key].pop("timeId")
    tables["ActivityTable"][key]["instructionId"] = "instru_gift"
    after, = calculate((period,), (tables,), {}).versions
    assert after.baseline == replace(before.baseline, diamond=before.baseline.diamond + 6000)
    assert after.paid_extras == before.paid_extras
    assert next(row for row in after.activities if row.label == "免费月卡").diamond == 6000


@pytest.mark.parametrize("retain", [False, True])
def test_anniversary_pass_splits_at_reset_and_survives_a_removed_or_repeated_table_entry(retain):
    first = current_period()
    next_period = Release("2.0", "苍白的终结者", first.end, date(2027, 2, 18), (), (), ())
    current, following = build(), build()
    following["BattlePassSeasonTable"]["bp_02"] = {"levelGroupId": "regular"}
    following["BattlePassTaskTable"]["bp_02_normal"] = {"groupId": "normal", "addexp": 174250}
    current["CheckInRewardTable"]["activity_checkin_v1d7_end"] = {
        "stageList": [{"day": 1, "rewardId": "reward_checkin_end"}],
    }
    current["RewardTable"]["reward_checkin_end"] = bundle(item_diamond=500, item_ticketgacha_standard_single=2)
    baseline = calculate((first, next_period), (current, following), {})
    for tables in (current, following) if retain else (current,):
        add_free_pass(tables, "anniversary", "2026/12/27 4:00:00", "2027/2/1 4:00:00", stages=36, limit=30)
    today = calculate((first,), (current,), {})
    full = calculate((first, next_period), (current, following), {})
    assert today.versions[0].baseline == full.versions[0].baseline
    assert full.versions[0].pools == baseline.versions[0].pools
    assert [row.baseline.diamond - old.baseline.diamond
            for row, old in zip(full.versions, baseline.versions, strict=True)] == [2200, 3800]
    assert today.permanent == full.permanent == baseline.permanent


def test_nonstandard_free_pass_follows_its_stages_and_mid_event_pool_cutoff():
    release = current_period()
    tables = build()
    before, = calculate((release,), (tables,), {}).versions
    add_free_pass(tables, "special", "2026/12/21 04:00:00", "2026/12/30 04:00:00", stages=9, limit=3, daily=100)
    tables["RewardTable"]["gift_3"] = bundle(item_diamond=500)
    tables["CheckInRewardTable"]["special"]["stageList"].reverse()
    after, = calculate((release,), (tables,), {}).versions
    assert after.baseline.diamond - before.baseline.diamond == 700
    assert after.pools[0].cumulative.diamond - before.pools[0].cumulative.diamond == 200


def test_preview_combined_reservation_and_browsing_total_belongs_to_named_release():
    def article(cid, title, body):
        return parse_article({"code": 0, "data": {
            "cid": cid, "title": title, "data": body,
            "displayTime": datetime(2026, 12, 29, tzinfo=BEIJING).timestamp(),
        }})

    names = ("一", "二", "三", "四", "五", "丹青渡", "穿越甚大蘑境与你相逢")
    starts = ("03/12", "04/17", "06/05", "07/16", "09/02", "10/15", "11/25")
    versions = tuple(f"1.{i}" for i in range(8))
    updates = [
        article(str(i), f"「{name}」版本更新说明", f"更新维护时间 2026/{day} 06:00")
        for i, (name, day) in enumerate(zip(names, starts, strict=True))
    ]
    updates.append(article("5970", "「穿越甚大蘑境与你相逢」新版本导览", "浏览即可领取【嵌晶玉】×1000"))
    notice = article("8533", "「苍白的终结者」新版本导览上线",
                     "预约并浏览新版本内容，共可领取【嵌晶玉】×2000。预约成功后发放【嵌晶玉】×500。")
    assert releases(versions, [*updates, notice]) == releases(versions, updates)
    next_update = article("next", "「苍白的终结者」版本更新说明", "更新维护时间 2027/01/07 06:00")
    previous, upcoming = releases((*versions, "2.0"), [*updates, notice, next_update])[-2:]
    assert [item.diamond for item in previous.mail] == [1000]
    assert [(item.label, item.diamond) for item in upcoming.mail] == [("版本导览", 2000)]


def test_actual_end_signin_opens_at_noon_and_only_counts_available_stages():
    release = current_period()
    tables = build()
    tables.update({name: {} for name in BUDGET_TABLES})
    tables["DailyActivationRewardTable"]["1"]["activation"] = 100
    key = "activity_checkin_v1d7_end"
    tables["ActivityTable"][key] = {"timeId": "end_signin"}
    tables["TimeRangeTable"]["end_signin"] = {"timeRangeList": [{
        "openTime": "2026/12/31 12:00:00", "closeTime": "2027/1/7 6:00:00",
    }]}
    tables["CheckInInfoTable"][key] = {"maxRewardCnt": 0}
    tables["CheckInRewardTable"][key] = {"stageList": [
        {"day": 1, "rewardId": "ticket"}, {"day": 2, "rewardId": "ticket"}, {"day": 3, "rewardId": "jade"},
    ]}
    tables["RewardTable"].update({"ticket": bundle(item_ticketgacha_standard_single=1),
                                  "jade": bundle(item_diamond=500)})
    _, rules, _ = calculate_with_rules((release,), (tables,), {})

    def amounts(now, target):
        upcoming, ongoing = event_rewards(rules, now, resolve_goal(release, target, now), BudgetOptions())
        return tuple(total(r for r in rows if r.label == "版本末签到") for rows in (upcoming, ongoing))

    before = datetime(2026, 12, 31, 11, 59, tzinfo=BEIJING)
    assert amounts(before, before.date()) == (Resources(standard_ticket=1), Resources())
    assert amounts(before.replace(hour=12, minute=0), date(2027, 1, 2)) == (
        Resources(), Resources(standard_ticket=2, diamond=500),
    )
