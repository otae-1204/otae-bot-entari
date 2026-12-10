from __future__ import annotations

import asyncio
import unittest
from dataclasses import replace
from unittest.mock import AsyncMock, patch

import plugins.endfield.catalog.handlers as catalog_handlers
import plugins.endfield.stages.handlers as stage_handlers
import plugins.endfield.handlers as endfield
from plugins.endfield.catalog import commands
from plugins.endfield.rendering import stage_detail
from plugins.endfield.stages.models import (
    BossRushStageDetails,
    MonumentStageDetails,
    Stage,
    StageCardView,
    StageCatalogGroup,
    StageCatalogItem,
    StageCatalogView,
    StageEnemy,
    StageEnemyResistance,
    StageSourceRef,
    StageVariant,
)
from plugins.endfield.stages.akedata import (
    ACTIVITY_TABLES,
    AkeDataStageSource,
    AkeDataVersion,
    SpawnerBinding,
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
    parse_scene_script_links,
    stage_display_names,
    stage_spawner_bindings,
)
from plugins.endfield.providers.warfarin import WarfarinAPIError
from plugins.endfield.stages.service import (
    EndfieldStageService,
    StageMatch,
    StageVariantNotFound,
    _match_item,
    select_variant,
)


def _card_texts(view: StageCardView) -> list[str]:
    """Every text the stage card draws, in document order."""
    def walk(node):
        yield node
        for child in node.get("children", ()):
            yield from walk(child)

    root = stage_detail.stage_document(view).to_dict()["root"]
    return [node.get("content", "") for node in walk(root) if node.get("type") == "Text"]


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


def _boss_stage() -> Stage:
    """A four-depth boss stage whose variants carry sort orders 1-4."""
    variants = tuple(
        StageVariant(
            id=f"rodin-{index}",
            label=label,
            sort_order=index,
            recommended_level=level,
            mechanics=(f"{label}客观机制说明",),
            enemies=(
                StageEnemy(
                    "rodin",
                    "罗丹",
                    level=level,
                    hp=index * 1000,
                    attack=index * 100,
                    defense=100,
                    article_title="敌人/罗丹",
                ),
            ),
        )
        for index, (label, level) in enumerate((("一级", 40), ("二级", 60), ("三级", 80), ("四级", 90)), 1)
    )
    return Stage(
        "boss-rush-rodin",
        "罗丹",
        ("危境再现/罗丹", "危境再现·罗丹"),
        "boss_rush",
        "危境再现",
        "协议空间中的领袖敌人重战关卡。",
        "",
        "",
        StageSourceRef("FZ Wiki", "危境再现/罗丹", "revision-1", "2026-07-24T01:02:03Z"),
        variants,
        BossRushStageDetails("罗丹", "boss-rush-rodin", "危境再现·罗丹", 4),
    )


_RESISTANCE_ROWS = [
    {"element": "Physical", "elementLabel": "物理", "percent": 80.0, "scalar": 0.8, "color": "888888"},
    {"element": "Fire", "elementLabel": "灼热", "percent": 100.0, "scalar": 1.0, "color": "FF623D"},
    {"element": "Pulse", "elementLabel": "电磁", "percent": 100.0, "scalar": 1.0, "color": "FFC000"},
    {"element": "Cryst", "elementLabel": "寒冷", "percent": 100.0, "scalar": 1.0, "color": "21C6D0"},
    {"element": "Natural", "elementLabel": "自然", "percent": 100.0, "scalar": 1.0, "color": "9EDC23"},
    {"element": "Ether", "elementLabel": "超域", "percent": 100.0, "scalar": 1.0, "color": "A678E8"},
]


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


    def test_default_variant_uses_sort_order(self):
        stage = _boss_stage()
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
        stage = _boss_stage()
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

    def test_catalog_leaves_out_simulation_training(self):
        """模拟训练 (dungeon_train) is not listed (owner #1060): its enemies can't be told apart."""
        version, _ = _akedata_fixture()
        texts = {"1": "攻势截断", "2": "基础训练", "3": "城堡准则"}
        series = {
            "dung_group_train01": {"id": "dung_group_train01", "gameCategory": "dungeon_train", "sortId": 1,
                                   "name": {"id": 2, "text": ""}, "includeDungeonIds": ["dung_train01"]},
            "dung01_group_activity01": {"id": "dung01_group_activity01", "gameCategory": "dungeon_actmonster",
                                        "sortId": 2, "name": {"id": 3, "text": ""},
                                        "includeDungeonIds": ["dung01_actmonster06"]},
        }
        dungeons = {
            "dung_train01": {"dungeonId": "dung_train01", "dungeonCategory": "dungeon_train",
                             "dungeonName": {"id": 1}, "recommendLv": 1},
            "dung01_actmonster06": {"dungeonId": "dung01_actmonster06", "dungeonCategory": "dungeon_actmonster",
                                    "dungeonName": {"id": 3}, "recommendLv": 0},
        }
        catalog = parse_akedata_catalog(version, series, dungeons, texts)
        titles = [item.title for group in catalog.groups for item in group.items]
        self.assertEqual(titles, ["dung01_actmonster06"])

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
            # The tag stays for the card to colour; only the 「- 」 bullets go.
            ("击败敌人时，恢复15点技力。", "战技伤害<@ba.vup>+60%</>。"),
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

        texts = _card_texts(StageCardView(stage, "detail", stage.variants[-1]))
        for label, value in (("失衡值上限", "980"), ("失衡恢复时间", "10s"), ("处决承伤系数", "1.50×"),
                             ("恢复时间系数", "1.80×")):
            self.assertEqual(texts[texts.index(label) + 1], value)
        self.assertNotIn("失衡节点", texts)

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

        texts = _card_texts(StageCardView(stage, "detail", hard))
        for label, value in (("生命", "2,905,574.76"), ("攻击", "3,304"), ("防御", "100")):
            self.assertEqual(texts[texts.index(label) + 1], value)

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
        texts = _card_texts(StageCardView(stage, "detail", hard))
        self.assertIn("2,905,574.76", texts)
        self.assertIn("2,641,431.60", texts)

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
        self.assertEqual(stage_detail.amount(2905574.76), "2,905,574.76")
        self.assertEqual(stage_detail.amount(2476342.8), "2,476,342.80")
        self.assertEqual(stage_detail.amount(3304), "3,304")
        self.assertEqual(stage_detail.amount(1000.0), "1,000")
        self.assertEqual(stage_detail.amount(None), "")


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
        # The three activity tables (same-named stages) and RichTextStyleTable are fetched once too.
        self.assertEqual(client.akedata_table.await_count, len(names) + len(ACTIVITY_TABLES) + 1)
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
            "public/Stage Json/SpawnerConfig/indie_hdg011/fixture.json": {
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
            "public/Stage Json/BuffData/buff_dung_maxhp_01.json": {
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
            # Both variants share the scene, so the source looks up their bound scripts (none here).
            "public/Stage Json/GameplayConfig/SubGameInstanceDataTable.json": {"dataTable": {}},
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
                    "root": "public/Stage Json",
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
        self.assertEqual(client.akedata_public_json.await_count, 3)
        await source.stage("indie_hard022")
        self.assertEqual(client.akedata_public_json.await_count, 3)
        self.assertEqual(client.akedata_asset_index.await_count, 1)

    async def test_spawner_index_rejects_unsafe_json_roots(self):
        for root in ("https://example.test/Json", "public/../Json", "public//Json"):
            with self.subTest(root=root):
                client = AsyncMock()
                client.akedata_asset_index.return_value = {
                    "datasets": {"json": {"root": root, "files": {"SpawnerConfig/scene/one.json": {}}}},
                }
                with self.assertRaisesRegex(WarfarinAPIError, "Json 根目录无效"):
                    await AkeDataStageSource(client)._load_scene_spawners("scene")
                client.akedata_public_json.assert_not_awaited()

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


class EndfieldAkeDataSharedSceneTests(unittest.TestCase):
    """战争回响 floors share one scene (indie_tower001); each floor's bound level script owns its
    spawner configs.  Expanding by ``templateId`` over the whole scene used to list the other floors'
    variants too (战争简史 残酷 showed two 酸液源石虫) and gave no counts."""

    SCENE_ID = "fixture_tower"
    BASE_ID = "eny_fixture_slime"
    OWN_ID = "eny_fixture_slime"
    FOREIGN_ID = "eny_fixture_slime_race002"
    EXTRA_ID = "eny_fixture_prism_floor10"

    @classmethod
    def _enemy_table(cls) -> dict:
        return {
            cls.BASE_ID: {"enemyId": cls.BASE_ID, "templateId": cls.BASE_ID},
            cls.FOREIGN_ID: {"enemyId": cls.FOREIGN_ID, "templateId": cls.BASE_ID},
            cls.EXTRA_ID: {"enemyId": cls.EXTRA_ID, "templateId": "eny_fixture_prism"},
        }

    @staticmethod
    def _config(config_id: str, level: int, placements: tuple, *, repeatable: bool = False) -> dict:
        """A SpawnerConfig whose one wave spawns ``count`` of each ``(enemy_id, count)``."""
        return {
            "configId": config_id,
            "enemyLibrary": [
                {"key": f"K{index}", "enemyId": enemy_id, "enemyLevel": level, "bornBuffList": []}
                for index, (enemy_id, _count) in enumerate(placements)
            ],
            "waveMap": {
                "1": {
                    "repeatable": repeatable,
                    "groupMap": {
                        "1": {
                            "actionMap": {
                                str(index): {
                                    "$type": "Beyond.Gameplay.SpawnerActions"
                                    "+SpawnMonsterFromTemplateV2, Gameplay.Beyond",
                                    "libraryKey": f"K{index}",
                                    "spawnCount": count,
                                }
                                for index, (_enemy_id, count) in enumerate(placements)
                            }
                        }
                    },
                }
            },
        }

    @classmethod
    def _scene_configs(cls) -> tuple[dict, ...]:
        """Scene order as loaded (alphabetical): another floor's 残酷 config, this floor's two
        configs, an orphan placed by no dungeon, and a referenced script's per-difficulty extras."""
        return (
            cls._config("sc_fixture_tower_23", 90, ((cls.FOREIGN_ID, 6),)),
            cls._config("sc_fixture_tower_56", 90, ((cls.OWN_ID, 2),)),
            cls._config("sc_fixture_tower_57", 90, ((cls.OWN_ID, 1),)),
            cls._config("sc_fixture_tower_88", 90, ((cls.OWN_ID, 4),)),
            cls._config("sc_fixture_tower_x60", 60, ((cls.EXTRA_ID, 1),), repeatable=True),
            cls._config("sc_fixture_tower_x90", 90, ((cls.EXTRA_ID, 1),), repeatable=True),
        )

    @classmethod
    def _level_data(cls) -> list[dict]:
        def ptr(kind: str, *values: int) -> dict:
            return {"type": kind, "valueArray": [{"valueBit64": value} for value in values]}

        return [
            {
                "sceneId": cls.SCENE_ID,
                "spawners": [
                    {"spawnerId": 23, "belongLevelScriptId": 11, "configId": "sc_fixture_tower_23"},
                    {"spawnerId": 56, "belongLevelScriptId": 28, "configId": "sc_fixture_tower_56"},
                    {"spawnerId": 57, "belongLevelScriptId": 28, "configId": "sc_fixture_tower_57"},
                ],
                "levelScriptBriefDataDict": {
                    "28": {"properties": [{"key": "extraScript", "value": ptr("LevelScriptPtr", 9)},
                                          {"key": "startEntity", "value": ptr("EntityPtr", 2)}]},
                },
            },
            {
                "sceneId": cls.SCENE_ID,
                "spawners": [
                    {"spawnerId": 60, "belongLevelScriptId": 9, "configId": "sc_fixture_tower_x60"},
                    {"spawnerId": 90, "belongLevelScriptId": 9, "configId": "sc_fixture_tower_x90"},
                ],
                "levelScriptBriefDataDict": {
                    # A reference cycle must not loop.
                    "9": {"properties": [{"key": "back", "value": ptr("LevelScriptPtr", 28)}]},
                },
            },
        ]

    @classmethod
    def _floor(cls, dungeon_id: str = "fixture_floor08_ex") -> dict:
        return {
            "dungeonId": dungeon_id,
            "sceneId": cls.SCENE_ID,
            "enemyIds": [cls.BASE_ID, cls.EXTRA_ID],
            "enemyLevels": [90, 90],
            "recommendLv": 90,
        }

    def _binding(self):
        links = parse_scene_script_links(self._level_data())
        floor = self._floor()
        unbound = {**self._floor("fixture_train01"), "sceneId": self.SCENE_ID}
        bindings = stage_spawner_bindings(
            (floor, unbound),
            {"fixture_floor08_ex": "28", "fixture_train01": "77"},
            {self.SCENE_ID: links},
        )
        self.assertEqual(set(bindings), {"fixture_floor08_ex"})
        return bindings["fixture_floor08_ex"]

    def test_binding_collects_owned_and_referenced_configs(self):
        binding = self._binding()
        self.assertEqual(binding.own, {"sc_fixture_tower_56", "sc_fixture_tower_57"})
        self.assertEqual(binding.referenced, {"sc_fixture_tower_x60", "sc_fixture_tower_x90"})

    def test_bound_stage_lists_only_its_own_variants_with_counts(self):
        spawned = _spawned_enemies(
            self._floor(), self._enemy_table(), self._scene_configs(), (), self._binding()
        )
        # Own configs add up (2 + 1); the referenced script's extra is the 残酷 one, endless.
        self.assertEqual(
            [(item.enemy_id, item.count, item.endless) for item in spawned],
            [(self.OWN_ID, 3, False), (self.EXTRA_ID, None, True)],
        )

    def test_unbound_stage_keeps_the_scene_wide_expansion(self):
        spawned = _spawned_enemies(self._floor(), self._enemy_table(), self._scene_configs())
        self.assertEqual(
            [(item.enemy_id, item.count) for item in spawned],
            [(self.FOREIGN_ID, None), (self.OWN_ID, None), (self.EXTRA_ID, None)],
        )

    def test_owned_configs_apply_at_any_level_referenced_ones_only_at_the_stage_level(self):
        # 毒雾求生 苦难: the stage's own endless hounds sit at Lv.80 while recommendLv is 90.
        hound = "eny_fixture_hound"
        enemies = {hound: {"enemyId": hound, "templateId": hound}}
        dungeon = {"dungeonId": "d", "enemyIds": [hound], "enemyLevels": [90], "recommendLv": 90}
        configs = (
            self._config("main", 90, ((hound, 2),)),
            self._config("endless", 80, ((hound, 1),), repeatable=True),
            self._config("other_difficulty", 60, ((hound, 5),)),
        )
        binding = SpawnerBinding(frozenset({"main", "endless"}), frozenset({"other_difficulty"}))
        [spawned] = _spawned_enemies(dungeon, enemies, configs, (), binding)
        self.assertEqual((spawned.count, spawned.endless), (2, True))
        [unbound] = _spawned_enemies(dungeon, enemies, configs)
        self.assertEqual((unbound.count, unbound.endless), (2, False))

    def test_binding_naming_no_loaded_config_falls_back(self):
        binding = SpawnerBinding(frozenset({"sc_not_exported"}))
        bound = _spawned_enemies(self._floor(), self._enemy_table(), self._scene_configs(), (), binding)
        unbound = _spawned_enemies(self._floor(), self._enemy_table(), self._scene_configs())
        self.assertEqual(bound, unbound)

    def test_buff_preload_follows_the_binding(self):
        foreign = self._config("sc_fixture_tower_23", 90, ((self.FOREIGN_ID, 6),))
        foreign["enemyLibrary"][0]["bornBuffList"] = [{"buffId": "buff_foreign_floor"}]
        configs = (foreign, *self._scene_configs()[1:])
        spawners = {self.SCENE_ID: configs}
        records = (self._floor(),)
        self.assertIn("buff_foreign_floor", _stage_buff_ids(records, self._enemy_table(), spawners))
        self.assertNotIn(
            "buff_foreign_floor",
            _stage_buff_ids(
                records, self._enemy_table(), spawners, None, {"fixture_floor08_ex": self._binding()}
            ),
        )


class EndfieldAkeDataSharedSceneSourceTests(unittest.IsolatedAsyncioTestCase):
    async def test_high_difficulty_uses_bound_scene_enemy_and_its_spawn_buffs_without_waves(self):
        version, fixture_tables = _akedata_fixture()
        tables = list(fixture_tables)
        scene = "fixture_battle"
        normal_id, hard_id = "indie_hard022", "indie_hard022_s"
        tables[1] = {key: {**row, "sceneId": scene} for key, row in tables[1].items()}
        base_id = tables[1][hard_id]["enemyIds"][0]
        variant_id = f"{base_id}_battle"
        tables[5][variant_id] = {**tables[5][base_id], "enemyId": variant_id}
        names = (
            "DungeonSeriesTable", "DungeonTable", "I18nTextTable_CN", "RewardTable", "ItemTable",
            "EnemyTable", "EnemyTemplateDisplayInfoTable", "EnemyAttributeTemplateTable",
        )
        table_map = dict(zip(names, tables))
        battle_path = f"LevelData/{scene}/{scene}_lv_data_sub_battle.json"
        main_path = f"LevelData/{scene}/{scene}_lv_data.json"
        placement = {"levelLogicId": 1, "entityDataIdKey": variant_id, "level": 60}
        scene_buff = {"buffId": "buff_spawn_hp", "blackboard": [{"key": "ratio", "valueFloat": 1}]}
        foreign_buff = {"buffId": "buff_foreign"}
        resources = {
            "public/Json/GameplayConfig/SubGameInstanceDataTable.json": {
                "dataTable": {hard_id: {"bindScriptId": 101}, normal_id: {"bindScriptId": 102}}
            },
            f"public/Json/{battle_path}": {
                "levelScriptBriefDataDict": {
                    "101": {"refWorldEntityIdList": ["2"]},
                    "102": {"refWorldEntityIdList": [3]},
                },
                "enemies": [
                    {**placement, "buffs": [foreign_buff]},
                    {**placement, "levelLogicId": 2, "buffs": [scene_buff]},
                ],
            },
            f"public/Json/{main_path}": {
                "enemies": [{**placement, "levelLogicId": 3, "buffs": [foreign_buff]}]
            },
            "public/Json/BuffData/buff_spawn_hp.json": {
                "attributeModifier": {"attributeModifiers": [{
                    "attributeType": "MaxHp", "formulaItem": "Multiplier",
                    "param": {"useBlackboardKey": True, "blackboardKey": "ratio", "value": 0.5},
                }]}
            },
        }
        client = AsyncMock()
        client.akedata_manifest.return_value = {
            "latest": version.id, "versions": [{"id": version.id, "tableCfgPath": version.table_cfg_path}],
        }
        client.akedata_table.side_effect = lambda path, name: table_map.get(name, {})
        client.akedata_asset_index.return_value = {
            "schemaVersion": 2, "datasets": {"json": {"files": {battle_path: {}, main_path: {}}}},
        }
        client.akedata_public_json.side_effect = resources.__getitem__

        stage, _ = await AkeDataStageSource(client).stage(hard_id)
        enemies = {variant.id: variant.enemies for variant in stage.variants}
        [hard] = enemies[hard_id]
        [normal] = enemies[normal_id]
        self.assertEqual((hard.enemy_id, hard.level, hard.hp), (variant_id, 60, 717760))
        self.assertEqual((normal.enemy_id, normal.level, normal.hp), (base_id, 60, 358880))

    async def test_source_binds_shared_scene_stages_through_subgame_and_level_data(self):
        version, fixture_tables = _akedata_fixture()
        tables = list(fixture_tables)
        # Both fixture variants share one scene, as 战争回响 floors do.
        tables[1] = {
            dungeon_id: {**row, "sceneId": "fixture_tower"} for dungeon_id, row in tables[1].items()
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
        hard_id = "indie_hard022_s"
        normal_id = "indie_hard022"
        enemy_id = tables[1][hard_id]["enemyIds"][0]
        level = tables[1][hard_id]["enemyLevels"][0]
        config = EndfieldAkeDataSharedSceneTests._config
        resource_map = {
            "public/Json/SpawnerConfig/fixture_tower/a.json": config("sc_a", level, ((enemy_id, 2),)),
            "public/Json/SpawnerConfig/fixture_tower/b.json": config("sc_b", level, ((enemy_id, 5),)),
            "public/Json/GameplayConfig/SubGameInstanceDataTable.json": {
                "dataTable": {hard_id: {"bindScriptId": 101}, normal_id: {"bindScriptId": 102}}
            },
            "public/Json/LevelData/fixture_tower/fixture_tower_lv_data_sub_battle.json": {
                "spawners": [
                    {"spawnerId": 1, "belongLevelScriptId": 101, "configId": "sc_a"},
                    {"spawnerId": 2, "belongLevelScriptId": 102, "configId": "sc_b"},
                ]
            },
        }
        files = {
            path.removeprefix("public/Json/"): {"size": 1, "md5": "0" * 32}
            for path in resource_map
            if "/fixture_tower/" in path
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
            "datasets": {"json": {"files": files}},
        }
        client.akedata_public_json.side_effect = lambda path: resource_map[path]

        source = AkeDataStageSource(client)
        stage, _ = await source.stage(hard_id)
        hard = next(item for item in stage.variants if item.id == hard_id)
        self.assertEqual([enemy.count for enemy in hard.enemies], [2])
        fetched = client.akedata_public_json.await_count
        await source.stage(hard_id)
        self.assertEqual(client.akedata_public_json.await_count, fetched)
        self.assertGreater(source.clear_caches(), 0)

    async def test_missing_subgame_table_keeps_the_stage_available(self):
        version, fixture_tables = _akedata_fixture()
        tables = list(fixture_tables)
        tables[1] = {
            dungeon_id: {**row, "sceneId": "fixture_tower"} for dungeon_id, row in tables[1].items()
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
        hard_id = "indie_hard022_s"
        enemy_id = tables[1][hard_id]["enemyIds"][0]
        level = tables[1][hard_id]["enemyLevels"][0]
        config = EndfieldAkeDataSharedSceneTests._config
        resources = {
            "public/Json/SpawnerConfig/fixture_tower/a.json": config("sc_a", level, ((enemy_id, 2),)),
            "public/Json/SpawnerConfig/fixture_tower/b.json": config("sc_b", level, ((enemy_id, 5),)),
        }

        async def public_json(path):
            if path in resources:
                return resources[path]
            raise WarfarinAPIError("AkeData 返回结构异常")

        client = AsyncMock()
        client.akedata_manifest.return_value = {
            "latest": version.id,
            "updatedAt": version.updated_at,
            "versions": [{"id": version.id, "tableCfgPath": version.table_cfg_path}],
        }
        client.akedata_table.side_effect = lambda path, name: table_map.get(name, {})
        client.akedata_asset_index.return_value = {
            "schemaVersion": 2,
            "datasets": {"json": {"files": {
                path.removeprefix("public/Json/"): {"size": 1, "md5": "0" * 32} for path in resources
            }}},
        }
        client.akedata_public_json.side_effect = public_json

        stage, _ = await AkeDataStageSource(client).stage(hard_id)
        hard = next(item for item in stage.variants if item.id == hard_id)
        # Unbound: two fixed configs are alternatives, so no count.
        self.assertEqual([enemy.count for enemy in hard.enemies], [None])


class EndfieldStageCatalogTests(unittest.IsolatedAsyncioTestCase):
    async def test_stage_service_defaults_to_akedata_and_rejects_fz(self):
        parsed = _boss_stage()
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


if __name__ == "__main__":
    unittest.main()
