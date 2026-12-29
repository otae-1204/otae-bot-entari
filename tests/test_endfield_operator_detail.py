"""干员详情卡的数据整理（catalog/operator_detail.py），用 AKEData 1.6.4 的真实行。

夹具 ``fixtures/endfield_operator_detail_1_6_4.json`` 是 ``AkeCatalog.operator_raw(...)["data"]``
（已本地化）的切片：诀（双形态）与明河（单形态）完整保留技能、天赋、潜能；梨诺、骏卫只留终结技。
技能等级只留 Lv9–M3（9–12 级），天赋节点只留带效果的。
"""

from __future__ import annotations

import json
import unittest
from pathlib import Path

from plugins.endfield.catalog.models import SkillMetricRow
from plugins.endfield.catalog.operator_detail import (
    best_value_index,
    build_operator_detail,
    build_skill_details,
    effect_text,
    metric_display,
    skill_specs,
    split_metrics,
)

FIXTURE = json.loads(
    (Path(__file__).parent / "fixtures/endfield_operator_detail_1_6_4.json").read_text(encoding="utf-8")
)


def _skill(detail, category):
    return next(skill for skill in detail.skills if skill.category == category)


def _rows(skill, name):
    return [(row.form, row.values) for row in skill.metrics if row.name == name]


class JueTwoFormsTests(unittest.TestCase):
    """诀：阵诀·智 / 阵诀·意 的同名数值各自保留，形态冷却按天赋叠加。"""

    @classmethod
    def setUpClass(cls):
        cls.detail = build_operator_detail(FIXTURE["jue"])

    def test_forms_and_attributes(self):
        self.assertEqual(["普攻", "战技", "连携技", "终结技"], [skill.category for skill in self.detail.skills])
        self.assertEqual(["阵诀·智", "阵诀·意"], [form.name for form in _skill(self.detail, "战技").forms])
        self.assertEqual(("智识", "意志"), (self.detail.main_attribute, self.detail.sub_attribute))

    def test_same_named_values_of_each_form_survive(self):
        battle = _skill(self.detail, "战技")
        self.assertEqual(
            [(0, ["400%", "428%", "461%", "500%"]), (1, ["240%", "257%", "277%", "300%"])],
            _rows(battle, "伤害倍率"),
        )
        ultimate = _skill(self.detail, "终结技")
        self.assertEqual(
            [(0, ["1152%", "1232%", "1328%", "1440%"]), (1, ["288%", "308%", "332%", "360%"])],
            _rows(ultimate, "破晦诀明伤害倍率"),
        )
        # Equal in both forms: one shared row.
        self.assertEqual([(-1, ["288%", "308%", "332%", "360%"])], _rows(ultimate, "集束打击总伤害倍率"))

    def test_form_cooldowns_come_from_talent_param_modifiers(self):
        combo = _skill(self.detail, "连携技")
        cooldowns = [(row.form, row.values) for row in combo.metrics if row.cooldown]
        self.assertEqual(
            [(0, ["13s", "13s", "13s", "12s"]), (1, ["19s", "19s", "19s", "18s"])],
            cooldowns,
        )
        self.assertNotIn("冷却", dict(combo.header_specs))
        self.assertEqual([(0, ["4"] * 4), (1, ["6"] * 4)], _rows(combo, "囹圄及脆弱持续时间（秒）"))

    def test_combo_explains_imprisonment_in_order_before_form_effects(self):
        combo = _skill(self.detail, "连携技")
        self.assertFalse(combo.description)
        for form in combo.forms:
            text = form.description
            self.assertLess(text.index("并使该目标进入"), text.index("状态结束时"))
            self.assertLess(text.index("状态结束时"), text.index(form.name))
        self.assertIn("2层及以上", combo.forms[0].description)
        self.assertNotIn("2层及以上", combo.forms[1].description)
        self.assertIn("冷却时间更短", combo.forms[0].description)
        self.assertIn("牵引", combo.forms[1].description)

    def test_line_breaks_and_list_items_are_kept(self):
        form = _skill(self.detail, "连携技").forms[0]
        lines = form.description.split("\n")
        self.assertGreater(len(lines), 3)
        self.assertIn("<@ba.key>阵诀·智</>：", lines)
        self.assertTrue(any(line.startswith("- ") for line in lines))
        self.assertNotIn("{", form.description)
        effects = FIXTURE["jue"]["potentialTalentEffectTable"]
        talent = next(text for key, effect in effects.items() if "_talent_" in key
                      and "阵诀·智" in (text := effect_text(effect)))
        self.assertIn("\n", talent)

    def test_head_and_body_specs(self):
        head, body, table = skill_specs(_skill(self.detail, "终结技"))
        self.assertEqual([("所需能量", "100"), ("冷却", "20s")], head)
        self.assertIn(("强制腐蚀持续", "15s", 0), body)
        self.assertIn(("破晦阵持续时间", "20s", -1), body)
        self.assertEqual({-1, 0, 1}, {row.form for row in table})


class MingheOneFormTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.detail = build_operator_detail(FIXTURE["minghe"])

    def test_single_form_skills(self):
        self.assertTrue(all(not skill.forms for skill in self.detail.skills))
        self.assertEqual(("意志", "力量"), (self.detail.main_attribute, self.detail.sub_attribute))

    def test_combo_cooldown_that_changes_with_level_is_a_table_row(self):
        combo = _skill(self.detail, "连携技")
        self.assertEqual([("冷却", ["19s", "19s", "19s", "18s"])],
                         [(row.name, row.values) for row in combo.metrics if row.cooldown])
        head, body, table = skill_specs(combo)
        self.assertEqual([("失衡值", "10")], head)
        self.assertEqual([("替换持续", "20s", -1), ("回复能量", "10", -1)], body)
        self.assertEqual(["伤害倍率", "冷却"], [row.name for row in table])


    def test_normal_attack_poise_in_head(self):
        attack = _skill(self.detail, "普攻")
        self.assertEqual([("重击失衡", "23")], attack.header_specs)


class SingleSkillTests(unittest.TestCase):
    def test_liino_keeps_both_same_named_heal_values(self):
        data = FIXTURE["liino"]
        (ultimate,) = build_skill_details(data["charGrowthTable"], data["skillPatchTable"], {})
        self.assertEqual(
            [(-1, ["1.59", "1.63", "1.66", "1.7"]), (-1, ["0.18", "0.18", "0.18", "0.19"])],
            _rows(ultimate, "每点敏捷增加的治疗值"),
        )

    def test_pograni_bare_duration_gets_seconds(self):
        data = FIXTURE["pograni"]
        (ultimate,) = build_skill_details(data["charGrowthTable"], data["skillPatchTable"], {})
        constants, _ = split_metrics(ultimate.metrics)
        self.assertIn(("铁誓持续时间", "30s", -1), constants)


class DisplayTests(unittest.TestCase):
    def test_metric_display(self):
        self.assertEqual(("演唱姿态持续时间", "60s"), metric_display("演唱姿态持续时间（秒）", "60"))
        self.assertEqual(("回复能量", "10"), metric_display("获得终结技能量", "10"))
        self.assertEqual(("伤害倍率", None), metric_display("伤害倍率"))

    def test_best_value_index(self):
        self.assertEqual(3, best_value_index(SkillMetricRow("冷却", ["19s", "19s", "19s", "18s"], cooldown=True)))
        self.assertEqual(3, best_value_index(SkillMetricRow("伤害", ["10", "12", "12", "12"])))
        self.assertEqual(1, best_value_index(SkillMetricRow("伤害", ["10", "13", "12", "12"])))


if __name__ == "__main__":
    unittest.main()
