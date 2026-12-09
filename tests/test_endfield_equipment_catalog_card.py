"""装备图鉴卡（rendering.equipment_catalog）。"""

import unittest

from plugins.endfield.catalog.models import (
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


if __name__ == "__main__":
    unittest.main()
