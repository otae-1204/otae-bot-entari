"""干员详情卡的结构化数据：按 AKEData 原表逐行整理技能数值、形态与说明文字。

旧的 ``akedata.operator_skills`` 把每个等级的数值按名字塞进一个字典，带来几处错误（HANDOFF
「干员详情卡」1–5）：

- ``SkillPatchTable.subDescDataList[].conditionId`` 被丢掉，同名数值互相覆盖：双形态的诀，
  阵诀·智的战技 500%、终结技破晦诀明 1440% 都被阵诀·意的值盖掉；梨诺终结技同一列表里的两条
  「每点敏捷增加的治疗值」也只剩一条。这里按 ``(conditionId, 技能 ID, 同名序号, 名称)`` 保留。
- 形态各自的连携冷却（诀：阵诀·智 13→12s、阵诀·意 19→18s）在
  ``PotentialTalentEffectTable.dataList[].skillParamModifier`` 里，按形态叠加到冷却上。
- 说明文字逐行套模板，保留原文的换行与「- 」列表。
- 主 / 副属性取 ``CharacterTable.mainAttrType / subAttrType``。
- 不带「（秒）」的「持续时间」数值补 ``s``（骏卫「铁誓持续时间 30」）。

输入是 ``AkeCatalog.operator_raw`` 已本地化的行（I18n 文本已替换成字符串）。
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from typing import Any

from ..providers.repository import AkeDataIncomplete
from .models import (
    LEVEL_COLUMNS,
    OperatorDetailView,
    SkillDetailView,
    SkillFormView,
    SkillMetricRow,
)
from .views.common import _format_fz_template, _format_plain_number, clean_text
from .views.constants import SKILL_CATEGORY_ORDER
from .views.operators import _effect_values, _skill_group_category
from .views.weapons import _blackboard_values

ATTRIBUTE_NAMES = {39: "力量", 40: "敏捷", 41: "智识", 42: "意志"}
CATEGORY_ORDER = {"普攻": 0, "战技": 1, "连携技": 2, "终结技": 3}
#: 能放进技能卡头部的固定数值（最多两项，且不属于某个形态）。
HEAD_PRIORITY_KEYS = ("所需能量", "所需终结技能量", "技力消耗", "冷却", "冷却时间", "失衡值", "重击失衡")
_DISPLAY_RENAMES = (
    ("替换战技持续时间", "替换持续"),
    ("获得终结技能量", "回复能量"),
    ("意志提供最大额外脆弱效果", "意志最大额外脆弱"),
    ("最大额外脆弱效果对应意志值", "满额脆弱所需意志"),
    ("囹圄及脆弱持续时间", "囹圄/脆弱持续"),
    ("额外脆弱持续时间", "额外脆弱持续"),
    ("强制腐蚀持续时间", "强制腐蚀持续"),
)
_NUMBER = re.compile(r"\d+(?:\.\d+)?")


# --- text ---------------------------------------------------------------------------------------------------------


def format_lines(raw: Any, values: dict) -> str:
    """套模板，但逐行进行：``_format_fz_template`` 会把空白（含换行）折成一个空格。"""
    lines = []
    for line in str(raw or "").replace("\\n", "\n").splitlines():
        stripped = line.strip()
        lines.append(_format_fz_template(stripped, values) if stripped else "")
    return "\n".join(lines).strip()


def _checked(text: str) -> str:
    if "--" in text or re.search(r"\{[^{}]+\}", text):
        # Reject unresolved parameters instead of publishing invented values.
        raise AkeDataIncomplete("AKE talent/potential parameters unavailable")
    return text


def effect_text(effect: dict) -> str:
    """天赋 / 潜能说明，保留换行；参数取不到时报 ``AkeDataIncomplete``。"""
    from .akedata import effect_values

    return _checked(format_lines(effect.get("desc", ""), effect_values(effect)))


# --- skills -------------------------------------------------------------------------------------------------------


def _record(bundle: dict, level: int) -> dict:
    return next((row for row in bundle.get("SkillPatchDataBundle", []) if row.get("level") == level), {})


def highest_talent_effects(growth: dict, effects: dict) -> list[dict]:
    """每个天赋槽位最高等级的那条效果（``chr_x_talent_1_2`` 归到 ``chr_x_talent_1``）。"""
    best: dict[str, tuple[int, dict]] = {}
    for node in (growth.get("talentNodeMap") or {}).values():
        info = node.get("passiveSkillNodeInfo") or {}
        effect_id = info.get("talentEffectId")
        if not effect_id or effect_id not in effects:
            continue
        level = int(info.get("level") or 0)
        slot = re.sub(r"_\d+$", "", effect_id)
        if slot not in best or level >= best[slot][0]:
            best[slot] = (level, effects[effect_id])
    return [effect for _, effect in best.values()]


def condition_cooldown_delta(talents: Iterable[dict], skill_ids: Iterable[str], condition_id: str) -> float:
    """形态条件下的冷却增减：``skillParamModifier`` 中 ``modifyType == 1`` 的加值，
    ``paramType`` 4 优先、否则 2，只算 ``activeCondition`` 含该形态的条目。"""
    totals = {2: 0.0, 4: 0.0}
    found = {2: False, 4: False}
    ids = set(skill_ids)
    for effect in talents:
        for item in effect.get("dataList") or []:
            modifier = item.get("skillParamModifier") or {}
            kind = modifier.get("paramType")
            if kind not in (2, 4) or modifier.get("modifyType") != 1 or modifier.get("skillId") not in ids:
                continue
            if condition_id not in (item.get("activeCondition") or []):
                continue
            value = modifier.get("paramValue")
            if isinstance(value, (int, float)):
                totals[kind] += float(value)
                found[kind] = True
    if found[4]:
        return totals[4]
    return totals[2] if found[2] else 0.0


def _seconds(value: float) -> str:
    return f"{_format_plain_number(value)}s" if value > 0 else ""


def build_skill_details(growth: dict, patches: dict, effects: dict) -> list[SkillDetailView]:
    talents = highest_talent_effects(growth, effects)
    result: list[SkillDetailView] = []
    for group in (growth.get("skillGroupMap") or {}).values():
        category = _skill_group_category(group.get("skillGroupType"))
        ids = [sid for sid in group.get("skillIdList") or [] if sid]
        if category not in SKILL_CATEGORY_ORDER or not ids:
            continue
        if any(not patches.get(sid, {}).get("SkillPatchDataBundle") for sid in ids):
            raise AkeDataIncomplete(f"AKE skill group is incomplete: {ids[0]}")
        best_values: dict = {}
        for sid in ids:
            best_values.update(_blackboard_values(_record(patches[sid], 12).get("blackboard", [])))

        forms: list[SkillFormView] = []
        for index in (1, 2):
            condition = str(group.get(f"conditionId{index}") or "").strip()
            name = clean_text(group.get(f"conditionName{index}"))
            if condition and name:
                desc = group.get(f"conditionPostDesc{index}") or group.get(f"conditionDesc{index}") or ""
                forms.append(SkillFormView(condition, name, str(group.get(f"conditionIcon{index}") or "").strip(),
                                           format_lines(desc, best_values)))
        form_index = {form.condition_id: index for index, form in enumerate(forms)}

        # (conditionId, skill id, same-name occurrence, name) → values per level; official order kept.
        keys: list[tuple[str, str, int, str]] = []
        values_by_key: dict[tuple[str, str, int, str], list[str]] = {}
        cooldowns: list[float] = []
        poise: list[str] = []
        cost = ""
        for column, (level, _label) in enumerate(LEVEL_COLUMNS):
            first: dict = {}
            for sid in ids:
                row = _record(patches[sid], level)
                if not row:
                    raise AkeDataIncomplete(f"AKE skill level missing: {sid} Lv{level}")
                first = first or row
                board = _blackboard_values(row.get("blackboard", []))
                seen: dict[tuple[str, str], int] = {}
                entries = [
                    (str(metric.get("conditionId") or "").strip(), clean_text(metric.get("name")),
                     _format_fz_template(metric.get("desc", ""), board))
                    for metric in row.get("subDescDataList", [])
                ]
                # Older table revisions name their values in two parallel lists.
                entries += [("", clean_text(name), str(value))
                            for name, value in zip(row.get("subDescNameList", []), row.get("subDescList", []))]
                for condition, name, value in entries:
                    if not name:
                        continue
                    condition = condition if condition in form_index else ""
                    occurrence = seen.get((condition, name), 0)
                    seen[(condition, name)] = occurrence + 1
                    if "倍率" in name and _NUMBER.fullmatch(value):
                        value = _format_plain_number(float(value) * 100) + "%"
                    key = (condition, sid, occurrence, name)
                    if key not in values_by_key:
                        keys.append(key)
                        values_by_key[key] = [""] * len(LEVEL_COLUMNS)
                    values_by_key[key][column] = value
            cooldowns.append(float(first.get("coolDown") or 0.0))
            if level == 12 and first.get("costValue"):
                cost = _format_plain_number(first.get("costValue"))
            if category == "普攻":
                finish = next((sid for sid in ids if re.search(r"attack_?5$", sid)), ids[-1])
                board = _blackboard_values(_record(patches[finish], level).get("blackboard", []))
                value = board.get("display_poise", board.get("poise"))
                poise.append(_format_plain_number(value) if value is not None else "")

        form_cooldowns: list[SkillMetricRow] = []
        if category == "连携技" and len(forms) >= 2 and any(cooldowns):
            deltas = [condition_cooldown_delta(talents, ids, form.condition_id) for form in forms]
            if len(set(deltas)) > 1:
                form_cooldowns = [
                    SkillMetricRow("冷却时间", [f"{_format_plain_number(max(0.0, base + delta))}s" for base in cooldowns],
                                   form=index, cooldown=True)
                    for index, delta in enumerate(deltas)
                ]

        plain_cooldowns = [_seconds(value) for value in cooldowns]
        uniform_cooldown = plain_cooldowns[0] if any(plain_cooldowns) and len(set(plain_cooldowns)) == 1 else ""
        header: list[tuple[str, str]] = []
        if category == "普攻" and any(poise) and len(set(poise)) == 1:
            header.append(("重击失衡", poise[0]))
        elif category == "战技" and cost:
            header.append(("技力消耗", cost))
        elif category == "终结技":
            if cost:
                header.append(("所需能量", cost))
            if uniform_cooldown:
                header.append(("冷却", uniform_cooldown))
        elif category == "连携技" and not form_cooldowns and uniform_cooldown:
            header.append(("冷却", uniform_cooldown))

        rows: list[SkillMetricRow] = list(form_cooldowns)
        for key in keys:
            condition, _sid, _occurrence, name = key
            rows.append(SkillMetricRow(name, values_by_key[key], form=form_index.get(condition, -1)))
        metrics = _merge_shared_rows(rows, len(forms))
        if category in ("连携技", "终结技") and not form_cooldowns and any(plain_cooldowns) and len(set(plain_cooldowns)) > 1:
            metrics.append(SkillMetricRow("冷却", plain_cooldowns, cooldown=True))

        description = group.get("desc") or _record(patches[ids[0]], 12).get("description", "")
        result.append(SkillDetailView(
            skill_id=ids[0],
            title=clean_text(group.get("name")) or category,
            category=category,
            icon_id=str(group.get("icon") or ""),
            description=format_lines(description, best_values),
            header_specs=header,
            metrics=metrics,
            forms=forms,
            icon_fallbacks=tuple(ids),
        ))
    return sorted(result, key=lambda skill: CATEGORY_ORDER.get(skill.category, 9))


def _merge_shared_rows(rows: list[SkillMetricRow], form_count: int) -> list[SkillMetricRow]:
    """A value every form has, with the same numbers in each, is one shared row (where it first appears)."""
    if form_count < 2:
        return rows
    by_name: dict[str, list[SkillMetricRow]] = {}
    for row in rows:
        if row.form >= 0:
            by_name.setdefault(row.name, []).append(row)
    merged: list[SkillMetricRow] = []
    done: set[str] = set()
    for row in rows:
        if row.form >= 0:
            siblings = by_name[row.name]
            if len({s.form for s in siblings}) == form_count and len({tuple(s.values) for s in siblings}) == 1:
                if row.name not in done:
                    done.add(row.name)
                    merged.append(SkillMetricRow(row.name, row.values, cooldown=row.cooldown))
                continue
        merged.append(row)
    return merged


# --- operator -----------------------------------------------------------------------------------------------------


def build_operator_detail(data: dict) -> OperatorDetailView:
    """``operator_raw()["data"]`` → the card's structured view."""
    character = data.get("characterTable") or {}
    growth = data.get("charGrowthTable") or {}
    effects = data.get("potentialTalentEffectTable") or {}
    talent_texts: dict[str, str] = {}
    for node in (growth.get("talentNodeMap") or {}).values():
        effect_id = (node.get("passiveSkillNodeInfo") or {}).get("talentEffectId")
        if effect_id and effect_id in effects:
            talent_texts[effect_id] = effect_text(effects[effect_id])
    potential_texts: dict[int, str] = {}
    for item in (data.get("characterPotentialTable") or {}).get("potentialUnlockBundle") or []:
        level = int(item.get("level") or 0)
        effect_id = item.get("potentialEffectId")
        if level and effect_id in effects:
            potential_texts[level] = effect_text(effects[effect_id])
    return OperatorDetailView(
        skills=build_skill_details(growth, data.get("skillPatchTable") or {}, effects),
        talent_texts=talent_texts,
        potential_texts=potential_texts,
        main_attribute=ATTRIBUTE_NAMES.get(character.get("mainAttrType"), ""),
        sub_attribute=ATTRIBUTE_NAMES.get(character.get("subAttrType"), ""),
    )


# --- presentation of the metrics ----------------------------------------------------------------------------------


def metric_display(name: str, value: str | None = None) -> tuple[str, str | None]:
    """Short label of a metric, and its constant value with a unit: ``（秒）`` becomes ``s`` on the value,
    as does a bare number of a 持续时间 / 间隔时间."""
    label = name.strip()
    seconds = label.endswith(("（秒）", "(秒)"))
    if seconds:
        label = label[:-3]
    if (seconds or label.endswith(("持续时间", "间隔时间"))) and value is not None and _NUMBER.fullmatch(value):
        value = f"{value}s"
    for old, new in _DISPLAY_RENAMES:
        label = label.replace(old, new)
    return label, value


def split_metrics(metrics: list[SkillMetricRow]) -> tuple[list[tuple[str, str, int]], list[SkillMetricRow]]:
    """Constants (one value at every level) as ``(label, value, form)``; the rest stay table rows."""
    constants: list[tuple[str, str, int]] = []
    scaling: list[SkillMetricRow] = []
    for row in metrics:
        present = [value for value in row.values if value]
        if present and len(set(present)) == 1:
            label, value = metric_display(row.name, present[0])
            constants.append((label, value or present[0], row.form))
            continue
        label, _ = metric_display(row.name)
        seconds = row.name.endswith("（秒）")
        values = [f"{value}s" if seconds and value and not value.endswith("s") else value for value in row.values]
        scaling.append(SkillMetricRow(label, values, form=row.form, cooldown=row.cooldown))
    return constants, scaling


def skill_specs(skill: SkillDetailView) -> tuple[list[tuple[str, str]], list[tuple[str, str, int]], list[SkillMetricRow]]:
    """``(head specs, body specs, table rows)``: up to two shared priority constants join the card head."""
    constants, scaling = split_metrics(skill.metrics)
    head = list(skill.header_specs)
    body: list[tuple[str, str, int]] = []
    for label, value, form in constants:
        if (form < 0 and len(head) < 2 and label.startswith(HEAD_PRIORITY_KEYS)
                and len(label) + len(value) <= 10):
            head.append((label, value))
        else:
            body.append((label, value, form))
    return head, body, scaling


def best_value_index(row: SkillMetricRow) -> int:
    """The column to highlight: the largest value (the smallest cooldown), rightmost on ties."""
    if not row.values:
        return 0
    missing = 999999.0 if row.cooldown else -1e9
    numbers = []
    for value in row.values:
        match = re.search(r"-?\d+(?:\.\d+)?", value or "")
        numbers.append(float(match.group(0)) if match else missing)
    target = min(numbers) if row.cooldown else max(numbers)
    return max(index for index, number in enumerate(numbers) if number == target)


__all__ = [
    "ATTRIBUTE_NAMES",
    "HEAD_PRIORITY_KEYS",
    "best_value_index",
    "build_operator_detail",
    "build_skill_details",
    "condition_cooldown_delta",
    "effect_text",
    "format_lines",
    "highest_talent_effects",
    "metric_display",
    "skill_specs",
    "split_metrics",
]
