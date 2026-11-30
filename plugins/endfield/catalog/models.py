from __future__ import annotations

from dataclasses import dataclass, field


LEVEL_COLUMNS: tuple[tuple[int, str], ...] = (
    (9, "Lv9"),
    (10, "M1"),
    (11, "M2"),
    (12, "M3"),
)


@dataclass(slots=True)
class SkillLevelView:
    label: str
    level: int
    values: dict[str, str] = field(default_factory=dict)
    cooldown: str = "--"
    cost: str = "--"
    charge: str = "--"
    description: str = ""


@dataclass(slots=True)
class SkillView:
    skill_id: str
    title: str
    icon_id: str = ""
    category: str = "技能"
    description: str = ""
    form_descriptions: list[tuple[str, str]] = field(default_factory=list)
    levels: list[SkillLevelView] = field(default_factory=list)
    extra_levels: dict[str, list[SkillLevelView]] = field(default_factory=dict)
    icon_fallbacks: tuple[str, ...] = ()
    preserve_metric_rows: bool = False


@dataclass(slots=True)
class EffectView:
    effect_id: str
    title: str
    description: str
    kind: str
    icon_url: str = ""
    icon_fallbacks: tuple[str, ...] = ()


@dataclass(slots=True)
class TermStyleView:
    term: str
    color: str = ""
    icon_url: str = ""


@dataclass(slots=True)
class SkillMetricRow:
    """One row of a skill's value table: a value per level column (``LEVEL_COLUMNS``)."""

    name: str
    values: list[str]
    #: Index into ``SkillDetailView.forms``; -1 for a value every form shares.
    form: int = -1
    #: A cooldown: the smallest value is the best one.
    cooldown: bool = False


@dataclass(slots=True)
class SkillFormView:
    """A skill form (``conditionId`` of the skill group, e.g. 诀's 阵诀·智 / 阵诀·意)."""

    condition_id: str
    name: str
    icon_id: str = ""
    description: str = ""


@dataclass(slots=True)
class SkillDetailView:
    skill_id: str
    title: str
    category: str
    icon_id: str = ""
    #: Rich text with its original line breaks and ``- `` list items.
    description: str = ""
    #: Fixed values of the card head, e.g. ``("技力消耗", "100")``.
    header_specs: list[tuple[str, str]] = field(default_factory=list)
    #: Every value in the official order; same-named values of different forms stay apart.
    metrics: list[SkillMetricRow] = field(default_factory=list)
    forms: list[SkillFormView] = field(default_factory=list)
    icon_fallbacks: tuple[str, ...] = ()


@dataclass(slots=True)
class OperatorDetailView:
    """The detail card's own data (AKEData): skills by form, multi-line talent and potential text."""

    skills: list[SkillDetailView] = field(default_factory=list)
    #: Talent effect id → description with line breaks.
    talent_texts: dict[str, str] = field(default_factory=dict)
    #: Potential level (1–5) → description with line breaks.
    potential_texts: dict[int, str] = field(default_factory=dict)
    main_attribute: str = ""
    sub_attribute: str = ""
    #: Column labels of the value tables (other sources may show other levels than Lv9–M3).
    level_labels: list[str] = field(default_factory=lambda: [label for _, label in LEVEL_COLUMNS])


@dataclass(slots=True)
class OperatorView:
    name: str
    slug: str
    operator_id: str
    english_name: str = ""
    rarity: int = 0
    profession: str = "未知职业"
    damage_type: str = "未知属性"
    weapon_type: str = "未知武器"
    species: str = "未知种族"
    species_label: str = "种族"
    tags: list[str] = field(default_factory=list)
    icon_url: str = ""
    round_icon_url: str = ""
    portrait_url: str = ""
    skills: list[SkillView] = field(default_factory=list)
    talents: list[EffectView] = field(default_factory=list)
    potentials: list[EffectView] = field(default_factory=list)
    term_styles: dict[str, TermStyleView] = field(default_factory=dict)
    source_version: str = ""
    source_name: str = ""
    #: AKEData only: the detail card's per-form skill data (other sources leave it empty).
    detail: OperatorDetailView | None = None


@dataclass(slots=True)
class WeaponSkillLevelView:
    level: int
    values: dict[str, float | int | str] = field(default_factory=dict)


@dataclass(slots=True)
class WeaponSkillView:
    title: str
    description: str = ""
    levels: list[WeaponSkillLevelView] = field(default_factory=list)
    skill_id: str = ""                 # SkillPatchTable id: ``sk_wpn_*`` is the weapon's own (专精) skill


@dataclass(slots=True)
class WeaponView:
    name: str
    slug: str
    title: str
    weapon_id: str = ""
    source_name: str = "api.fz.wiki"
    english_name: str = ""
    rarity: int = 0
    weapon_type: str = "未知武器"
    operator_names: list[str] = field(default_factory=list)
    operators: list[tuple[str, str]] = field(default_factory=list)   # (character id, name), recommendation order
    atk_levels: list[tuple[int, int]] = field(default_factory=list)  # (weapon level, base attack), every level
    max_level: int = 0
    max_atk: int | str = "--"
    icon_url: str = ""
    skills: list[WeaponSkillView] = field(default_factory=list)
    rich_text_styles: dict[str, dict] = field(default_factory=dict)
    rich_text_links: dict[str, dict] = field(default_factory=dict)
    source_version: str = ""


@dataclass(slots=True)
class OperatorCatalogItemView:
    name: str
    title: str
    operator_id: str = ""
    english_name: str = ""
    rarity: int = 0
    element: str = ""
    element_color: str = "#888888"
    profession: str = ""
    weapon_type: str = ""
    icon_url: str = ""
    element_icon_url: str = ""
    profession_icon_url: str = ""
    weapon_type_icon_url: str = ""
    #: added in the current minor version
    is_new: bool = False


@dataclass(slots=True)
class OperatorCatalogProfessionView:
    name: str
    icon_url: str = ""
    items: list[OperatorCatalogItemView] = field(default_factory=list)


@dataclass(slots=True)
class OperatorCatalogElementView:
    name: str
    color: str = "#888888"
    icon_url: str = ""
    professions: list[OperatorCatalogProfessionView] = field(default_factory=list)


@dataclass(slots=True)
class OperatorCatalogView:
    title: str
    elements: list[OperatorCatalogElementView] = field(default_factory=list)
    total_count: int = 0
    element_filter: str = ""
    profession_filter: str = ""
    source_version: str = ""
    source_name: str = "api.fz.wiki"


@dataclass(slots=True)
class WeaponCatalogItemView:
    name: str
    title: str
    weapon_id: str = ""
    english_name: str = ""
    rarity: int = 0
    weapon_type: str = ""
    max_level: int = 0
    max_atk: int | str = "--"
    icon_url: str = ""
    weapon_type_icon_url: str = ""
    substrate_icon_url: str = ""
    terms_main: list[str] = field(default_factory=list)
    terms_sub: list[str] = field(default_factory=list)
    terms_skill: list[str] = field(default_factory=list)
    #: added in the current minor version
    is_new: bool = False


@dataclass(slots=True)
class WeaponCatalogGroupView:
    name: str
    icon_url: str = ""
    items: list[WeaponCatalogItemView] = field(default_factory=list)


@dataclass(slots=True)
class WeaponCatalogView:
    title: str
    groups: list[WeaponCatalogGroupView] = field(default_factory=list)
    total_count: int = 0
    weapon_type_filter: str = ""
    source_version: str = ""
    source_name: str = "api.fz.wiki"


@dataclass(slots=True)
class EquipmentStatView:
    label: str
    value: str
    values: list[str] = field(default_factory=list)
    icon_key: str = ""
    is_base: bool = False              # the base 防御力 line: not forged, shown in the header


@dataclass(slots=True)
class EquipmentPieceView:
    name: str
    slot_type: str = "装备"
    icon_url: str = ""
    equipment_id: str = ""
    rarity: int = 0
    stat_labels: list[str] = field(default_factory=list)   # its forge stats, for the small icons


@dataclass(slots=True)
class EquipmentView:
    name: str
    title: str
    equipment_id: str = ""
    rarity: int = 0
    max_level: int = 0
    part_type: str = ""
    slot_type: str = "装备"
    suit_name: str = ""
    group_name: str = ""
    description: str = ""
    flavor: str = ""
    icon_url: str = ""
    stats: list[EquipmentStatView] = field(default_factory=list)
    suit_required_count: int = 0
    suit_description: str = ""
    suit_pieces: list[EquipmentPieceView] = field(default_factory=list)
    acquisition: str = "未知方式"
    term_styles: dict[str, TermStyleView] = field(default_factory=dict)
    source_version: str = ""
    source_name: str = "api.fz.wiki"


@dataclass(slots=True)
class EquipmentCatalogAttributeView:
    label: str
    value: str = ""
    role: str = ""


@dataclass(slots=True)
class EquipmentCatalogItemView:
    name: str
    title: str
    group_name: str
    equipment_id: str = ""
    level: int = 0
    rarity: int = 0
    slot_type: str = "装备"
    icon_url: str = ""
    attributes: list[EquipmentCatalogAttributeView] = field(default_factory=list)
    main_attribute: str = ""
    sub_attribute: str = ""
    #: added in the current minor version
    is_new: bool = False


@dataclass(slots=True)
class EquipmentCatalogGroupView:
    name: str
    items: list[EquipmentCatalogItemView] = field(default_factory=list)
    suit_name: str = ""
    suit_required_count: int = 0
    suit_effect_description: str = ""


@dataclass(slots=True)
class EquipmentCatalogView:
    title: str
    groups: list[EquipmentCatalogGroupView] = field(default_factory=list)
    total_count: int = 0
    rarity_filter: str = "gold"
    attribute_filter: str = ""
    source_version: str = ""
    source_name: str = "api.fz.wiki"


@dataclass(slots=True)
class LoadoutPanelStatView:
    key: str
    label: str
    value: str
    detail: str = ""


@dataclass(slots=True)
class LoadoutEquipmentView:
    name: str
    slot_type: str
    enhance_levels: tuple[int, ...] = ()
    icon_url: str = ""
    equipment_id: str = ""
    suit_name: str = ""
    stats: list[EquipmentStatView] = field(default_factory=list)
    #: each stat's forge level, aligned with ``stats`` (``None``: a line that isn't forged)
    stat_forges: list[int | None] = field(default_factory=list)


@dataclass(slots=True)
class LoadoutEffectView:
    source: str
    description: str
    active: bool = False


@dataclass(slots=True)
class LoadoutStatusLevelView:
    level: int
    value: str
    detail: str
    duration: str


@dataclass(slots=True)
class LoadoutStatusEffectView:
    name: str
    source: str
    forced: bool = False
    levels: list[LoadoutStatusLevelView] = field(default_factory=list)
    note: str = ""


@dataclass(slots=True)
class LoadoutView:
    operator_name: str
    weapon_name: str
    operator_level: int
    operator_potential: int
    weapon_level: int
    weapon_potential: int
    main_attribute: str
    sub_attribute: str
    weapon_type: str
    #: the weapon's base attack at its level
    weapon_attack: int = 0
    #: (name, level) of each weapon skill as applied
    weapon_skills: list[tuple[str, int]] = field(default_factory=list)
    #: (suit name, pieces required) of each suit whose set effect is active
    active_suits: list[tuple[str, int]] = field(default_factory=list)
    operator_icon_url: str = ""
    weapon_icon_url: str = ""
    operator_id: str = ""
    weapon_id: str = ""
    equipment: list[LoadoutEquipmentView] = field(default_factory=list)
    primary_stats: list[LoadoutPanelStatView] = field(default_factory=list)
    ability_stats: list[LoadoutPanelStatView] = field(default_factory=list)
    advanced_stats: list[LoadoutPanelStatView] = field(default_factory=list)
    status_effect_bonus: float = 0.0
    status_effects: list[LoadoutStatusEffectView] = field(default_factory=list)
    effects: list[LoadoutEffectView] = field(default_factory=list)
    source_version: str = ""
    term_styles: dict[str, TermStyleView] = field(default_factory=dict)
    source_name: str = "api.fz.wiki"


@dataclass(slots=True)
class AttendanceRewardView:
    name: str
    count: int = 1
    icon_url: str = ""


@dataclass(slots=True)
class AttendanceMilestoneView:
    day: int
    count: int
    icon_url: str = ""


# Same wording as the Arknights card: both games share one sign-in result, so the
# headline never echoes the raw API message (which may be an untranslated error).
ATTENDANCE_STATUS_LABELS = {
    "success": "签到成功",
    "already": "今日已签到",
    "failed": "签到失败",
}


@dataclass(slots=True)
class AttendanceRoleView:
    nickname: str
    uid: str
    server_name: str
    status: str
    message: str
    rewards: list[AttendanceRewardView] = field(default_factory=list)
    monthly_count: int | None = None
    calendar_days: int | None = None
    milestones: list[AttendanceMilestoneView] = field(default_factory=list)

    @property
    def status_label(self) -> str:
        return ATTENDANCE_STATUS_LABELS.get(self.status, "签到失败")


@dataclass(slots=True)
class AttendanceCardView:
    roles: list[AttendanceRoleView] = field(default_factory=list)
    generated_at: str = ""


@dataclass(slots=True)
class DailyAccountView:
    nickname: str
    uid: str
    server_name: str
    avatar_url: str = ""
    account_level: int | None = None
    stamina_current: int | None = None
    stamina_max: int | None = None
    stamina_recover_text: str = ""
    daily_current: int | None = None
    daily_max: int | None = None
    weekly_current: int | None = None
    weekly_max: int | None = None
    bp_level: int | None = None
    bp_max: int | None = None
    status: str = "ok"
    message: str = ""


@dataclass(slots=True)
class DailyDashboardView:
    accounts: list[DailyAccountView] = field(default_factory=list)
    generated_at: str = ""


@dataclass(slots=True)
class GachaHistoryItemView:
    time: str
    pool_name: str
    item_name: str
    rarity: int
    item_type: str
    detail: str = ""
    icon_path: str = ""


@dataclass(slots=True)
class GachaHistoryView:
    nickname: str
    uid: str
    server_name: str
    page: int
    total_pages: int
    total: int
    pool_filter: str = ""
    items: list[GachaHistoryItemView] = field(default_factory=list)


# ----- 蚀刻章/奖章（medal）模块 -----

@dataclass(slots=True)
class MedalItemView:
    medal_id: str
    name: str
    category_name: str = ""
    group_name: str = ""
    init_level: int = 0
    max_level: int = 0
    can_be_upgraded: bool = False
    can_be_plated: bool = False
    order: int = 0
    icon_url: str = ""
    description: str = ""
    condition: str = ""
    plate_condition: str = ""
    tier_desc: dict[int, str] = field(default_factory=dict)
    tier_cond: dict[int, str] = field(default_factory=dict)
    next_description: str = ""
    next_condition: str = ""
    next_icon_url: str = ""


@dataclass(slots=True)
class MedalSnapshotView:
    """奖章全量快照：既是版本对比基线，也是命令读取的性能缓存。"""
    medals: list[MedalItemView] = field(default_factory=list)
    version: str = ""                       # FZ 根条目 updatedAt[:10] 标签
    fetched_at: int = 0
    source: str = "fz"
    total_count: int = 0
    level_counts: dict[int, int] = field(default_factory=dict)      # {max_level: 数量}
    platable_count: int = 0
    upgradable_count: int = 0
    category_counts: dict[str, int] = field(default_factory=dict)   # {category_name: 数量}
    source_revision: str = ""             # 完整来源修订指纹；空值表示需要补全刷新


@dataclass(slots=True)
class MedalBaselineView:
    """版本对比基线：akedata 上一游戏版本的 achv_id 集合（源和源对比的 previous 方）。

    与本地 current 快照同为 akedata 源数据，口径一致；只存 diff 所需的 id 黑名单，
    不含名字/图标（新增章展示信息取自 current）。version 用 major.minor（如「1.3」）。
    """
    version: str = ""                       # 上一游戏版本 major.minor 标签
    version_id: str = ""                    # 完整 manifest id，如 "1.3.3@8190425-29"
    ids: list[str] = field(default_factory=list)   # 上一版本全部 achv_id
    fetched_at: int = 0


@dataclass(slots=True)
class MedalDiffView:
    """F1 版本对比视图：当前快照 + 相较上一版本的新增奖章。"""
    current: MedalSnapshotView = field(default_factory=MedalSnapshotView)
    previous_version: str = ""
    new_medals: list[MedalItemView] = field(default_factory=list)


# ----- Phase 2：个人缺章（F2） -----

@dataclass(slots=True)
class MedalProgressView:
    """SDK 玩家奖章进度归一化，按 medal_id 索引。"""
    medal_id: str = ""
    level: int = 0
    plated: bool = False
    init_level: int = 0       # achievementData.initLevel：用于校正森空岛 level 偏移（initLevel>1 时）
    plated_icon: str = ""     # achievementData.platedIcon：镀层后图标（未镀层双卡右卡用）


MEDAL_WALL_MAX_SLOTS = 10  # 森空岛 achieve.display 展示位上限；解析与渲染共用


@dataclass(slots=True)
class MedalWallItemView:
    """奖章墙的一格：账号在游戏名片里公开展示的一枚已获得奖章。

    ``slot`` 是森空岛 ``achieve.display`` 的展示位序号（1 起），决定蜂窝排布顺序；
    ``icon_url`` 优先为 AKEData 原图，``fallback_icon_url`` 保留同档位的森空岛图标。
    """
    slot: int = 0
    medal_id: str = ""        # achievementData.id（hex = md5(achv_id)）
    name: str = ""
    icon_url: str = ""
    level: int = 0            # 校正后的实际档位
    plated: bool = False
    fallback_icon_url: str = ""


@dataclass(slots=True)
class MedalMissingView:
    """F2 个人缺章视图：未获得 / 未升满 / 未镀层。"""
    nickname: str = ""
    uid: str = ""
    server_name: str = ""
    snapshot_version: str = ""
    total_count: int = 0
    owned_count: int = 0
    not_obtained: list[MedalItemView] = field(default_factory=list)
    not_maxed: list[MedalItemView] = field(default_factory=list)
    not_plated: list[MedalItemView] = field(default_factory=list)
    not_obtained_count: int = 0       # 截断前的真实未获得总数（统计区用，非显示条目数）
    not_maxed_count: int = 0          # 截断前的真实未升满总数
    not_plated_count: int = 0         # 截断前的真实未镀层总数
    truncated: bool = False
    shown_count: int = 0
    level_counts: dict[int, int] = field(default_factory=dict)
    wall: list[MedalWallItemView] = field(default_factory=list)   # 账号展示的奖章墙（最多 10 格）


# ----- 档案库（archive）模块 -----
# 有效范围 = PrtsPage 三大页签（中枢档案/见闻辑录/音像存档）下的 PrtsAllItem 条目；
# 任务文本/地图文本（DialogTextTable/LevelDescTable 合成的虚拟分类）不计入。

@dataclass(slots=True)
class ArchiveItemView:
    item_id: str                       # nar_* id
    name: str = ""
    page_id: str = ""                  # PrtsPage pageType：document|multi_media|text（=条目 type）
    page_name: str = ""                # 中枢档案/音像存档/见闻辑录
    category_id: str = ""              # PrtsCategory categoryId
    category_name: str = ""            # 中枢档案/调查报告/纸质记录/电子档案/藏品/多媒体
    group_id: str = ""                 # PrtsFirstLv firstLvId
    group_name: str = ""
    group_sub_name: str = ""
    item_type: str = ""                # PrtsAllItem type（与 page_id 同值，保留原始字段）
    order: int = 0
    icon_url: str = ""                 # 组图标（PrtsFirstLv.icon → AKEData sprites）


@dataclass(slots=True)
class ArchiveSnapshotView:
    """档案库全量快照：既是版本对比的 current 方，也是命令读取的性能缓存。"""
    items: list[ArchiveItemView] = field(default_factory=list)
    version: str = ""                  # 游戏版本 major.minor 标签（如「1.5」）
    fetched_at: int = 0
    source: str = "akedata"
    total_count: int = 0
    page_counts: dict[str, int] = field(default_factory=dict)      # {page_name: 数量}
    category_counts: dict[str, int] = field(default_factory=dict)  # {category_name: 数量}
    group_count: int = 0               # 有条目归属的档案组数
    source_revision: str = ""          # 完整来源修订指纹；空值表示需要补全刷新


@dataclass(slots=True)
class ArchiveBaselineView:
    """版本对比基线：akedata 上一游戏版本的 nar_ id 集合。

    只存 diff 所需的 id 黑名单；新增档案的展示信息取自 current（2026-09-10 实测
    1.4.4→1.5.3 id 重叠 100%，跨版本稳定）。
    """
    version: str = ""
    version_id: str = ""
    ids: list[str] = field(default_factory=list)
    fetched_at: int = 0


@dataclass(slots=True)
class ArchiveDiffView:
    """版本对比视图：当前快照 + 相较上一版本的新增档案。"""
    current: ArchiveSnapshotView = field(default_factory=ArchiveSnapshotView)
    previous_version: str = ""
    new_items: list[ArchiveItemView] = field(default_factory=list)


@dataclass(slots=True)
class ArchiveProgressView:
    """个人档案收集进度。森空岛 card/detail 只给 ``base.docNum`` 总数、无逐条明细，
    故仅做「已获得/总数」展示；``over_total`` 标记 docNum 超过快照总数的口径异常。
    """
    nickname: str = ""
    uid: str = ""
    server_name: str = ""
    snapshot_version: str = ""
    collected: int = 0                 # 森空岛 docNum
    total_count: int = 0
    missing: int = 0
    over_total: bool = False
    page_counts: dict[str, int] = field(default_factory=dict)  # 参考用各页签总数
    category_counts: dict[str, int] = field(default_factory=dict)
