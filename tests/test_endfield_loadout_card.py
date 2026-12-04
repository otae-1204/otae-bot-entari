"""配装卡（rendering.loadout）。"""

import unittest

from plugins.endfield.catalog.models import (
    EquipmentStatView,
    LoadoutEffectView,
    LoadoutEquipmentView,
    LoadoutPanelStatView,
    LoadoutStatusEffectView,
    LoadoutStatusLevelView,
    LoadoutView,
)
from plugins.endfield.rendering import challenge_common as cc
from plugins.endfield.rendering import loadout as card


def _view(**extra):
    levels = [LoadoutStatusLevelView(n, f"法术易伤 {n}0%", f"基础 {n}%", f"{n}秒") for n in range(1, 5)]
    values = dict(
        operator_name="佩丽卡", weapon_name="爆破单元", operator_level=90, operator_potential=5, weapon_level=90,
        weapon_potential=5, main_attribute="智识", sub_attribute="意志", weapon_type="施术单元",
        weapon_attack=490, weapon_skills=[("主能力提升·大", 9), ("迸发·冠军威赫", 9)],
        active_suits=[("脉冲式", 3)], operator_id="chr_0004_pelica", weapon_id="wpn_funnel_0008",
        equipment=[
            LoadoutEquipmentView("脉冲式干扰服", "护甲", (3, 3, 3), "", "eq_a", "脉冲式",
                                 [EquipmentStatView("智识", "113"), EquipmentStatView("主能力（智识）", "35")]),
            LoadoutEquipmentView("排障刀", "配件", (3, 2), "", "eq_b", "",
                                 [EquipmentStatView("法术伤害加成", "24.2%"), EquipmentStatView("意志", "20")],
                                 [3, 2]),
        ],
        primary_stats=[LoadoutPanelStatView("Atk", "攻击力", "3783", "303 + 490"),
                       LoadoutPanelStatView("MaxHp", "生命值", "5950"), LoadoutPanelStatView("Def", "防御力", "140")],
        ability_stats=[LoadoutPanelStatView("Str", "力量", "91"), LoadoutPanelStatView("Wisd", "智识", "615"),
                       LoadoutPanelStatView("Will", "意志", "348")],
        advanced_stats=[LoadoutPanelStatView("CriticalRate", "暴击率", "5.0%"),
                        LoadoutPanelStatView("FireResistance", "灼热抗性", "38.1%")],
        status_effect_bonus=0.894,
        status_effects=[
            LoadoutStatusEffectView("导电", "普通附带效果", levels=levels, note="源石技艺增益 +89.4%"),
            LoadoutStatusEffectView("导电", "即时协议·闪链", forced=True, levels=levels[:1], note="强制异常按 Lv1"),
        ],
        effects=[LoadoutEffectView("干员 · 能力天赋", "智识+60", active=True),
                 LoadoutEffectView("干员 · 监督重任", "<#ba.conduct>导电</>后攻击力<@ba.vup>+20%</>，最多2层")],
        source_version="1.7.2@12190603-5", source_name="AKEData",
    )
    values.update(extra)
    return LoadoutView(**values)


class LoadoutCardTests(unittest.TestCase):
    def test_helpers(self):
        self.assertEqual(card.grouped("3783"), "3,783")
        self.assertEqual(card.grouped("615"), "615")
        self.assertEqual(card.forge_summary((3, 3, 3)), "全部 3锻")
        self.assertEqual(card.forge_summary((3, 2)), "3锻 / 2锻")
        self.assertEqual(card.forge_summary(()), "无精锻")
        self.assertEqual(card.icon_label("主能力（智识）"), "主能力")
        self.assertEqual(card.icon_label("副能力（力量）"), "副能力")
        self.assertEqual(card.icon_label("智识"), "智识")
        active, triggered = card.split_effects(_view())
        self.assertEqual(([e.source for e in active], [e.source for e in triggered]),
                         (["干员 · 能力天赋"], ["干员 · 监督重任"]))

    def test_document(self):
        document = card.loadout_document(_view()).model_dump_json(by_alias=True)
        for expected in ("佩丽卡", "配装面板", "Lv.90", "5潜", "爆破单元", "+490", "主能力提升·大 ", "3,783", "5,950",
                         "主属性", "副属性", "灼热抗", "装备配置", "脉冲式 3件套", "全部 3锻", "脉冲式套组",
                         "独立装备", "+113", "最终异常效果", "源石技艺增益 +89.4%", "常规异常", "强制异常",
                         "持续 1秒", "效果明细", "常驻生效", "条件触发", "1 项", "1.7.2@12190603-5"):
            self.assertIn(expected, document)
        self.assertNotIn("<@", document)

    def test_mixed_forges_tag_each_line(self):
        piece = _view().equipment[1]
        self.assertTrue(card.mixed_forges(piece))
        self.assertFalse(card.mixed_forges(_view().equipment[0]))
        document = card.loadout_document(_view()).model_dump_json(by_alias=True)
        self.assertNotIn("3锻 / 2锻", document)
        self.assertIn('"3锻"', document)
        self.assertIn('"2锻"', document)

    def test_without_status_effects_or_equipment(self):
        document = card.loadout_document(_view(status_effects=[], equipment=[], active_suits=[]))
        document = document.model_dump_json(by_alias=True)
        self.assertNotIn("最终异常效果", document)
        self.assertIn("装备配置", document)
        self.assertEqual(document.count("未装备"), 4)
        self.assertIn("效果明细", document)

    def test_slots_are_filled_in_order_and_the_rest_left_empty(self):
        slots = card.slotted(_view())
        self.assertEqual([(slot, item.name if item else None) for slot, item, _urls in slots],
                         [("护甲", "脉冲式干扰服"), ("护手", None), ("配件", "排障刀"), ("配件", None)])

    def test_plain_numbers_are_highlighted(self):
        spans = card.rich_spans("持续15秒，最多2层", {}, cc.ChallengeArt(), numbers=True)
        bold = [span.text for span in spans if not isinstance(span, str) and span.font_weight == 700]
        self.assertEqual(bold, ["15", "2"])

    def test_image_urls_and_completeness(self):
        view = _view()
        urls = card.image_urls(view)
        self.assertTrue(any("chr_0004_pelica" in url for url in urls))
        self.assertTrue(any("wpn_funnel_0008" in url for url in urls))
        self.assertTrue(any("eq_b" in url for url in urls))
        self.assertFalse(card.complete(view, cc.ChallengeArt()))


if __name__ == "__main__":
    unittest.main()
