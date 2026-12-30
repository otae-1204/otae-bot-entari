from __future__ import annotations

from dataclasses import dataclass

from ..detail.models import AccountOperatorView


@dataclass(frozen=True, slots=True)
class Talent:
    name: str
    icon: str
    level: int
    maximum: int


@dataclass(frozen=True, slots=True)
class Term:
    name: str
    level: int
    maximum: int
    base: int
    matched: bool
    attr: str
    relevance: str = "core"

    @property
    def exempt(self) -> bool:
        return self.relevance != "core"


@dataclass(frozen=True, slots=True)
class Stat:
    label: str
    value: str
    level: int
    maximum: int
    relevance: str


@dataclass(frozen=True, slots=True)
class Panel:
    main: str
    sub: str
    abilities: dict[str, int]
    attack: int
    hp: int
    defense: int
    base_attack: int
    weapon_attack: int
    base_hp: int
    attack_bonus: float
    ability_bonus: float
    advanced: tuple[tuple[str, str], ...]


@dataclass(frozen=True, slots=True)
class OperatorScore:
    operator_key: str
    name: str
    english: str
    portrait: str
    category: str
    stage: int
    body_pct: float
    gear_pct: float
    potential: int
    weapon_name: str
    weapon_potential: int
    pot_bonus: float
    rank_score: float
    active_suit: str
    active_form: str
    attack: int
    main_attr: str
    main_value: int
    skill_gap: int
    forge: int
    forge_max: int
    all_forge: int
    all_max: int


@dataclass(frozen=True, slots=True)
class OperatorBuild:
    operator: AccountOperatorView
    score: OperatorScore
    panel: Panel
    talents: tuple[Talent, ...]
    trust: Talent
    trust_bonus: str
    terms: tuple[Term, ...]
    slots: tuple[tuple[Stat, ...], ...]
    direction: str
    progress: tuple[float, ...]
    gem_maxed: bool
    full_equips: int
    unforgeable_slots: tuple[str, ...]
    suggestions: tuple[tuple[str, str, str], ...]

    @property
    def matched(self) -> int:
        return sum(t.matched and not t.exempt for t in self.terms)

    @property
    def required(self) -> int:
        return sum(not t.exempt for t in self.terms)

    @property
    def suit_label(self) -> str:
        if self.score.active_suit:
            return self.score.active_suit + " 3 件套"
        return "装备未齐" if self.operator.equipped_count < 4 else "散搭"


# 主力人数：总览名单、养成进度和账号榜均分共用。
TEAM_SIZE = 9

@dataclass(frozen=True, slots=True)
class AccountScore:
    nickname: str
    avatar: str
    authority: int
    operator_count: int
    high_count: int
    top4_body_avg: float
    team_body_avg: float
    team_rank_avg: float
    team_base_avg: float
    stage_90p: int
    stage_90: int
    stage_80: int
    stage_60: int
    m3_total: int
    gem_maxed: int
    full_equips: int
    stamina: float | None

    @property
    def stages(self) -> tuple[int, ...]:
        return self.stage_90p, self.stage_90, self.stage_80, self.stage_60


@dataclass(frozen=True, slots=True)
class BuildReport:
    uid: str
    server: str
    world_level: int
    version: str
    account: AccountScore
    operators: tuple[OperatorBuild, ...]
    missing: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class BuildEntry:
    account: AccountScore
    operator: OperatorScore | None
    mine: bool
    achieved_at: int
    rank: int = 0
    server_id: str = ""


@dataclass(frozen=True, slots=True)
class Ranking:
    scope: str
    mode: str
    bindings: int
    total: int
    average: float
    stages: tuple[int, ...]
    rows: tuple[BuildEntry, ...]
    mine: BuildEntry | None
    servers: tuple[str, ...] = ()
