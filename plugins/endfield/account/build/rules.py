from __future__ import annotations

from ...catalog.views.constants import EQUIPMENT_ABILITY_ATTRIBUTES

JUE = "chr_0032_lizhiyan"
EXTRA_ATTRIBUTES = {
    "chr_0015_lifeng": {"Wisd", "Will"},
    "chr_0007_ikut": {"Wisd"},
    "chr_0020_meurs": {"Will"},
    "chr_0037_minghe": {"PhysicalAndSpellInflictionEnhance"},
}
ELEMENTS = {
    "灼热": "Fire", "寒冷": "Cryst", "自然": "Natural", "电磁": "Pulse",
    "物理": "Physical", "异质": "Ether",
}
DAMAGE_TYPES = {kind + "DamageIncrease": {kind} for kind in ELEMENTS.values()}
DAMAGE_TYPES.update({
    "FireAndNaturalDamageIncrease": {"Fire", "Natural"},
    "CrystAndPulseDamageIncrease": {"Cryst", "Pulse"},
    "SpellDamageIncrease": {"Fire", "Natural", "Cryst", "Pulse"},
})


# 武器的基础、附加属性与装备词条共用同一套适用性判断。武器专属技能始终计入。
_WEAPON_ATTRS = {
    **{f"wpn_attr_{key.lower()}": key for key in EQUIPMENT_ABILITY_ATTRIBUTES},
    "wpn_attr_main": "Main",
    "wpn_sp_attr_heal": "HealOutputIncrease",
    "wpn_sp_attr_hp": "MaxHp",
    "wpn_sp_attr_firedam": "FireDamageIncrease",
    "wpn_sp_attr_crystdam": "CrystDamageIncrease",
    "wpn_sp_attr_naturaldam": "NaturalDamageIncrease",
    "wpn_sp_attr_electrondam": "PulseDamageIncrease",
    "wpn_sp_attr_magicdam": "SpellDamageIncrease",
    "wpn_sp_attr_phydam": "PhysicalDamageIncrease",
}


def weapon_attribute(key: str, name: str) -> str:
    if attr := _WEAPON_ATTRS.get(key.rpartition("_")[0]):
        return attr
    return next((k for k, label in EQUIPMENT_ABILITY_ATTRIBUTES.items() if name.startswith(label + "提升")), "")


def relevance(key: str, attr: str, main: str, sub: str, element: str, healer: bool, form: str) -> str:
    target = {"Main": main, "Sub": sub}.get(attr, attr)
    if form == "阵诀·意" and target == "Wisd":
        return "hold"
    if target in EXTRA_ATTRIBUTES.get(key, ()):
        return "core"
    if target in EQUIPMENT_ABILITY_ATTRIBUTES:
        return "core" if target in (main, sub) else "skip"
    if target in DAMAGE_TYPES:
        return "core" if ELEMENTS.get(element) in DAMAGE_TYPES[target] else "mismatch"
    if target == "HealOutputIncrease" and not healer:
        return "skip"
    return "optional" if target in {"MaxHp", "Def"} else "core"


def potential_bonus(rarity: int, potential: int, weapon_rarity: int, refine: int) -> float:
    character = {6: 2.5, 5: 1.0, 4: 0.4}.get(rarity, 0)
    # 排行以 0 潜 6★ 武器为基准 0 分；5★/4★ 设星级负偏移保证 6★ 0 潜 > 5★ 满潜 > 4★ 满潜，未装备取最低档防脱装涨分。
    weapon_base, weapon_step = {6: (0.0, 1.5), 5: (-3.5, 0.6), 4: (-6.0, 0.2)}.get(weapon_rarity, (-6.0, 0.0))
    return round(character * min(5, potential) + weapon_base + weapon_step * min(5, refine), 1)


def level_progress(level: int, phase: int) -> float:
    return 0.7 * min(level / 90, 1) + 0.3 * min(phase / 4, 1)


def official_stage(stages: dict, level: int, phase: int, weapon: int, skills: list[int], talents_full: bool) -> int:
    actual = sorted(skills, reverse=True)
    best = 0
    for row in stages.values():
        required = sorted(row["skillLevel"], reverse=True)
        if (level >= row["level"] and phase >= row["breakStage"] and weapon >= row["weaponLevel"]
                and (talents_full or not row["containTalent"]) and len(actual) >= len(required)
                and all(a >= b for a, b in zip(actual, required))):
            best = max(best, row["stageId"])
    return best
