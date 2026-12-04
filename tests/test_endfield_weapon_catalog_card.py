"""武器图鉴卡（rendering.weapon_catalog）。"""

import unittest

from plugins.endfield.catalog.models import WeaponCatalogGroupView, WeaponCatalogItemView, WeaponCatalogView
from plugins.endfield.rendering import challenge_common as cc
from plugins.endfield.rendering import weapon_catalog as card


def _item(name, rarity, atk, weapon_id, **extra):
    values = dict(weapon_id=weapon_id, rarity=rarity, weapon_type="单手剑", max_atk=atk, terms_main=["智识提升·大"],
                  terms_sub=["源石技艺强度提升·中"], terms_skill=["夜幕·嘶鸣烈火"])
    values.update(extra)
    return WeaponCatalogItemView(name, f"武器/{name}", **values)


def _view(**extra):
    items = [_item("宏愿", 6, 500, "wpn_sword_0021"), _item("宏愿", 6, 500, "wpn_sword_0021_ink", is_new=True),
             _item("塔尔11", 3, 283, "wpn_sword_0001", terms_skill=[])]
    values = dict(title="全部武器", groups=[WeaponCatalogGroupView("单手剑", items=items)], total_count=3,
                  source_version="1.7.2@12190603-5", source_name="AKEData")
    values.update(extra)
    return WeaponCatalogView(**values)


class WeaponCatalogCardTests(unittest.TestCase):
    def test_terms_are_shortened(self):
        self.assertEqual(card.short_term("智识提升·大"), "智识")
        self.assertEqual(card.short_term("源石技艺强度提升·中"), "源石技艺")
        self.assertEqual(card.short_term("终结技充能效率提升·小"), "终结技充能")
        self.assertEqual(card.short_term("夜幕·嘶鸣烈火", skill=True), "夜幕")
        self.assertEqual(card.terms(_view().groups[0].items[2]), [("智识", False), ("源石技艺", False)])

    def test_heading_counts_and_version(self):
        self.assertEqual(card.heading(_view()), "武器图鉴")
        self.assertEqual(card.heading(_view(title="长柄武器")), "长柄武器")
        self.assertEqual(card.group_counts(_view().groups[0]), "6★ 2 · 3★ 1")
        self.assertEqual(card.minor_version(_view()), "1.7")

    def test_document(self):
        document = card.weapon_catalog_document(_view()).model_dump_json(by_alias=True)
        for expected in ("武器图鉴", "件武器", "单手剑", "3 件", "6★ 2 · 3★ 1", "1.7 新增 1", "ATK 500", "智识",
                         "源石技艺", "夜幕", "/ef 武器 <名称>", "1.7.2@12190603-5"):
            self.assertIn(expected, document)
        # Same name, matched by id: one NEW card.
        self.assertEqual(document.count("inset 0 0 0 1.5px"), 1)
        plain = card.weapon_catalog_document(_view(groups=[WeaponCatalogGroupView(
            "单手剑", items=[_item("宏愿", 6, 500, "wpn_sword_0021")])])).model_dump_json(by_alias=True)
        self.assertNotIn("新增", plain)

    def test_image_urls(self):
        urls = card.image_urls(_view())
        self.assertTrue(any("wpn_sword_0021_ink" in url for url in urls))
        self.assertNotEqual(card._tile(None, "#e05836", True), card._tile(None, "#e05836", False))
        self.assertIsNotNone(card.tile(_view().groups[0].items[0], cc.ChallengeArt()))


if __name__ == "__main__":
    unittest.main()
