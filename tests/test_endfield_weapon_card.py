"""武器详情卡（catalog.weapon_detail + rendering.weapon）：节点、基质词条、专精技能拆分与条件、通用推荐。"""

import unittest

from plugins.endfield.catalog import weapon_detail as wd
from plugins.endfield.catalog.models import (
    WeaponSkillLevelView,
    WeaponSkillView,
    WeaponView,
)
from plugins.endfield.rendering import weapon as card


def _levels(key, values):
    return [WeaponSkillLevelView(index + 1, {key: value}) for index, value in enumerate(values)]


def _view():
    attr = WeaponSkillView("智识提升·大", "智识+{wisd:0}", _levels("wisd", [20, 36, 156]), "wpn_attr_wisd_high")
    passive = WeaponSkillView(
        "迸发·陷坚挫锐",
        "攻击力<@ba.vup>+{atk:0.0%}</>。\n装备者智识值≥意志值：装备者施加<#ba.spellinflict>法术附着</>时，"
        "造成的法术伤害<@ba.vup>+{dmg:0.0%}</>，持续{duration:0}秒。\n<@ba.info>同名效果无法叠加。</>",
        [WeaponSkillLevelView(n + 1, {"atk": a, "dmg": d, "duration": 20})
         for n, (a, d) in enumerate([(0.16, 0.2), (0.192, 0.24), (0.448, 0.56)])],
        "sk_wpn_funnel_0016",
    )
    return WeaponView("四二式·肃阵", "x", "武器/四二式·肃阵", weapon_id="wpn_funnel_0016", rarity=6,
                      weapon_type="施术单元", max_level=90, max_atk=505, skills=[attr, passive],
                      atk_levels=[(level, level * 5) for level in range(1, 91)])


class WeaponDetailTests(unittest.TestCase):
    def test_milestones_and_essence_tags(self):
        detail = wd.weapon_detail(_view())
        self.assertEqual([level for level, _ in detail.atk_milestones], [1, 20, 40, 60, 80, 90])
        self.assertEqual(detail.essence_tags, ["智识提升", "迸发"])
        self.assertEqual(detail.attr_rows[0].values, ["+20", "+36", "+156"])

    def test_passive_ranges_conditions_and_constants(self):
        skill = wd.weapon_detail(_view()).passive
        self.assertIn(f"攻击力{wd.RANGE_OPEN}+16.0%~44.8%{wd.RANGE_CLOSE}", skill.text)
        self.assertIn("持续20秒", skill.text)  # the unchanging value is written in
        self.assertNotIn("<@ba.vup>" + wd.RANGE_OPEN, skill.text)
        self.assertEqual([(p.condition, p.label) for p in skill.params], [("", "攻击力"), ("智识≥意志", "法术伤害")])

    def test_passive_without_skill_ids_is_the_last_skill(self):
        view = _view()
        for skill in view.skills:
            skill.skill_id = ""
        self.assertEqual(wd.weapon_detail(view).passive.name, "迸发·陷坚挫锐")

    def test_document_builds_and_falls_back_to_generic_operator(self):
        document = card.weapon_document(_view()).model_dump_json(by_alias=True)
        for expected in ("四二式·肃阵", "基础攻击力", "属性词条", "专精技能", "智识≥意志", "通用", "同名效果无法叠加。"):
            self.assertIn(expected, document)


if __name__ == "__main__":
    unittest.main()


class FallbackSourceTests(unittest.TestCase):
    def test_kicker_names_the_source_and_short_level_lists_keep_their_columns(self):
        view = _view()
        view.source_name, view.atk_levels = "api.fz.wiki", []
        view.skills[0].levels = view.skills[0].levels[:2]
        self.assertEqual(card.source_kicker(view), "FZ WIKI")
        document = card.weapon_document(view).model_dump_json(by_alias=True)
        self.assertIn("ENDFIELD / FZ WIKI", document)
        self.assertNotIn("基础攻击力", document)
        self.assertEqual(len(card.value_cells(["+1", "+2"], 9, p0=False, alt=False)), 9)


class FzSplitLayoutTests(unittest.TestCase):
    """FZ articles (2026-11) split the weapon into Hero / Stats / Skills nodes, skills as wikiCardItem children."""

    def test_split_layout_is_read(self):
        from plugins.endfield.catalog.views.weapons import build_weapon_view

        def level(n, agi):
            return {"level": n, "name": "敏捷提升·大", "desc": "敏捷<@ba.vup>+{agi}</>", "values": {"agi": agi}}

        raw = {
            "article": {"title": "武器/宏愿", "updatedAt": "2026-11-20T00:00:00Z"},
            "revision": {"contentJson": {"type": "doc", "content": [
                {"type": "endfieldCardWeaponHero", "attrs": {
                    "name": "宏愿", "nameEn": "Grand Vision", "rarity": 6, "maxLv": 90, "weaponType": "单手剑",
                    "weaponId": "wpn_sword_0021", "iconUrl": "https://assets.fz.wiki/x/icon.png"}},
                {"type": "heading", "attrs": {"level": 2}},
                {"type": "endfieldCardWeaponStats", "attrs": {"curve": [{"lv": 1, "atk": 51}, {"lv": 90, "atk": 500}]}},
                {"type": "endfieldCardWeaponSkills", "attrs": {"id": "skills"}, "content": [
                    {"type": "wikiCardItem", "attrs": {"data": {
                        "skillId": "wpn_attr_agi_high", "name": "敏捷提升·大", "isPotential": False,
                        "levels": [level(1, 20.0), level(9, 156.0)]}}},
                ]},
            ]}},
        }
        view = build_weapon_view(raw)
        self.assertEqual((view.weapon_type, view.max_atk, view.weapon_id), ("单手剑", 500, "wpn_sword_0021"))
        self.assertEqual(view.atk_levels, [(1, 51), (90, 500)])
        self.assertEqual([(s.skill_id, s.description) for s in view.skills],
                         [("wpn_attr_agi_high", "敏捷<@ba.vup>+{agi}</>")])
        self.assertEqual(wd.weapon_detail(view).attr_rows[0].values, ["+20", "+156"])
