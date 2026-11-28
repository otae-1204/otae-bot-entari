"""图鉴查询的数据结构：只放 dataclass。

`tests/test_architecture.py` 对 `models.py` 的禁令照旧生效：不 import
`arclet.entari`、`otae_bot.messaging`，也不 import 路径含 `rendering` 的模块。
索引 dataclass 放在这里，`draw` / `service` 就不必为了类型去 import 带锁的 `index.py`。
"""

from __future__ import annotations

from dataclasses import dataclass, field

from ..catalog.aliases import normalize_alias_text
from ..catalog.models import TermStyleView


@dataclass(frozen=True, slots=True)
class IndexEntry:
    """一条可检索的图鉴条目。索引里只放名字、短描述与图标，不放长正文。"""

    kind: str
    key: str
    display_name: str
    extra_names: tuple[str, ...] = ()
    listed: bool = True
    summary: str = ""
    group: str = ""
    icon_url: str = ""
    rarity: int = 0
    subtitle: str = ""
    facet: str = ""
    """A second grouping next to ``group`` (敌人: ``group`` the strength, ``facet`` the faction)."""


@dataclass(frozen=True, slots=True)
class EncyclopediaIndex:
    """按 (revision, kind) 分片建出来的索引；`types` 是目录分组名。"""

    kind: str
    revision: str
    entries: tuple[IndexEntry, ...] = ()
    types: tuple[tuple[str, str], ...] = ()
    redirects: frozenset[str] = frozenset()
    facets: tuple[tuple[str, str], ...] = ()
    """Groups of the second dimension (``IndexEntry.facet``), keys distinct from ``types``'."""
    type_label: str = ""
    facet_label: str = ""
    """What the two groupings are called (「强度」 / 「阵营」); empty for a single grouping."""

    def exact_names(self, kind: str, query: str) -> tuple[str, ...]:
        """规范化后全等命中；返回正式名元组，别名添加据此拒绝歧义。"""
        normalized = normalize_alias_text(query)
        if not normalized:
            return ()
        names = {
            entry.display_name
            for entry in self.entries
            if entry.kind == kind
            and normalize_alias_text(entry.display_name) == normalized
        }
        return tuple(sorted(names))

    def type_name(self, key: str) -> str:
        for type_key, name in self.types:
            if type_key == str(key):
                return name
        return ""

    def group_entries(self, group: str) -> tuple[IndexEntry, ...]:
        if self.is_facet(group):
            return tuple(entry for entry in self.entries if entry.facet == str(group))
        return tuple(entry for entry in self.entries if entry.group == str(group))

    def is_facet(self, key: str) -> bool:
        return any(facet_key == str(key) for facet_key, _name in self.facets)


@dataclass(slots=True)
class CatalogItem:
    key: str
    name: str
    icon_url: str = ""
    rarity: int = 0
    subtitle: str = ""
    section: str = ""
    """The sub-heading this item goes under inside an opened group (the other grouping's name)."""


@dataclass(slots=True)
class CatalogGroup:
    key: str
    name: str
    count: int = 0
    items: tuple[CatalogItem, ...] = ()


@dataclass(slots=True)
class EncyclopediaCatalogView:
    kind: str
    title: str
    groups: tuple[CatalogGroup, ...] = ()
    total: int = 0
    source: str = "akedata"
    revision: str = ""
    page_number: int = 1
    page_count: int = 1
    facet_groups: tuple[CatalogGroup, ...] = ()
    """The other grouping's groups (counts only), drawn as their own panel."""
    group_label: str = ""
    facet_label: str = ""


@dataclass(slots=True)
class RecipeItemView:
    """配方里的一种物品：名字、数量、图标与稀有度（画卡用）。"""

    item_id: str
    name: str
    count: int = 1
    icon_url: str = ""
    rarity: int = 0


@dataclass(slots=True)
class RecipeView:
    """一条设备配方（FactoryMachineCraftTable）：哪台设备、一轮几秒、原料与产物。"""

    machine: str
    seconds: float | None = None
    inputs: tuple[RecipeItemView, ...] = ()
    outputs: tuple[RecipeItemView, ...] = ()


@dataclass(slots=True)
class ItemUseView:
    """下游用途：用本物品作原料的配方产出的物品，与加工它的设备。"""

    product: RecipeItemView
    machine: str = ""


@dataclass(slots=True)
class ItemView:
    item_id: str
    name: str
    type_name: str = ""
    rarity: int = 0
    icon_url: str = ""
    description: str = ""
    deco_description: str = ""
    obtain_ways: tuple[str, ...] = ()
    no_obtain_hint: str = ""
    recipes: tuple[RecipeView, ...] = ()
    uses: tuple[ItemUseView, ...] = ()
    specs: tuple[tuple[str, str], ...] = ()
    """看情况才有的数值（电池：供电功率 / 持续时间；设备：耗电 / 占地 / 可加工配方），``(标签, 值)``。"""
    spec_title: str = ""
    source: str = "akedata"
    revision: str = ""


@dataclass(slots=True)
class PropView:
    item_id: str
    name: str
    type_name: str = ""
    bucket: str = ""
    rarity: int = 0
    icon_url: str = ""
    effect_lines: tuple[str, ...] = ()
    duration: float | None = None
    is_persistent: bool = False
    cooldown: float | None = None
    cast_time: float | None = None
    charge_count: int | None = None
    recover_upper_count: int | None = None
    term_styles: dict[str, TermStyleView] = field(default_factory=dict)
    source: str = "akedata"
    revision: str = ""


@dataclass(slots=True)
class EnemyAbilityView:
    name: str = ""
    description: str = ""


@dataclass(slots=True)
class EnemyResistanceView:
    """与关卡卡同形：`percent` 是受伤比例，颜色不带 `#`。"""

    element: str
    label: str
    percent: float | None = None
    color: str = ""


@dataclass(slots=True)
class EnemyStatView:
    """一个等级节点上的基础数值；属性类型与关卡卡同口径（0 等级 / 1 生命 / 2 攻击 / 3 防御）。"""

    level: int
    hp: int | None = None
    attack: int | None = None
    defense: int | None = None


@dataclass(slots=True)
class EnemyView:
    template_id: str
    name: str = ""
    nickname: str = ""
    description: str = ""
    display_type: int = 0
    display_type_name: str = ""
    icon_url: str = ""
    abilities: tuple[EnemyAbilityView, ...] = ()
    resistances: tuple[EnemyResistanceView, ...] = ()
    resistance_template_count: int = 0
    distributions: tuple[str, ...] = ()
    distribution_count: int = 0
    variant_count: int = 0
    stats: tuple[EnemyStatView, ...] = ()
    stat_node_count: int = 0
    poise: int | None = None
    tower_attack: float | None = None
    source: str = "akedata"
    revision: str = ""


# 一条技能文案对词条的作用方式；渲染顺序也按这个顺序。
TERM_SOURCE_ROLES: tuple[str, ...] = ("apply", "enhance", "trigger", "consume")
TERM_SOURCE_ROLE_NAMES = {
    "apply": "施加",
    "enhance": "增强",
    "trigger": "触发",
    "consume": "消耗",
    "mention": "提及",
}


@dataclass(slots=True)
class TermSourceView:
    name: str
    skill: str = ""
    role: str = "apply"
    kind: str = ""


@dataclass(slots=True)
class TermValueRow:
    """词条数值表的一行：四个异常等级各一个值，或一个固定值（len == 1）。"""

    label: str
    values: tuple[str, ...] = ()
    calc: str = ""


@dataclass(slots=True)
class TermView:
    term_id: str
    name: str = ""
    family_id: str = ""
    family: str = ""
    color: str = ""
    icon_url: str = ""
    summary: str = ""
    related: tuple[str, ...] = ()
    # 关联词条的中文名，与 `related` 一一对应；画卡片用它，查数据用 id。
    related_names: tuple[str, ...] = ()
    sources: tuple[TermSourceView, ...] = ()
    source_total: int = 0
    mention_total: int = 0
    values: tuple[TermValueRow, ...] = ()
    values_note: str = ""
    source: str = "akedata"
    revision: str = ""


@dataclass(slots=True)
class ArchiveContentBlock:
    """档案正文的一段：``text``（保留 ``<@nar.*>`` / ``<@qu.key>`` / ``<@strike>`` 标签，``align`` 为
    center / right / 空）、``image``（插图地址）或 ``break``（空行）。"""

    kind: str
    text: str = ""
    align: str = ""
    image_url: str = ""


@dataclass(slots=True)
class ArchiveEntryView:
    item_id: str
    name: str = ""
    page_name: str = ""
    category_name: str = ""
    group_name: str = ""
    group_sub_name: str = ""
    icon_url: str = ""
    version: str = ""
    content_title: str = ""
    content: tuple[ArchiveContentBlock, ...] = ()
    source: str = "akedata"
