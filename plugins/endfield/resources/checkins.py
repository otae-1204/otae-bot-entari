"""签到按领取顺序取奖励，赠送月卡按国服游戏日分摊。"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta

from ..announcements.models import BEIJING
from ..rendering.resource_models import Resources
from .models import Period, Tables
from .periodic import bundles, resources

CHECKIN_TABLES = ("CheckInInfoTable", "TimeRangeTable")


def game_day(now: datetime) -> date:
    return (now.astimezone(BEIJING) - timedelta(hours=4)).date()


def checkin_stages(tables: Tables, key: str) -> list[dict]:
    stages = tables["CheckInRewardTable"][key]["stageList"]
    limit = tables.get("CheckInInfoTable", {}).get(key, {}).get("maxRewardCnt") or 0
    ordered = sorted(stages, key=lambda stage: stage.get("day", 0))
    return ordered[:limit] if limit > 0 else ordered


def checkin_window(tables: Tables, key: str) -> Period | None:
    activity = tables["ActivityTable"].get(key, {})
    # 早期配置没有 timeId，活动说明与时间表沿用相同的活动名。
    instruction = (activity.get("instructionId") or "").removeprefix("instru_")
    ranges = tables.get("TimeRangeTable", {})
    for time_id in (activity.get("timeId"), f"time_{key}", f"time_{instruction}"):
        windows = ranges.get(time_id, {}).get("timeRangeList")
        if windows:
            # 多个地区分别配置时间，只取国服，不能把重复窗口相加。
            window = windows[0]
            start, end = (
                datetime.strptime(window[field], "%Y/%m/%d %H:%M:%S").replace(tzinfo=BEIJING)
                for field in ("openTime", "closeTime")
            )
            last = game_day(end - timedelta(seconds=1))
            return Period("", game_day(start), last + timedelta(days=1), int(start.timestamp()), int(end.timestamp()))
    return None


@dataclass(frozen=True, slots=True)
class FreePass:
    window: Period
    rewards: tuple[Resources, ...]

    def between(self, start: date, end: date) -> tuple[Resources, ...]:
        """领取序号从活动首个游戏日起算，版本切换不重置。"""
        first = max(start, self.window.start)
        stop = min(end, self.window.end)
        if first >= stop:
            return ()
        return self.rewards[(first - self.window.start).days:(stop - self.window.start).days]


def free_passes(builds: tuple[Tables, ...]) -> dict[str, FreePass]:
    # 同一活动可能在多个版本中出现，也可能跨版后从新表中消失。
    passes = {}
    for tables in reversed(builds):
        for key in tables["CheckInRewardTable"]:
            if key in passes or tables["ActivityTable"].get(key, {}).get("panelId") != "ActivityFreeMonthlyPass":
                continue
            window = checkin_window(tables, key)
            if window is not None:
                amounts = tuple(
                    resources(bundles(tables["RewardTable"][stage["rewardId"]]))
                    for stage in checkin_stages(tables, key)
                )
                passes[key] = FreePass(window, amounts)
    return passes
