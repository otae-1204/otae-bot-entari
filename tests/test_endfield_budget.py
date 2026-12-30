"""验证按角色、游戏日和卡池隔离攒抽进度。"""
from __future__ import annotations

import asyncio
import time
from dataclasses import replace
from datetime import date, datetime
from unittest.mock import AsyncMock, patch

import pytest

from plugins.endfield.account.client import CurrencyLogItem, EndfieldOfficialClient
from plugins.endfield.account.crypto import CredentialCipher
from plugins.endfield.account.store import (
    EndfieldRole,
    EndfieldStore,
    GachaRecord,
    RoleCandidate,
)
from plugins.endfield.announcements.models import BEIJING
from plugins.endfield.catalog.commands import parse_command
from plugins.endfield.gacha.models import PoolAnalysis
from plugins.endfield.rendering.resource_models import (
    PeriodicRewards,
    ResourceHistory,
    Resources,
    Reward,
    UnboundBudget,
    VersionResources,
)
from plugins.endfield.resources.akedata_extractor import Grant
from plugins.endfield.resources.budget import build_budget, resolve_goal
from plugins.endfield.resources.budget_options import (
    BudgetError,
    BudgetOptions,
    parse_budget,
)
from plugins.endfield.resources.budget_rules import BudgetRules, Milestone
from plugins.endfield.resources.budget_service import BudgetService
from plugins.endfield.resources.cache import Snapshot, save_snapshot
from plugins.endfield.resources.checkins import FreePass
from plugins.endfield.resources.models import Mail, Period, Release
from plugins.endfield.resources.periodic import PassLevel, PassTrack
from plugins.endfield.resources.service import ResourceService

TODAY = datetime(2026, 12, 13, 18, tzinfo=BEIJING)
ROLE = EndfieldRole(1, 1, "sender", "game", "123456789", "1", "测试角色", "China", True)
FIRST = Period("本期寻访", date(2026, 12, 1), date(2026, 12, 15))
SECOND = Period("下期寻访", FIRST.end, date(2026, 12, 29))


def plan():
    release = Release(
        "1.7", "测试版本", FIRST.start, date(2027, 1, 7), (FIRST, SECOND),
        (Mail("未来邮件", 300, date(2026, 12, 16)), Mail("历史邮件", 900, FIRST.start)), (),
    )
    grants = (
        Grant(Reward(label="已结束", diamond=900), FIRST.start, event=replace(FIRST, end=TODAY.date())),
        Grant(Reward(label="网页活动", diamond=300), FIRST.start, event=replace(FIRST, name="网页活动")),
        Grant(Reward(label="常驻地图", diamond=900), FIRST.start, permanent=True),
        Grant(Reward(label="签到", limited_ticket=10), FIRST.start, event=FIRST),
        Grant(Reward(label="签到", limited_ticket=10), SECOND.start, event=SECOND),
        Grant(Reward(label="末签", standard_ticket=2), date(2027, 1, 4)),
    )
    levels = (
        PassLevel(1000, False, {"item_diamond": 200}),
        PassLevel(2000, False, {"item_originium_recharge": 2}),
        PassLevel(6500, True, {"item_case_bp_random_2": 1}),
    )
    return BudgetRules(
        release, grants,
        tuple(Milestone(s, 40, 2000 if s == 100 else 0) for s in (20, 40, 60, 80, 100)),
        (Milestone(2, 100), Milestone(4, 100), Milestone(6, 150), Milestone(8, 150)),
        PassTrack(30, levels), PassTrack(60, (*levels[:-1], PassLevel(6500, True, {"item_case_bp_random_3": 1}))),
        {}, 200, 12, 25, {"map01": ((1, Resources(originium=1)), (4, Resources(originium=2)))},
        10, Resources(diamond=330, originium=1), {"special_1_7_1": ("up",)},
    )


def progress():
    return {
        "dailyMission": {"dailyActivation": 40, "maxDailyActivation": 100},
        "weeklyMission": {"score": 4, "total": 10},
        "bpSystem": {"curLevel": 1, "maxLevel": 2},
        "domain": [{"domainId": "domain_1", "levels": [{
            "levelId": "test", "trchestCount": {"count": 12, "total": 22},
            "puzzleCount": {"count": 2, "total": 4}, "pieceCount": {"count": 4, "total": 6},
        }]}],
    }


def estimate(text="", *, detail=None, now=TODAY, pools=(), monthly=None):
    options = parse_budget(tuple(text.split()))
    return build_budget(plan(), ROLE, options, now, detail=detail if detail is not None else progress(),
                        balances={1: 10, 2: 10000}, pools=pools, monthly_last=monthly, signed_days=11)


def test_current_progress_and_exploration_never_inflate_confirmed_pulls():
    view = estimate("2026-12-14 --含额外")
    # 本日 120 + 下日 200；本周尚余 300 + 周一刷新 500。已过的通行证等级不重复发放。
    low, high = view.projected_range
    assert low == Resources(diamond=11120, originium=12)
    assert high == replace(low, diamond=11420, limited_ticket=10)
    assert view.extra_periodic == PeriodicRewards(50, 80)
    assert {(r.label, r.end_at) for r in view.ongoing} == {("网页活动", "12-15"), ("签到", "12-15")}
    assert [(item.label, item.count) for item in view.exploration.items] == [
        ("储藏箱", 10), ("醚质", 2), ("故障机器人", 2),
    ]
    assert view.exploration.estimate == Resources(diamond=370, originium=3)
    cleared = estimate("--已清 2026-12-14", detail={**progress(), "domain": []})
    assert cleared.projected_range == (low, low)
    assert not cleared.ongoing and cleared.exploration is None
    assert cleared.extra_periodic == PeriodicRewards()


def test_four_am_reset_and_capped_weekly_diamond_milestone():
    data = progress()
    data["weeklyMission"]["score"] = 8
    data["dailyMission"]["dailyActivation"] = 100
    data["bpSystem"]["curLevel"] = 2
    before = datetime(2026, 12, 14, 3, 59, tzinfo=BEIJING)
    assert estimate("2026-12-14", detail=data, now=before).projected_range[0].diamond == 10700
    after = before.replace(hour=4, minute=0)
    assert estimate("2026-12-14", detail=data, now=after).projected_range[0].diamond == 10000
    with pytest.raises(BudgetError):
        estimate("2026-12-13", now=after)
    with pytest.raises(BudgetError):
        estimate("2027-01-07")
    with pytest.raises(BudgetError):
        resolve_goal(plan().release, "下一池", datetime(2026, 12, 20, tzinfo=BEIJING))


def test_cross_pool_keeps_only_target_tickets_and_shared_pity():
    current = PoolAnalysis("special_1_7_1", FIRST.name, "角色", 41, 11, is_current=True,
                           kind_key="special", small_pity_progress=11, large_pity_progress=41,
                           large_pity_known=True)
    first = estimate("本期 --限时 3 --垫抽 15", pools=(current,))
    assert (first.small_pity_pulls, first.up_pity_pulls) == (15, 41)
    assert [row.limited_ticket for row in first.projected_range] == [3, 10]
    assert estimate("2026-12-15", pools=(current,)).up_pity_pulls is None
    second = estimate("下期 --限时 3", pools=(current,))
    assert second.cross_pool
    assert (second.small_pity_pulls, second.up_pity_pulls) == (11, None)
    assert [row.limited_ticket for row in second.projected_range] == [10, 10]
    assert "未来邮件" in {row.label for row in second.remaining_guaranteed}
    for other in (replace(current, large_pity_consumed=True), replace(current, large_pity_known=False),
                  replace(current, name="旧池", pool_id="special_1_6_2")):
        assert estimate("本期", pools=(other,)).up_pity_pulls is None
    assert estimate("本期").small_pity_pulls is None


def test_new_pool_after_close_keeps_shared_progress_and_drops_expired_tickets():
    previous = PoolAnalysis("special_1_7_2", SECOND.name, "角色", 62, 37, is_current=True,
                            kind_key="special", small_pity_progress=37, large_pity_progress=62,
                            large_pity_known=True)
    before = datetime(2026, 12, 29, 11, 59, tzinfo=BEIJING)
    current = estimate("本期 --限时 3", now=before, pools=(previous,))
    assert not current.new_pool and current.up_pity_pulls == 62
    closed = estimate("版本末 --限时 3", now=before.replace(hour=12, minute=0), pools=(previous,))
    assert not closed.cross_pool and closed.no_active_pool and closed.new_pool
    assert closed.up_pity_pulls is None and closed.small_pity_pulls == 37
    assert all(row.limited_ticket == 0 for row in closed.projected_range)
    assert not estimate("本期", now=before).new_pool


def test_future_signin_only_includes_days_available_before_custom_cutoff():
    rules = replace(plan(), checkins={"2": (
        Resources(limited_ticket=2), Resources(limited_ticket=2), Resources(limited_ticket=1),
    )})
    view = build_budget(rules, ROLE, BudgetOptions(target=SECOND.start), TODAY,
                        detail={}, balances={}, pools=())
    # 首日签到 2 张 + 当期商店 5 张，之前池子的券不能带入。
    assert [amount.limited_ticket for amount in view.projected_range] == [7, 7]


def test_monthly_tier_detected_only_from_recent_receipts_and_never_overrides_user_choice():
    claim = int(TODAY.timestamp()) - 60
    paid = estimate("2026-12-17", monthly=claim)
    monthly = next(row for row in paid.remaining_guaranteed if row.label == "小月卡")
    assert paid.tier == "小月卡" and monthly.diamond == 800
    assert estimate("零氪", monthly=claim).tier == "零氪"
    assert estimate(monthly=claim - 48 * 3600).tier == "零氪"
    free = estimate("版本末 零氪")
    both = estimate("版本末 大小月卡")
    assert next(r for r in both.remaining_guaranteed if r.label == "协议通行证").diamond > next(
        r for r in free.remaining_guaranteed if r.label == "协议通行证"
    ).diamond


def test_role_isolation_balance_fallback_and_local_gacha(tmp_path):
    rules = plan()
    version = VersionResources(version="1.7", name="测试", start=FIRST.start, end=rules.release.end, fixed=(), activities=())
    path = tmp_path / "public.json"
    save_snapshot(path, Snapshot("sample", time.time(), ResourceHistory((version,), "1.7"), {}, rules))
    store = EndfieldStore(tmp_path / "account.db")
    cipher = CredentialCipher(bytes(32))
    roles = [RoleCandidate("b1", ROLE.role_id, "1", ROLE.nickname, "China"),
             RoleCandidate("b2", "345671234", "2", "二号", "Asia")]
    store.bind_roles("sender", "test", roles, cipher)
    store.insert_gacha_records([
        GachaRecord(ROLE.role_id, "1", "special_1_7_1", FIRST.name, "E_CharacterGachaPoolType_Special",
                    str(i), int(TODAY.timestamp()) - 10 + i, "other", "干员", 6 if i == 1 else 5, "角色")
        for i in range(3)
    ])
    client = AsyncMock(spec=EndfieldOfficialClient)
    client.currency_balances.return_value = {1: 30, 2: 18000}
    client.currency_logs.return_value = {2: (CurrencyLogItem(2, 1, "21", 200, 18000, int(TODAY.timestamp()), 1),)}
    client.attendance_progress.return_value = 11
    loader = AsyncMock(return_value=(progress(), False))
    service = BudgetService(ResourceService(path), store, client, loader)

    async def query(*args, user="sender"):
        return await service.query(user, parse_budget(args), now=TODAY)

    async def check():
        unbound = await query(user="stranger")
        assert isinstance(unbound, UnboundBudget) and unbound.public.version == "1.7"
        with pytest.raises(BudgetError):
            await query("不存在")
        loader.assert_not_awaited()
        asia = await query("1234")
        assert asia.uid == roles[1].role_id and asia.stock is None and asia.stock_source is None
        manual = await query("二号", "--玉", "0", "--源石", "15", "--垫抽", "22")
        assert manual.stock == Resources(originium=15) and manual.stock_source == "manual"
        assert manual.small_pity_pulls == 22
        client.currency_balances.assert_not_awaited()
        client.currency_logs.assert_not_awaited()
        cn = await query("本期", "--含月签")
        assert cn.stock == Resources(diamond=18000, originium=30) and cn.stock_source == "official"
        assert cn.tier == "小月卡"
        assert (cn.small_pity_pulls, cn.up_pity_pulls) == (1, 3)
        mixed = await query("1", "--玉", "0", "--特许", "4")
        assert mixed.stock_source == "mixed" and mixed.stock == Resources(originium=30, special_ticket=4)
        client.currency_balances.side_effect = TimeoutError
        loader.side_effect = TimeoutError
        degraded = await query()
        assert degraded.stock is None and degraded.detail_unavailable
        assert degraded.remaining_guaranteed and degraded.exploration is None

    try:
        with patch.object(CredentialCipher, "from_settings", return_value=cipher):
            asyncio.run(check())
    finally:
        store.close()


def test_public_command_aliases_reject_invalid_or_conflicting_options():
    for alias in ("攒抽", "攒抽估算", "存抽", "budget"):
        cmd = parse_command(f"{alias} 测试角色 本期 小月卡 --已清 --玉 0")
        assert cmd.action == "budget"
        assert parse_budget(cmd.args) == BudgetOptions(
            selector="测试角色", target="当前池", tier="小月卡", diamond=0, flags=("--已清",),
        )
    for text in ("--玉 -1", "--垫抽 80", "--源石", "--限时 1 --限时 2", "2026-02-30", "下期 本期", "--未定义"):
        with pytest.raises(BudgetError):
            parse_budget(tuple(text.split()))


def test_gift_pass_splits_today_from_future_and_keeps_claim_limit_across_versions():
    start, update, end = date(2026, 12, 27), date(2027, 1, 7), date(2027, 2, 1)
    card = FreePass(Period("", start, end), (Resources(diamond=200),) * 30)

    def query(when, *, target="版本末", cleared=False):
        release = plan().release
        if when >= datetime(2027, 1, 7, 4, tzinfo=BEIJING):
            release = Release("2.0", "下个版本", update, date(2027, 2, 18), (), (), ())
        available = max(release.start, start)
        amount = 2200 if available == start else 3800
        grant = Grant(Reward(label="免费月卡", diamond=amount), available, free_pass=card)
        rules = replace(plan(), release=release, grants=(grant,))
        options = BudgetOptions(target=target, flags=("--已清",) if cleared else ())
        view = build_budget(rules, ROLE, options, when, detail=progress(), balances={}, pools=())
        return tuple(sum(r.diamond for r in rows if r.label == "免费月卡")
                     for rows in (view.remaining_guaranteed, view.ongoing))

    dec30 = datetime(2026, 12, 30, 12, tzinfo=BEIJING)
    assert query(dec30) == (1400, 200)
    assert query(dec30, cleared=True) == (1400, 0)
    assert query(dec30, target=date(2026, 12, 31)) == (200, 200)
    assert query(datetime(2027, 1, 7, 3, 59, tzinfo=BEIJING)) == (0, 200)
    assert query(datetime(2027, 1, 7, 4, tzinfo=BEIJING)) == (3600, 200)
    assert query(datetime(2027, 1, 25, 11, tzinfo=BEIJING)) == (0, 200)
    assert query(datetime(2027, 1, 26, 4, tzinfo=BEIJING)) == (0, 0)
