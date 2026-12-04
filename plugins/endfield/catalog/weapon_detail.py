"""武器详情卡的数据整理（style_audit C·武器详情 r6 的口径），纯函数，只读 ``WeaponView``。

- 基础攻击力：Lv1 / 20 / 40 / 60 / 80 / 满级 的节点。
- 属性词条（``wpn_attr_*`` / ``wpn_sp_attr_*``）：每条一行 Lv1–Lv9，取说明里第一个占位符。
- 专精技能（``sk_wpn_*``）：说明只出一次，随等级变化的数值写成「最小~最大」区间（``RANGE_OPEN`` …
  ``RANGE_CLOSE`` 包住，交给渲染层上色）；不变的数值直接代入。变化的数值按（条件, 各级取值）归成参数行，
  行名取占位符前一小句（「攻击力」「法术伤害」），同一曲线的多处合成「法术伤害 / 攻击力」；
  行首「装备者智识值≥意志值：」这样的条件写进参数行的条件标签。
- 基质词条：属性词条去掉「·大 / 中 / 小」，专精技能取「·」前的词。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from .models import WeaponSkillView, WeaponView
from .views.common import _format_fz_template

ATK_MILESTONES = (1, 20, 40, 60, 80, 90)
PASSIVE_PREFIX = "sk_wpn_"
RANGE_OPEN, RANGE_CLOSE = "", ""   # private-use marks around a 「16.0%~44.8%」 range
_PLACEHOLDER = re.compile(r"([+\-]?)\{([^{}]+)\}")
_TAG = re.compile(r"<[^>]+>")


@dataclass(slots=True)
class AttrRow:
    name: str                     # 「智识提升·大」
    values: list[str]             # Lv1..Lv9


@dataclass(slots=True)
class ParamRow:
    condition: str                # 「智识≥意志」, "" without one
    label: str                    # 「法术伤害 / 攻击力」
    values: list[str]


@dataclass(slots=True)
class PassiveSkill:
    name: str
    text: str                     # rich text, ranges between RANGE_OPEN / RANGE_CLOSE
    params: list[ParamRow] = field(default_factory=list)
    level_count: int = 0


@dataclass(slots=True)
class WeaponDetail:
    atk_milestones: list[tuple[int, int]]
    essence_tags: list[str]
    attr_rows: list[AttrRow]
    passive: PassiveSkill | None


def is_passive(skill: WeaponSkillView, index: int, count: int) -> bool:
    """The weapon's own skill: ``sk_wpn_*``; without ids (FZ / Warfarin views) the last of several."""
    if skill.skill_id:
        return skill.skill_id.startswith(PASSIVE_PREFIX)
    return count > 1 and index == count - 1


def atk_milestones(view: WeaponView) -> list[tuple[int, int]]:
    by_level = dict(view.atk_levels)
    milestones = [(level, by_level[level]) for level in ATK_MILESTONES if level in by_level]
    if view.max_level in by_level and (not milestones or milestones[-1][0] != view.max_level):
        milestones.append((view.max_level, by_level[view.max_level]))
    return milestones


def essence_tag(name: str, passive: bool) -> str:
    name = name.strip()
    if passive:
        return name.split("·", 1)[0].strip() if "·" in name else name
    return re.sub(r"·[大中小]$", "", name).strip()


def _values(skill: WeaponSkillView, sign: str, expr: str) -> list[str]:
    return [sign + _format_fz_template("{" + expr + "}", level.values) for level in skill.levels]


def attr_row(skill: WeaponSkillView) -> AttrRow:
    match = _PLACEHOLDER.search(skill.description or "")
    if match:
        values = _values(skill, match.group(1), match.group(2))
    else:
        values = [_TAG.sub("", _format_fz_template(skill.description, level.values)) for level in skill.levels]
    return AttrRow(skill.title, values)


def param_label(prefix: str) -> str:
    """A short stat name from the clause just before a placeholder (「…造成的法术伤害」 → 「法术伤害」)."""
    s = re.split(r"[。；，：、\n]", prefix)[-1].strip()
    s = re.sub(r"[\[\(（×*+\-=/\s]+$", "", s).strip()
    s = re.sub(r"^受到装备者治疗的干员", "受治疗干员", s)
    s = re.sub(r"^装备者(?:通过自身技能)?(?:施加|触发|造成|获得)?的?", "", s)
    s = re.sub(r"^(?:可|会|将|再)?(?:额外)?(?:获得|提升|提高|增加|回复|恢复|造成)", "", s).strip()
    for old, new in (("使目标敌人", "目标"), ("使目标", "目标"), ("使敌人", "敌人"), ("使自身", ""),
                     ("使全队", "全队"), ("使队伍中所有干员", "全队")):
        if s.startswith(old):
            s = new + s[len(old):]
            break
    s = re.sub(r"^(?:自身的|自身|造成的|提供的|获得的|的|为|至)", "", s).strip()
    s = re.sub(r"(?:提升|提高|增加|降低|减少|变为)$", "", s).strip()
    s = s.replace("受到的", "受到")
    return (s[-13:] if len(s) > 13 else s) or "效果数值"


def line_condition(head: str) -> str:
    """「装备者智识值≥意志值」 → 「智识≥意志」; "" when the text before 「：」 is not a short condition."""
    plain = _TAG.sub("", head).strip()
    if 2 <= len(plain) <= 14 and not re.search(r"[，。；]", plain):
        return re.sub(r"^装备者", "", plain).replace("值", "").strip()
    return ""


def passive_skill(skill: WeaponSkillView) -> PassiveSkill:
    raw = skill.description or ""
    groups: dict[tuple[str, tuple[str, ...]], int] = {}
    params: list[ParamRow] = []
    labels: list[list[str]] = []
    chunks: list[str] = []
    cursor = 0
    for match in _PLACEHOLDER.finditer(raw):
        values = _values(skill, match.group(1), match.group(2))
        chunks.append(raw[cursor:match.start()])
        cursor = match.end()
        if len(set(values)) <= 1:
            chunks.append(values[0] if values else "")
            continue
        line_start = raw.rfind("\n", 0, match.start()) + 1
        line_head = raw[line_start:match.start()]
        colon = line_head.find("：")
        condition = line_condition(line_head[:colon]) if 0 < colon < 20 else ""
        key = (condition, tuple(values))
        if key not in groups:
            groups[key] = len(params)
            params.append(ParamRow(condition, "", values))
            labels.append([])
        label = param_label(_TAG.sub("", raw[:match.start()]))
        if label not in labels[groups[key]]:
            labels[groups[key]].append(label)
        chunks.append(f"{RANGE_OPEN}{values[0]}~{values[-1].lstrip('+')}{RANGE_CLOSE}")
    chunks.append(raw[cursor:])
    text = "".join(chunks)
    # A range is coloured on its own: drop the <@ba.vup> wrapped around it.
    text = re.sub(rf"<@ba\.vup>({RANGE_OPEN}[^{RANGE_CLOSE}]*{RANGE_CLOSE})</>", r"\1", text)
    for row, names in zip(params, labels, strict=True):
        row.label = " / ".join(names[:2]) or "效果数值"
    return PassiveSkill(skill.title, text, params, len(skill.levels))


def weapon_detail(view: WeaponView) -> WeaponDetail:
    attr_rows: list[AttrRow] = []
    passive: PassiveSkill | None = None
    tags: list[str] = []
    for index, skill in enumerate(view.skills):
        if is_passive(skill, index, len(view.skills)):
            passive = passive_skill(skill)
            tags.append(essence_tag(skill.title, True))
        else:
            attr_rows.append(attr_row(skill))
            tags.append(essence_tag(skill.title, False))
    return WeaponDetail(atk_milestones(view), tags, attr_rows, passive)


__all__ = [
    "RANGE_CLOSE",
    "RANGE_OPEN",
    "AttrRow",
    "ParamRow",
    "PassiveSkill",
    "WeaponDetail",
    "line_condition",
    "weapon_detail",
]
