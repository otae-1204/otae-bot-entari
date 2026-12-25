"""按森空岛当前穿戴计算本体、配装和排行分。"""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass, replace
from math import floor
from statistics import mean

from ...catalog.akedata import ATTRIBUTES, MODIFIERS, SHARED_OPERATOR_GROWTH, _record
from ...catalog.views.constants import EQUIPMENT_ABILITY_ATTRIBUTES as ABILITIES
from ...catalog.views.constants import LOADOUT_ATTRIBUTE_NAMES
from ...catalog.views.loadout import (
    _apply_loadout_description,
    _apply_loadout_equipment_row,
    loadout_panel_values,
)
from ...providers.repository import localize
from ..detail.models import AccountOperatorView
from ..detail.names import AccountDetailNameMap
from ..detail.service import EQUIP_SLOTS, _build_operator, _character_id
from .catalog import BuildCatalog
from .models import (
    TEAM_SIZE,
    AccountScore,
    OperatorBuild,
    OperatorScore,
    Panel,
    Stat,
    Talent,
    Term,
)
from .rules import (
    DAMAGE_TYPES,
    ELEMENTS,
    JUE,
    level_progress,
    official_stage,
    potential_bonus,
    relevance,
    weapon_attribute,
)

_LABELS = {
    **LOADOUT_ATTRIBUTE_NAMES, "Main": "主能力", "Sub": "副能力", "Atk": "攻击力", "MaxHp": "生命值",
    "FireAndNaturalDamageIncrease": "灼热与自然伤害", "CrystAndPulseDamageIncrease": "寒冷与电磁伤害",
    "AllSkillDamageIncrease": "所有技能伤害", "DamageToBrokenUnitIncrease": "失衡伤害",
}


def _node_key(node: str) -> str:
    for variant, shared in SHARED_OPERATOR_GROWTH.items():
        if node.startswith(variant + "_"):
            return shared + node[len(variant):]
    return node


def talents_for(nodes: dict, unlocked: dict, texts: dict, main: str):
    active = {_node_key(k) for k in (unlocked.get("latestPassiveSkillNodes") or []) if k}
    attrs = {_node_key(k) for k in (unlocked.get("attrNodes") or []) if k}
    bonuses = Counter()
    passive = {}
    learned = {}
    current = Counter()
    titles = []
    trust = total = 0
    icon = ""
    for nid, node in nodes.items():
        if node["nodeType"] == 3:
            info = node["attributeNodeInfo"]
            total += 1
            titles.append(localize(info.get("title"), texts))
            icon = icon or info.get("customIcon")
            if _node_key(nid) in attrs:
                trust += 1
                for mod in info["attributeModifiers"]:
                    bonuses[ATTRIBUTES[mod["attrType"]]] += mod["attrValue"]
        elif node["nodeType"] == 4:
            info = node["passiveSkillNodeInfo"]
            i, level = info["index"], info["level"]
            if _node_key(nid) in active and level > current[i]:
                current[i] = level
                learned[i] = info.get("talentEffectId")
            if i not in passive or level > passive[i]["level"]:
                passive[i] = info
    talents = tuple(Talent(localize(info["name"], texts), info["iconId"], current[i], info["level"])
                    for i, info in sorted(passive.items()))
    title = "/".join(dict.fromkeys(filter(None, titles))) or "信赖强化"
    return talents, Talent(title, icon or "icon_talenttree_" + main.lower(), trust, total), bonuses, list(learned.values())


def _weapon(raw: dict, catalog: BuildCatalog, add: dict, final: dict, factors: dict):
    weapon = raw.get("weapon") or {}
    wid = (weapon.get("weaponData") or {}).get("id") or weapon.get("weaponId")
    template = catalog.weapons.get(wid, {}).get("levelTemplateId")
    levels = catalog.templates.get(template, {}).get("list", [])
    attack = next((row["baseAtk"] for row in levels if row["weaponLv"] == weapon.get("level")), 0)
    gem = weapon.get("gem") or {}
    present = {t["id"] for t in gem.get("terms") or [] if t.get("id")}
    terms = []
    for skill in weapon.get("skills") or []:
        level = int(skill.get("level") or 0)
        patch = _record(catalog.skills.get(skill["key"], {}), level)
        name = localize(patch.get("skillName"), catalog.texts) or skill.get("name") or "武器技能"
        _passive(patch, catalog.texts, add, final, factors)
        attr = weapon_attribute(skill["key"], name)
        terms.append(Term(name, level, int(skill.get("currentMaxLevel") or 0),
                          int(skill.get("currentBaseLevel") or 0), skill.get("gemTermId") in present, attr))
    return attack, tuple(terms)


def _passive(patch: dict, texts: dict, add: dict, final: dict, factors: dict):
    desc = localize(patch.get("description"), texts)
    values = {b["key"]: b["value"] for b in patch.get("blackboard", [])}
    _apply_loadout_description(desc, values, add, final, factors, [], "")


def _equipment(raw, catalog, main, sub, add, multipliers, final, factors):
    slots = []
    suits = Counter()
    for slot, _ in EQUIP_SLOTS:
        equip = raw.get(slot) or {}
        data = equip.get("equipData") or {}
        row = catalog.equipment.get(data.get("id") or equip.get("equipId"), {})
        if row.get("suitID"):
            suits[row["suitID"]] += 1
        add["Def"] += row.get("displayBaseAttrModifier", {}).get("attrValue", data.get("baseAttrValue") or 0)
        stats = []
        for mod in row.get("displayAttrModifiers", ()):
            attr = mod.get("packAttrType") or ATTRIBUTES.get(mod["attrType"], "")
            values = [mod["attrValue"], *mod["enhancedAttrValues"]]
            maximum = len(values) - 1 if equip.get("canEnhance") else 0
            level = min(maximum, int((equip.get("enhance") or {}).get(str(mod["enhancedAttrIndex"])) or 0))
            percent = attr not in (*ABILITIES, "PhysicalAndSpellInflictionEnhance") or mod["modifierType"] == 6
            # 攻击力和生命值的倍率作用于角色与武器的基础值。
            kind = MODIFIERS[mod["modifierType"]]
            if attr in ("Atk", "MaxHp") and kind == "BaseMultiplier":
                kind = "BaseAddition"
            item = {"attrType": attr, "modifierType": kind, "isPercent": percent, "values": values}
            _apply_loadout_equipment_row(item, level, ABILITIES[main], ABILITIES[sub], add, multipliers, final, factors)
            value = 1 - values[level] if attr == "AllDamageTakenScalar" else values[level]
            label = _LABELS.get(attr, "其他属性")
            display = f"{value:+.1%}" if percent else f"{value:+.0f}"
            stats.append((attr, Stat(label, display, level, maximum, "")))
        slots.append(stats)
    for key, count in suits.items():
        for suit in catalog.suits.get(key, {}).get("list", ()):
            if count >= suit["equipCnt"]:
                patch = _record(catalog.skills.get(suit["skillID"], {}), suit["skillLv"])
                _passive(patch, catalog.texts, add, final, factors)
                return slots, localize(suit["suitName"], catalog.texts)
    return slots, ""


def _panel(raw, catalog, op, base, main, sub, bonuses, healer, effects):
    add = defaultdict(float, bonuses)
    multipliers, final, factors = {}, {}, {}
    for effect in effects:
        for mod in catalog.effects.get(effect, ()):
            attr = ATTRIBUTES.get(mod["attrType"])
            if not attr:
                continue
            if mod["modifierType"] == 6 and attr in {"MaxHp", "Atk"}:
                attr += "Percent"
            add[attr] += mod["attrValue"]
    weapon_attack, terms = _weapon(raw, catalog, add, final, factors)
    slots, suit = _equipment(raw, catalog, main, sub, add, multipliers, final, factors)
    stats, attack, hp, defense, ability_bonus = loadout_panel_values(
        base, add, multipliers, final, main, sub, weapon_attack
    )
    abilities = {key: floor(stats[key]) for key in ABILITIES}
    element = ELEMENTS.get(op.element)
    damage = sum(add[k] for k, types in DAMAGE_TYPES.items() if element in types)
    charge = 1 + stats.get("UltimateSpGainScalar", 0)
    intensity = floor(stats.get("PhysicalAndSpellInflictionEnhance", 0))
    advanced = (
        ("暴击率", f"{stats.get('CriticalRate', 0):.1%}"),
        ("暴击伤害", f"{stats.get('CriticalDamageIncrease', .5):.1%}"),
        (op.element + "伤害", f"{damage:+.1%}"), ("终结技充能", f"{charge:.1%}"),
        ("源石技艺强度", str(intensity)), ("攻击力加成", f"{add['AtkPercent']:+.1%}"),
        ("战技伤害", f"{add['NormalSkillDamageIncrease']:+.1%}"),
        ("连携技伤害", f"{add['ComboSkillDamageIncrease']:+.1%}"),
    )
    panel = Panel(main, sub, abilities, attack, hp, defense, int(base["Atk"]), int(weapon_attack),
                  int(base["MaxHp"]), add["AtkPercent"], ability_bonus, advanced)
    direction = "治疗" if healer else "循环" if charge >= 1.35 else "异常" if intensity >= 40 else "输出"
    return panel, terms, slots, suit, op.element + direction


@dataclass(frozen=True, slots=True)
class _Enhancements:
    terms: tuple[Term, ...]
    slots: tuple[tuple[Stat, ...], ...]

    @property
    def cores(self):
        return tuple(tuple(s for s in slot if s.maximum and s.relevance == "core") for slot in self.slots)

    @property
    def required(self):
        return tuple(t for t in self.terms if not t.exempt)

    @property
    def forge_ratio(self) -> float:
        # 空槽、不可精锻的装备计零。可精锻但没有有效词条的装备不参与平均。
        ratios = []
        for stats, core in zip(self.slots, self.cores):
            if core:
                ratios.append(sum(s.level for s in core) / sum(s.maximum for s in core))
            elif not any(s.maximum for s in stats):
                ratios.append(0)
        return mean(ratios) if ratios else 1.0

    @property
    def etch_ratio(self) -> float:
        terms = self.required
        capacity = sum(max(0, t.maximum - t.base) for t in terms)
        if not capacity:
            return float(bool(terms) and all(t.matched for t in terms))
        etched = sum(max(0, min(t.level, t.maximum) - t.base) for t in terms if t.matched)
        return etched / capacity

    @property
    def gem_maxed(self) -> bool:
        return self.etch_ratio == 1 and all(t.matched for t in self.required)

    @property
    def points(self) -> float:
        terms = self.required
        match = sum(t.matched for t in terms) / len(terms) if terms else 0
        return 36 * (.45 * match + .55 * self.etch_ratio) + 24 * self.forge_ratio


class MissingOperator(ValueError):
    """当前版本缺少该干员或其等级、突破阶段对应的养成数据。"""


def evaluate_operator(raw: dict, catalog: BuildCatalog, names: AccountDetailNameMap) -> OperatorBuild:
    op = _build_operator(raw, names)
    character = catalog.characters.get(_character_id(raw))
    if not character:
        raise MissingOperator(op.name)
    key, levels, main_type, sub_type, healer = character
    main, sub = ATTRIBUTES[main_type], ATTRIBUTES[sub_type]
    level, phase = op.level or 1, op.evolve_phase or 0
    nodes = catalog.growth.get(SHARED_OPERATOR_GROWTH.get(key, key)) or catalog.growth.get(key)
    if not nodes or (level, phase) not in levels:
        raise MissingOperator(op.name)
    base = {ATTRIBUTES[k]: v for k,v in levels[level, phase].items() if k in ATTRIBUTES}
    talents, trust, bonuses, effects = talents_for(nodes, raw.get("talent") or {}, catalog.texts, main)
    effects.extend(p["potentialEffectId"] for p in catalog.potentials.get(key, {}).get("potentialUnlockBundle", ())
                   if p["level"] <= (op.potential_level or 0))
    skills = [min(s.level or 1, 12) for s in op.skills]
    # maxLevel 随突破阶段改变，满专始终按 Lv12 计算。
    skill_progress = sum(skills) / max(1, len(skills) * 12)
    level_ratio = level_progress(level, phase)
    trust_ratio = trust.level / max(1, trust.maximum)
    passive = sum(t.level for t in talents) / max(1, sum(t.maximum for t in talents))
    body = round(25 * level_ratio + 25 * (.65 * trust_ratio + .35 * passive) + 50 * skill_progress, 1)
    weapon = op.weapon
    wl = (weapon.level or 0) if weapon else 0
    stage = official_stage(catalog.stages, level, phase, wl, skills, trust_ratio == passive == 1)
    panel, terms, slots, suit, direction = _panel(raw, catalog, op, base, main, sub, bonuses, healer, effects)
    form = ""
    if key == JUE:
        form = "阵诀·意" if panel.abilities["Will"] > panel.abilities["Wisd"] else "阵诀·智"

    def classify(attr: str) -> str:
        return relevance(key, attr, main, sub, op.element, healer, form)

    terms = tuple(replace(t, relevance=classify(t.attr)) for t in terms)
    equipment = tuple(tuple(replace(s, relevance=classify(attr)) for attr, s in stats) for stats in slots)
    current = _Enhancements(terms, equipment)
    blocked = tuple(e for e, stats in zip(op.equips, equipment) if e and stats and not any(s.maximum for s in stats))
    cores = current.cores
    full = sum(bool(slot) and all(s.level == s.maximum for s in slot) for slot in cores)
    forge = sum(s.level for slot in cores for s in slot)
    maximum = sum(s.maximum for slot in cores for s in slot)
    suit_ratio = op.equipped_count / 4 * (1 if suit else .65)
    wp = level_progress(wl, weapon.breakthrough_level or 0) if weapon else 0
    gear = round(24 * wp + 16 * suit_ratio + current.points, 1)
    potential, refine = op.potential_level or 0, (weapon.potential_level or 0) if weapon else 0
    bonus = potential_bonus(op.rarity, potential, weapon.rarity if weapon else 0, refine)
    rank = max(0.0, round(round((body + gear) / 2, 1) + bonus, 1))
    category = " · ".join(filter(None, (op.element, op.profession, op.weapon_type)))
    score = OperatorScore(
        operator_key=SHARED_OPERATOR_GROWTH.get(key, key), name=op.name,
        english=raw["charData"].get("name") or "", portrait=op.portrait_url, category=category,
        stage=stage, body_pct=body, gear_pct=gear, potential=potential,
        weapon_name=weapon.name if weapon else "未装备", weapon_potential=refine,
        pot_bonus=bonus, rank_score=rank, active_suit=suit, active_form=form, attack=panel.attack,
        main_attr=ABILITIES[main], main_value=panel.abilities[main], skill_gap=sum(s < 12 for s in skills),
        forge=forge, forge_max=maximum, all_forge=sum(s.level for slot in equipment for s in slot),
        all_max=sum(s.maximum for slot in equipment for s in slot),
    )
    progress = (level_ratio, trust_ratio, skill_progress, .45 * wl / 90 + .55 * current.etch_ratio, current.forge_ratio)
    trust_bonus = " · ".join(f"{ABILITIES[k]} +{v:.0f}" for k,v in bonuses.items() if k in ABILITIES)
    return OperatorBuild(op, score, panel, talents, trust, trust_bonus, current.terms, equipment, direction,
                         progress, current.gem_maxed, full, tuple(e.slot_label for e in blocked),
                         suggestions(op, score, trust, talents, current, blocked))


def suggestions(op: AccountOperatorView, score: OperatorScore, trust: Talent, talents, current: _Enhancements, blocked):
    items = []
    required = current.required
    if op.equipped_count < 4:
        items.append(("gap", "补齐空缺装备", f"已装备 {op.equipped_count} / 4"))
    elif not score.active_suit:
        items.append(("gap", "凑齐 3 件套", "套装未激活"))
    missing = sum(not t.matched for t in required)
    if not op.weapon:
        items.append(("gap", "装备武器", "武器空缺"))
    elif missing:
        items.append(("gap", f"更换匹配“{op.weapon.name}”的基质", f"缺 {missing} 条词条"))
    if blocked:
        target = "、".join(equip.slot_label for equip in blocked)
        if len(blocked) == 1:
            target += f"“{blocked[0].name}”"
        items.append(("gap", f"更换{target}", "当前装备不可精锻"))
    if any(t.level < t.maximum for t in talents):
        items.append(("body", "升级战斗天赋", " · ".join(f"{t.name} {t.level}/{t.maximum}" for t in talents)))
    if trust.level < trust.maximum:
        items.append(("body", "点亮信赖强化节点", f"剩余 {trust.maximum - trust.level} 个"))
    if score.skill_gap:
        skill = max((s for s in op.skills if (s.level or 1) < 12), key=lambda s: s.level or 1)
        lv = skill.level or 1
        label = f"M{lv-9}" if lv > 9 else f"Lv{lv}"
        items.append(("body", f"“{skill.name}”升至 M3（{label} → M3）", f"共 {score.skill_gap} 项未满专"))
    if (op.level or 0) < 90:
        items.append(("body", "干员升至 Lv.90", f"当前 Lv.{op.level}"))
    if op.weapon and (op.weapon.level or 0) < 90:
        items.append(("body", f"“{op.weapon.name}”升至 Lv.90", f"当前 Lv.{op.weapon.level}"))
    if not missing:
        for term in required:
            if term.matched and term.level < term.maximum:
                items.append(("rng", f"“{term.name}”蚀刻 +{term.level-term.base} → +{term.level-term.base+1}", "基质蚀刻"))
                break
    for (_, label), slot in zip(EQUIP_SLOTS, current.cores):
        for stat in slot:
            if stat.level < stat.maximum:
                items.append(("rng", f"{label}“{stat.label}”精锻 +{stat.level} → +{stat.level+1}", "装备精锻"))
                break
    return tuple(items[:3])


def account_score(ops: tuple[OperatorBuild, ...], base: dict, stamina: float | None) -> AccountScore:
    scores = [o.score for o in ops]
    best = sorted(scores, key=lambda s: (s.rank_score, -s.pot_bonus), reverse=True)[:TEAM_SIZE]
    stages = Counter(s.stage for s in scores)
    body = sorted((s.body_pct for s in scores), reverse=True)
    return AccountScore(
        nickname=base.get("name") or "管理员", avatar=base.get("avatarUrl") or "",
        authority=int(base.get("level") or 0), operator_count=len(ops), high_count=sum(v >= 80 for v in body),
        top4_body_avg=round(mean(body[:4]), 1), team_body_avg=round(mean(body[:TEAM_SIZE]), 1),
        team_rank_avg=round(mean(s.rank_score for s in best), 1),
        team_base_avg=round(mean(round((s.body_pct + s.gear_pct) / 2, 1) for s in best), 1),
        stage_90p=stages[4], stage_90=stages[3], stage_80=stages[2], stage_60=stages[1],
        m3_total=sum(s.level == 12 for o in ops for s in o.operator.skills),
        gem_maxed=sum(o.gem_maxed for o in ops), full_equips=sum(o.full_equips for o in ops),
        stamina=stamina,
    )
