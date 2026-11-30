"""干员图鉴卡（rendering.operator_catalog）。"""

import unittest

from plugins.endfield.catalog.models import (
    OperatorCatalogElementView,
    OperatorCatalogItemView,
    OperatorCatalogProfessionView,
    OperatorCatalogView,
)
from plugins.endfield.rendering import challenge_common as cc
from plugins.endfield.rendering import operator_catalog as card


def _item(name, rarity, profession, **extra):
    return OperatorCatalogItemView(name, f"干员/{name}", operator_id=f"chr_{name}", rarity=rarity, element="物理",
                                   profession=profession, weapon_type="单手剑", **extra)


def _view(**extra):
    guard = OperatorCatalogProfessionView("近卫", items=[_item("乙", 5, "近卫"), _item("丙", 6, "近卫")])
    vanguard = OperatorCatalogProfessionView("先锋", items=[_item("甲", 6, "先锋", is_new=True)])
    values = dict(title="全部干员", elements=[OperatorCatalogElementView("物理", professions=[guard, vanguard])],
                  total_count=3, source_version="1.7.2@12190603-5", source_name="AKEData")
    values.update(extra)
    return OperatorCatalogView(**values)


class OperatorCatalogCardTests(unittest.TestCase):
    def test_order_and_counts(self):
        element = _view().elements[0]
        self.assertEqual([item.name for item in card.operators(element)], ["甲", "丙", "乙"])
        self.assertEqual(card.profession_counts(element), "近卫 2 · 先锋 1")
        self.assertEqual(card.heading(_view()), "干员图鉴")
        self.assertEqual(card.heading(_view(title="灼热干员", element_filter="灼热")), "灼热干员")

    def test_document(self):
        document = card.operator_catalog_document(_view()).model_dump_json(by_alias=True)
        for expected in ("干员图鉴", "位干员", "物理", "3 位", "近卫 2 · 先锋 1", "先锋", "单手剑",
                         "/ef 干员 <名称>", "1.7.2@12190603-5"):
            self.assertIn(expected, document)
        # The NEW card: a white ground with the thin yellow frame.
        self.assertIn(card.NEW_LINE, document)
        plain = card.operator_catalog_document(_view(elements=[OperatorCatalogElementView(
            "物理", professions=[OperatorCatalogProfessionView("近卫", items=[_item("乙", 5, "近卫")])])]))
        self.assertNotIn(card.NEW_LINE, plain.model_dump_json(by_alias=True))

    def test_new_tab_changes_the_portrait(self):
        self.assertNotEqual(card._avatar(None, "#e05836", True), card._avatar(None, "#e05836", False))

    def test_image_urls(self):
        urls = card.image_urls(_view())
        self.assertTrue(any("chr_甲" in url for url in urls))
        self.assertTrue(any("charattrtype_physical" in url for url in urls))
        self.assertTrue(any("profession" in url for url in urls))
        self.assertIsNone(card.first(cc.ChallengeArt(), urls))


if __name__ == "__main__":
    unittest.main()
