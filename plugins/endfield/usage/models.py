"""群内关卡成员使用率报告对象。

只读视图：不出现 QQ、游戏 UID、昵称、`role_id` 或样本级列表，
渲染层只消费这里的字段。
"""

from __future__ import annotations

import re

from dataclasses import (
    dataclass,
    field,
)
from time import (
    time,
)

FAMILY_MONUMENT = "monument"
FAMILY_WAR_ECHO = "war_echo"

FAMILY_LABELS = {
    FAMILY_MONUMENT: "影拓丰碑",
    FAMILY_WAR_ECHO: "战争回响",
}

DIFFICULTY_LABELS = {
    "normal": "普通",
    "hard": "困难",
    "cruel": "残酷",
    "ladder": "阶梯",   # fallback only: ladder stages show their tier, 「Lv Ⅷ」 (difficulty_label)
}


#: A ladder tier's numeral at the end of its stage name (「凶行揭明·三位一体Ⅷ」).
_TIER_NUMERAL = re.compile(r"([\u2160-\u216b])\s*$")


def difficulty_label(difficulty: str, stage_names: tuple[str, ...] = ()) -> str:
    """普通 / 困难 / 残酷; a ladder theme's stages by their tier, 「Lv Ⅷ」, when they share one (仓库所有者 #1237)."""
    if difficulty == "ladder":
        numerals = {match.group(1) for name in stage_names if (match := _TIER_NUMERAL.search(str(name or "")))}
        if len(numerals) == 1:
            return f"Lv {numerals.pop()}"
    return DIFFICULTY_LABELS.get(difficulty, difficulty)

@dataclass(frozen=True, slots=True)
class UsageStageKey:
    """一个可统计的关卡变体。"""

    family: str
    activity_id: str
    scope_id: str
    stage_id: str
    difficulty: str

    @property
    def identity(self) -> tuple[str, str, str, str, str]:
        return (
            self.family,
            self.activity_id,
            self.scope_id,
            self.stage_id,
            self.difficulty,
        )


@dataclass(frozen=True, slots=True)
class UsageOperator:
    operator_key: str
    name: str
    rarity: int
    profession: str
    sort_order: int
    avatar_url: str
    used_count: int
    sample_count: int
    usage_rate: float | None


@dataclass(frozen=True, slots=True)
class UsageTeamMember:
    operator_key: str
    name: str
    rarity: int
    avatar_url: str


@dataclass(frozen=True, slots=True)
class UsageTeam:
    members: tuple[UsageTeamMember, ...]
    count: int
    rate: float
    latest_ts: int = 0
    avg_pass_time: int = 0


@dataclass(frozen=True, slots=True)
class UsageStageReport:
    key: UsageStageKey
    stage_name: str
    activity_name: str
    scope_name: str
    difficulty: str
    scope: str
    sample_count: int
    bound_role_count: int
    coverage: float | None
    insufficient: bool
    operators: tuple[UsageOperator, ...] = ()
    teams: tuple[UsageTeam, ...] = ()
    team_combo_total: int = 0
    latest_record_ts: int = 0
    regions: tuple[str, ...] = ()
    generated_at: int = field(default_factory=lambda: int(time()))
    snapshot_updated_at: int = 0
    subject_label: str = ""

    @property
    def family_label(self) -> str:
        return FAMILY_LABELS.get(self.key.family, self.key.family)

    @property
    def difficulty_label(self) -> str:
        return difficulty_label(self.difficulty, (self.stage_name,))


@dataclass(frozen=True, slots=True)
class UsageStageSummary:
    """概览卡里的一关：样本数与全部干员的使用率（``leads`` 是其中前 3 名）；关卡很少时另带常用队伍。"""

    stage_name: str
    stage_id: str
    difficulty: str
    sample_count: int
    insufficient: bool
    leads: tuple[UsageOperator, ...] = ()
    bound_role_count: int = 0
    operators: tuple[UsageOperator, ...] = ()
    teams: tuple[UsageTeam, ...] = ()
    team_combo_total: int = 0


@dataclass(frozen=True, slots=True)
class UsageOverviewReport:
    family: str
    activity_name: str
    scope_name: str
    difficulty: str
    scope: str
    bound_role_count: int
    stages: tuple[UsageStageSummary, ...] = ()
    recorded_role_count: int = 0
    regions: tuple[str, ...] = ()
    generated_at: int = field(default_factory=lambda: int(time()))
    snapshot_updated_at: int = 0
    latest_record_ts: int = 0
    subject_label: str = ""

    @property
    def family_label(self) -> str:
        return FAMILY_LABELS.get(self.family, self.family)

    @property
    def difficulty_label(self) -> str:
        return difficulty_label(self.difficulty, tuple(stage.stage_name for stage in self.stages))


@dataclass(frozen=True, slots=True)
class UsageHistoryEntry:
    """历史卡里的一期：赛季 + 轮换。"""

    activity_id: str
    activity_name: str
    scope_id: str
    scope_name: str
    stage_count: int
    done_stage_count: int
    recorded_role_count: int
    bound_role_count: int
    coverage: float | None
    latest_record_ts: int
    scope_start_ts: int = 0
    scope_end_ts: int = 0
    current: bool = False


@dataclass(frozen=True, slots=True)
class UsageHistoryReport:
    """跨全部期次合并后的干员总使用率。"""

    family: str
    scope: str
    difficulty: str
    bound_role_count: int
    sample_count: int = 0
    recorded_role_count: int = 0
    period_count: int = 0
    operators: tuple[UsageOperator, ...] = ()
    teams: tuple[UsageTeam, ...] = ()
    team_combo_total: int = 0
    latest_record_ts: int = 0
    entries: tuple[UsageHistoryEntry, ...] = ()
    regions: tuple[str, ...] = ()
    generated_at: int = field(default_factory=lambda: int(time()))
    snapshot_updated_at: int = 0
    subject_label: str = ""

    @property
    def family_label(self) -> str:
        return FAMILY_LABELS.get(self.family, self.family)

    @property
    def difficulty_label(self) -> str:
        return DIFFICULTY_LABELS.get(self.difficulty, self.difficulty)
