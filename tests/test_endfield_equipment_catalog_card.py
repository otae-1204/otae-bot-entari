"""装备图鉴卡（rendering.equipment_catalog）。"""

import unittest

from plugins.endfield.catalog.models import (
    EquipmentCatalogAttributeView,
    EquipmentCatalogGroupView,
    EquipmentCatalogItemView,
    EquipmentCatalogView,
)
from plugins.endfield.rendering import equipment_catalog as card


def _item(name, slot, *, new=False, attributes=()):
    return EquipmentCatalogItemView(name, f"装备/{name}", "长息", equipment_id=f"eq_{name}", level=70, rarity=5,
                                    slot_type=slot, is_new=new, attributes=list(attributes))


def _suit(count=3, new=0):
    slots = ["护甲", "护手", "配件"]
    items = [_item(f"件{i}", slots[i % 3], new=i >= count - new) for i in range(count)]
    return EquipmentCatalogGroupView("长息", items, suit_name="长息", suit_required_count=3,
                                     suit_effect_description="3件套组效果：装备者生命值<@ba.vup>+1000</>，持续15秒。")


def _loose():
    return EquipmentCatalogGroupView("独立装备套组", [_item("涉渊轻甲", "护甲", new=True), _item("涉渊白刃", "配件")])


def _view(groups, **extra):
    values = dict(title="全部装备套组", groups=groups, total_count=sum(len(g.items) for g in groups),
                  source_version="1.7.2@12190603-5", source_name="AKEData")
    values.update(extra)
    return EquipmentCatalogView(**values)


class EquipmentCatalogCardTests(unittest.TestCase):
    def test_levels(self):
        self.assertTrue(card.is_overview(_view([_suit(), _loose()])))
        self.assertFalse(card.is_overview(_view([_suit()], title="长息")))
        self.assertFalse(card.is_overview(_view([_suit()], title="主智识", attribute_filter="主智识")))
        self.assertTrue(card.is_loose(_loose()))
        self.assertFalse(card.is_loose(_suit()))

    def test_data_helpers(self):
        suit = _suit(17, new=2)
        shown, more = card.thumbnails(suit)
        self.assertEqual(len(shown) + more, 17)
        self.assertEqual(len(shown), card.THUMBS - 1)
        self.assertTrue(all(item.is_new for item in shown[:2]))
        self.assertEqual(card.thumbnails(_suit(card.THUMBS))[1], 0)
        self.assertEqual(card.slot_counts(_suit(3)), "护甲 1 · 护手 1 · 配件 1")
        self.assertEqual(card.effect_text(_suit()), "装备者生命值<@ba.vup>+1000</>，持续15秒。")
        bold = [s.text for s in card.effect_spans("生命值<@ba.vup>+1000</>，持续15秒") if not isinstance(s, str)]
        self.assertEqual(bold, ["+1000", "15"])

    def test_overview_document(self):
        document = card.equipment_catalog_document(_view([_suit(17, new=2), _loose()])).model_dump_json(by_alias=True)
        for expected in ("装备图鉴", "金色装备", "套组", "件装备", "长息", "NEW +2", "17 件", "3件套", "+1000",
                         "独立装备套组", "无套装效果", "NEW +1", "/ef 装备 <套组名>", "1.7.2@12190603-5"):
            self.assertIn(expected, document)
        self.assertNotIn("3件套组效果", document)
        self.assertIn('"dashed"', document)

    def test_detail_document(self):
        attributes = [EquipmentCatalogAttributeView("智识", role="main"), EquipmentCatalogAttributeView("防御力")]
        suit = _suit(3, new=1)
        suit.items[0].attributes = attributes
        detail = card.equipment_catalog_document(_view([suit], title="长息")).model_dump_json(by_alias=True)
        for expected in ("长息", "1.7 新增 1", "Lv.70", "/ef 装备 <名称>"):
            self.assertIn(expected, detail)
        self.assertNotIn('"主"', detail)
        filtered = card.equipment_catalog_document(_view([suit], title="主智识", attribute_filter="主智识"))
        self.assertIn('"主"', filtered.model_dump_json(by_alias=True))

    def test_single_suit_names_itself_once_and_drops_the_suit_count(self):
        single = card.equipment_catalog_document(_view([_suit(3)], title="长息")).model_dump_json(by_alias=True)
        self.assertEqual(single.count('"content":"长息"'), 1)  # the header title only
        self.assertNotIn('"套组"', single)
        self.assertIn('"件装备"', single)
        filtered = card.equipment_catalog_document(_view([_suit(3)], title="主智识", attribute_filter="主智识"))
        self.assertIn('"长息"', filtered.model_dump_json(by_alias=True))  # filters still name each suit


if __name__ == "__main__":
    unittest.main()
