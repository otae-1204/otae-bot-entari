"""个人攒抽。日常按北京时间 04:00 分日，活动和寻访按各自的结束时刻判断。"""
from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass, replace
from datetime import date, datetime, time, timedelta

from ..account.detail.service import build_daily_account_view
from ..account.exploration.artwork import map_id
from ..account.exploration.models import COLLECTION_COLUMNS
from ..account.exploration.service import build_exploration_view
from ..account.i18n import server_label
from ..account.store import EndfieldRole
from ..announcements.models import BEIJING
from ..gacha.models import PoolAnalysis
from ..gacha.pools import SPECIAL
from ..rendering.resource_models import (
    Exploration,
    ExplorationItem,
    PeriodicRewards,
    PersonalBudget,
    Resources,
    Reward,
    total,
)
from .budget_options import BudgetError, BudgetOptions
from .budget_rules import BudgetRules, Milestone
from .checkins import game_day
from .models import Period, Release, dates
from .periodic import SIGN_IN, reward, weekly_resets


def at(day: date, hour: int = 4) -> datetime:
    return datetime.combine(day, time(hour), BEIJING)


@dataclass(frozen=True, slots=True)
class Goal:
    label: str
    until: datetime
    active: Period | None
    cross_pool: bool

    @property
    def end(self) -> date:
        """最后一个可领日的次日。中午闭池时，当日 04:00 刷新的奖励仍可领取。"""
        return game_day(self.until - timedelta(seconds=1)) + timedelta(days=1)


def resolve_goal(release: Release, target: str | date, now: datetime) -> Goal:
    today = game_day(now)
    if not release.start <= today < release.end:
        raise BudgetError("当前版本排期尚未更新，请稍后再试。")
    end = at(release.end)
    active = next((pool for pool in release.pools if at(pool.start, 12) <= now < min(end, at(pool.end, 12))), None)
    upcoming = [pool for pool in release.pools if now < at(pool.start, 12)]
    if isinstance(target, date):
        if not today <= target < release.end:
            raise BudgetError(f"截止日期可选范围为 {today}～{release.end - timedelta(days=1)}。")
        return Goal(f"截至 {target:%m-%d}", at(target + timedelta(days=1)), active,
                    any(pool.start <= target for pool in upcoming))
    if target == "版本末":
        return Goal(f"版本末 {release.end:%m-%d}", end, active, bool(upcoming))
    pool = active if target == "当前池" else next(iter(upcoming), None)
    if pool is None:
        raise BudgetError(f"当前版本没有可查询的{target}排期，请发送 /ef 攒抽 版本末。")
    return Goal(f"{pool.name} · {pool.end:%m-%d}", min(end, at(pool.end, 12)), active, target == "下一池")


def stock_with_overrides(balances: dict[int, int], options: BudgetOptions):
    manual = options.overrides
    data = {key: balances[num] for key, num in (("originium", 1), ("diamond", 2))
            if isinstance(balances.get(num), int) and balances[num] >= 0 and key not in manual}
    if not data and not manual:
        return None, None
    source = "mixed" if manual and data else "manual" if manual else "official"
    return Resources(**data, **manual), source


def pity_progress(pools: tuple[PoolAnalysis, ...], goal: Goal, rules: BudgetRules, override: int | None):
    special = max((p for p in pools if p.kind_key == SPECIAL.key and p.is_current and p.total),
                  key=lambda p: p.latest_ts, default=None)
    if special is None:
        return override, None
    small = override if override is not None else special.small_pity_progress
    if goal.active is None or goal.cross_pool or not special.large_pity_known or special.large_pity_consumed:
        return small, None
    if goal.until > at(goal.active.end, 12):
        # 截止日含闭池后才能取得的资源，不能用于当期 UP 保底。
        return small, None
    index = rules.release.pools.index(goal.active) + 1
    expected = f"special_{rules.release.version.replace('.', '_')}_{index}"
    if special.pool_id != expected and (special.pool_id in rules.up_ids or special.name != goal.active.name):
        return small, None
    return small, special.large_pity_progress


def exploration_estimate(detail: dict, rules: BudgetRules) -> Exploration | None:
    if not detail.get("domain"):
        return None
    view = build_exploration_view(detail, uid="")
    remaining = defaultdict(int)
    ether = []
    known = set()
    for region in view.regions:
        gathered = missing = 0
        for level in region.levels:
            for (key, _), progress in zip(COLLECTION_COLUMNS, level.collections, strict=True):
                if key not in {"trchestCount", "puzzleCount", "pieceCount"}:
                    continue
                if progress.total is None or progress.count is None or progress.inconsistent:
                    continue
                known.add(key)
                left = progress.total - progress.count
                remaining[key] += left
                if key == "puzzleCount":
                    gathered += progress.count
                    missing += left
        thresholds = rules.ether.get(map_id(region.region_id), ())
        ether.extend(award for needed, award in thresholds if gathered < needed <= gathered + missing)
    if len(known) < 3 or not rules.chest_count or not rules.ether:
        return None
    boxes, robots = remaining["trchestCount"], remaining["pieceCount"]
    chest_rewards = Resources(
        diamond=round(rules.chest_sum.diamond * boxes / rules.chest_count),
        originium=round(rules.chest_sum.originium * boxes / rules.chest_count),
    )
    return Exploration((
        ExplorationItem("储藏箱", boxes, chest_rewards),
        ExplorationItem("醚质", remaining["puzzleCount"], total(ether)),
        ExplorationItem("故障机器人", robots, Resources(diamond=20 * robots)),
    ))


def _unearned(rows: tuple[Milestone, ...], score: int | None, maximum: int | None):
    if score is None or score < 0 or not maximum or score >= maximum:
        return ()
    return tuple(row for row in rows if row.score > score)


def _task_xp(rules: BudgetRules, today: date, end: date) -> int:
    """周任务按开放周计，其他任务按剩余天数分摊，已过期及追赶任务不参与。"""
    release = rules.release
    task_xp = 0
    for group, xp in rules.tasks.items():
        match = re.search(r"_weekly_(\d+)$", group)
        if match:
            start = release.start + timedelta(weeks=int(match[1]) - 1)
            stop = min(start + timedelta(days=7), release.end)
        else:
            start, stop = release.start, release.end
        days = (min(end, stop) - max(today, start)).days
        if days > 0:
            task_xp += xp * days // (stop - start).days
    return task_xp


def regular_rewards(rules: BudgetRules, detail: dict, today: date, end: date,
                    tier: str, monthly_claimed: bool) -> list[Reward]:
    progress = build_daily_account_view(detail, uid="", nickname="", server_name="")
    days = (end - today).days - 1
    weeks = weekly_resets(today + timedelta(days=1), end)
    daily_left = _unearned(rules.daily, progress.daily_current, progress.daily_max)
    weekly_left = _unearned(rules.weekly, progress.weekly_current, progress.weekly_max)
    rows = []
    for label, count, unit, milestones, current in (
        ("日常活跃", days, "天", rules.daily, daily_left),
        ("周常事务", weeks, "周", rules.weekly, weekly_left),
    ):
        extra = sum(row.diamond for row in current)
        amount = count * sum(row.diamond for row in milestones) + extra
        if amount:
            note = f"剩余 {count} {unit}" if count else ""
            if extra:
                current_label = "今日" if unit == "天" else "本周"
                note = " · ".join(filter(None, (note, f"{current_label}剩余 {extra} 玉")))
            rows.append(Reward(label=label, note=note, diamond=amount, source="skland"))
    if progress.bp_level is not None and progress.bp_level >= 0:
        track = rules.paid if tier == "大小月卡" else rules.free
        xp = days * sum(row.xp for row in rules.daily) + sum(row.xp for row in daily_left)
        xp += _task_xp(rules, today, end)
        result = track.earn(xp, current=progress.bp_level)
        if result.amount != Resources():
            note = f"当前 {progress.bp_level} 级"
            if result.overflow:
                note += f" · 另计 {result.overflow} 级溢出"
            rows.append(reward("协议通行证", result.amount, note=note, estimated=True))
    if tier != "零氪":
        count = days + int(not monthly_claimed)
        if count:
            rows.append(Reward(label="小月卡", note=f"按 {count} 天折算", diamond=rules.monthly * count,
                               originium=round(rules.monthly_purchase * count / 30), estimated=True))
    return rows


def _window(rules: BudgetRules, event: Period | None, day: date) -> tuple[datetime, datetime]:
    release = rules.release
    if event is None:
        return at(day), at(release.end)
    pool = event in release.pools
    start = datetime.fromtimestamp(event.start_at, BEIJING) if event.start_at else at(day, 12 if pool else 4)
    end = datetime.fromtimestamp(event.end_at, BEIJING) if event.end_at else at(event.end, 12 if pool else 4)
    return start, min(end, at(release.end))


def _activity_label(item: Reward, event: Period | None) -> str:
    if item.limited_ticket:
        return item.label
    if item.label == "干员剧情与试用":
        return "干员试用"
    if item.label == "版本活动与玩法" and event is None:
        return "其他版本活动"
    if event and event.name:
        name = re.search("「([^」]+)」", event.name)
        return name[1] if name else event.name
    return item.label


def event_rewards(rules: BudgetRules, now: datetime, goal: Goal, options: BudgetOptions):
    upcoming, ongoing = [], []
    for grant in rules.grants:
        if grant.permanent and grant.event is None:
            continue
        if card := grant.free_pass:
            today = game_day(now)
            start, end = _window(rules, card.window, grant.available)
            if now >= end or start >= goal.until:
                continue
            # 档案不提供实领天数，按此前全勤扣减。今日份只放入待自核。
            first = max(grant.available, today)
            limit_note = f"按全勤计 · 上限 {len(card.rewards)} 天"
            if start <= now:
                first = today + timedelta(days=1)
                current = card.between(today, first)
                if current:
                    note = f"今日份 · {limit_note}" if card.window.start < rules.release.start else "今日份"
                    ongoing.append((at(first), reward("免费月卡", current[0], note=note, source="akedata")))
            future_days = card.between(first, goal.end)
            if future_days:
                note = f"{len(future_days)} 天 · {limit_note}"
                row = reward("免费月卡", total(future_days), note=note, source="akedata")
                upcoming.append((max(at(first), start), row))
            continue
        event = grant.event
        start, end = _window(rules, event, grant.available)
        if now >= end or start >= goal.until:
            continue
        row = grant.reward
        # 领取需要连续多天，截止日前尚未解锁的签到档位不计入上下限。
        days = (goal.end - grant.available).days
        if row.label == "版本末签到" and rules.checkins.get("end"):
            amount = total(rules.checkins["end"][:days])
            if amount == Resources():
                continue
            row = reward(row.label, amount, estimated=row.estimated, source=row.source)
        elif row.limited_ticket and event in rules.release.pools:
            index = str(rules.release.pools.index(event) + 1)
            delayed = total(rules.checkins.get(index, ())[days:]).limited_ticket
            row = replace(row, limited_ticket=max(0, row.limited_ticket - delayed))
        future = now < start
        if row.limited_ticket:
            if future:
                row = replace(row, for_target_pool=True, note="仅限目标池")
            else:
                remaining = max(0, row.limited_ticket - (options.limited_ticket or 0))
                if not remaining:
                    continue
                row = replace(row, limited_ticket=remaining, note="仅限当期池")
        label = _activity_label(row, event)
        row = replace(row, label=label, end_at=f"{end:%m-%d}")
        (upcoming if future else ongoing).append((start if future else end, row))
    for mail in rules.release.mail:
        if now < at(mail.issued) < goal.until:
            upcoming.append((at(mail.issued), Reward(label=mail.label, diamond=mail.diamond, source="official",
                                                       note=f"{mail.issued:%m-%d} 发放")))

    def ordered(rows):
        return tuple(item for _, item in sorted(rows, key=lambda pair: (pair[0], pair[1].label)))

    return ordered(upcoming), ordered(ongoing)


def build_budget(rules: BudgetRules, role: EndfieldRole, options: BudgetOptions, now: datetime, *,
                 detail: dict, balances: dict[int, int], pools: tuple[PoolAnalysis, ...],
                 monthly_last: int | None = None, signed_days: int | None = None) -> PersonalBudget:
    now = now.astimezone(BEIJING)
    today = game_day(now)
    goal = resolve_goal(rules.release, options.target, now)
    monthly = monthly_last is not None and 0 <= now.timestamp() - monthly_last <= 48 * 3600
    claimed = monthly and monthly_last >= at(today).timestamp()
    tier = options.tier or ("小月卡" if monthly else "零氪")
    stock, source = stock_with_overrides(balances, options)
    small, up = pity_progress(pools, goal, rules, options.pity)
    fixed = regular_rewards(rules, detail, today, goal.end, tier, claimed)
    future, ongoing = event_rewards(rules, now, goal, options)
    extra = "--含额外" in options.flags
    signin = 0
    if extra or "--含月签" in options.flags:
        count = min(signed_days, today.day) if signed_days is not None else today.day - 1
        for day in dates(today, goal.end):
            if day.day == 1 and day != today:
                count = 0
            if day == today and count == today.day:
                continue
            count += 1
            signin += SIGN_IN.get(count, 0)
    periodic = PeriodicRewards(
        rules.credit * (goal.end - today).days if extra or "--含信用" in options.flags else 0,
        signin,
    )
    return PersonalBudget(
        version=rules.release.version, nickname=role.nickname,
        server=server_label(role.server_name or role.server_id), uid=role.role_id, target=goal.label,
        tier=tier, stock=stock, stock_source=source,
        remaining_guaranteed=(*fixed, *future), remaining_ongoing_unverified=ongoing,
        cleared_ongoing="--已清" in options.flags, cross_pool=goal.cross_pool,
        no_active_pool=goal.active is None, small_pity_pulls=small, up_pity_pulls=up, extra_periodic=periodic,
        exploration=exploration_estimate(detail, rules), detail_unavailable=not detail,
    )
