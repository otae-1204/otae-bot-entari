"""资源卡展示契约。"""

from dataclasses import replace
from datetime import date

from plugins.endfield.rendering.resource_distribution import distribution
from plugins.endfield.rendering.resource_models import (
    Exploration,
    ExplorationItem,
    PeriodicRewards,
    PermanentResources,
    PersonalBudget,
    PoolPeriod,
    ResourceHistory,
    Resources,
    Reward,
    UnboundBudget,
    VersionResources,
)
from plugins.endfield.rendering.resources import resource_document


def texts(view, **options) -> list[str]:
    def walk(node):
        if node["type"] == "Text":
            yield node["content"]
        for child in node.get("children", ()):
            yield from walk(child)

    return list(walk(resource_document(view, **options).to_dict()["root"]))


def test_budget_range_and_clear_keep_standard_tickets_and_exploration_out_of_pity():
    view = PersonalBudget(
        version="1.7", nickname="管理员", server="国服", uid="12345678", target="本期结束",
        stock=Resources(diamond=249, originium=3, special_ticket=1, limited_ticket=2),
        remaining_guaranteed=(Reward(label="签到", diamond=25, standard_ticket=20),),
        remaining_ongoing_unverified=(Reward(label="活动商店", diamond=1500),),
        exploration=Exploration((
            ExplorationItem("储藏箱", 12, Resources(diamond=360)),
            ExplorationItem("醚质", 7, Resources(originium=2)),
            ExplorationItem("故障机器人", 2, Resources(diamond=40)),
        )),
        small_pity_pulls=75, up_pity_pulls=12,
    )
    # 499 玉只差 1 玉即可再抽一次，不能用表头四舍五入后的数值判定保底。
    content = texts(view)
    assert {"360 玉", "2 源石", "40 玉", "400 玉 · 2 源石", "约 1.1 抽"} <= set(content)
    assert "3.998～6.998" in content
    assert "预计累计 78～81 抽" in content
    assert "还差 102～105 抽" in content
    assert "活动商店" in content
    assert "20" in content
    assert "****5678" in " ".join(content)
    assert view.uid not in " ".join(content)
    cleared = texts(replace(view, cleared_ongoing=True), reveal_uid=True)
    assert view.uid in " ".join(cleared)
    assert "活动商店" not in cleared
    assert "进行中待自核" not in cleared
    assert "还差 2 抽" in cleared
    assert "还差 105 抽" in cleared


def test_missing_stock_hides_pity_but_zero_balance_is_known():
    view = PersonalBudget(
        version="1.7", nickname="管理员", server="亚服", uid="12345678", target="下一池",
        remaining_guaranteed=(Reward(label="签到", diamond=500, limited_ticket=5),),
        small_pity_pulls=0, cross_pool=True,
    )
    content = texts(view)
    assert "1.0" in content
    assert "80 抽小保底" not in content
    assert "ENDFIELD / SKLAND" in content
    assert "官方资源流水" not in " ".join(content)
    assert "还差 79 抽" in texts(replace(view, stock=Resources()))


def test_stock_attribution_changes_without_changing_budget_or_pity():
    view = PersonalBudget(
        version="1.7", nickname="管理员", server="国服", uid="12345678", target="本期结束",
        remaining_guaranteed=(Reward(label="签到", diamond=500),),
        stock=Resources(diamond=12000, originium=30), small_pity_pulls=11,
    )
    official = texts(view)
    assert official == texts(replace(view, stock_source="official"))
    assert "ENDFIELD / OFFICIAL" in official
    assert "官方资源流水" in " ".join(official)
    assert "手动" not in " ".join(official)

    manual = texts(replace(view, server="亚服", stock_source="manual"))
    assert "ENDFIELD / SKLAND" in manual
    assert "手动输入库存" in " ".join(manual)
    assert "官方资源流水" not in " ".join(manual)
    assert "暂无余额" not in " ".join(manual)
    assert {"29.5", "还差 40 抽"} <= set(manual) & set(official)

    mixed = texts(replace(view, stock=Resources(diamond=12000, originium=30, special_ticket=5),
                          stock_source="mixed"))
    assert "ENDFIELD / OFFICIAL" in mixed
    assert "官方资源流水" in " ".join(mixed)
    assert "手动补充库存" in " ".join(mixed)
    assert {"34.5", "还差 35 抽"} <= set(mixed)


def test_optional_rewards_are_consistent_across_public_cards_and_personal_projection():
    version = VersionResources(
        version="1.7", name="穿越甚大蘑境与你相逢", start=date(2026, 11, 25), end=date(2027, 1, 7),
        fixed=(Reward(label="日常与公告", diamond=18314, originium=3, standard_ticket=6),),
        activities=(Reward(label="活动与常驻", diamond=11720, originium=9, limited_ticket=10, standard_ticket=6),),
        extra_periodic=PeriodicRewards(credit_shop_diamond=1075, skland_signin_diamond=340),
    )
    for view in (version, ResourceHistory((version,)), UnboundBudget(version)):
        default = texts(view)
        assert {"30,034", "70.1", "71.9", "83.9"} <= set(default)
        assert "信用商店" not in default and "森空岛月签" not in default
        with_details = texts(view, include_periodic=True)
        assert {"30,034", "70.1", "71.9", "83.9", "1,075 玉", "340 玉"} <= set(with_details)
        assert "31,449" not in with_details

    personal = PersonalBudget(
        version="1.7", nickname="管理员", server="国服", uid="12345678", target="本期结束",
        stock=Resources(), remaining_guaranteed=(Reward(label="日常", diamond=1000),),
        extra_periodic=PeriodicRewards(credit_shop_diamond=100, skland_signin_diamond=100),
    )
    assert "2.0" in texts(personal)
    with_details = texts(personal, include_periodic=True)
    assert {"2.0", "信用商店", "森空岛月签"} <= set(with_details)
    assert "2.4" not in with_details


def test_history_shows_permanent_pulls_separately_without_counting_them_twice():
    permanent = Reward(label="探索与建设", diamond=1200, originium=4, special_ticket=1, standard_ticket=10)
    version = VersionResources(
        version="1.0", name="零号委托", start=date(2026, 1, 22), end=date(2026, 3, 12),
        fixed=(Reward(label="版本奖励", diamond=1500, standard_ticket=2),),
        activities=(permanent,),
    )
    history = ResourceHistory((version,))
    missing = texts(history)
    content = texts(replace(history, permanent=permanent))
    assert {"7.0", "12", "19.0"} <= set(missing) & set(content)
    assert "新账号常驻" not in missing
    cumulative = content[content.index("开服累计"):content.index("新账号常驻")]
    permanent_row = content[content.index("新账号常驻"):content.index("逐版本明细")]
    assert {"限定（含源石）", "7.0", "2,700", "12", "19.0"} <= set(cumulative)
    assert {"限定（含源石）", "4.0", "1,200", "10", "14.0"} <= set(permanent_row)


def test_new_pool_starts_at_zero_only_when_inactive_or_crossing_pools():
    view = PersonalBudget(
        version="1.7", nickname="管理员", server="国服", uid="12345678", target="版本末",
        stock=Resources(diamond=10000, limited_ticket=5), remaining_guaranteed=(), small_pity_pulls=30,
    )
    # 当期垫抽未知或保底已使用，不能由空值推断“新池”。
    assert "120 抽新池大保底" not in texts(view)
    current = texts(replace(view, up_pity_pulls=37))
    assert {"120 抽当期 UP 保底", "已垫 37 抽", "还差 58 抽"} <= set(current)
    closed = replace(view, no_active_pool=True)
    assert {"120 抽新池大保底", "已垫 0 抽", "已垫 30 抽", "还差 100 抽"} <= set(texts(closed))
    assert "120 抽新池大保底" not in texts(replace(closed, stock=None))
    upcoming = Reward(label="下期签到", limited_ticket=5, for_target_pool=True)
    cross = replace(view, cross_pool=True, remaining_guaranteed=(upcoming,))
    assert {"120 抽新池大保底", "还差 95 抽"} <= set(texts(cross))


def test_chart_sources_partition_each_currency_and_exclude_limited_tickets():
    rewards = (
        Reward(label="日常活跃", diamond=8600),
        Reward(label="维护补偿", diamond=900),
        Reward(label="修复补偿", diamond=900),
        Reward(label="地区建设与醚质", originium=6, standard_ticket=4),
        Reward(label="活动签到", limited_ticket=10),
        Reward(label="版本末签到", diamond=500, standard_ticket=2),
    )
    jade, stones, standard = distribution(rewards, permanent=False)
    assert jade == [("日常活跃", 8600), ("公告与补偿", 1800), ("活动与签到", 500)]
    assert stones == [("地区建设与醚质", 6)]
    assert standard == [("地区建设与醚质", 4), ("版本末签到", 2)]


def test_permanent_card_identifies_beginner_pulls_and_excludes_them_from_limited():
    view = PermanentResources(
        period="1.0～1.7",
        items=(
            Reward(label="地图探索", diamond=1250, originium=10),
            Reward(label="新手与等阶奖励", special_ticket=12, standard_ticket=20),
            Reward(label="新手寻访（仅新手池）", standard_ticket=40),
        ),
    )
    content = texts(view)
    assert {"常驻资源分布", "16.0", "60", "76.0", "普池一栏含 40 抽新手池专用券"} <= set(content)


def test_paid_history_uses_one_tier_for_all_versions_without_changing_permanent_rewards():
    permanent = Resources(diamond=1000, originium=2)
    first = VersionResources(
        version="1.0", name="零号委托", start=date(2026, 1, 22), end=date(2026, 3, 12),
        fixed=(Reward(label="日常活跃", diamond=10000),),
        activities=(Reward(label="地图探索", diamond=1000, originium=2),),
        paid_extras=(Reward(label="小月卡", diamond=9800, originium=20),
                     Reward(label="大小月卡", diamond=10339, originium=56)),
    )
    second = replace(first, version="1.1", name="新潮起", start=first.end, end=date(2026, 4, 17),
                     activities=(), paid_extras=(Reward(label="大小月卡", diamond=7526, originium=50),
                                                 Reward(label="小月卡", diamond=7200, originium=14)))
    history = ResourceHistory((first, second), permanent=permanent)
    free = texts(history)
    assert free == texts(replace(history, tier="零氪"))
    assert "42.3" in free
    paid = texts(replace(history, tier="大小月卡"))
    assert "1.0～1.1 · 2 个版本 · 85 天 · 大小月卡" in paid
    assert "93.9" in paid[:paid.index("开服累计")]
    assert {"38,865", "108", "93.9"} <= set(paid[paid.index("开服累计"):paid.index("新账号常驻")])
    assert paid[paid.index("新账号常驻"):paid.index("各版本限定抽数")] == free[
        free.index("新账号常驻"):free.index("各版本限定抽数")
    ]
    assert {"大小月卡 · 含源石", "51.4", "42.6"} <= set(paid[paid.index("各版本限定抽数"):paid.index("逐版本明细")])
    assert {"大小月卡", "21,339", "17,526", "51.4", "42.6", "93.9"} <= set(paid[paid.index("逐版本明细"):])


def test_selected_version_tier_controls_headline_chart_details_and_pool_caption():
    view = VersionResources(
        version="1.7", name="穿越甚大蘑境与你相逢", start=date(2026, 11, 25), end=date(2027, 1, 7),
        fixed=(Reward(label="周期奖励", diamond=30534, originium=12),),
        activities=(Reward(label="签到", limited_ticket=10, standard_ticket=12),),
        paid_extras=(Reward(label="小月卡", diamond=8600, originium=17),
                     Reward(label="大小月卡", diamond=9094, originium=53)),
    )
    for tier, expected, at_close, caption in (
        ("零氪", "72.9", Resources(diamond=24963, originium=12, limited_ticket=10), "累计 61.7 抽"),
        ("小月卡", "92.6", Resources(diamond=30563, originium=23, limited_ticket=10), "小月卡累计 74.6 抽"),
        ("大小月卡", "99.0", Resources(diamond=30711, originium=59, limited_ticket=10), "大小月卡累计 80.3 抽"),
    ):
        pool = PoolPeriod("本期寻访", view.start, date(2026, 12, 23), at_close)
        content = texts(replace(view, tier=tier, pools=(pool,)))
        header = content[:content.index("版本资源对比")]
        assert expected in header and any(line.endswith(f"· {tier}") for line in header)
        assert {f"{tier}资源分布", f"{tier}奖励明细", caption, "84.9", "104.6", "111.0"} <= set(content)
        detail = content[content.index(f"{tier}奖励明细"):content.index("卡池排期")]
        assert ("8,600 玉 · 17 源石" in detail) == (tier != "零氪")
        assert ("494 玉 · 36 源石" in detail) == (tier == "大小月卡")


def test_distribution_keeps_paid_sources_visible_even_when_smaller_than_other_rewards():
    rows = (
        Reward(label="小月卡", diamond=8600, originium=17),
        Reward(label="协议定制", diamond=494, originium=36),
        *(Reward(label=f"活动 {i}", diamond=1000, originium=20) for i in range(7)),
    )
    jade, stones, _ = distribution(rows, permanent=False)
    assert {("小月卡", 8600), ("协议定制", 494)} <= set(jade)
    assert {("小月卡", 17), ("协议定制", 36)} <= set(stones)
    assert sum(value for _, value in jade) == 16094
    assert sum(value for _, value in stones) == 193
