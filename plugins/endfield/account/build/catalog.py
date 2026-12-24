"""练度与已穿戴装备使用同一版本的公开数据。"""

from __future__ import annotations

import asyncio
from hashlib import md5
from typing import NamedTuple

from loguru import logger

from ...providers.repository import snapshot
from .rules import JUE


class BuildCatalog(NamedTuple):
    version: str
    characters: dict
    growth: dict
    weapons: dict
    templates: dict
    equipment: dict
    suits: dict
    skills: dict
    stages: dict
    texts: dict
    potentials: dict
    effects: dict


def indexed(table: dict) -> dict:
    # 森空岛按实体 ID 的 MD5 返回索引。
    result = dict(table)
    result.update((md5(key.encode()).hexdigest(), value) for key, value in table.items())
    return result


def build_catalog(version: str, characters: dict, growth: dict, weapons: dict, templates: dict,
                  equipment: dict, suits: dict, skills: dict, stages: dict, texts: dict,
                  potentials: dict, effects: dict) -> BuildCatalog:
    for key, char in growth.items():
        if key != JUE and any(
            (value or {}).get("id") for group in char["skillGroupMap"].values()
            for field, value in group.items() if field.startswith("conditionName")
        ):
            logger.warning("[endfield] 需核对干员 {} 的形态条件", key)
    # 只保留需要的等级数值，不常驻整份角色表和语音文本。
    compact = {}
    for key, char in characters.items():
        levels = {}
        for row in char["attributes"]:
            attrs = {a["attrType"]: a["attrValue"] for a in row["Attribute"]["attrs"]}
            levels[int(attrs[0]), row["breakStage"]] = attrs
        compact[key] = (key, levels, char["mainAttrType"], char["subAttrType"], "tag_06" in char["charBattleTagIds"])
    # 只纳入直接改变面板的常驻属性，不预设战斗条件已经触发。
    static = {k: tuple(d["attrModifier"] for d in row["dataList"]
                       if d["modifyType"] == 4 and not d["activeCondition"]) for k, row in effects.items()}
    return BuildCatalog(version, indexed(compact), {k: v["talentNodeMap"] for k,v in growth.items()},
                        indexed(weapons), templates, indexed(equipment), suits, skills, stages, texts, potentials, static)


async def fetch_build_catalog() -> BuildCatalog:
    from ...caches import _BUILD_CATALOG_CACHE

    source = await snapshot()

    async def load():
        tables = await source.tables(
            "CharacterTable", "CharGrowthTable", "WeaponBasicTable", "WeaponUpgradeTemplateTable",
            "EquipTable", "EquipSuitTable", "SkillPatchTable", "ForesightGrowthStageTable", "I18nTextTable_CN",
            "CharacterPotentialTable", "PotentialTalentEffectTable",
        )
        return await asyncio.to_thread(build_catalog, source.version, *tables)

    return await _BUILD_CATALOG_CACHE.get_or_create(source.revision, load)
