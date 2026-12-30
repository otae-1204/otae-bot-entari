from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class InvestmentResourceView:
    item_id: str
    name: str
    count: int
    icon_url: str = ""
    stamina_cost: float | None = None

    @property
    def estimated_stamina(self) -> float | None:
        if self.stamina_cost is None:
            return None
        return self.count * self.stamina_cost


@dataclass(frozen=True, slots=True)
class InvestmentCategoryView:
    key: str
    label: str
    stamina: float
    note: str = ""


@dataclass(frozen=True, slots=True)
class InvestmentContributionView:
    operator_id: str
    name: str
    portrait_url: str = ""
    rarity: int = 0
    body_stamina: float = 0.0
    skill_stamina: float = 0.0
    weapon_stamina: float = 0.0
    missing: tuple[str, ...] = ()
    exact_total_stamina: float | None = None

    @property
    def total_stamina(self) -> float:
        if self.exact_total_stamina is not None:
            return self.exact_total_stamina
        return self.body_stamina + self.skill_stamina + self.weapon_stamina


@dataclass(frozen=True, slots=True)
class AccountInvestmentView:
    nickname: str
    uid: str
    server_name: str = ""
    saved_at: str = ""
    source_revision: str = ""
    operator_count: int = 0
    equipped_weapon_count: int = 0
    character_exp: int = 0
    weapon_exp: int = 0
    gold: int = 0
    stamina: float = 0.0
    categories: tuple[InvestmentCategoryView, ...] = ()
    resources: tuple[InvestmentResourceView, ...] = ()
    contributions: tuple[InvestmentContributionView, ...] = ()
    covered_components: int = 0
    expected_components: int = 0
    missing: tuple[str, ...] = ()
    estimate: InvestmentEstimate | None = None
    declared_operator_count: int | None = None

    @property
    def complete(self) -> bool:
        return not self.missing and self.covered_components >= self.expected_components

    @property
    def coverage_label(self) -> str:
        if self.declared_operator_count and self.declared_operator_count != self.operator_count:
            return f"已返回 {self.operator_count}/{self.declared_operator_count} 名干员"
        if self.expected_components <= 0:
            return "暂无可统计的养成对象"
        return f"数据覆盖 {self.covered_components}/{self.expected_components} 项"

    @property
    def total_label(self) -> str:
        return "当前档案可见养成投入" if self.complete else "已知投入至少"


@dataclass(frozen=True, slots=True)
class InvestmentEstimate:
    gem_label: str
    gems: int
    gem_steps: int
    gem_expected: float
    gem_limit: int
    equips: int
    forge_steps: int
    forge_expected: float
    forge_limit: int
    materials: tuple[tuple[str, float], ...]
    incomplete: bool = False
