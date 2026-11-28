from __future__ import annotations

import asyncio
import unittest
from dataclasses import replace
from unittest.mock import AsyncMock, patch

import plugins.endfield.catalog.handlers as catalog_handlers
import plugins.endfield.stages.handlers as stage_handlers
import plugins.endfield.handlers as endfield
from plugins.endfield.catalog import commands
from plugins.endfield.stages import draw as stage_draw
from plugins.endfield.stages.draw import (
    _stage_icon_urls,
    render_stage_card_html,
)
from plugins.endfield.stages.models import (
    CrisisContractStageDetails,
    MonumentStageDetails,
    Stage,
    StageCardView,
    StageCatalogGroup,
    StageCatalogItem,
    StageCatalogView,
    StageEnemyPoise,
    StageEnemyResistance,
    StageSourceRef,
    StageVariant,
    WarEchoStageDetails,
)
from plugins.endfield.stages.akedata import (
    ACTIVITY_TABLES,
    AkeDataStageSource,
    AkeDataVersion,
    _applicable_spawner_configs,
    _buff_modifiers,
    _enemy_metrics,
    _enemy_modifiers,
    _enemy_poise,
    _enemy_resistances,
    _enemy_instance_config,
    _enemy_template_id,
    _matching_script_buffs,
    _matching_spawner_buffs,
    _spawned_enemies,
    _stage_buff_ids,
    _translated,
    _wave_library_entries,
    akedata_activity_names,
    parse_akedata_catalog,
    parse_akedata_stage,
    stage_display_names,
)
from plugins.endfield.stages.service import (
    EndfieldStageService,
    StageMatch,
    StageVariantNotFound,
    _match_item,
    select_variant,
)
from plugins.endfield.stages.fz import _localized, parse_enemy_resistances, parse_fz_stage


def _resistance_models() -> tuple[StageEnemyResistance, ...]:
    return tuple(
        StageEnemyResistance(
            element=row["element"],
            label=row["elementLabel"],
            percent=row["percent"],
            scalar=row["scalar"],
            color=row["color"],
        )
        for row in _RESISTANCE_ROWS
    )
from plugins.endfield.providers.registry import source_order


def _article(title: str, content: list[dict], *, description: str = "测试说明") -> dict:
    return {
        "article": {
            "title": title,
            "description": description,
            "categories": ["副本", "危境再现"] if title.startswith("危境再现/") else ["能量淤积点"],
            "currentRevisionId": "revision-1",
            "updatedAt": "2026-07-24T01:02:03Z",
        },
        "revision": {
            "id": "revision-1",
            "createdAt": "2026-07-24T01:02:03Z",
            "contentJson": {"type": "doc", "content": content},
        },
    }


def _boss_fixture() -> dict:
    depths = []
    for order, (label, level) in enumerate((("一级", 40), ("二级", 60), ("三级", 80), ("四级", 90)), 1):
        depths.append(
            {
                "dungeonId": f"rodin-{order}",
                "depthLabel": label,
                "recommendLv": level,
                "flavor": f"{label}客观机制说明",
                "enemies": [
                    {
                        "enemyId": "rodin",
                        "name": "罗丹",
                        "level": level,
                        "hp": order * 1000,
                        "atk": order * 100,
                        "def": 100,
                    }
                ],
            }
        )
    return _article(
        "危境再现/罗丹",
        [
            {
                "type": "wikiTemplateInstance",
                "attrs": {
                    "hero": {
                        "bossName": "罗丹",
                        "intro": "协议空间中的领袖敌人重战关卡。",
                        "seriesId": "boss-rush-rodin",
                        "seriesName": "危境再现·罗丹",
                        "depthCount": 4,
                    },
                    "depths": {"depths": depths},
                },
            }
        ],
    )


_RESISTANCE_ROWS = [
    {"element": "Physical", "elementLabel": "物理", "percent": 80.0, "scalar": 0.8, "color": "888888"},
    {"element": "Fire", "elementLabel": "灼热", "percent": 100.0, "scalar": 1.0, "color": "FF623D"},
    {"element": "Pulse", "elementLabel": "电磁", "percent": 100.0, "scalar": 1.0, "color": "FFC000"},
    {"element": "Cryst", "elementLabel": "寒冷", "percent": 100.0, "scalar": 1.0, "color": "21C6D0"},
    {"element": "Natural", "elementLabel": "自然", "percent": 100.0, "scalar": 1.0, "color": "9EDC23"},
    {"element": "Ether", "elementLabel": "超域", "percent": 100.0, "scalar": 1.0, "color": "A678E8"},
]


_POISE_GROUP = {
    "key": "poise",
    "label": "失衡",
    "rows": [
        {"label": "失衡值上限", "value": 280.0, "format": "scalar", "attrType": "MaxPoise"},
        {
            "label": "失衡承伤倍率",
            "value": 1.75,
            "format": "multiplier",
            "attrType": "BreakingAttackDamageTakenScalar",
        },
        {"label": "失衡恢复时间", "value": 11.0, "format": "seconds", "attrType": "PoiseRecTime"},
    ],
}


def _enemy_article_fixture(*, knots: list | None = None) -> dict:
    """A standalone `敌人/<name>` article — the only place poise knots are published."""
    return {
        "article": {"title": "敌人/碾骨先锋", "categories": ["敌人", "普通敌人"], "currentRevisionId": "enemy-r1"},
        "revision": {
            "id": "enemy-r1",
            "contentJson": {
                "type": "doc",
                "content": [
                    {"type": "endfieldCardEnemyHero", "attrs": {"name": "碾骨先锋"}},
                    {
                        "type": "endfieldCardEnemyStats",
                        "attrs": {
                            "curve": [{"level": 1, "hp": 166, "atk": 26, "def": 100}],
                            "groups": [dict(_POISE_GROUP)],
                            "poiseKnots": [0.25, 0.5, 0.75] if knots is None else knots,
                        },
                    },
                    {"type": "endfieldCardEnemyResistances", "attrs": {"rows": list(_RESISTANCE_ROWS)}},
                ],
            },
        },
    }


def _akedata_fixture() -> tuple[AkeDataVersion, tuple[dict, ...]]:
    version = AkeDataVersion(
        "1.4.4@fixture-1",
        "public/1.4.4/fixture-1/TableCfg",
        "2026-07-27T00:00:00Z",
    )
    texts = {
        "1": "山中见犼",
        "2": "撼山雾火",
        "3": "撼山雾火·苦难",
        "4": "雾中有兽，撼山而来。",
        "5": "- 敌人进入雾中时获得强化。\n<@ba.info>- 敌人抗性被调整。</>",
        "6": "- 禁止使用战术物品。",
        "7": "巨山犼兽",
        "8": "存续的痕迹",
    }
    series = {
        "indie_group_h06": {
            "id": "indie_group_h06",
            "gameCategory": "dungeon_highdifficulty",
            "sortId": 6,
            "name": {"id": 1, "text": ""},
            "includeDungeonIds": ["indie_hard022", "indie_hard022_s"],
        }
    }
    normal = {
        "dungeonId": "indie_hard022",
        "dungeonSeriesId": "indie_group_h06",
        "dungeonCategory": "dungeon_highdifficulty",
        "dungeonName": {"id": 2, "text": ""},
        "dungeonDesc": {"id": 4, "text": ""},
        "featureDesc": {"id": 5, "text": ""},
        "recommendLv": 60,
        "costStamina": 0,
        "enemyIds": ["eny_monument_fixture"],
        "enemyLevels": [60],
        "firstPassRewardId": "reward_monument_fixture",
    }
    hard = dict(normal)
    hard.update(
        dungeonId="indie_hard022_s",
        dungeonName={"id": 3, "text": ""},
        featureDesc={"id": 6, "text": ""},
        recommendLv=90,
        enemyLevels=[90],
    )
    dungeons = {normal["dungeonId"]: normal, hard["dungeonId"]: hard}
    rewards = {
        "reward_monument_fixture": {
            "rewardId": "reward_monument_fixture",
            "itemBundles": [{"id": "item_char_skill_crown", "count": 1}],
        }
    }
    items = {
        "item_char_skill_crown": {
            "id": "item_char_skill_crown",
            "name": {"id": 8, "text": ""},
            "iconId": "item_char_skill_crown",
            "rarity": 5,
        }
    }
    enemies = {
        "eny_monument_fixture": {
            "enemyId": "eny_monument_fixture",
            "templateId": "eny_monument",
            "attrTemplateId": "eny_monument_fixture",
        }
    }
    displays = {"eny_monument": {"templateId": "eny_monument", "name": {"id": 7, "text": ""}}}
    attributes = {
        "eny_monument_fixture": {
            "levelDependentAttributes": [
                {
                    "attrs": [
                        {"attrType": 0, "attrValue": level},
                        {"attrType": 1, "attrValue": hp},
                        {"attrType": 2, "attrValue": attack},
                        {"attrType": 3, "attrValue": 100},
                    ]
                }
                for level, hp, attack in ((60, 358880, 1916), (90, 1329887, 3304))
            ],
            "physicalResistance": 0,
            "fireResistance": 16,
            "pulseResistance": 16,
            "crystResistance": 16,
            "naturalResistance": 16,
            "poiseKnotPctList": [0.5],
        }
    }
    return version, (series, dungeons, texts, rewards, items, enemies, displays, attributes)


_BALANCE_RESISTANCE_BUFF_ID = "buff_common_BalanceResistance"


def _balance_resistance_buff() -> dict:
    """Shaped like BuffData/buff_common_BalanceResistance.json: no attributeModifiers, only a
    DuringBuffEnable OverrideRawAttributeAction setting five raw resistances to ``ratio``."""
    return {
        "buffId": _BALANCE_RESISTANCE_BUFF_ID,
        "blackboard": [{"key": "ratio", "valueFloat": 11.0}],
        "attributeModifier": {"attributeModifiers": []},
        "buffEventAction": [
            {
                "eventType": "DuringBuffEnable",
                "actions": [
                    {
                        "actionData": [
                            {
                                "$type": "Beyond.Gameplay.Actions"
                                ".OverrideRawAttributeAction, Gameplay.Beyond",
                                "attributeOverrides": [
                                    {
                                        "attributeType": name,
                                        "overrideValue": {
                                            "useBlackboardKey": True,
                                            "blackboardKey": "ratio",
                                            "value": 0.0,
                                        },
                                    }
                                    for name in (
                                        "PhysicalResistance",
                                        "FireResistance",
                                        "CrystResistance",
                                        "NaturalResistance",
                                        "PulseResistance",
                                    )
                                ],
                            }
                        ]
                    }
                ],
            }
        ],
    }


def _shared_flavor_fixture() -> dict:
    """Depth flavor repeats the stage intro, exactly like the live FZ entries."""
    intro = "极度危险的协议空间。想要进入其中的话，就做好全方位的准备吧。"
    icon = "https://assets.fz.wiki/boss.png"
    rows = (("一级", 60, 247504, 2395, "“你将重逢毫无情感的毁灭。”"), ("二级", 80, 595357, 3604, "“你将窥见冰冷过去的一角。”"))
    depths = [
        {
            "dungeonId": f"trinity-{order}",
            "depthLabel": label,
            "recommendLv": level,
            "flavor": f"{intro}\n{quote}",
            "enemies": [
                {
                    "enemyId": "trinity",
                    "name": "三位一体",
                    "iconUrl": icon,
                    "level": level,
                    "hp": hp,
                    "atk": atk,
                    "def": 100,
                    "resistances": list(_RESISTANCE_ROWS),
                    "groups": [dict(_POISE_GROUP)],
                }
            ],
        }
        for order, (label, level, hp, atk, quote) in enumerate(rows, 1)
    ]
    return _article(
        "危境再现/三位一体",
        [
            {
                "type": "wikiTemplateInstance",
                "attrs": {
                    "hero": {
                        "bossName": "三位一体",
                        "intro": intro,
                        "seriesId": "trinity",
                        "seriesName": "危境再现·三位一体",
                        "depthCount": 2,
                        "iconUrl": icon,
                    },
                    "depths": {"depths": depths},
                },
            }
        ],
    )


def _energy_fixture(*, include_tables: bool = True) -> dict:
    content = [
        {
            "type": "paragraph",
            "content": [
                {"type": "text", "text": "强度：普通 · 推荐等级：50 · 地区：四号谷地"}
            ],
        },
        {
            "type": "paragraph",
            "content": [{"type": "text", "text": "能量淤积于此，激活后会有敌人出现。"}],
        },
    ]
    if include_tables:
        content.extend(
            [
                {
                    "type": "wikiIndexTable",
                    "attrs": {
                        "columns": [
                            {"key": "name"},
                            {"key": "rarity"},
                            {"key": "skill"},
                        ],
                        "entries": [{"name": "无瑕基质·切骨", "rarity": 5, "skill": "切骨"}],
                    },
                },
                {
                    "type": "wikiIndexTable",
                    "attrs": {
                        "columns": [
                            {"key": "name"},
                            {"key": "weaponType"},
                            {"key": "maxLv"},
                        ],
                        "entries": [{"name": "不知归", "weaponType": "单手剑", "maxLv": 90}],
                    },
                },
                {
                    "type": "wikiIndexTable",
                    "attrs": {
                        "columns": [
                            {"key": "name"},
                            {"key": "wave"},
                            {"key": "cond"},
                            {"key": "count"},
                            {"key": "level"},
                        ],
                        "entries": [
                            {
                                "enemyId": "enemy-1",
                                "name": "碾骨先锋",
                                "title": "敌人/碾骨先锋",
                                "wave": 1,
                                "cond": "立即",
                                "time": 1,
                                "count": 2,
                                "level": 50,
                            }
                        ],
                    },
                },
            ]
        )
    return _article("能量淤积点·供能高地", content)


def _crisis_contract_fixture() -> dict:
    return _article(
        "危机合约",
        [
            {
                "type": "wikiTemplateInstance",
                "attrs": {
                    "templateName": "危机合约",
                    "overview": {"title": "危机合约 重燃测试作战", "intro": "仅展示客观活动规则。"},
                    "board": {
                        "activityId": "activity-contract-0",
                        "contracts": [
                            {
                                "tagId": 102801,
                                "name": {"zh": "队列：萎缩"},
                                "desc": {"zh": "干员主能力值降低。"},
                                "score": 1,
                                "level": 1,
                                "groupId": 1028,
                                "lockIds": ["102802"],
                                "conflictId": "c1028",
                            }
                        ],
                        "unlockRegions": [{"label": "指标集Ⅰ", "score": 1}],
                        "dungeon": {
                            "dungeonId": "indie-contract-1",
                            "recommendLv": 80,
                            "desc": "包含连续波次战斗。",
                            "featureDesc": "敌人由天使构成。",
                            "configs": [
                                {
                                    "configId": "standard",
                                    "label": "标准",
                                    "waves": [
                                        {
                                            "waveIdx": "001",
                                            "enemies": [
                                                {"enemyId": "angel", "name": "大角天使", "level": 60},
                                                {"enemyId": "angel", "name": "大角天使", "level": 60},
                                            ],
                                        }
                                    ],
                                    "enemies": [
                                        {
                                            "enemyId": "angel",
                                            "name": "大角天使",
                                            "level": 60,
                                            "baseAttrs": {"MaxHp": 24750, "Atk": 1198, "Def": 100},
                                        }
                                    ],
                                }
                            ],
                        },
                    },
                    "levels": {
                        "title": "等级奖励",
                        "levels": [
                            {
                                "level": 1,
                                "score": 25,
                                "rewards": [{"itemId": "coin", "name": {"zh": "晶化硬币"}, "count": 15}],
                            }
                        ],
                    },
                    "tasks": {
                        "title": "作战任务",
                        "groups": [
                            {
                                "groupId": "weekly",
                                "name": {"zh": "每周任务"},
                                "tasks": [
                                    {
                                        "taskId": "task-1",
                                        "desc": {"zh": "完成指定指标组合。"},
                                        "rewards": [{"itemId": "coin", "name": {"zh": "晶化硬币"}, "count": 500}],
                                    }
                                ],
                            }
                        ],
                    },
                    "shop": {
                        "title": "机密圣所",
                        "currencyName": {"zh": "晶化硬币"},
                        "shops": [
                            {
                                "shopId": "shop-1",
                                "name": {"zh": "常设兑换"},
                                "goods": [
                                    {
                                        "items": [{"itemId": "sticker", "name": {"zh": "贴纸"}, "count": 1}],
                                        "actualPrice": 200,
                                        "currencyName": {"zh": "晶化硬币"},
                                    }
                                ],
                            }
                        ],
                    },
                },
            }
        ],
    )


def _war_echo_fixture() -> dict:
    return _article(
        "活动/战争回响/谵妄赛季",
        [
            {
                "type": "wikiTemplateInstance",
                "attrs": {
                    "templateName": "战争回响",
                    "overview": {
                        "name": {"zh": "谵妄赛季"},
                        "desc": "赛季制常驻战斗挑战。",
                        "ranks": [{"stars": 1}, {"stars": 9}],
                    },
                    "cycles": {
                        "cycles": [
                            {
                                "week": 1,
                                "name": {"zh": "谵妄轮换Ⅰ"},
                                "themes": [{"groupId": "tower-1", "name": {"zh": "野性旧事"}}],
                            }
                        ]
                    },
                    "stages": {
                        "themes": [
                            {
                                "groupId": "tower-1",
                                "name": {"zh": "野性旧事"},
                                "featureLines": ["击败敌人时恢复技力。"],
                                "difficulties": [
                                    {
                                        "gameId": "tower-normal",
                                        "star": 1,
                                        "label": "普通",
                                        "recommendLv": 60,
                                        "flavor": "野兽徘徊于战争遗迹。",
                                        "enemies": [
                                            {"enemyId": "beast", "name": "撕裂牙兽", "level": 60, "count": 2, "hp": 1000}
                                        ],
                                        "waves": [{"wave": 1, "entries": [{"name": "撕裂牙兽", "count": 2}]}],
                                        "rewards": [{"itemId": "gold", "name": {"zh": "折金票"}, "count": 25000}],
                                    },
                                    {
                                        "gameId": "tower-hard",
                                        "star": 2,
                                        "label": "困难",
                                        "recommendLv": 75,
                                        "enemies": [],
                                        "waves": [],
                                        "rewards": [],
                                    },
                                ],
                            }
                        ]
                    },
                },
            }
        ],
    )


class EndfieldStageCommandTests(unittest.TestCase):
    def test_stage_and_dungeon_aliases_are_equivalent(self):
        stage = commands.parse_command("关卡 罗丹 三级")
        dungeon = commands.parse_command("副本 罗丹 三级")
        self.assertEqual((stage.action, stage.scope, stage.query), ("query", "stage", "罗丹 三级"))
        self.assertEqual(dungeon, stage)

    def test_stage_catalog_and_scoped_search(self):
        catalog = commands.parse_command("副本")
        search = commands.parse_command("搜索 副本 罗丹")
        self.assertEqual((catalog.scope, catalog.query), ("stage", ""))
        self.assertEqual((search.action, search.scope, search.query), ("search", "stage", "罗丹"))

    def test_help_and_source_list_stage(self):
        self.assertIn("/ef 副本 <关卡名> [变体名|总览]", commands.format_help())
        source_text = commands.format_source()
        stage_line = next(line for line in source_text.splitlines() if line.startswith("关卡："))
        # 关卡只列 AkeData 一个来源，没有 FZ / Warfarin 回退。
        self.assertIn("AkeData", stage_line)
        self.assertNotIn("FZ", stage_line)
        self.assertNotIn("Warfarin", stage_line)
        self.assertEqual(source_order("stage"), ("akedata",))

    def test_akedata_source_option_and_alias(self):
        parsed = commands.parse_command("副本 撼山雾火 --source ake")
        self.assertEqual((parsed.scope, parsed.query, parsed.source), ("stage", "撼山雾火", "akedata"))
        self.assertIn("fz、akedata、warfarin", commands.parse_command("副本 --source unknown").error)

    def test_longest_stage_name_does_not_become_a_variant(self):
        item = StageCatalogItem(
            "能量淤积点·训练三级",
            "训练三级",
            "energy_deposit",
            "能量淤积点",
            "r1",
            "2026-07-24",
        )
        match = _match_item("训练三级", item)
        self.assertEqual((match.display_name, match.selector, match.mode), ("训练三级", "", "detail"))


class EndfieldStageSourceTests(unittest.TestCase):
    def test_boss_depths_become_ordered_variants(self):
        stage = parse_fz_stage(_boss_fixture())
        self.assertEqual(stage.name, "罗丹")
        self.assertEqual([item.label for item in stage.variants], ["一级", "二级", "三级", "四级"])
        self.assertEqual([item.sort_order for item in stage.variants], [1, 2, 3, 4])
        self.assertEqual(stage.variants[-1].enemies[0].hp, 4000)
        self.assertIsNone(stage.variants[-1].rewards)

    def test_energy_tables_are_typed(self):
        stage = parse_fz_stage(_energy_fixture())
        variant = stage.variants[0]
        self.assertEqual(stage.location, "四号谷地")
        self.assertEqual(variant.recommended_level, 50)
        self.assertEqual(variant.rewards[0].name, "无瑕基质·切骨")
        self.assertEqual(variant.extension.weapon_references, ("不知归",))
        self.assertEqual(variant.extension.waves[0].enemy.count, 2)

    def test_missing_energy_tables_stay_unknown(self):
        stage = parse_fz_stage(_energy_fixture(include_tables=False))
        variant = stage.variants[0]
        self.assertIsNone(variant.rewards)
        self.assertIsNone(variant.enemies)
        self.assertIsNone(variant.extension.matrices)
        self.assertIsNone(variant.extension.waves)

    def test_boss_resistances_are_read_inline(self):
        stage = parse_fz_stage(_shared_flavor_fixture())
        rows = stage.variants[0].enemies[0].resistances
        self.assertEqual([(row.label, row.percent) for row in rows][:2], [("物理", 80.0), ("灼热", 100.0)])
        self.assertFalse(rows[0].is_standard)
        self.assertEqual(rows[0].reduction, 20.0)
        self.assertTrue(rows[1].is_standard)

    def test_absent_resistance_field_stays_unknown(self):
        stage = parse_fz_stage(_boss_fixture())
        self.assertIsNone(stage.variants[0].enemies[0].resistances)

    def test_enemy_article_resistance_card_is_parsed(self):
        rows = parse_enemy_resistances(_enemy_article_fixture())
        self.assertEqual([(row.label, row.percent) for row in rows][:2], [("物理", 80.0), ("灼热", 100.0)])
        self.assertIsNone(parse_enemy_resistances({"revision": {"contentJson": {"content": []}}}))

    def test_crisis_contract_sections_are_typed_and_enemy_counts_are_merged(self):
        stage = parse_fz_stage(_crisis_contract_fixture(), family_key="crisis_contract")
        self.assertIsInstance(stage.extension, CrisisContractStageDetails)
        self.assertEqual(stage.name, "危机合约 重燃测试作战")
        self.assertEqual(stage.extension.activity_id, "activity-contract-0")
        self.assertEqual(stage.extension.level_scores, (25,))
        self.assertEqual(stage.extension.metrics[0].lock_ids, ("102802",))
        self.assertEqual(stage.extension.task_groups[0].task_ids, ("task-1",))
        self.assertEqual(stage.extension.shops[0].goods_count, 1)
        self.assertEqual(stage.variants[0].enemies[0].count, 2)
        self.assertEqual(stage.variants[0].enemies[0].hp, 24750)
        self.assertEqual(stage.variants[0].waves[0].enemy.count, 2)
        self.assertEqual([block.key for block in stage.blocks], ["contracts", "levels", "tasks", "shop"])

    def test_war_echo_season_cycles_and_difficulties_are_typed(self):
        stage = parse_fz_stage(
            _war_echo_fixture(), entry_key="tower-1", family_key="war_echo"
        )
        self.assertIsInstance(stage.extension, WarEchoStageDetails)
        self.assertEqual(stage.name, "野性旧事")
        self.assertEqual(stage.extension.season_name, "谵妄赛季")
        self.assertEqual((stage.extension.week_count, stage.extension.max_stars), (1, 9))
        self.assertEqual(stage.extension.cycles[0].stage_group_ids, ("tower-1",))
        self.assertEqual([variant.label for variant in stage.variants], ["普通", "困难"])
        self.assertEqual(stage.variants[0].waves[0].enemy.name, "撕裂牙兽")
        self.assertEqual(stage.variants[0].rewards[0].quantity_text, "×25,000")

    def test_default_variant_uses_sort_order(self):
        stage = parse_fz_stage(_boss_fixture())
        shuffled = Stage(
            stage.id,
            stage.name,
            stage.aliases,
            stage.family_key,
            stage.family_name,
            stage.summary,
            stage.location,
            stage.unlock_condition,
            stage.source,
            (stage.variants[2], stage.variants[0], stage.variants[3], stage.variants[1]),
            stage.extension,
        )
        self.assertEqual(select_variant(shuffled).label, "四级")
        self.assertEqual(select_variant(shuffled, "三级").recommended_level, 80)

    def test_invalid_variant_lists_valid_labels(self):
        stage = parse_fz_stage(_boss_fixture())
        with self.assertRaises(StageVariantNotFound) as raised:
            select_variant(stage, "五级")
        self.assertEqual(raised.exception.valid_labels, ("一级", "二级", "三级", "四级"))
        self.assertIn("可选：一级、二级、三级、四级", str(raised.exception))


class EndfieldAkeDataStageSourceTests(unittest.TestCase):
    def test_localizes_object_shaped_stage_text(self):
        self.assertEqual(
            _translated(
                {"id": "stage-name"},
                {"stage-name": {"zh": "中文关卡", "en": "English Stage"}},
            ),
            "中文关卡",
        )
        self.assertEqual(_localized({"zh-CN": "中文标题", "en": "English Title"}), "中文标题")

    def test_level_script_enemies_are_normalized_as_spawner_instances(self):
        config = _enemy_instance_config(
            {
                "scriptId": 47900010002,
                "enemies": {
                    "30001": {
                        "entityDataIdKey": "eny_0120_klbear",
                        "level": 90,
                        "buffs": [
                            {
                                "buffId": "buff_common_maxhpup",
                                "blackboard": [{"key": "ratio", "valueFloat": 1.3}],
                            }
                        ],
                    }
                },
            }
        )

        self.assertEqual(config["configId"], "47900010002")
        self.assertEqual(
            config["enemyLibrary"][0],
            {
                "enemyId": "eny_0120_klbear",
                "enemyLevel": 90,
                "bornBuffList": [
                    {
                        "buffId": "buff_common_maxhpup",
                        "blackboard": [{"key": "ratio", "valueFloat": 1.3}],
                    }
                ],
            },
        )

    def test_catalog_discovers_monument_stages_and_keeps_series(self):
        version, tables = _akedata_fixture()
        catalog = parse_akedata_catalog(version, *tables[:3])
        self.assertEqual((catalog.source, catalog.revision), ("AkeData", version.id))
        self.assertEqual(catalog.groups[0].name, "影拓丰碑")
        item = catalog.groups[0].items[0]
        self.assertEqual((item.name, item.region, item.recommended_level), ("撼山雾火", "山中见犼", 90))
        self.assertEqual((item.stage_key, item.source), ("indie_hard022", "akedata"))
        self.assertEqual((item.series_id, item.series_name, item.category),
                         ("indie_group_h06", "山中见犼", "dungeon_highdifficulty"))

    def test_catalog_drops_level_zero_and_numbers_shared_names(self):
        version, _ = _akedata_fixture()
        texts = {"1": "危机合约", "2": "生存特训", "3": "城堡准则"}
        series = {
            "indie_group_ccdg": {"id": "indie_group_ccdg", "gameCategory": "dungeon_contract", "sortId": 1,
                                 "name": {"id": 0, "text": ""},
                                 "includeDungeonIds": ["indie_contract001", "indie_contract002"]},
            "dung01_group_activity01": {"id": "dung01_group_activity01", "gameCategory": "dungeon_actmonster",
                                        "sortId": 1, "name": {"id": 2, "text": ""},
                                        "includeDungeonIds": ["dung01_actmonster06"]},
        }
        dungeons = {
            "indie_contract001": {"dungeonId": "indie_contract001", "dungeonCategory": "dungeon_contract",
                                  "dungeonName": {"id": 1}, "recommendLv": 80},
            "indie_contract002": {"dungeonId": "indie_contract002", "dungeonCategory": "dungeon_contract",
                                  "dungeonName": {"id": 1}, "recommendLv": 80},
            "dung01_actmonster06": {"dungeonId": "dung01_actmonster06", "dungeonCategory": "dungeon_actmonster",
                                    "dungeonName": {"id": 3}, "recommendLv": 0},
        }
        catalog = parse_akedata_catalog(version, series, dungeons, texts)
        groups = {group.key: group for group in catalog.groups}
        contracts = groups["crisis_contract"].items
        self.assertEqual([(item.title, item.name) for item in contracts],
                         [("indie_contract001", "危机合约 1"), ("indie_contract002", "危机合约 2")])
        challenge = groups["challenge_activity"].items[0]
        self.assertEqual((challenge.name, challenge.recommended_level), ("城堡准则", None))
        self.assertEqual((challenge.series_id, challenge.series_name, challenge.category),
                         ("dung01_group_activity01", "生存特训", "dungeon_actmonster"))

    @staticmethod
    def _same_named_tables():
        texts = {"1": "危机合约", "4": "谷地像差", "5": "武陵城", "6": "危机合约 重燃测试作战",
                 "7": "危机合约 浸蓝测试作战"}
        series = {
            "indie_group_ccdg": {"id": "indie_group_ccdg", "gameCategory": "dungeon_contract", "sortId": 1,
                                 "name": {"id": 0, "text": ""},
                                 "includeDungeonIds": ["indie_contract001", "indie_contract002"]},
            "dung01_group_wrdg001": {"id": "dung01_group_wrdg001", "gameCategory": "dungeon_weeklyraid",
                                     "sortId": 2, "name": {"id": 4, "text": ""},
                                     "includeDungeonIds": ["dung01_wrdg001", "dung01_wrdg001_guide"]},
            **{f"dung_group_wuling0{index}": {"id": f"dung_group_wuling0{index}", "gameCategory": "dungeon_wuling_A",
                                              "sortId": 3 + index, "name": {"id": 0, "text": ""},
                                              "includeDungeonIds": [f"dung_wuling_0{index}"]}
               for index in (1, 2, 3)},
        }
        dungeons = {
            "indie_contract001": {"dungeonId": "indie_contract001", "dungeonCategory": "dungeon_contract",
                                  "dungeonName": {"id": 1}, "recommendLv": 80},
            "indie_contract002": {"dungeonId": "indie_contract002", "dungeonCategory": "dungeon_contract",
                                  "dungeonName": {"id": 1}, "recommendLv": 80},
            "dung01_wrdg001": {"dungeonId": "dung01_wrdg001", "dungeonCategory": "dungeon_weeklyraid",
                               "dungeonName": {"id": 4}},
            "dung01_wrdg001_guide": {"dungeonId": "dung01_wrdg001_guide", "dungeonCategory": "dungeon_weeklyraid",
                                     "dungeonName": {"id": 4}},
            **{f"dung_wuling_0{index}": {"dungeonId": f"dung_wuling_0{index}", "dungeonCategory": "dungeon_wuling_A",
                                         "dungeonName": {"id": 5}} for index in (1, 2, 3)},
        }
        contracts = {
            "activity_contingency_contract_0": {"activityId": "activity_contingency_contract_0",
                                                "gameId": "indie_contract001"},
            "activity_contingency_contract_1": {"activityId": "activity_contingency_contract_1",
                                                "gameId": "indie_contract002"},
        }
        activities = {
            "activity_contingency_contract_0": {"id": "activity_contingency_contract_0", "name": {"id": 6}},
            "activity_contingency_contract_1": {"id": "activity_contingency_contract_1", "name": {"id": 7}},
        }
        activity_dungeons = {
            "activity_contingency_contract_1": {"activityId": "activity_contingency_contract_1",
                                                "gameMap": {"indie_contract002": {"gameId": "indie_contract002"}}},
        }
        return series, dungeons, texts, akedata_activity_names(contracts, activities, activity_dungeons, texts)

    def test_same_named_stages_take_activity_names_guide_suffix_or_numbers(self):
        version, _ = _akedata_fixture()
        series, dungeons, texts, activities = self._same_named_tables()
        self.assertEqual(activities, {"indie_contract001": "危机合约 重燃测试作战",
                                      "indie_contract002": "危机合约 浸蓝测试作战"})
        catalog = parse_akedata_catalog(version, series, dungeons, texts, activity_names=activities)
        names = {item.title: item.name for group in catalog.groups for item in group.items}
        self.assertEqual(names, {
            "indie_contract001": "危机合约 重燃测试作战",
            "indie_contract002": "危机合约 浸蓝测试作战",
            "dung01_wrdg001": "谷地像差",
            "dung01_wrdg001_guide": "谷地像差（引导）",
            "dung_wuling_01": "武陵城 1",
            "dung_wuling_02": "武陵城 2",
            "dung_wuling_03": "武陵城 3",
        })
        # Without the activity tables the contracts fall back to numbers; the rest is unchanged.
        fallback = stage_display_names(series, dungeons, texts)
        self.assertEqual((fallback["indie_contract001"], fallback["indie_contract002"]), ("危机合约 1", "危机合约 2"))
        self.assertEqual(fallback["dung01_wrdg001_guide"], "谷地像差（引导）")

    def test_stage_detail_uses_the_catalog_name(self):
        version, tables = _akedata_fixture()
        series, dungeons, texts, activities = self._same_named_tables()
        rest = tables[3:]
        for key, name in (("indie_contract002", "危机合约 浸蓝测试作战"), ("dung01_wrdg001_guide", "谷地像差（引导）"),
                          ("dung01_wrdg001", "谷地像差"), ("dung_wuling_02", "武陵城 2")):
            stage = parse_akedata_stage(version, key, series, dungeons, texts, *rest, activity_names=activities)
            self.assertEqual(stage.name, name)
            self.assertIn(name, stage.aliases)

    def test_stage_facts_carry_no_internal_ids(self):
        version, tables = _akedata_fixture()
        series, dungeons, texts, activities = self._same_named_tables()
        contract = parse_akedata_stage(version, "indie_contract001", series, dungeons, texts, *tables[3:],
                                       activity_names=activities)
        # An unnamed series (indie_group_ccdg) gets no 关卡系列 fact; no variant carries its dungeon id.
        self.assertEqual(contract.facts, ())
        self.assertEqual([variant.facts for variant in contract.variants], [()])
        guided = parse_akedata_stage(version, "dung01_wrdg001_guide", series, dungeons, texts, *tables[3:])
        self.assertEqual([(fact.label, fact.value) for fact in guided.facts], [("关卡系列", "谷地像差")])

    def test_short_forms_and_exact_names_pick_one_same_named_stage(self):
        def item(title, name, family="other", family_name="其他玩法"):
            return StageCatalogItem(title, name, family, family_name, "r", "u", source="akedata")

        items = (item("indie_contract001", "危机合约 重燃测试作战", "crisis_contract", "危机合约"),
                 item("indie_contract002", "危机合约 浸蓝测试作战", "crisis_contract", "危机合约"),
                 item("dung01_wrdg001", "谷地像差"), item("dung01_wrdg001_guide", "谷地像差（引导）"))

        service = EndfieldStageService(AsyncMock())
        source = AsyncMock()
        source.catalog.return_value = StageCatalogView(
            (StageCatalogGroup("all", "全部", items),), "AkeData", "r", "u")
        service.sources = {"akedata": source}

        def resolve(query):
            matches = asyncio.run(service.discover_matches(query))
            return commands.choose_candidate([
                commands.EndfieldCandidate("stage", match.key, match.display_name, score, match.source,
                                           mode=match.mode)
                for match in matches
                if (score := commands.score_candidate(match.query_text, match.display_name, match.title))
                >= commands.CANDIDATE_SCORE_THRESHOLD])

        for query, title, mode in (("危机合约 浸蓝", "indie_contract002", "detail"),
                                   ("危机合约 重燃 总览", "indie_contract001", "overview"),
                                   ("谷地像差", "dung01_wrdg001", "detail"),
                                   ("谷地像差（引导）", "dung01_wrdg001_guide", "detail"),
                                   ("谷地像差 引导", "dung01_wrdg001_guide", "detail")):
            best, _ = resolve(query)
            self.assertIsNotNone(best, query)
            self.assertEqual((best.key, best.mode), (title, mode), query)
        # The family alone still lists both contracts.
        best, listed = resolve("危机合约")
        self.assertIsNone(best)
        self.assertEqual(len(listed), 2)

    def test_normal_and_hard_dungeons_become_typed_variants(self):
        version, tables = _akedata_fixture()
        stage = parse_akedata_stage(version, "indie_hard022", *tables)
        self.assertIsInstance(stage.extension, MonumentStageDetails)
        self.assertEqual((stage.name, stage.extension.series_name), ("撼山雾火", "山中见犼"))
        self.assertEqual([variant.label for variant in stage.variants], ["普通", "苦难"])
        self.assertEqual([variant.recommended_level for variant in stage.variants], [60, 90])
        hard = stage.variants[-1]
        self.assertEqual((hard.enemies[0].name, hard.enemies[0].hp), ("巨山犼兽", 1329887))
        self.assertEqual(hard.enemies[0].resistances[1].percent, 84.0)
        self.assertEqual(hard.enemies[0].poise.knots, (0.5,))
        self.assertEqual((hard.rewards[0].name, hard.rewards[0].quantity_text), ("存续的痕迹", "×1"))
        self.assertEqual(hard.reward_sets.title, "首通奖励")
        self.assertEqual(hard.mechanics, ("禁止使用战术物品。",))
        self.assertEqual(stage.source.revision, version.id)

    def test_mechanics_fill_placeholders_from_the_same_row_param_list(self):
        version, tables = _akedata_fixture()
        series, dungeons, texts, rewards, items, enemies, displays, attributes = tables
        normal = dict(dungeons["indie_hard022"])
        normal["featureDesc"] = {"id": "9", "text": ""}
        normal["paramList"] = [
            {"key": "sp_val", "value": 15, "valueStr": ""},
            {"key": "damage_up", "value": 0.6, "valueStr": ""},
        ]
        dungeons = {**dungeons, normal["dungeonId"]: normal}
        texts = {
            **texts,
            "9": "- 击败敌人时，恢复{sp_val:0}点技力。\n- 战技伤害<@ba.vup>+{damage_up:0%}</>。",
        }
        stage = parse_akedata_stage(
            version, "indie_hard022", series, dungeons, texts, rewards, items, enemies, displays, attributes
        )
        self.assertEqual(
            stage.variants[0].mechanics,
            ("击败敌人时，恢复15点技力。", "战技伤害+60%。"),
        )

    def test_mechanics_keep_placeholders_the_row_cannot_resolve(self):
        version, tables = _akedata_fixture()
        series, dungeons, texts, rewards, items, enemies, displays, attributes = tables
        normal = dict(dungeons["indie_hard022"])
        normal["featureDesc"] = {"id": "9", "text": ""}
        dungeons = {**dungeons, normal["dungeonId"]: normal}
        texts = {**texts, "9": "- 恢复{sp_val:0}点技力。"}
        stage = parse_akedata_stage(
            version, "indie_hard022", series, dungeons, texts, rewards, items, enemies, displays, attributes
        )
        self.assertEqual(stage.variants[0].mechanics, ("恢复{sp_val:0}点技力。",))

    def test_enemy_stats_include_instance_and_spawner_buff_modifiers(self):
        version, tables = _akedata_fixture()
        series, dungeons, texts, rewards, items, enemies, displays, attributes = tables
        hard = dict(dungeons["indie_hard022_s"])
        hard["sceneId"] = "indie_hdg011"
        dungeons = {**dungeons, hard["dungeonId"]: hard}
        enemies = {
            **enemies,
            "eny_monument_fixture": {
                **enemies["eny_monument_fixture"],
                "bornBuffs": ["buff_poise_recover_fixture"],
                "attrModifiers": [
                    {"attrType": 1, "modifierType": 1, "attrValue": 0.5}
                ],
            },
        }
        attributes = {
            **attributes,
            "eny_monument_fixture": {
                **attributes["eny_monument_fixture"],
                "levelIndependentAttributes": {
                    "attrs": [
                        {"attrType": 20, "attrValue": 980},
                        {"attrType": 21, "attrValue": 10},
                        {"attrType": 27, "attrValue": 1.5},
                    ]
                },
                "poiseKnotPctList": [],
                "levelDependentAttributes": [
                    {
                        "attrs": [
                            {"attrType": 0, "attrValue": 90},
                            {"attrType": 1, "attrValue": 917164},
                            {"attrType": 2, "attrValue": 4130},
                            {"attrType": 3, "attrValue": 100},
                        ]
                    }
                ],
            },
        }
        # Mirrors a real SpawnerConfig export: every library entry carries a `key`, and
        # the wave actions reference it. AkeData only applies the bornBuffList of library
        # entries the waves actually place, so a config without a waveMap contributes no
        # library buffs.
        spawners = {
            "indie_hdg011": (
                {
                    "configId": "sc_indie_hdg011_fixture",
                    "enemyLibrary": [
                        {
                            "key": "FIXTURE90",
                            "enemyId": "eny_monument_fixture",
                            "enemyLevel": 90,
                            "bornBuffList": [
                                {
                                    "buffId": "buff_dung_maxhp_01",
                                    "blackboard": [{"key": "ratio", "valueFloat": 0.8}],
                                }
                            ],
                        }
                    ],
                    "waveMap": {
                        "1": {
                            "groupMap": {
                                "1": {
                                    "actionMap": {
                                        "1": {
                                            "$type": "Beyond.Gameplay.SpawnerActions"
                                            "+SpawnMonsterFromTemplateV2, Gameplay.Beyond",
                                            "libraryKey": "FIXTURE90",
                                            "spawnCount": 1,
                                        }
                                    }
                                }
                            }
                        }
                    },
                },
            )
        }
        buffs = {
            "buff_dung_maxhp_01": {
                "blackboard": [{"key": "ratio", "valueDouble": 0.1}],
                "attributeModifier": {
                    "attributeModifiers": [
                        {
                            "attributeType": "MaxHp",
                            "formulaItem": "Multiplier",
                            "param": {
                                "useBlackboardKey": True,
                                "blackboardKey": "ratio",
                                "value": -0.2,
                            },
                        }
                    ]
                },
            },
            "buff_poise_recover_fixture": {
                "attributeModifier": {
                    "attributeModifiers": [
                        {
                            "attributeType": "PoiseRecTimeScalar",
                            "formulaItem": "Multiplier",
                            "param": {"useBlackboardKey": False, "value": 0.8},
                        }
                    ]
                }
            },
        }
        stage = parse_akedata_stage(
            version,
            "indie_hard022",
            series,
            dungeons,
            texts,
            rewards,
            items,
            enemies,
            displays,
            attributes,
            spawners_by_scene=spawners,
            buff_table=buffs,
        )
        enemy = stage.variants[-1].enemies[0]
        # 917164 × 1.5 × 1.8 keeps its fraction instead of being truncated.
        self.assertEqual((enemy.hp, enemy.attack, enemy.defense), (2476342.8, 4130, 100))
        self.assertEqual((enemy.poise.max_value, enemy.poise.recover_seconds), (980.0, 10.0))
        self.assertEqual((enemy.poise.damage_scalar, enemy.poise.recover_scalar), (1.5, 1.8))
        self.assertIsNone(enemy.poise.knots)

        html = render_stage_card_html(StageCardView(stage, "detail", stage.variants[-1]))
        self.assertIn("<span>失衡值上限</span><b>980</b>", html)
        self.assertIn("<span>失衡恢复时间</span><b>10s</b>", html)
        self.assertIn("<span>处决承伤系数</span><b>1.50</b>", html)
        self.assertIn("<span>失衡恢复时间系数</span><b>1.80</b>", html)
        self.assertNotIn("失衡节点", html)

    def test_ritual_vortex_hard_applies_both_spawner_hp_buffs(self):
        enemy = {
            "attrModifiers": [
                {"attrType": 1, "modifierType": 4, "attrValue": 2.5}
            ],
            "bornBuffs": [],
        }
        library_buffs = (
            {"buffId": "buff_main_enemy", "blackboard": []},
            {
                "buffId": "buff_common_maxhpup",
                "blackboard": [{"key": "ratio", "valueFloat": 0.3}],
            },
        )
        buff_table = {
            "buff_main_enemy": {
                "attributeModifier": {
                    "attributeModifiers": [
                        {
                            "attributeType": "MaxHp",
                            "formulaItem": "BaseFinalMultiplier",
                            "param": {"useBlackboardKey": False, "value": 1.8},
                        },
                        {
                            "attributeType": "PoiseRecTime",
                            "formulaItem": "Addition",
                            "param": {"useBlackboardKey": False, "value": -3.0},
                        },
                    ]
                }
            },
            "buff_common_maxhpup": {
                "attributeModifier": {
                    "attributeModifiers": [
                        {
                            "attributeType": "MaxHp",
                            "formulaItem": "Multiplier",
                            "param": {
                                "useBlackboardKey": True,
                                "blackboardKey": "ratio",
                                "value": 0.5,
                            },
                        }
                    ]
                }
            },
        }
        attributes = {
            "levelDependentAttributes": [
                {
                    "attrs": [
                        {"attrType": 0, "attrValue": 90},
                        {"attrType": 1, "attrValue": 504440},
                        {"attrType": 2, "attrValue": 3097},
                        {"attrType": 3, "attrValue": 100},
                    ]
                }
            ],
            "levelIndependentAttributes": {
                "attrs": [
                    {"attrType": 20, "attrValue": 160},
                    {"attrType": 21, "attrValue": 7},
                    {"attrType": 27, "attrValue": 1.25},
                ]
            },
        }

        modifiers = _enemy_modifiers(enemy, library_buffs, buff_table)

        self.assertEqual(_enemy_metrics(attributes, 90, modifiers), (2950974, 3097, 100))
        self.assertEqual(_enemy_poise(attributes, modifiers).recover_seconds, 4.0)

    @staticmethod
    def _balance_stage(*, born_buffs=(), spawner_buffs=(), script_buffs=()) -> Stage:
        """The monument fixture with raw resistances 0/20/40/60/80; only 苦难 has a scene."""
        version, tables = _akedata_fixture()
        series, dungeons, texts, rewards, items, enemies, displays, attributes = tables
        hard = {**dungeons["indie_hard022_s"], "sceneId": "indie_hdg011"}
        dungeons = {**dungeons, hard["dungeonId"]: hard}
        enemies = {
            "eny_monument_fixture": {
                **enemies["eny_monument_fixture"],
                "bornBuffs": list(born_buffs),
            }
        }
        attributes = {
            "eny_monument_fixture": {
                **attributes["eny_monument_fixture"],
                "physicalResistance": 0,
                "fireResistance": 20,
                "pulseResistance": 40,
                "crystResistance": 60,
                "naturalResistance": 80,
            }
        }
        spawners = {
            "indie_hdg011": (
                {
                    "configId": "sc_indie_hdg011_fixture",
                    "enemyLibrary": [
                        {
                            "key": "FIXTURE90",
                            "enemyId": "eny_monument_fixture",
                            "enemyLevel": 90,
                            "bornBuffList": list(spawner_buffs),
                        }
                    ],
                    "waveMap": {
                        "1": {
                            "groupMap": {
                                "1": {
                                    "actionMap": {
                                        "1": {
                                            "$type": "Beyond.Gameplay.SpawnerActions"
                                            "+SpawnMonsterFromTemplateV2, Gameplay.Beyond",
                                            "libraryKey": "FIXTURE90",
                                        }
                                    }
                                }
                            }
                        }
                    },
                },
            )
        }
        scripts = {
            "indie_hdg011": (
                _enemy_instance_config(
                    {
                        "scriptId": 47400010001,
                        "enemies": {
                            "30001": {
                                "entityDataIdKey": "eny_monument_fixture",
                                "level": 90,
                                "buffs": list(script_buffs),
                            }
                        },
                    }
                ),
            )
        }
        return parse_akedata_stage(
            version,
            "indie_hard022",
            series,
            dungeons,
            texts,
            rewards,
            items,
            enemies,
            displays,
            attributes,
            spawners_by_scene=spawners,
            scripts_by_scene=scripts,
            buff_table={_BALANCE_RESISTANCE_BUFF_ID: _balance_resistance_buff()},
        )

    @staticmethod
    def _percents(variant: StageVariant) -> list[float]:
        return [row.percent for row in variant.enemies[0].resistances]

    def test_resistances_without_balance_buff_keep_the_template_points(self):
        stage = self._balance_stage()
        for variant in stage.variants:
            self.assertEqual(self._percents(variant), [100.0, 80.0, 60.0, 40.0, 20.0])

    def test_balance_resistance_born_buff_overrides_every_raw_resistance(self):
        stage = self._balance_stage(born_buffs=[_BALANCE_RESISTANCE_BUFF_ID])
        for variant in stage.variants:
            rows = variant.enemies[0].resistances
            self.assertEqual(
                [(row.label, row.percent, row.scalar) for row in rows],
                [(label, 89.0, 0.89) for label in ("物理", "灼热", "电磁", "寒冷", "自然")],
            )
        # Resistance points are overridden; HP/ATK/DEF still come from the template.
        self.assertEqual(
            [(v.enemies[0].hp, v.enemies[0].attack) for v in stage.variants],
            [(358880, 1916), (1329887, 3304)],
        )

    def test_born_buff_list_blackboard_overrides_the_balance_ratio(self):
        cases = {
            "spawner": {"key": "ratio", "valueDouble": 25.0},
            "script": {"key": "ratio", "valueFloat": 25.0},
        }
        for layer, blackboard in cases.items():
            with self.subTest(layer=layer):
                buffs = [{"buffId": _BALANCE_RESISTANCE_BUFF_ID, "blackboard": [blackboard]}]
                normal, hard = self._balance_stage(**{f"{layer}_buffs": buffs}).variants
                self.assertEqual(self._percents(hard), [75.0] * 5)
                self.assertEqual(self._percents(normal), [100.0, 80.0, 60.0, 40.0, 20.0])
                # A later library override wins over the EnemyTable.bornBuffs default.
                normal, hard = self._balance_stage(
                    born_buffs=[_BALANCE_RESISTANCE_BUFF_ID], **{f"{layer}_buffs": buffs}
                ).variants
                self.assertEqual(self._percents(hard), [75.0] * 5)
                self.assertEqual(self._percents(normal), [89.0] * 5)

    def test_balance_resistance_applies_without_attribute_modifiers(self):
        """The AkeData site dropped buffs whose attributeModifiers were empty."""
        expected = [
            {"attrType": name, "modifierType": 9, "attrValue": 11}
            for name in (
                "PhysicalResistance",
                "FireResistance",
                "CrystResistance",
                "NaturalResistance",
                "PulseResistance",
            )
        ]
        buff = _balance_resistance_buff()
        self.assertEqual(buff["attributeModifier"]["attributeModifiers"], [])
        self.assertEqual(list(_buff_modifiers(buff)), expected)
        del buff["attributeModifier"]
        self.assertEqual(list(_buff_modifiers(buff)), expected)

    def test_overridden_resistance_is_listed_even_when_the_template_lacks_it(self):
        attributes = {"physicalResistance": 0, "fireResistance": 20}
        self.assertEqual(
            [row.element for row in _enemy_resistances(attributes)], ["Physical", "Fire"]
        )
        modifiers = _buff_modifiers(_balance_resistance_buff())
        self.assertEqual(
            [(row.element, row.percent) for row in _enemy_resistances(attributes, modifiers)],
            [(element, 89.0) for element in ("Physical", "Fire", "Pulse", "Cryst", "Natural")],
        )

    def test_raw_overrides_precede_formula_stages_and_the_last_one_wins(self):
        enemy = {
            "attrModifiers": [{"attrType": 1, "modifierType": 9, "attrValue": 1000}],
            "bornBuffs": ["buff_override_hp_fixture"],
        }
        buff_table = {
            "buff_override_hp_fixture": {
                "attributeModifier": {
                    "attributeModifiers": [
                        {
                            "attributeType": "MaxHp",
                            "formulaItem": "Multiplier",
                            "param": {"useBlackboardKey": False, "value": 0.5},
                        }
                    ]
                },
                "buffEventAction": [
                    {
                        "actions": [
                            {
                                "actionData": [
                                    {
                                        "$type": "Beyond.Gameplay.Actions"
                                        ".OverrideRawAttributeAction, Gameplay.Beyond",
                                        "attributeOverrides": [
                                            {
                                                "attributeType": "MaxHp",
                                                "overrideValue": {
                                                    "useBlackboardKey": True,
                                                    "blackboardKey": "hp",
                                                    "value": 2000,
                                                },
                                            }
                                        ],
                                    }
                                ]
                            }
                        ]
                    }
                ],
            }
        }
        attributes = {
            "levelDependentAttributes": [
                {
                    "attrs": [
                        {"attrType": 0, "attrValue": 90},
                        {"attrType": 1, "attrValue": 504440},
                        {"attrType": 2, "attrValue": 3097},
                        {"attrType": 3, "attrValue": 100},
                    ]
                }
            ]
        }

        modifiers = _enemy_modifiers(enemy, (), buff_table)

        # The buff has no "hp" blackboard entry, so its override falls back to 2000 and
        # replaces the inline 1000; only then does the +50% multiplier apply.
        self.assertEqual(_enemy_metrics(attributes, 90, modifiers), (3000, 3097, 100))


class EndfieldAkeDataSpawnerSemanticsTests(unittest.TestCase):
    """Locks the AkeData spawner semantics the site itself implements.

    These rules decide which ``bornBuffList`` reach an enemy's HP.  Getting them wrong
    is exactly the "HP does not match akedata.wiki" bug: the plugin used to join on the
    variant ``enemyId`` and merge every per-difficulty config of a scene.
    """

    #: base monster -> variant, as in real exports
    ENEMY_TABLE = {
        "eny_base": {"enemyId": "eny_base", "templateId": "eny_base"},
        "eny_base_dungeon": {"enemyId": "eny_base_dungeon", "templateId": "eny_base"},
    }

    @staticmethod
    def _config(config_id: str, enemy_id: str, level: int, ratio: float,
                library_key: str = "KEY", pause: bool = False) -> dict:
        return {
            "configId": config_id,
            "enemyLibrary": [
                {
                    "key": library_key,
                    "enemyId": enemy_id,
                    "enemyLevel": level,
                    "bornBuffList": [
                        {"buffId": "buff_dung_maxhp_01",
                         "blackboard": [{"key": "ratio", "valueFloat": ratio}]}
                    ],
                }
            ],
            "waveMap": {
                "1": {
                    "groupMap": {
                        "1": {
                            "actionMap": {
                                "1": {
                                    "$type": "SpawnerActions+Pause, Gameplay" if pause
                                    else "SpawnerActions+SpawnMonsterFromTemplateV2, Gameplay",
                                    "libraryKey": library_key,
                                }
                            }
                        }
                    }
                }
            },
        }

    def test_library_buffs_join_on_template_id_not_variant_id(self):
        """A base id in DungeonTable must still pick up its variant's library buffs."""
        configs = (self._config("sc_a", "eny_base_dungeon", 60, 0.8),)
        buffs = _matching_spawner_buffs(configs, "eny_base", self.ENEMY_TABLE)
        self.assertEqual([b["buffId"] for b in buffs], ["buff_dung_maxhp_01"])

    def test_library_buffs_ignore_the_entry_level(self):
        """The site buckets buffs per spawned instance, so levels must not filter."""
        configs = (self._config("sc_a", "eny_base_dungeon", 90, 0.8),)
        buffs = _matching_spawner_buffs(configs, "eny_base", self.ENEMY_TABLE)
        self.assertEqual(len(buffs), 1)

    def test_duplicate_buff_ids_resolve_first_wins(self):
        configs = (
            self._config("sc_a", "eny_base_dungeon", 60, 0.1),
            self._config("sc_b", "eny_base_dungeon", 60, 0.9),
        )
        buffs = _matching_spawner_buffs(configs, "eny_base", self.ENEMY_TABLE)
        self.assertEqual(len(buffs), 1)
        self.assertEqual(buffs[0]["blackboard"][0]["valueFloat"], 0.1)

    def test_unreferenced_and_paused_library_entries_contribute_nothing(self):
        """Only library entries a wave action actually places carry their buffs."""
        config = self._config("sc_a", "eny_base_dungeon", 60, 0.8)
        config["enemyLibrary"].append(
            {
                "key": "UNUSED",
                "enemyId": "eny_base_dungeon",
                "enemyLevel": 60,
                "bornBuffList": [{"buffId": "buff_unused", "blackboard": []}],
            }
        )
        self.assertEqual(_wave_library_entries(config)[0]["key"], "KEY")
        buffs = _matching_spawner_buffs((config,), "eny_base", self.ENEMY_TABLE)
        self.assertEqual([b["buffId"] for b in buffs], ["buff_dung_maxhp_01"])

        paused = self._config("sc_p", "eny_base_dungeon", 60, 0.8, pause=True)
        self.assertEqual(_wave_library_entries(paused), ())
        self.assertEqual(_matching_spawner_buffs((paused,), "eny_base", self.ENEMY_TABLE), ())

    def test_configs_are_filtered_by_recommend_level(self):
        configs = (
            self._config("sc_lv60", "eny_base_dungeon", 60, 0.1),
            self._config("sc_lv90", "eny_base_dungeon", 90, 0.9),
        )
        kept = _applicable_spawner_configs(configs, {"recommendLv": 60})
        self.assertEqual([c["configId"] for c in kept], ["sc_lv60"])
        # recommendLv 0 keeps every config: cross-difficulty buffs legitimately stack.
        kept = _applicable_spawner_configs(configs, {"recommendLv": 0})
        self.assertEqual([c["configId"] for c in kept], ["sc_lv60", "sc_lv90"])

    def test_zero_level_and_empty_library_configs_are_skipped(self):
        zero = self._config("sc_zero", "eny_base_dungeon", 0, 0.5)
        empty = {"configId": "sc_empty", "enemyLibrary": [], "waveMap": {}}
        kept = _applicable_spawner_configs((zero, empty), {"recommendLv": 0})
        self.assertEqual(kept, ())

    def test_script_buffs_prefer_exact_level_then_single_match(self):
        """``_matching_script_buffs`` consumes normalized LevelScriptData configs."""
        scripts = (
            {"scriptId": "47400010001", "enemyLibrary": [
                {"enemyId": "eny_base_dungeon", "enemyLevel": 60,
                 "bornBuffList": [{"buffId": "buff_lv60", "blackboard": []}]},
            ]},
            {"scriptId": "47400010002", "enemyLibrary": [
                {"enemyId": "eny_base_dungeon", "enemyLevel": 90,
                 "bornBuffList": [{"buffId": "buff_lv90", "blackboard": []}]},
            ]},
        )
        self.assertEqual(
            [b["buffId"] for b in
             _matching_script_buffs(scripts, "eny_base", 90, self.ENEMY_TABLE)],
            ["buff_lv90"],
        )
        # A level with no entry falls back to the single same-enemy match.
        single = ({"scriptId": "47400010003", "enemyLibrary": [
            {"enemyId": "eny_base_dungeon", "enemyLevel": 60,
             "bornBuffList": [{"buffId": "buff_only", "blackboard": []}]},
        ]},)
        self.assertEqual(
            [b["buffId"] for b in
             _matching_script_buffs(single, "eny_base", 75, self.ENEMY_TABLE)],
            ["buff_only"],
        )
        # Ambiguous levels with no exact match contribute nothing.
        self.assertEqual(
            _matching_script_buffs(scripts, "eny_base", 75, self.ENEMY_TABLE), ()
        )

    def test_template_id_falls_back_to_the_raw_id(self):
        self.assertEqual(_enemy_template_id("eny_unknown", {}), "eny_unknown")


class EndfieldAkeDataVariantEnemyTests(unittest.TestCase):
    """``DungeonTable.enemyIds`` name the base monster; the waves place a variant row whose
    own ``attrModifiers`` (出生加成) must reach the card.  Numbers follow indie_hard032_s
    苦难: base Lv90 HP 1467462 / ATK 4130, the _hdg032 variant ×1.8 HP, the spawner +10% HP
    and -20% ATK; the game shows 2,905,574.76 / 3,304 / 100."""

    BASE_ID = "eny_0127_bigents"
    VARIANT_ID = "eny_0127_bigents_hdg032"
    SIBLING_ID = "eny_0127_bigents_hdg032_elite"
    SCENE_ID = "indie_hdg032"
    HARD_BUFFS = (
        {"buffId": "buff_dung_maxhp_01", "blackboard": [{"key": "ratio", "valueFloat": 0.1}]},
        {"buffId": "buff_dung_atk_01", "blackboard": [{"key": "ratio", "valueFloat": -0.2}]},
    )

    @classmethod
    def _enemy_table(cls) -> dict:
        def row(enemy_id: str, born_buffs: list, hp_bonus: float | None) -> dict:
            return {
                "enemyId": enemy_id,
                "templateId": cls.BASE_ID,
                "attrTemplateId": cls.BASE_ID,
                "bornBuffs": born_buffs,
                "attrModifiers": (
                    [{"attrType": 1, "modifierType": 1, "attrValue": hp_bonus}]
                    if hp_bonus is not None
                    else []
                ),
            }

        return {
            cls.BASE_ID: row(cls.BASE_ID, ["buff_base_only_fixture"], None),
            cls.VARIANT_ID: row(cls.VARIANT_ID, ["buff_hdg032_born_fixture"], 0.8),
            cls.SIBLING_ID: row(cls.SIBLING_ID, [], 0.5),
        }

    @staticmethod
    def _ratio_buff(attribute_type: str) -> dict:
        return {
            "attributeModifier": {
                "attributeModifiers": [
                    {
                        "attributeType": attribute_type,
                        "formulaItem": "Multiplier",
                        "param": {"useBlackboardKey": True, "blackboardKey": "ratio", "value": 0.0},
                    }
                ]
            }
        }

    @staticmethod
    def _config(config_id: str, level: int, entries: tuple) -> dict:
        """A SpawnerConfig whose one wave places every ``(key, enemy_id, buffs)`` entry."""
        return {
            "configId": config_id,
            "enemyLibrary": [
                {"key": key, "enemyId": enemy_id, "enemyLevel": level, "bornBuffList": list(buffs)}
                for key, enemy_id, buffs in entries
            ],
            "waveMap": {
                "1": {
                    "groupMap": {
                        "1": {
                            "actionMap": {
                                str(index): {
                                    "$type": "Beyond.Gameplay.SpawnerActions"
                                    "+SpawnMonsterFromTemplateV2, Gameplay.Beyond",
                                    "libraryKey": key,
                                }
                                for index, (key, _, _) in enumerate(entries, 1)
                            }
                        }
                    }
                }
            },
        }

    def _records(self) -> tuple[dict, dict]:
        normal = {
            "dungeonId": "indie_hard032",
            "dungeonSeriesId": "indie_group_h16",
            "dungeonCategory": "dungeon_highdifficulty",
            "dungeonName": {"id": 2, "text": ""},
            "sceneId": self.SCENE_ID,
            "recommendLv": 60,
            "enemyIds": [self.BASE_ID],
            "enemyLevels": [60],
        }
        hard = {
            **normal,
            "dungeonId": "indie_hard032_s",
            "dungeonName": {"id": 3, "text": ""},
            "recommendLv": 90,
            "enemyLevels": [90],
        }
        return normal, hard

    def _spawners(self, hard_entries: tuple | None = None) -> dict:
        if hard_entries is None:
            hard_entries = (("BOSS", self.VARIANT_ID, self.HARD_BUFFS),)
        return {
            self.SCENE_ID: (
                self._config("sc_indie_hdg032_hard", 90, hard_entries),
                self._config("sc_indie_hdg032_normal", 60, (("BOSS", self.VARIANT_ID, ()),)),
            )
        }

    def _stage(self, hard_entries: tuple | None = None, *, spawners: dict | None = None) -> Stage:
        version = AkeDataVersion(
            "1.6.0@fixture-1", "public/1.6.0/fixture-1/TableCfg", "2026-10-23T00:00:00Z"
        )
        normal, hard = self._records()
        series = {
            "indie_group_h16": {
                "id": "indie_group_h16",
                "gameCategory": "dungeon_highdifficulty",
                "sortId": 16,
                "name": {"id": 1, "text": ""},
                "includeDungeonIds": [normal["dungeonId"], hard["dungeonId"]],
            }
        }
        texts = {"1": "丰碑测试系列", "2": "丰碑测试", "3": "丰碑测试·苦难", "4": "测试巨兽"}
        displays = {self.BASE_ID: {"templateId": self.BASE_ID, "name": {"id": 4, "text": ""}}}
        attributes = {
            self.BASE_ID: {
                "levelDependentAttributes": [
                    {
                        "attrs": [
                            {"attrType": 0, "attrValue": level},
                            {"attrType": 1, "attrValue": hp},
                            {"attrType": 2, "attrValue": attack},
                            {"attrType": 3, "attrValue": 100},
                        ]
                    }
                    for level, hp, attack in ((60, 358880, 1916), (90, 1467462, 4130))
                ]
            }
        }
        buffs = {
            "buff_dung_maxhp_01": self._ratio_buff("MaxHp"),
            "buff_dung_atk_01": self._ratio_buff("Atk"),
            "buff_hdg032_born_fixture": {
                "attributeModifier": {
                    "attributeModifiers": [
                        {
                            "attributeType": "PoiseRecTimeScalar",
                            "formulaItem": "Multiplier",
                            "param": {"useBlackboardKey": False, "value": 0.8},
                        }
                    ]
                }
            },
        }
        return parse_akedata_stage(
            version,
            "indie_hard032",
            series,
            {normal["dungeonId"]: normal, hard["dungeonId"]: hard},
            texts,
            {},
            {},
            self._enemy_table(),
            displays,
            attributes,
            spawners_by_scene=self._spawners(hard_entries) if spawners is None else spawners,
            buff_table=buffs,
        )

    @staticmethod
    def _stats(variant: StageVariant) -> list[tuple]:
        return [
            (enemy.enemy_id, enemy.level, enemy.hp, enemy.attack, enemy.defense)
            for enemy in variant.enemies
        ]

    def test_hard_stats_include_the_variant_birth_bonus(self):
        stage = self._stage()
        hard = stage.variants[-1]
        self.assertEqual(hard.label, "苦难")
        # Before: the base row only, 1467462 × 1.1 truncated to 1614208.
        self.assertEqual(self._stats(hard), [(self.VARIANT_ID, 90, 2905574.76, 3304, 100)])
        self.assertEqual(hard.enemies[0].name, "测试巨兽")
        # The variant's own bornBuffs apply too, not the base row's.
        self.assertEqual(hard.enemies[0].poise.recover_scalar, 1.8)

        html = render_stage_card_html(StageCardView(stage, "detail", hard))
        self.assertIn("<span>生命</span><b>2,905,574.76</b>", html)
        self.assertIn("<span>攻击</span><b>3,304</b>", html)
        self.assertIn("<span>防御</span><b>100</b>", html)

    def test_normal_stats_use_the_variant_without_the_hard_spawner_buffs(self):
        normal, _hard = self._stage().variants
        self.assertEqual(normal.label, "普通")
        self.assertEqual(self._stats(normal), [(self.VARIANT_ID, 60, 645984, 1916, 100)])

    def test_each_placed_variant_is_listed_separately(self):
        sibling_buffs = (
            {"buffId": "buff_dung_maxhp_01", "blackboard": [{"key": "ratio", "valueFloat": 0.2}]},
        )
        stage = self._stage(
            (
                ("BOSS", self.VARIANT_ID, self.HARD_BUFFS),
                ("ELITE", self.SIBLING_ID, sibling_buffs),
            )
        )
        hard = stage.variants[-1]
        # Each variant keeps its own library bucket: the sibling's +20% HP does not reach
        # the boss, and the boss's -20% ATK does not reach the sibling.
        self.assertEqual(
            self._stats(hard),
            [
                (self.VARIANT_ID, 90, 2905574.76, 3304, 100),
                (self.SIBLING_ID, 90, 2641431.6, 4130, 100),
            ],
        )
        html = render_stage_card_html(StageCardView(stage, "detail", hard))
        self.assertIn("<span>生命</span><b>2,905,574.76</b>", html)
        self.assertIn("<span>生命</span><b>2,641,431.60</b>", html)

    def test_stage_without_variant_rows_keeps_the_base_row(self):
        # The waves place the base id itself: template + spawner buffs, as before.
        hard = self._stage((("BOSS", self.BASE_ID, self.HARD_BUFFS),)).variants[-1]
        self.assertEqual(self._stats(hard), [(self.BASE_ID, 90, 1614208.2, 3304, 100)])
        # No spawner export at all: the bare template.
        normal, hard = self._stage(spawners={}).variants
        self.assertEqual(self._stats(normal), [(self.BASE_ID, 60, 358880, 1916, 100)])
        self.assertEqual(self._stats(hard), [(self.BASE_ID, 90, 1467462, 4130, 100)])

    def test_buff_preload_covers_the_variant_born_buffs(self):
        buff_ids = _stage_buff_ids(self._records(), self._enemy_table(), self._spawners())
        self.assertEqual(
            buff_ids,
            {"buff_hdg032_born_fixture", "buff_dung_maxhp_01", "buff_dung_atk_01"},
        )

    def test_level_script_places_the_variant_when_no_wave_does(self):
        enemies = self._enemy_table()
        dungeon = {"enemyIds": [self.BASE_ID], "enemyLevels": [90], "recommendLv": 90}
        script = _enemy_instance_config(
            {
                "scriptId": 47400320001,
                "enemies": {
                    "30001": {"entityDataIdKey": self.VARIANT_ID, "level": 90, "buffs": []}
                },
            }
        )
        self.assertEqual(
            [spawned.enemy_id for spawned in _spawned_enemies(dungeon, enemies, (), (script,))],
            [self.VARIANT_ID],
        )
        self.assertEqual(
            [spawned.enemy_id for spawned in _spawned_enemies(dungeon, enemies)],
            [self.BASE_ID],
        )

    def test_base_and_variant_ids_resolving_to_one_placement_are_listed_once(self):
        dungeon = {
            "enemyIds": [self.BASE_ID, self.VARIANT_ID],
            "enemyLevels": [90, 90],
            "recommendLv": 90,
        }
        configs = self._spawners()[self.SCENE_ID]
        spawned = _spawned_enemies(dungeon, self._enemy_table(), configs)
        self.assertEqual([item.enemy_id for item in spawned], [self.VARIANT_ID])

    def test_fractional_stats_render_with_two_decimals(self):
        self.assertEqual(stage_draw._amount(2905574.76), "2,905,574.76")
        self.assertEqual(stage_draw._amount(2476342.8), "2,476,342.80")
        self.assertEqual(stage_draw._amount(3304), "3,304")
        self.assertEqual(stage_draw._amount(1000.0), "1,000")
        self.assertEqual(stage_draw._amount(None), "")


class EndfieldAkeDataStageSourceAsyncTests(unittest.IsolatedAsyncioTestCase):
    async def test_crisis_fragment_boss_stats_come_directly_from_akedata(self):
        version, _ = _akedata_fixture()
        series = {
            "dung02_group_minibossrush02": {
                "id": "dung02_group_minibossrush02",
                "gameCategory": "dungeon_bossrush",
                "sortId": 1,
                "name": {"id": 1, "text": ""},
                "includeDungeonIds": [
                    "dung02_minibossrush02_01",
                    "dung02_minibossrush02_02",
                ],
            },
            "dung02_group_minibossrush01": {
                "id": "dung02_group_minibossrush01",
                "gameCategory": "dungeon_bossrush",
                "sortId": 2,
                "name": {"id": 2, "text": ""},
                "includeDungeonIds": ["dung02_minibossrush01_02"],
            },
        }
        dungeons = {
            "dung02_minibossrush02_01": {
                "dungeonId": "dung02_minibossrush02_01",
                "dungeonSeriesId": "dung02_group_minibossrush02",
                "dungeonCategory": "dungeon_bossrush",
                "dungeonName": {"id": 1, "text": ""},
                "dungeonLevelDesc": {"id": 3, "text": ""},
                "sceneId": "dung02_bdg004",
                "recommendLv": 75,
                "enemyIds": ["eny_0120_klbear"],
                "enemyLevels": [75],
            },
            "dung02_minibossrush02_02": {
                "dungeonId": "dung02_minibossrush02_02",
                "dungeonSeriesId": "dung02_group_minibossrush02",
                "dungeonCategory": "dungeon_bossrush",
                "dungeonName": {"id": 1, "text": ""},
                "dungeonLevelDesc": {"id": 4, "text": ""},
                "sceneId": "dung02_bdg004",
                "recommendLv": 90,
                "enemyIds": ["eny_0120_klbear"],
                "enemyLevels": [90],
            },
            "dung02_minibossrush01_02": {
                "dungeonId": "dung02_minibossrush01_02",
                "dungeonSeriesId": "dung02_group_minibossrush01",
                "dungeonCategory": "dungeon_bossrush",
                "dungeonName": {"id": 2, "text": ""},
                "dungeonLevelDesc": {"id": 4, "text": ""},
                "sceneId": "dung02_bdg003",
                "recommendLv": 90,
                "enemyIds": ["eny_0114_jzmking"],
                "enemyLevels": [90],
            },
        }
        enemies = {
            "eny_0120_klbear": {
                "enemyId": "eny_0120_klbear",
                "attrTemplateId": "eny_0120_klbear",
                "bornBuffs": [],
                "attrModifiers": [],
            },
            "eny_0114_jzmking": {
                "enemyId": "eny_0114_jzmking",
                "attrTemplateId": "eny_0114_jzmking",
                "bornBuffs": [],
                "attrModifiers": [
                    {"attrType": 1, "modifierType": 1, "attrValue": 0.5}
                ],
            },
        }
        attributes = {
            "eny_0120_klbear": {
                "levelDependentAttributes": [
                    {
                        "attrs": [
                            {"attrType": 0, "attrValue": 75},
                            {"attrType": 1, "attrValue": 559347},
                            {"attrType": 2, "attrValue": 3352},
                            {"attrType": 3, "attrValue": 100},
                        ]
                    },
                    {
                        "attrs": [
                            {"attrType": 0, "attrValue": 90},
                            {"attrType": 1, "attrValue": 1008880},
                            {"attrType": 2, "attrValue": 4130},
                            {"attrType": 3, "attrValue": 100},
                        ]
                    }
                ]
            },
            "eny_0114_jzmking": {
                "levelDependentAttributes": [
                    {
                        "attrs": [
                            {"attrType": 0, "attrValue": 90},
                            {"attrType": 1, "attrValue": 1329887},
                            {"attrType": 2, "attrValue": 3304},
                            {"attrType": 3, "attrValue": 100},
                        ]
                    }
                ]
            },
        }
        texts = {
            "1": "蚀影噪雷",
            "2": "巨山犼兽",
            "3": "一级",
            "4": "二级",
            "5": "蚀影噪雷",
            "6": "巨山犼兽",
        }
        displays = {
            "eny_0120_klbear": {"name": {"id": 5, "text": ""}},
            "eny_0114_jzmking": {"name": {"id": 6, "text": ""}},
        }
        table_map = {
            "DungeonSeriesTable": series,
            "DungeonTable": dungeons,
            "I18nTextTable_CN": texts,
            "RewardTable": {},
            "ItemTable": {},
            "EnemyTable": enemies,
            "EnemyTemplateDisplayInfoTable": displays,
            "EnemyAttributeTemplateTable": attributes,
        }
        resource_map = {
            "public/Json/LevelScriptData/dung02_bdg004/47900010001.json": {
                "scriptId": 47900010001,
                "enemies": {
                    "30001": {
                        "entityDataIdKey": "eny_0120_klbear",
                        "level": 75,
                        "buffs": [
                            {
                                "buffId": "buff_common_maxhpup",
                                "blackboard": [{"key": "ratio", "valueFloat": 1.3}],
                            }
                        ],
                    }
                },
            },
            "public/Json/LevelScriptData/dung02_bdg004/47900010002.json": {
                "scriptId": 47900010002,
                "enemies": {
                    "30001": {
                        "entityDataIdKey": "eny_0120_klbear",
                        "level": 90,
                        "buffs": [
                            {
                                "buffId": "buff_common_maxhpup",
                                "blackboard": [{"key": "ratio", "valueFloat": 1.3}],
                            }
                        ],
                    }
                },
            },
            "public/Json/BuffData/buff_common_maxhpup.json": {
                "attributeModifier": {
                    "attributeModifiers": [
                        {
                            "attributeType": "MaxHp",
                            "formulaItem": "Multiplier",
                            "param": {
                                "useBlackboardKey": True,
                                "blackboardKey": "ratio",
                                "value": 0.5,
                            },
                        }
                    ]
                }
            },
        }
        client = AsyncMock()
        client.akedata_manifest.return_value = {
            "latest": version.id,
            "updatedAt": version.updated_at,
            "versions": [{"id": version.id, "tableCfgPath": version.table_cfg_path}],
        }
        client.akedata_table.side_effect = lambda path, name: table_map.get(name, {})
        client.akedata_asset_index.return_value = {
            "schemaVersion": 2,
            "datasets": {
                "json": {
                    "files": {
                        "LevelScriptData/dung02_bdg004/47900010001.json": {
                            "size": 1,
                            "md5": "0" * 32,
                        },
                        "LevelScriptData/dung02_bdg004/47900010002.json": {
                            "size": 1,
                            "md5": "0" * 32,
                        }
                    }
                }
            },
        }
        client.akedata_public_json.side_effect = lambda path: resource_map[path]

        source = AkeDataStageSource(client)
        catalog = await source.catalog()
        groups = {group.key: group for group in catalog.groups}
        self.assertEqual(
            [item.name for item in groups["crisis_fragment"].items],
            ["巨山犼兽", "蚀影噪雷"],
        )
        noise_stage, _ = await source.stage("series:dung02_group_minibossrush02")
        mountain_stage, _ = await source.stage("series:dung02_group_minibossrush01")

        self.assertEqual(
            [variant.enemies[0].hp for variant in noise_stage.variants],
            [1286498.1, 2320424],
        )
        self.assertEqual(mountain_stage.variants[0].enemies[0].hp, 1994830.5)
        self.assertEqual(noise_stage.source.source, "AkeData")
        self.assertEqual(mountain_stage.source.source, "AkeData")

    async def test_source_resolves_manifest_path_and_reuses_loaded_tables(self):
        version, tables = _akedata_fixture()
        names = (
            "DungeonSeriesTable",
            "DungeonTable",
            "I18nTextTable_CN",
            "RewardTable",
            "ItemTable",
            "EnemyTable",
            "EnemyTemplateDisplayInfoTable",
            "EnemyAttributeTemplateTable",
        )
        table_map = dict(zip(names, tables))
        client = AsyncMock()
        client.akedata_manifest.return_value = {
            "latest": version.id,
            "updatedAt": version.updated_at,
            "versions": [{"id": version.id, "tableCfgPath": version.table_cfg_path}],
        }
        client.akedata_table.side_effect = lambda path, name: table_map.get(name, {})
        source = AkeDataStageSource(client)
        catalog = await source.catalog()
        stage, unreachable = await source.stage(catalog.groups[0].items[0].stage_key)
        self.assertEqual((stage.name, unreachable), ("撼山雾火", ()))
        # The three activity tables (same-named stages) are fetched once too.
        self.assertEqual(client.akedata_table.await_count, len(names) + len(ACTIVITY_TABLES))
        self.assertTrue(
            all(call.args[0] == version.table_cfg_path for call in client.akedata_table.await_args_list)
        )

    async def test_source_loads_and_caches_spawner_and_buff_resources(self):
        version, fixture_tables = _akedata_fixture()
        tables = list(fixture_tables)
        dungeons = {
            dungeon_id: {**row, "sceneId": "indie_hdg011"}
            for dungeon_id, row in tables[1].items()
        }
        enemies = {
            **tables[5],
            "eny_monument_fixture": {
                **tables[5]["eny_monument_fixture"],
                "attrModifiers": [{"attrType": 1, "modifierType": 1, "attrValue": 0.5}],
            },
        }
        attributes = {
            **tables[7],
            "eny_monument_fixture": {
                **tables[7]["eny_monument_fixture"],
                "levelDependentAttributes": [
                    {
                        "attrs": [
                            {"attrType": 0, "attrValue": 60},
                            {"attrType": 1, "attrValue": 247504},
                            {"attrType": 2, "attrValue": 2395},
                            {"attrType": 3, "attrValue": 100},
                        ]
                    },
                    {
                        "attrs": [
                            {"attrType": 0, "attrValue": 90},
                            {"attrType": 1, "attrValue": 917164},
                            {"attrType": 2, "attrValue": 4130},
                            {"attrType": 3, "attrValue": 100},
                        ]
                    },
                ],
            },
        }
        tables[1], tables[5], tables[7] = dungeons, enemies, attributes
        names = (
            "DungeonSeriesTable",
            "DungeonTable",
            "I18nTextTable_CN",
            "RewardTable",
            "ItemTable",
            "EnemyTable",
            "EnemyTemplateDisplayInfoTable",
            "EnemyAttributeTemplateTable",
        )
        table_map = dict(zip(names, tables))
        # Faithful to a real export: one library entry per monster, carrying a `key`
        # that a wave action references. Real SpawnerConfigs never list the same enemy
        # at two levels, and only wave-referenced entries contribute their bornBuffList.
        resource_map = {
            "public/Json/SpawnerConfig/indie_hdg011/fixture.json": {
                "configId": "sc_indie_hdg011_fixture",
                "enemyLibrary": [
                    {
                        "key": "FIXTURE90",
                        "enemyId": "eny_monument_fixture",
                        "enemyLevel": 90,
                        "bornBuffList": [
                            {
                                "buffId": "buff_dung_maxhp_01",
                                "blackboard": [{"key": "ratio", "valueFloat": 0.8}],
                            }
                        ],
                    }
                ],
                "waveMap": {
                    "1": {
                        "groupMap": {
                            "1": {
                                "actionMap": {
                                    "1": {
                                        "$type": "Beyond.Gameplay.SpawnerActions"
                                        "+SpawnMonsterFromTemplateV2, Gameplay.Beyond",
                                        "libraryKey": "FIXTURE90",
                                        "spawnCount": 1,
                                    }
                                }
                            }
                        }
                    }
                },
            },
            "public/Json/BuffData/buff_dung_maxhp_01.json": {
                "attributeModifier": {
                    "attributeModifiers": [
                        {
                            "attributeType": "MaxHp",
                            "formulaItem": "Multiplier",
                            "param": {
                                "useBlackboardKey": True,
                                "blackboardKey": "ratio",
                                "value": 0.1,
                            },
                        }
                    ]
                }
            },
        }
        client = AsyncMock()
        client.akedata_manifest.return_value = {
            "latest": version.id,
            "updatedAt": version.updated_at,
            "versions": [{"id": version.id, "tableCfgPath": version.table_cfg_path}],
        }
        client.akedata_table.side_effect = lambda path, name: table_map.get(name, {})
        client.akedata_asset_index.return_value = {
            "schemaVersion": 2,
            "datasets": {
                "json": {
                    "files": {
                        "SpawnerConfig/indie_hdg011/fixture.json": {
                            "size": 1,
                            "md5": "0" * 32,
                        }
                    }
                }
            },
        }
        client.akedata_public_json.side_effect = lambda path: resource_map[path]
        source = AkeDataStageSource(client)
        stage, _ = await source.stage("indie_hard022")
        self.assertEqual(stage.variants[-1].enemies[0].hp, 2476342.8)
        self.assertEqual(client.akedata_public_json.await_count, 2)
        await source.stage("indie_hard022")
        self.assertEqual(client.akedata_public_json.await_count, 2)
        self.assertEqual(client.akedata_asset_index.await_count, 1)

    async def test_missing_optional_spawner_files_keep_stage_query_available(self):
        version, fixture_tables = _akedata_fixture()
        tables = list(fixture_tables)
        tables[1] = {
            dungeon_id: {**row, "sceneId": "indie_hdg002"}
            for dungeon_id, row in tables[1].items()
        }
        names = (
            "DungeonSeriesTable",
            "DungeonTable",
            "I18nTextTable_CN",
            "RewardTable",
            "ItemTable",
            "EnemyTable",
            "EnemyTemplateDisplayInfoTable",
            "EnemyAttributeTemplateTable",
        )
        table_map = dict(zip(names, tables))
        client = AsyncMock()
        client.akedata_manifest.return_value = {
            "latest": version.id,
            "updatedAt": version.updated_at,
            "versions": [{"id": version.id, "tableCfgPath": version.table_cfg_path}],
        }
        client.akedata_table.side_effect = lambda path, name: table_map.get(name, {})
        client.akedata_asset_index.return_value = {
            "schemaVersion": 2,
            "datasets": {"json": {"files": {}}},
        }

        source = AkeDataStageSource(client)
        catalog = await source.catalog()
        stage, unreachable = await source.stage(catalog.groups[0].items[0].stage_key)

        self.assertEqual((stage.name, unreachable), ("撼山雾火", ()))
        client.akedata_public_json.assert_not_awaited()


class EndfieldStageCatalogTests(unittest.IsolatedAsyncioTestCase):
    async def test_stage_service_defaults_to_akedata_and_rejects_fz(self):
        parsed = parse_fz_stage(_boss_fixture())
        stage = replace(
            parsed,
            source=StageSourceRef("AkeData", "DungeonSeriesTable/fixture", "ake-r1"),
        )
        service = EndfieldStageService(AsyncMock())
        akedata_source = AsyncMock()
        akedata_source.stage.return_value = (stage, ())
        service.sources = {"akedata": akedata_source}

        view = await service.get_stage_view("series:fixture")

        akedata_source.stage.assert_awaited_once_with("series:fixture")
        self.assertEqual(view.stage.source.source, "AkeData")
        with self.assertRaisesRegex(endfield.StageDataIncomplete, "fz"):
            await service.get_stage_view("series:fixture", source="fz")
        self.assertEqual(akedata_source.stage.await_count, 1)

    async def test_default_catalog_uses_only_akedata(self):
        version, tables = _akedata_fixture()
        akedata_catalog = parse_akedata_catalog(version, *tables[:3])
        service = EndfieldStageService(AsyncMock())
        akedata_source = AsyncMock()
        akedata_source.catalog.return_value = akedata_catalog
        service.sources = {"akedata": akedata_source}

        catalog = await service.get_catalog_view()
        match = (await service.discover_matches("撼山雾火"))[0]

        self.assertEqual((catalog.source, len(catalog.groups)), ("AkeData", 1))
        self.assertEqual((match.display_name, match.source), ("撼山雾火", "akedata"))
        self.assertEqual(akedata_source.catalog.await_count, 2)


class EndfieldStageIntegrationTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        await endfield._CARD_CACHE.clear()

    async def test_explicit_warfarin_stage_query_reports_unsupported(self):
        session = AsyncMock()
        command = commands.ParsedEndfieldCommand(
            "query", scope="stage", query="罗丹", source="warfarin"
        )
        await endfield._handle_command(session, None, command)
        session.send.assert_awaited_once()
        message = session.send.await_args.args[0]
        self.assertIn("Warfarin Wiki", message)
        self.assertIn("不支持", message)
        self.assertIn("AkeData", message)

    async def test_explicit_fz_stage_query_reports_akedata_only(self):
        session = AsyncMock()
        command = commands.ParsedEndfieldCommand(
            "query", scope="stage", query="蚀影噪雷", source="fz"
        )

        await endfield._handle_command(session, None, command)

        session.send.assert_awaited_once()
        message = session.send.await_args.args[0]
        self.assertIn("FZ Wiki", message)
        self.assertIn("不支持", message)
        self.assertIn("AkeData", message)

    async def test_stage_card_cache_key_includes_revision(self):
        renderer = AsyncMock(side_effect=(b"revision-one", b"revision-two"))
        first = commands.EndfieldCandidate(
            "stage_catalog", "", "关卡资料目录", 100, "akedata", revision="r1"
        )
        second = commands.EndfieldCandidate(
            "stage_catalog", "", "关卡资料目录", 100, "akedata", revision="r2"
        )
        with patch.dict(catalog_handlers.CONTENT_RENDERERS, {"stage_catalog": renderer}):
            self.assertEqual(await catalog_handlers._render_candidate(first, "akedata"), (b"revision-one",))
            self.assertEqual(await catalog_handlers._render_candidate(first, "akedata"), (b"revision-one",))
            self.assertEqual(await catalog_handlers._render_candidate(second, "akedata"), (b"revision-two",))
        self.assertEqual(renderer.await_count, 2)

    async def test_auto_candidate_renders_from_its_discovered_source(self):
        candidate = commands.EndfieldCandidate(
            "stage",
            "indie_hard022",
            "撼山雾火",
            100,
            "akedata",
            revision="1.4.4@fixture-1",
        )
        renderer = AsyncMock(return_value=(b"akedata-stage", False))
        with patch.object(catalog_handlers, "_render_stage", renderer):
            self.assertEqual(await catalog_handlers._render_candidate(candidate), (b"akedata-stage",))
        renderer.assert_awaited_once_with(
            "indie_hard022",
            "akedata",
            mode="detail",
            selector="",
        )

    async def test_default_resolver_keeps_akedata_candidate_source(self):
        match = StageMatch(
            key="indie_hard022",
            title="indie_hard022",
            display_name="撼山雾火",
            query_text="撼山雾火",
            selector="",
            mode="detail",
            revision="1.4.4@fixture-1",
            updated_at="2026-07-27T00:00:00Z",
            queryable=True,
            source="akedata",
        )
        with patch.object(stage_handlers.stage_service, "discover_matches", AsyncMock(return_value=(match,))):
            candidates = await stage_handlers._resolve_stage_candidates("撼山雾火")
        self.assertEqual(len(candidates), 1)
        self.assertEqual(
            (candidates[0].key, candidates[0].source, candidates[0].score),
            ("indie_hard022", "akedata", 100),
        )


class EndfieldStageDrawTests(unittest.TestCase):
    def test_detail_html_marks_unknown_fields_without_fabricating_zero(self):
        stage = parse_fz_stage(_energy_fixture(include_tables=False))
        html = render_stage_card_html(StageCardView(stage, "detail", stage.variants[0]))
        self.assertIn("数据源暂未提供该项资料", html)
        self.assertNotIn("理智消耗</span><b>0", html)
        self.assertIn("revision-1", html)

    def test_unreachable_enemy_article_is_reported_as_retryable_not_missing(self):
        stage = parse_fz_stage(_energy_fixture())
        self.assertIsNone(stage.variants[0].extension.waves[0].enemy.resistances)
        html = render_stage_card_html(
            StageCardView(stage, "detail", stage.variants[0], unreachable_enemies=("敌人/碾骨先锋",))
        )
        # A failed fetch must not be reported as "the source does not publish this".
        self.assertIn("本次未能取得，稍后重试", html)
        self.assertNotIn("数据源暂未提供该项资料：敌人元素抗性", html)

    def test_detail_rail_lists_every_variant_and_marks_the_selected_one(self):
        stage = parse_fz_stage(_boss_fixture())
        detail = render_stage_card_html(StageCardView(stage, "detail", stage.variants[-1]))
        for label in ("一级", "二级", "三级", "四级"):
            self.assertIn(f"<b>{label}</b>", detail)
        self.assertIn('<div class="variant-tab active"><b>四级</b>', detail)

    def test_detail_compares_variant_metrics_side_by_side(self):
        stage = parse_fz_stage(_boss_fixture())
        detail = render_stage_card_html(StageCardView(stage, "detail", stage.variants[2]))
        self.assertIn("变体对比", detail)
        self.assertIn('<tr class="is-current"><th scope="row">三级</th>', detail)
        for hp in ("1,000", "2,000", "3,000", "4,000"):
            self.assertIn(f"<td>{hp}</td>", detail)

    def test_description_shared_with_the_stage_is_not_printed_twice(self):
        stage = parse_fz_stage(_shared_flavor_fixture())
        detail = render_stage_card_html(StageCardView(stage, "detail", stage.variants[0]))
        self.assertEqual(detail.count("极度危险的协议空间。"), 1)
        self.assertIn("“你将重逢毫无情感的毁灭。”", detail)

    def test_boss_icon_is_requested_and_rendered_when_available(self):
        stage = parse_fz_stage(_shared_flavor_fixture())
        self.assertIn("https://assets.fz.wiki/boss.png", _stage_icon_urls(stage))
        detail = render_stage_card_html(
            StageCardView(stage, "detail", stage.variants[0]),
            {"https://assets.fz.wiki/boss.png": "https://endfield.local/assets/boss"},
        )
        self.assertIn('<img class="hero-icon" src="https://endfield.local/assets/boss"', detail)

    def test_boss_card_shows_visible_elements_the_fz_way(self):
        stage = parse_fz_stage(_shared_flavor_fixture())
        detail = render_stage_card_html(StageCardView(stage, "detail", stage.variants[0]))
        for label in ("物理", "灼热", "电磁", "寒冷", "自然"):
            self.assertIn(f"<span>{label}</span>", detail)
        self.assertIn("<b>抗 20%</b>", detail)
        self.assertIn("<em>受伤 80%</em>", detail)
        self.assertIn("<b>标准</b>", detail)
        self.assertIn("<em>受伤 100%</em>", detail)

    def test_ether_resistance_is_hidden_everywhere(self):
        stage = parse_fz_stage(_shared_flavor_fixture())
        detail = render_stage_card_html(StageCardView(stage, "detail", stage.variants[0]))
        self.assertNotIn("超域", detail)
        self.assertEqual(detail.count('class="resist-cell'), 5)

        energy = parse_fz_stage(_energy_fixture())
        waves = tuple(
            replace(wave, enemy=replace(wave.enemy, resistances=_resistance_models()))
            for wave in energy.variants[0].extension.waves
        )
        variant = replace(
            energy.variants[0], extension=replace(energy.variants[0].extension, waves=waves)
        )
        matrix = render_stage_card_html(
            StageCardView(replace(energy, variants=(variant,)), "detail", variant)
        )
        self.assertNotIn("超域", matrix)
        self.assertEqual(matrix.count("<th style="), 5)

    def test_percent_is_never_relabelled_as_resistance(self):
        """FZ publishes damage taken; calling 80% a resistance would invert the meaning."""
        stage = parse_fz_stage(_shared_flavor_fixture())
        detail = render_stage_card_html(StageCardView(stage, "detail", stage.variants[0]))
        self.assertNotIn("抗性 80%", detail)
        self.assertNotIn("抗 80%", detail)

    def test_element_colour_from_source_is_sanitised(self):
        stage = parse_fz_stage(_shared_flavor_fixture())
        poisoned = replace(
            stage.variants[0].enemies[0].resistances[0], color="red;background:url(x)"
        )
        enemy = replace(stage.variants[0].enemies[0], resistances=(poisoned,))
        variant = replace(stage.variants[0], enemies=(enemy,))
        detail = render_stage_card_html(
            StageCardView(replace(stage, variants=(variant,)), "detail", variant)
        )
        self.assertNotIn("background:url", detail)
        self.assertIn("--el:#8a9296", detail)

    def test_boss_card_shows_poise_values_and_knots(self):
        stage = parse_fz_stage(_shared_flavor_fixture())
        boss = replace(
            stage.variants[0].enemies[0],
            poise=StageEnemyPoise(
                max_value=280.0, damage_scalar=1.75, recover_seconds=11.0, knots=(0.25, 0.5, 0.75)
            ),
        )
        variant = replace(stage.variants[0], enemies=(boss,))
        detail = render_stage_card_html(
            StageCardView(replace(stage, variants=(variant,)), "detail", variant)
        )
        self.assertIn("<span>失衡值上限</span><b>280</b>", detail)
        self.assertIn("<span>处决承伤系数</span><b>1.75</b>", detail)
        self.assertIn("<span>失衡恢复时间</span><b>11s</b>", detail)
        self.assertIn("<span>失衡节点</span><b>25% · 50% · 75%</b>", detail)

    def test_enemy_without_knots_says_none_rather_than_omitting(self):
        """[] means the source says this enemy has no knots; None means it never said."""
        stage = parse_fz_stage(_shared_flavor_fixture())
        boss = replace(
            stage.variants[0].enemies[0], poise=StageEnemyPoise(max_value=80.0, knots=())
        )
        variant = replace(stage.variants[0], enemies=(boss,))
        detail = render_stage_card_html(
            StageCardView(replace(stage, variants=(variant,)), "detail", variant)
        )
        self.assertIn("<span>失衡节点</span><b>无</b>", detail)

        silent = replace(stage.variants[0].enemies[0], poise=StageEnemyPoise(max_value=80.0))
        quiet_variant = replace(stage.variants[0], enemies=(silent,))
        quiet = render_stage_card_html(
            StageCardView(replace(stage, variants=(quiet_variant,)), "detail", quiet_variant)
        )
        self.assertNotIn("失衡节点", quiet)

    def test_multi_enemy_stage_gets_a_poise_table(self):
        stage = parse_fz_stage(_energy_fixture())
        base = stage.variants[0].extension.waves[0]
        waves = (
            replace(
                base,
                enemy=replace(
                    base.enemy,
                    name="甲",
                    poise=StageEnemyPoise(max_value=320.0, damage_scalar=1.5, knots=(0.5,)),
                ),
            ),
            replace(base, enemy=replace(base.enemy, enemy_id="e2", name="乙", poise=None)),
        )
        variant = replace(
            stage.variants[0], extension=replace(stage.variants[0].extension, waves=waves)
        )
        detail = render_stage_card_html(
            StageCardView(replace(stage, variants=(variant,)), "detail", variant)
        )
        self.assertIn("敌人失衡", detail)
        self.assertIn("节点为失衡条上的刻度位置", detail)
        self.assertIn("<td>320</td>", detail)
        self.assertIn("<td>50%</td>", detail)
        self.assertIn("1 个敌人数据源暂未提供", detail)

    def test_vulnerable_and_unknown_rows_render_without_inverting_meaning(self):
        """percent > 100 is damage taken above normal, i.e. a weakness — never a resistance."""
        rows = (
            StageEnemyResistance("Fire", "灼热", percent=120.0, scalar=1.2, color="FF623D"),
            StageEnemyResistance("Cryst", "寒冷", percent=None, scalar=None, color="21C6D0"),
        )
        stage = parse_fz_stage(_shared_flavor_fixture())
        enemy = replace(stage.variants[0].enemies[0], resistances=rows)
        variant = replace(stage.variants[0], enemies=(enemy,))
        detail = render_stage_card_html(
            StageCardView(replace(stage, variants=(variant,)), "detail", variant)
        )
        self.assertIn("<b>易伤 20%</b>", detail)
        self.assertIn("<em>受伤 120%</em>", detail)
        self.assertNotIn("抗 20%", detail)
        self.assertIn("<b>未提供</b>", detail)
        self.assertIn("<em>受伤未提供</em>", detail)

    def test_matrix_columns_join_on_element_code_not_label(self):
        stage = parse_fz_stage(_energy_fixture())
        base = stage.variants[0].extension.waves[0]
        labelled = StageEnemyResistance("Physical", "物理", percent=80.0, scalar=0.8, color="888888")
        unlabelled = StageEnemyResistance("Physical", "Physical", percent=100.0, scalar=1.0, color="888888")
        waves = (
            replace(base, enemy=replace(base.enemy, name="甲", resistances=(labelled,))),
            replace(base, enemy=replace(base.enemy, enemy_id="e2", name="乙", resistances=(unlabelled,))),
        )
        variant = replace(
            stage.variants[0], extension=replace(stage.variants[0].extension, waves=waves)
        )
        detail = render_stage_card_html(
            StageCardView(replace(stage, variants=(variant,)), "detail", variant)
        )
        self.assertEqual(detail.count("<th style="), 1)
        self.assertNotIn('class="resist-none"', detail)

    def test_boss_with_explicitly_empty_resistances_says_so(self):
        """() means the source published no rows; None means we never got an answer."""
        stage = parse_fz_stage(_shared_flavor_fixture())
        empty = replace(stage.variants[0].enemies[0], resistances=())
        variant = replace(stage.variants[0], enemies=(empty,))
        detail = render_stage_card_html(
            StageCardView(replace(stage, variants=(variant,)), "detail", variant)
        )
        self.assertIn("来源明确标注暂无元素抗性", detail)
        self.assertNotIn("数据源暂未提供该项资料：敌人元素抗性", detail)

    def test_boss_with_absent_resistances_is_marked_unprovided(self):
        stage = parse_fz_stage(_shared_flavor_fixture())
        absent = replace(stage.variants[0].enemies[0], resistances=None)
        variant = replace(stage.variants[0], enemies=(absent,))
        detail = render_stage_card_html(
            StageCardView(replace(stage, variants=(variant,)), "detail", variant)
        )
        self.assertIn("数据源暂未提供该项资料：敌人元素抗性", detail)
        self.assertNotIn("来源明确标注暂无元素抗性", detail)

    def test_matrix_note_separates_empty_from_unprovided(self):
        stage = parse_fz_stage(_energy_fixture())
        base = stage.variants[0].extension.waves[0]
        waves = (
            replace(base, enemy=replace(base.enemy, name="有抗性", resistances=_resistance_models())),
            replace(base, enemy=replace(base.enemy, enemy_id="e2", name="来源为空", resistances=())),
            replace(base, enemy=replace(base.enemy, enemy_id="e3", name="未提供", resistances=None)),
        )
        variant = replace(
            stage.variants[0], extension=replace(stage.variants[0].extension, waves=waves)
        )
        detail = render_stage_card_html(
            StageCardView(replace(stage, variants=(variant,)), "detail", variant)
        )
        self.assertIn("1 个敌人来源标注暂无抗性", detail)
        self.assertIn("1 个敌人数据源暂未提供", detail)

    def test_overview_renders_the_matrix_and_never_doubles_the_strip(self):
        multi = parse_fz_stage(_energy_fixture())
        waves = tuple(
            replace(wave, enemy=replace(wave.enemy, resistances=_resistance_models()))
            for wave in multi.variants[0].extension.waves
        )
        variant = replace(
            multi.variants[0], extension=replace(multi.variants[0].extension, waves=waves)
        )
        overview = render_stage_card_html(
            StageCardView(replace(multi, variants=(variant,)), "overview")
        )
        self.assertIn("敌人元素抗性", overview)
        self.assertEqual(overview.count('class="resist-table"'), 1)

        solo = parse_fz_stage(_shared_flavor_fixture())
        single = replace(solo, variants=(solo.variants[0],))
        card = render_stage_card_html(StageCardView(single, "overview"))
        self.assertEqual(card.count('class="resist-strip"'), 1)

    def test_resistances_appear_once_when_a_stage_has_several_bosses(self):
        """A lone boss shows a strip; more than one falls back to the matrix so nothing renders twice."""
        stage = parse_fz_stage(_shared_flavor_fixture())
        boss = stage.variants[0].enemies[0]
        variant = replace(stage.variants[0], enemies=(boss, replace(boss, name="第二头目")))
        detail = render_stage_card_html(
            StageCardView(replace(stage, variants=(variant,)), "detail", variant)
        )
        self.assertEqual(detail.count('class="resist-strip"'), 0)
        self.assertEqual(detail.count('class="resist-table"'), 1)
        self.assertIn('<th scope="row">第二头目</th>', detail)

        solo = render_stage_card_html(StageCardView(stage, "detail", stage.variants[0]))
        self.assertEqual(solo.count('class="resist-strip"'), 1)
        self.assertEqual(solo.count('class="resist-table"'), 0)

    def test_multi_enemy_stage_gets_a_resistance_matrix(self):
        stage = parse_fz_stage(_energy_fixture())
        rows = tuple(
            replace(wave, enemy=replace(wave.enemy, resistances=_resistance_models()))
            for wave in stage.variants[0].extension.waves
        )
        extension = replace(stage.variants[0].extension, waves=rows)
        variant = replace(stage.variants[0], extension=extension)
        detail = render_stage_card_html(
            StageCardView(replace(stage, variants=(variant,)), "detail", variant)
        )
        self.assertIn("敌人元素抗性", detail)
        self.assertIn("数值为受到该元素伤害的比例", detail)
        self.assertIn('<th scope="row">碾骨先锋</th>', detail)
        self.assertIn('class="resist-lo"', detail)
        self.assertIn('class="resist-std"', detail)

    def test_energy_waves_are_grouped_by_wave(self):
        stage = parse_fz_stage(_energy_fixture())
        detail = render_stage_card_html(StageCardView(stage, "detail", stage.variants[0]))
        self.assertIn("第 1 波", detail)
        self.assertIn("立即", detail)
        self.assertIn("×2", detail)

    def test_overview_html(self):
        stage = parse_fz_stage(_boss_fixture())
        overview = render_stage_card_html(StageCardView(stage, "overview"))
        self.assertIn("一级", overview)
        self.assertIn("四级", overview)
        self.assertIn("各变体说明", overview)


if __name__ == "__main__":
    unittest.main()
