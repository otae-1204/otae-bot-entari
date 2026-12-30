"""组装公开资源卡。合计外周期奖励只在选择视图时过滤。"""
from __future__ import annotations

import json
from collections import defaultdict
from dataclasses import replace
from datetime import date
from pathlib import Path

from ..rendering.resource_models import (
    PeriodicRewards,
    PermanentResources,
    PoolPeriod,
    ResourceHistory,
    Resources,
    Reward,
    VersionResources,
    total,
)
from .akedata_extractor import Extractor, Grant
from .budget_rules import BUDGET_TABLES, BudgetRules, budget_rules
from .models import Release, Tables
from .periodic import PURCHASE_TABLES, fixed_rewards, periodic_rewards, reward


def grouped(grants: tuple[Grant, ...]) -> tuple[Reward, ...]:
    rows = defaultdict(list)
    for grant in grants:
        row = grant.reward
        rows[row.label, row.estimated, row.source].append(row)
    return tuple(
        reward(label, total(amounts), estimated=estimate, source=source, note=amounts[0].note if len(amounts) == 1 else "")
        for (label, estimate, source), amounts in rows.items()
    )


def calculate(timeline: tuple[Release, ...], builds: tuple[Tables, ...],
              robots: dict[str, int]) -> ResourceHistory:
    return calculate_with_rules(timeline, builds, robots)[0]


def calculate_with_rules(timeline: tuple[Release, ...], builds: tuple[Tables, ...],
                         robots: dict[str, int]) -> tuple[ResourceHistory, BudgetRules | None, PermanentResources]:
    patch = json.loads(Path(__file__).with_name("historical_patch.json").read_text(encoding="utf-8"))
    if patch.keys() - {f"1.{i}" for i in range(6)}:
        raise ValueError("历史补录仅适用于 1.0～1.5")
    config = builds[-1]
    seasons = sorted(config["BattlePassSeasonTable"], key=lambda key: int(key.split("_")[-1]))
    extractor = Extractor(builds)
    versions = []
    permanent = defaultdict(list)
    permanent_labels = {"版本活动与玩法": "常驻玩法与挑战", "干员剧情与试用": "干员剧情"}
    for index, (release, tables) in enumerate(zip(timeline, builds, strict=True)):
        season = seasons[index]
        # 等级组与任务按赛季索引，商城商品和购买奖励取当期版本的配置。
        period_config = config | {name: tables[name] for name in PURCHASE_TABLES}
        fixed, extras = fixed_rewards(release, period_config, tables["RewardTable"], season)
        mail = tuple(
            Grant(Reward(label=item.label, diamond=item.diamond, source="official"), item.issued)
            for item in release.mail
        )
        if release.version in patch:
            supplement = reward("早期公告与赠礼", Resources(**patch[release.version]))
            mail += (Grant(supplement, release.start),)
        activities = extractor.extract(
            release, tables, latest=index == len(builds) - 1, robots=robots.get(release.version, 0)
        )
        for grant in activities:
            if grant.permanent:
                label = grant.reward.label
                permanent[permanent_labels.get(label, label)].append(grant.reward)
        pools = []
        for pool in release.pools:
            earned, pool_extras = fixed_rewards(
                release, period_config, tables["RewardTable"], season, until=pool.end,
            )
            available = (grant.before(pool.end) for grant in (*mail, *activities) if grant.available < pool.end)
            pools.append(PoolPeriod(
                pool.name, pool.start, pool.end, total((*earned, *available)), paid_extras=pool_extras,
            ))
        versions.append(VersionResources(
            version=release.version, name=release.name, start=release.start, end=release.end,
            fixed=(*fixed, *grouped(mail)), activities=grouped(activities), paid_extras=extras,
            pools=tuple(pools), extra_periodic=periodic_rewards(release, tables),
        ))
    first, last = versions[0].version, versions[-1].version
    details = PermanentResources(
        period=first if first == last else f"{first}～{last}",
        items=tuple(reward(label, total(rows)) for label, rows in sorted(permanent.items())),
        special_sources=tuple(extractor.permanent_ticket_sources.most_common()),
    )
    history = ResourceHistory(tuple(versions), last, total(details.items))
    rules = None
    if all(name in config for name in BUDGET_TABLES):
        rules = budget_rules(timeline[-1], versions[-1], activities, config, seasons[len(versions) - 1])
    return history, rules, details


class UnknownVersion(ValueError):
    pass


def select_view(history: ResourceHistory, version: str, today: date, *,
                credit: bool, signin: bool, tier: str = "零氪") -> VersionResources | ResourceHistory:
    current = next((v.version for v in history.versions if v.start <= today < v.end), history.current_version)
    rows = []
    for row in history.versions:
        extra = PeriodicRewards(
            row.extra_periodic.credit_shop_diamond if credit else 0,
            row.extra_periodic.skland_signin_diamond if signin else 0,
        )
        pools = tuple(replace(pool, cumulative=pool.for_tier(tier)) for pool in row.pools)
        rows.append(replace(row, tier=tier, pools=pools, extra_periodic=extra,
                            as_of=today if current == row.version else None))
    if version in {"历史", "全部", "all"}:
        return replace(history, versions=tuple(rows), current_version=current, tier=tier)
    for row in rows:
        if row.version == (version or current):
            return row
    raise UnknownVersion(f"暂无该版本的资源数据，可查询 {rows[0].version}～{rows[-1].version}。")
