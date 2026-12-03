from __future__ import annotations

import io
import unittest
from dataclasses import replace
from unittest.mock import AsyncMock, patch

from PIL import Image

from plugins.endfield.rendering import challenge_common as cc
from plugins.endfield.rendering import stage_detail as card
from plugins.endfield.stages.models import (
    BossRushStageDetails,
    EnergyDepositStageDetails,
    Stage,
    StageBlock,
    StageBlockEntry,
    StageCardView,
    StageEnemy,
    StageEnemyPoise,
    StageEnemyResistance,
    StageFact,
    StageReward,
    StageRewardGroup,
    StageRewards,
    StageSourceRef,
    StageVariant,
    StageWave,
)
from tests.test_endfield_stage import _resistance_models

ICON = "https://data.akedata.wiki/public/images/assets/beyond/dynamicassets/gameplay/ui/sprites/itemiconbig/x.png"
BOSS_ICON = "https://data.akedata.wiki/public/images/assets/beyond/dynamicassets/gameplay/ui/sprites/monstericonbig/b.png"


def walk(node):
    yield node
    for child in node.get("children", ()):
        yield from walk(child)


def texts(document) -> list[str]:
    root = document.to_dict()["root"]
    return [node.get("content", "") for node in walk(root) if node.get("type") == "Text"]


def images(document) -> list[str]:
    return [node["src"] for node in walk(document.to_dict()["root"]) if node.get("type") == "Image"]


def card_texts(view: StageCardView, art=None) -> list[str]:
    return texts(card.stage_document(view, art))


def value_after(found: list[str], label: str) -> str:
    return found[found.index(label) + 1]


def _png(color=(200, 60, 40, 255)) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGBA", (64, 64), color).save(buffer, format="PNG")
    return buffer.getvalue()


def _boss(level: int, hp: int, **fields) -> StageEnemy:
    values: dict = {"enemy_id": "eny_0051_rodin", "name": "“碾骨之拳”罗丹", "icon_url": BOSS_ICON, "level": level,
                    "hp": hp, "attack": level * 40, "defense": 100, "resistances": _resistance_models(),
                    "poise": StageEnemyPoise(max_value=280.0, damage_scalar=1.75, recover_seconds=10.0,
                                             knots=(0.5,))}
    values.update(fields)
    return StageEnemy(**values)


def _rodin(**stage_fields) -> Stage:
    rewards = (StageReward("item_adventureexp", "行动资历", ICON, "×200", 5),
               StageReward("item_diamond", "嵌晶玉", ICON, "×50", 6),
               StageReward("item_x", "超距辉映管", ICON, "×3", 5))
    variants = tuple(
        StageVariant(id=f"dung01_bossrush01_0{index}", label=label, sort_order=index, recommended_level=level,
                     stamina_cost=0, mechanics=(), enemies=(_boss(level, level * 10000),), rewards=rewards,
                     reward_sets=StageRewards((StageRewardGroup("首通", rewards),), title="首通奖励"))
        for index, (label, level) in enumerate((("一级", 40), ("二级", 60), ("三级", 80), ("四级", 90)), 1))
    values: dict = {"id": "dung01_group_bossrush01", "name": "罗丹", "aliases": ("罗丹",), "family_key": "boss_rush",
                    "family_name": "危境再现", "summary": "极度危险的协议空间。", "location": "", "unlock_condition": "",
                    "source": StageSourceRef("AkeData", "DungeonSeriesTable/x", "1.6.4@11775769-12",
                                             "2026-11-14T10:02:38+08:00"),
                    "variants": variants, "icon_url": BOSS_ICON, "facts": (StageFact("关卡系列", "危境再现·罗丹"),)}
    values.update(stage_fields)
    return Stage(**values)


def _shared_flavor_stage() -> Stage:
    """Each depth's mechanics repeat the stage intro before its own flavor line."""
    summary = "极度危险的协议空间。想要进入其中的话，就做好全方位的准备吧。"
    poise = StageEnemyPoise(max_value=280.0, damage_scalar=1.75, recover_seconds=11.0)
    variants = tuple(
        StageVariant(
            id=f"trinity-{index}", label=label, sort_order=index, recommended_level=level,
            mechanics=(f"{summary}\n{flavor}",),
            enemies=(StageEnemy("trinity", "三位一体", "https://assets.fz.wiki/boss.png", level, hp=hp, attack=attack,
                                defense=100, article_title="敌人/三位一体", resistances=_resistance_models(),
                                poise=poise),),
        )
        for index, (label, level, hp, attack, flavor) in enumerate(
            (("一级", 60, 247504, 2395, "“你将重逢毫无情感的毁灭。”"),
             ("二级", 80, 595357, 3604, "“你将窥见冰冷过去的一角。”")), 1)
    )
    return Stage("trinity", "三位一体", ("危境再现/三位一体", "危境再现·三位一体"), "boss_rush", "危境再现", summary, "",
                 "", StageSourceRef("FZ Wiki", "危境再现/三位一体", "revision-1", "2026-07-24T01:02:03Z"), variants,
                 BossRushStageDetails("三位一体", "trinity", "危境再现·三位一体", 2, "https://assets.fz.wiki/boss.png"))


def _energy_stage(*, include_tables: bool = True) -> Stage:
    """A one-variant energy deposit; without tables its enemies, waves and rewards are unknown."""
    summary = "能量淤积于此，激活后会有敌人出现。"
    if include_tables:
        enemy = StageEnemy("enemy-1", "碾骨先锋", level=50, count=2, article_title="敌人/碾骨先锋")
        waves = (StageWave(1, "立即", 1.0, enemy),)
        details = EnergyDepositStageDetails("四号谷地", "普通", ("无瑕基质·切骨",), ("不知归",), waves)
        enemies = (enemy,)
        rewards = (StageReward("无瑕基质·切骨", "无瑕基质·切骨", rarity=5),)
    else:
        waves = enemies = rewards = None
        details = EnergyDepositStageDetails("四号谷地", "普通")
    variant = StageVariant(id="能量淤积点·供能高地", label="普通", sort_order=1, recommended_level=50,
                           mechanics=(summary,), enemies=enemies, rewards=rewards, extension=details, waves=waves)
    return Stage("能量淤积点·供能高地", "供能高地", ("能量淤积点·供能高地", "能量淤积点 供能高地"), "energy_deposit",
                 "能量淤积点", summary, "四号谷地", "",
                 StageSourceRef("FZ Wiki", "能量淤积点·供能高地", "revision-1", "2026-07-24T01:02:03Z"), (variant,),
                 details)


def _detail(stage: Stage, index: int = -1) -> StageCardView:
    variants = sorted(stage.variants, key=lambda item: item.sort_order)
    return StageCardView(stage, "detail", variants[index])


def _with_variant(stage: Stage, variant: StageVariant) -> tuple[Stage, StageCardView]:
    updated = replace(stage, variants=tuple(variant if item.id == variant.id else item for item in stage.variants))
    return updated, StageCardView(updated, "detail", variant)


class StageDetailLayoutTests(unittest.TestCase):
    def test_design_texts_in_order(self):
        found = card_texts(_detail(_rodin()))
        self.assertEqual(found[:3], ["ENDFIELD / AKEDATA", "罗丹", "危境再现 · 四级（共 4 个变体）"])
        for label in ("一级", "二级", "三级", "四级", "Lv.40", "Lv.90"):
            self.assertIn(label, found)
        for label, value in (("所属玩法", "危境再现"), ("关卡系列", "危境再现·罗丹"), ("推荐等级", "Lv.90"),
                             ("首通奖励", "3 项")):
            self.assertEqual(value_after(found, label), value)
        for section in ("敌人资料", "首领单位", "元素抗性", "受伤比例越低越抗", "失衡参数", "变体对比", "4 个变体"):
            self.assertIn(section, found)
        # The current row of the compare table carries the 「当前」 pill.
        self.assertEqual(found[found.index("当前") - 1], "四级")
        self.assertIn("数据来源 AKEData · 发送 /ef 副本 罗丹 总览 对比全部变体", found)
        self.assertIn("1.6.4@11775769-12 · 更新 2026-11-14 10:02", found)

    def test_zero_stamina_and_internal_ids_are_not_written(self):
        stage = _rodin()
        found = card_texts(_detail(stage))
        self.assertNotIn("理智消耗", found)
        self.assertFalse(any("dung01_bossrush01" in value for value in found))
        variant = replace(stage.variants[-1], stamina_cost=80)
        _, view = _with_variant(stage, variant)
        self.assertEqual(value_after(card_texts(view), "理智消耗"), "80")

    def test_single_variant_has_no_rail_compare_or_overview_hint(self):
        stage = _rodin()
        only = replace(stage.variants[-1], label="详情")
        single = replace(stage, variants=(only,))
        found = card_texts(StageCardView(single, "detail", only))
        self.assertEqual(found[2], "危境再现")
        self.assertNotIn("变体对比", found)
        self.assertNotIn("详情", found)
        self.assertFalse(any("总览" in value for value in found))

    def test_many_variants_take_several_rail_rows(self):
        stage = _rodin()
        template = stage.variants[-1]
        variants = tuple(replace(template, id=f"v{index}", label=f"{index}级", sort_order=index)
                         for index in range(1, 9))
        many = replace(stage, variants=variants)
        rail = card.variant_rail(variants, variants[0]).to_dict()
        self.assertEqual([len(row["children"]) for row in rail["children"]], [4, 4])
        self.assertEqual(card_texts(StageCardView(many, "detail", variants[3])).count("8 个变体"), 1)

    def test_variant_mechanics_skip_the_shared_description(self):
        stage = _shared_flavor_stage()
        found = card_texts(StageCardView(stage, "detail", stage.variants[0]))
        self.assertEqual(sum("极度危险的协议空间。" in value for value in found), 1)
        self.assertIn("“你将重逢毫无情感的毁灭。”", found)

    def test_source_line_breaks_become_separate_lines(self):
        stage = _rodin(summary="- 行动包含4个波次。\n- 禁止使用战术物品。")
        found = card_texts(_detail(stage))
        self.assertIn("- 行动包含4个波次。", found)
        self.assertIn("- 禁止使用战术物品。", found)


class StageDetailPoiseTests(unittest.TestCase):
    def test_knot_values_are_rounded_not_float_tails(self):
        poise = StageEnemyPoise(max_value=320.0, knots=(0.33000001311302185, 0.6600000262260437))
        self.assertEqual([card.knot_label(poise, knot) for knot in card.knots(poise)], ["106", "211"])
        no_ceiling = StageEnemyPoise(knots=(0.33000001311302185, 0.125))
        self.assertEqual([card.knot_label(no_ceiling, knot) for knot in card.knots(no_ceiling)], ["12.5%", "33%"])
        self.assertEqual(card.number(1.7500000476837158), "1.75")
        self.assertEqual(card.number(1050.0), "1,050")

    def test_bar_ends_are_not_knots(self):
        poise = StageEnemyPoise(max_value=300.0, knots=(0.0, 0.25, 0.5, 0.75, 1.0))
        self.assertEqual(card.knots(poise), (0.25, 0.5, 0.75))
        self.assertEqual(card.knot_summary(poise), "3 处")
        self.assertEqual(card.knot_summary(StageEnemyPoise(max_value=80.0, knots=())), "无")
        self.assertEqual(card.knot_summary(StageEnemyPoise(max_value=80.0)), "")

    def test_boss_poise_box_with_groove_and_knot_labels(self):
        stage = _rodin()
        boss = _boss(90, 1, poise=StageEnemyPoise(max_value=280.0, damage_scalar=1.75, recover_seconds=10.0,
                                                  recover_scalar=1.8, knots=(0.25, 0.5, 0.75)))
        _, view = _with_variant(stage, replace(stage.variants[-1], enemies=(boss,)))
        document = card.stage_document(view)
        found = texts(document)
        for label, value in (("失衡值上限", "280"), ("处决承伤系数", "1.75×"), ("失衡恢复时间", "10s"),
                             ("恢复时间系数", "1.80×"), ("失衡节点", "3 处")):
            self.assertEqual(value_after(found, label), value)
        self.assertEqual(found[found.index("70"):found.index("70") + 4], ["70", "140", "210", "280"])
        self.assertTrue(any(src.startswith("data:image/svg+xml") for src in images(document)))

    def test_without_knots_there_is_no_groove(self):
        stage = _rodin()
        boss = _boss(90, 1, poise=StageEnemyPoise(max_value=80.0, knots=None))
        _, view = _with_variant(stage, replace(stage.variants[-1], enemies=(boss,)))
        document = card.stage_document(view)
        self.assertNotIn("失衡节点", texts(document))
        self.assertFalse(any(src.startswith("data:image/svg+xml") for src in images(document)))

    def test_groove_clasps_sit_on_whole_device_pixels(self):
        svg = card.groove_svg(card.RAIL_WIDTH, (0.33000001311302185,))
        self.assertIn('M356.5 0h12', svg)


class StageDetailEnemyTests(unittest.TestCase):
    def test_resistance_headlines_keep_damage_taken_meaning(self):
        rows = (StageEnemyResistance("Fire", "灼热", 120.0, 1.2, "FF623D"),
                StageEnemyResistance("Physical", "物理", 80.0, 0.8, "888888"),
                StageEnemyResistance("Cryst", "寒冷", None, None, "21C6D0"))
        self.assertEqual([card.resist_headline(row) for row in rows],
                         [("易伤 20%", "weak"), ("抗 20%", "res"), ("未提供", "std")])
        self.assertEqual(card.taken_text(rows[0]), "受伤 120%")
        self.assertEqual(card.taken_text(rows[2]), "受伤未提供")

    def test_ether_is_hidden_and_colours_are_sanitised(self):
        stage = _rodin()
        poisoned = replace(_resistance_models()[0], color="red;background:url(x)")
        boss = _boss(90, 1, resistances=(poisoned, *_resistance_models()[1:]))
        _, view = _with_variant(stage, replace(stage.variants[-1], enemies=(boss,)))
        document = card.stage_document(view)
        found = texts(document)
        self.assertNotIn("超域", found)
        self.assertEqual(found.count("受伤 100%"), 4)
        self.assertEqual(found.count("抗 20%"), 1)
        wire = str(document.to_dict())
        self.assertNotIn("background:url", wire)
        self.assertIn(card.ELEMENT_FALLBACK, wire)

    def test_several_enemies_get_cards_and_an_element_table(self):
        stage = _rodin()
        first = _boss(90, 2000, name="甲")
        rows = list(_resistance_models())
        rows[1] = replace(rows[1], percent=120.0)
        second = _boss(90, 1000, enemy_id="b", name="乙", resistances=tuple(rows), poise=None)
        third = _boss(90, 500, enemy_id="c", name="丙", resistances=None, poise=None)
        _, view = _with_variant(stage, replace(stage.variants[-1], enemies=(first, second, third)))
        found = card_texts(view)
        self.assertIn("3 种敌人", found)
        self.assertNotIn("首领单位", found)
        self.assertIn("1 个敌人未提供 · 受伤比例越低越抗", found)
        self.assertIn("易伤 20%", found)
        self.assertIn("2 个敌人未提供", found)  # the poise table
        self.assertEqual(found.count("甲"), 3)  # card, element table, poise table

    def test_identical_resistances_stay_cards(self):
        stage = _rodin()
        enemies = (_boss(90, 2000, name="甲"), _boss(90, 1000, enemy_id="b", name="乙"))
        _, view = _with_variant(stage, replace(stage.variants[-1], enemies=enemies))
        found = card_texts(view)
        self.assertIn("2 种敌人相同 · 受伤比例越低越抗", found)
        self.assertEqual(found.count("受伤 100%"), 4)

    def test_unreachable_enemies_are_reported_as_retryable(self):
        stage = _energy_stage()
        view = StageCardView(stage, "detail", stage.variants[0], unreachable_enemies=("敌人/碾骨先锋",))
        found = card_texts(view)
        self.assertTrue(any("本次未能取得，稍后重试" in value for value in found))
        self.assertIn("第 1 波", found)

    def test_unprovided_fields_go_to_the_footer(self):
        stage = _energy_stage(include_tables=False)
        found = card_texts(StageCardView(stage, "detail", stage.variants[0]))
        self.assertTrue(any(value.startswith("数据来源") and "暂未提供" in value for value in found))
        self.assertNotIn("理智消耗", found)


class StageDetailRewardTests(unittest.TestCase):
    def test_reward_icons_are_fetched_and_baked(self):
        view = _detail(_rodin())
        self.assertIn(ICON, card.image_urls(view))
        self.assertIn(BOSS_ICON, card.image_urls(view))
        art = cc.ChallengeArt({ICON: _png(), BOSS_ICON: _png((40, 40, 40, 255))})
        document = card.stage_document(view, art)
        sources = images(document)
        # Header portrait, boss portrait, three reward plates and the poise icon / groove.
        self.assertTrue(all(src.startswith("data:") for src in sources))
        self.assertGreaterEqual(sum(src.startswith("data:image/webp") for src in sources), 5)

    def test_missing_icons_draw_empty_plates_and_no_header_portrait(self):
        document = card.stage_document(_detail(_rodin()), cc.ChallengeArt())
        self.assertEqual(texts(document)[1], "罗丹")
        self.assertIn("行动资历", texts(document))

    def test_reward_columns_follow_the_design(self):
        self.assertEqual([card.reward_columns(count) for count in (1, 3, 4, 5, 6, 9)], [3, 3, 4, 5, 4, 4])

    def test_choice_rewards_say_how_many_are_picked(self):
        stage = _rodin()
        items = stage.variants[-1].rewards
        choice = StageRewards((StageRewardGroup("突袭奖励", items[:2]), StageRewardGroup("稳守奖励", items[1:])),
                              title="结算奖励", select_count=1)
        _, view = _with_variant(stage, replace(stage.variants[-1], reward_sets=choice))
        found = card_texts(view)
        self.assertIn("2 选 1", found)
        self.assertIn("突袭奖励", found)

    def test_no_rewards_no_panel(self):
        stage = _rodin()
        _, view = _with_variant(stage, replace(stage.variants[-1], rewards=(), reward_sets=None))
        found = card_texts(view)
        self.assertNotIn("首通奖励", found)


class StageDetailOverviewTests(unittest.TestCase):
    def test_overview_compares_without_a_current_row(self):
        stage = _rodin()
        found = card_texts(StageCardView(stage, "overview"))
        self.assertEqual(found[2], "危境再现 · 全部 4 个变体总览")
        self.assertEqual(value_after(found, "推荐等级"), "Lv.40–90")
        self.assertEqual(value_after(found, "变体"), "4 个")
        self.assertNotIn("当前", found)
        self.assertIn("四级 · 首领单位", found)
        self.assertIn("数据来源 AKEData · 发送 /ef 副本 罗丹 四级 查看单个变体", found)

    def test_overview_lists_each_variants_own_mechanics(self):
        stage = _shared_flavor_stage()
        found = card_texts(StageCardView(stage, "overview"))
        self.assertIn("各变体机制", found)
        self.assertIn("一级 · 机制特性", found)


class StageDetailBlockTests(unittest.TestCase):
    def test_adapter_blocks_are_trimmed_with_a_count(self):
        stage = _rodin()
        entries = tuple(StageBlockEntry(f"任务 {index}", "说明", meta="10 分", badges=("限时",))
                        for index in range(card.BLOCK_ENTRY_BUDGET + 3))
        block = StageBlock("tasks", "挑战任务", entries=entries, facts=(StageFact("任务数", "27"),))
        _, view = _with_variant(stage, replace(stage.variants[-1], blocks=(block,)))
        found = card_texts(view)
        self.assertIn("共 27 项 · 另有 3 项未展示", found)
        self.assertEqual(value_after(found, "任务数"), "27")
        self.assertNotIn(f"任务 {card.BLOCK_ENTRY_BUDGET}", found)


class StageDetailDrawTests(unittest.IsolatedAsyncioTestCase):
    async def test_draw_fetches_art_and_renders_through_the_server(self):
        view = _detail(_rodin())
        render = AsyncMock(return_value=b"png")
        load = AsyncMock(return_value=cc.ChallengeArt())
        with patch.object(card.cc, "load_art", load), patch.object(card.sc, "render", render):
            self.assertEqual(await card.draw_stage_card(view), b"png")
        self.assertEqual(set(load.await_args.args[0]), set(card.image_urls(view)))
        self.assertEqual(render.await_args.kwargs["width"], card.WIDTH)


if __name__ == "__main__":
    unittest.main()


class StageRichTextTests(unittest.TestCase):
    def test_translated_text_drops_game_tags(self):
        from plugins.endfield.stages import akedata as stage_akedata

        table = {"1": "<@ct.key>伊冯是一名通过暴击造成大量输出的干员。</>与 <#ba.vup>{x}</> 叠加"}
        self.assertEqual(
            stage_akedata._translated({"id": 1, "text": ""}, table),
            "伊冯是一名通过暴击造成大量输出的干员。与 {x} 叠加",
        )


class StageRichTextRenderTests(unittest.TestCase):
    def test_tag_spanning_lines_is_reopened(self):
        from plugins.endfield.richtext import split_rich_lines

        self.assertEqual(split_rich_lines("<@ba.info>- 甲\n- 乙</>\n丙"),
                         ["<@ba.info>- 甲</>", "<@ba.info>- 乙</>", "丙"])

    def test_mechanics_keep_tags_and_drop_bullets(self):
        from plugins.endfield.stages import akedata as stage_akedata

        self.assertEqual(stage_akedata._mechanics("<@ba.info>- 敌人属性提升。</>\n - 恢复<@ba.vup>+25</>技力"),
                         ("<@ba.info>敌人属性提升。</>", "恢复<@ba.vup>+25</>技力"))

    def test_runs_follow_the_operator_card_colours(self):
        from plugins.endfield.rendering import stage_detail as sd

        runs = sd.rich_runs("<@ct.key>甲<@ba.vup>+1</></><@ba.fire>燃烧</><#ba.zz>术语</>", {"ba.fire": "#ff8e59"})
        self.assertEqual(runs[0], ("甲", (None, None)))
        self.assertEqual(runs[1], ("+1", (sd.BLUE, 700)))
        self.assertEqual(runs[2], ("燃烧", (sd.light_ground_color("#ff8e59"), 700)))
        self.assertEqual(runs[3], ("术语", (sd.TERM_DEFAULT, 700)))

class StageSpawnCountTests(unittest.TestCase):
    SPAWN = "SpawnerActions+SpawnMonsterFromTemplateV2"

    @staticmethod
    def _config(*waves):
        """``waves``: (repeatable, actions) pairs."""
        library = [{"key": "A", "enemyId": "eny_a", "enemyLevel": 60},
                   {"key": "B", "enemyId": "eny_b", "enemyLevel": 60}]
        return {"enemyLibrary": library,
                "waveMap": {str(w): {"repeatable": repeatable,
                                     "groupMap": {"1": {"actionMap": {str(i): a for i, a in enumerate(actions)}}}}
                            for w, (repeatable, actions) in enumerate(waves)}}

    def _spawn(self, key, count=1):
        return {"$type": self.SPAWN, "libraryKey": key, "spawnCount": count}

    def test_one_config_sums_spawn_counts_and_skips_pauses(self):
        from plugins.endfield.stages import akedata as stage_akedata

        config = self._config((False, [self._spawn("A"), self._spawn("A", 2), self._spawn("B"),
                                       {"$type": "SpawnerActions+Pause"}]))
        self.assertEqual(stage_akedata._spawn_counts((config,)), ({"eny_a": 3, "eny_b": 1}, frozenset()))

    def test_repeating_waves_mark_enemies_endless(self):
        from plugins.endfield.stages import akedata as stage_akedata

        main = self._config((False, [self._spawn("A", 2)]), (True, [self._spawn("B")]))
        reinforcements = self._config((True, [self._spawn("A")]))
        self.assertEqual(stage_akedata._spawn_counts((main, reinforcements)),
                         ({"eny_a": 2}, frozenset({"eny_a", "eny_b"})))

    def test_counts_unknown_for_several_fixed_configs(self):
        from plugins.endfield.stages import akedata as stage_akedata

        config = self._config((False, [self._spawn("A")]))
        self.assertIsNone(stage_akedata._spawn_counts((config, config)))
        self.assertEqual(stage_akedata._spawn_counts(()), ({}, frozenset()))
