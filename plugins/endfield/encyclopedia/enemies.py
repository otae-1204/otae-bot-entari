"""敌人索引与敌人卡视图。

搜索单位是展示模板（`EnemyTemplateDisplayInfoTable` 的一行）。`EnemyTable` 里
相同 `templateId` 的行收成 `variants`。抗性按 `attrTemplateId or templateId`
去重，恰好一个且属性表有该行才填五系；否则卡上写「N 种属性模板」。
"""

from __future__ import annotations

from ..providers.assets import sprite_png
from ..providers.repository import AkeDataIncomplete, AkeSnapshot
from . import akedata
from .models import (
    EncyclopediaIndex,
    EnemyAbilityView,
    EnemyResistanceView,
    EnemyStatView,
    EnemyView,
    IndexEntry,
)

# displayType 的名字在 `DisplayEnemyTypeTable`（0 普通 / 1 精英 / 2 领袖 / 3 进阶 / 4 头目敌人，
# akedata.enemy_type_names）；表缺失时兜底「类型{n}」。分组按强度排：普通、进阶、精英、头目、领袖
# （AKEData 站点给的稀有度顺序）。
DISPLAY_TYPE_ORDER: tuple[int, ...] = (0, 3, 1, 4, 2)
# 第二种分组是游戏图鉴自己的阵营（WikiGroupTable / WikiEntryDataTable）；图鉴没收录的（靶标、护盾等）
# 归到最后的「图鉴未收录」。
UNLISTED_FACTION = ("faction_unlisted", "图鉴未收录")

# 等级节点最多画几个；真实属性模板可能给几十个等级，卡上只取等距节点。
STAT_NODE_LIMIT = 6

# 与关卡卡 `_enemy_resistances` 一致；颜色存不带 `#` 的形式，draw 再加。
RESISTANCE_FIELDS: tuple[tuple[str, str, str, str], ...] = (
    ("Physical", "物理", "physicalResistance", "888888"),
    ("Fire", "灼热", "fireResistance", "FF623D"),
    ("Pulse", "电磁", "pulseResistance", "FFC000"),
    ("Cryst", "寒冷", "crystResistance", "21C6D0"),
    ("Natural", "自然", "naturalResistance", "9EDC23"),
)


def display_type_name(display_type: int | None, names: dict[int, str] | None = None) -> str:
    if display_type is None:
        return "类型未知"
    return (names or {}).get(display_type) or f"类型{display_type}"


async def build_enemy_index(snapshot: AkeSnapshot) -> EncyclopediaIndex:
    display_rows = await akedata.enemy_display_rows(snapshot)
    texts = await akedata.texts(snapshot)
    type_names = await akedata.enemy_type_names(snapshot)
    factions, faction_of = await akedata.enemy_factions(snapshot)
    entries: list[IndexEntry] = []
    for template_id, row in display_rows.items():
        if not isinstance(row, dict):
            continue
        name = akedata.text_of(row.get("name"), texts)
        if not name:
            continue
        display_type = _int(row.get("displayType"))
        entries.append(
            IndexEntry(
                kind="enemy",
                key=str(template_id),
                display_name=name,
                extra_names=_extra_names(row, texts, str(template_id)),
                summary=akedata.text_of(row.get("description"), texts),
                group=str(display_type) if display_type is not None else "",
                icon_url=sprite_png("monstericonbig", str(template_id)),
                subtitle=display_type_name(display_type, type_names),
                facet=(faction_of.get(str(template_id)) or UNLISTED_FACTION[0]) if factions else "",
            )
        )
    entries.sort(key=lambda entry: entry.display_name)
    facets = tuple(
        (key, name) for key, name in (*factions, UNLISTED_FACTION) if any(e.facet == key for e in entries)
    ) if factions else ()
    return EncyclopediaIndex(
        kind="enemy",
        revision=snapshot.revision,
        entries=tuple(entries),
        types=_present_types(entries, type_names),
        facets=facets,
        type_label="强度" if facets else "",
        facet_label="阵营" if facets else "",
    )


async def build_enemy_view(snapshot: AkeSnapshot, template_id: str) -> EnemyView:
    display_rows = await akedata.enemy_display_rows(snapshot)
    row = display_rows.get(str(template_id))
    if not isinstance(row, dict):
        raise AkeDataIncomplete(f"AKE EnemyTemplateDisplayInfoTable is missing {template_id}")
    texts = await akedata.texts(snapshot)
    display_type = _int(row.get("displayType"))
    type_names = await akedata.enemy_type_names(snapshot)
    abilities = await _abilities(snapshot, row.get("abilityDescIds"), texts)
    template_ids, attributes = await _attribute_templates(snapshot, str(template_id))
    resistances = _resistances(attributes)
    stats, stat_node_count = _stats(attributes)
    distributions = await akedata.translate_field(
        snapshot, akedata.DISTRIBUTION_TABLE, row.get("distributionIds"), "areaName"
    )
    return EnemyView(
        template_id=str(template_id),
        name=akedata.text_of(row.get("name"), texts),
        nickname=akedata.text_of(row.get("nickname"), texts),
        description=akedata.text_of(row.get("description"), texts),
        display_type=display_type or 0,
        display_type_name=display_type_name(display_type, type_names),
        icon_url=sprite_png("monstericonbig", str(template_id)),
        abilities=abilities,
        resistances=resistances,
        resistance_template_count=len(template_ids),
        distributions=tuple(distributions),
        distribution_count=len(row.get("distributionIds") or ()),
        variant_count=await _variant_count(snapshot, str(template_id)),
        stats=stats,
        stat_node_count=stat_node_count,
        poise=_int(attributes.get("initialSuperArmor")),
        tower_attack=_float(attributes.get("attackValueAgainstTower")),
        revision=snapshot.revision,
    )


async def _abilities(
    snapshot: AkeSnapshot, ids: object, texts: dict
) -> tuple[EnemyAbilityView, ...]:
    if not isinstance(ids, (list, tuple)) or not ids:
        return ()
    rows = await akedata.enemy_ability_rows(snapshot)
    if not rows:
        return ()
    result: list[EnemyAbilityView] = []
    for ability_id in ids:
        row = rows.get(str(ability_id))
        if not isinstance(row, dict):
            continue
        description = akedata.text_of(row.get("description"), texts)
        name = akedata.text_of(row.get("name"), texts)
        if not description and not name:
            continue
        # 无名能力也保留说明。
        result.append(EnemyAbilityView(name=name, description=description))
    return tuple(result)


async def _attribute_templates(
    snapshot: AkeSnapshot, template_id: str
) -> tuple[set[str], dict]:
    enemies = await akedata.enemies(snapshot)
    attributes = await akedata.enemy_attribute_rows(snapshot)
    template_ids: set[str] = set()
    for row in enemies.values():
        if not isinstance(row, dict):
            continue
        if str(row.get("templateId") or "") != template_id:
            continue
        attr_id = str(row.get("attrTemplateId") or row.get("templateId") or template_id)
        if attr_id:
            template_ids.add(attr_id)
    if len(template_ids) != 1:
        return template_ids, {}
    attributes_row = attributes.get(next(iter(template_ids)))
    if not isinstance(attributes_row, dict):
        return template_ids, {}
    return template_ids, attributes_row


async def _variant_count(snapshot: AkeSnapshot, template_id: str) -> int:
    enemies = await akedata.enemies(snapshot)
    return sum(
        1
        for row in enemies.values()
        if isinstance(row, dict) and str(row.get("templateId") or "") == template_id
    )


def _stats(attributes: dict) -> tuple[tuple[EnemyStatView, ...], int]:
    """等级节点取等距样本；节点多于 STAT_NODE_LIMIT 时只留首末之间的均匀点。"""
    if not attributes:
        return (), 0
    rows: list[EnemyStatView] = []
    for row in attributes.get("levelDependentAttributes") or ():
        if not isinstance(row, dict):
            continue
        values = {
            _int(item.get("attrType")): item.get("attrValue")
            for item in row.get("attrs") or ()
            if isinstance(item, dict)
        }
        level = _int(values.get(0))
        if level is None:
            continue
        rows.append(
            EnemyStatView(
                level=level,
                hp=_int(values.get(1)),
                attack=_int(values.get(2)),
                defense=_int(values.get(3)),
            )
        )
    if not rows:
        return (), 0
    rows.sort(key=lambda stat: stat.level)
    total = len(rows)
    if total <= STAT_NODE_LIMIT:
        return tuple(rows), total
    picks = sorted(
        {round(index * (total - 1) / (STAT_NODE_LIMIT - 1)) for index in range(STAT_NODE_LIMIT)}
    )
    return tuple(rows[index] for index in picks), total


def _resistances(attributes: dict) -> tuple[EnemyResistanceView, ...]:
    if not attributes:
        return ()
    rows: list[EnemyResistanceView] = []
    for element, label, field, color in RESISTANCE_FIELDS:
        resistance = _float(attributes.get(field))
        if resistance is None:
            continue
        rows.append(
            EnemyResistanceView(
                element=element, label=label, percent=100.0 - resistance, color=color
            )
        )
    return tuple(rows)


def _extra_names(row: dict, texts: dict, template_id: str) -> tuple[str, ...]:
    names = [template_id]
    nickname = akedata.text_of(row.get("nickname"), texts)
    if nickname and nickname not in names:
        names.append(nickname)
    return tuple(names)


def _present_types(
    entries: list[IndexEntry], names: dict[int, str] | None = None
) -> tuple[tuple[str, str], ...]:
    seen: list[str] = []
    for entry in entries:
        if entry.group and entry.group not in seen:
            seen.append(entry.group)
    seen.sort(key=_strength_rank)
    return tuple((key, display_type_name(_int(key), names)) for key in seen)


def _strength_rank(key: str) -> tuple[int, int]:
    """普通 → 进阶 → 精英 → 头目 → 领袖, then unknown numbers in order, then non-numbers."""
    number = _int(key)
    if number is None:
        return (2, 0)
    if number in DISPLAY_TYPE_ORDER:
        return (0, DISPLAY_TYPE_ORDER.index(number))
    return (1, number)


def _float(value: object) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    if not isinstance(value, (int, float)):
        return None
    return float(value)


def _int(value: object) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None
