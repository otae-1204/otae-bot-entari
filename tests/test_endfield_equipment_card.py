"""装备详情卡（rendering.equipment）与 FZ 新版装备页解析。"""

import unittest

from plugins.endfield.catalog.models import (
    EquipmentPieceView,
    EquipmentStatView,
    EquipmentView,
)
from plugins.endfield.catalog.views.equipment import build_fz_equipment_view
from plugins.endfield.rendering import equipment as card


def _view(**extra):
    stats = [EquipmentStatView("防御力", "42", ["42"] * 4, is_base=True),
             EquipmentStatView("主能力", "27", ["27", "29", "32", "35"]),
             EquipmentStatView("寒冷和电磁伤害加成", "10%", ["10%", "11%", "12%", "13%"])]
    pieces = [EquipmentPieceView("甲", "配件", equipment_id="b", rarity=5, stat_labels=["力量"]),
              EquipmentPieceView("乙", "护甲", equipment_id="c", rarity=5),
              EquipmentPieceView("紫", "护甲", equipment_id="d", rarity=4)]
    values = {"name": "测试护手", "title": "装备/测试护手", "equipment_id": "a", "rarity": 5, "max_level": 70,
              "slot_type": "护手", "suit_name": "长息", "suit_required_count": 3,
              "suit_description": "3件套组效果：生命值<@ba.vup>+1000</>。\n第二行", "suit_pieces": pieces, "stats": stats,
              "acquisition": "装备蓝图宝箱", "source_name": "AKEData", "flavor": "一\n二"}
    values.update(extra)
    return EquipmentView(**values)


class EquipmentCardTests(unittest.TestCase):
    def test_pieces_keep_the_rarity_include_current_and_sort_by_slot(self):
        pieces = card.suit_pieces(_view())
        self.assertEqual([(p.name, current) for p, current in pieces], [("乙", False), ("测试护手", True), ("甲", False)])
        self.assertEqual(pieces[1][0].stat_labels, ["主能力", "寒冷和电磁伤害加成"])

    def test_forging_and_icons(self):
        self.assertTrue(card.forges(_view()))
        flat = _view(stats=[EquipmentStatView("力量", "20", ["20"] * 4)])
        self.assertFalse(card.forges(flat))
        self.assertEqual(len(card.icon_files("寒冷和电磁伤害加成")), 2)
        # One composite badge, not two icons side by side.
        self.assertEqual(card.attr_icons("寒冷和电磁伤害加成", 16).type, "Image")
        self.assertTrue(card.dual_badge(*card.icon_files("灼热和自然伤害加成"), 16, 0.6).startswith("data:image/"))
        # Any 「X和Y伤害加成」 takes the template, from X's and Y's icons.
        self.assertEqual(card.composite_parts("物理和超域伤害加成"), ("物理伤害加成", "超域伤害加成"))
        self.assertEqual(len(card.icon_files("物理和超域伤害加成")), 2)
        self.assertIsNone(card.composite_parts("灼热伤害加成"))

    def test_dual_badge_glyphs_sit_in_their_halves(self):
        top_left, bottom_right = card._dual_halves(card.DUAL_GRID)
        x1, y1, r1 = card._inscribed_circle(top_left, card.DUAL_SLIT * card.DUAL_GRID)
        x2, y2, r2 = card._inscribed_circle(bottom_right, card.DUAL_SLIT * card.DUAL_GRID)
        self.assertLess(x1 + y1, card.DUAL_GRID - 1)           # above the diagonal
        self.assertGreater(x2 + y2, card.DUAL_GRID - 1)        # below it
        self.assertAlmostEqual(r1, r2, delta=2)                # the halves mirror each other
        self.assertAlmostEqual(x1, y1, delta=2)                # on the half's axis
        self.assertAlmostEqual(x1 + x2, card.DUAL_GRID - 1, delta=2)
        self.assertGreater(r1, card.DUAL_GRID * 0.15)
        self.assertIsNotNone(card.attr_icons("主能力", 20))

    def test_document(self):
        document = card.equipment_document(_view()).model_dump_json(by_alias=True)
        for expected in ("测试护手", "长息套组", "金色品质", "+42", "3锻", "+35", "3件套", "同套组 3 件", "当前", "第二行"):
            self.assertIn(expected, document)
        self.assertNotIn("3件套组效果", document)
        solo = card.equipment_document(_view(suit_name="独立装备", suit_pieces=[], suit_description=""))
        solo = solo.model_dump_json(by_alias=True)
        self.assertIn("独立装备", solo)
        self.assertNotIn("同套组", solo)


class FzEquipmentSplitLayoutTests(unittest.TestCase):
    def test_split_nodes_are_read(self):
        raw = {"article": {"title": "装备/长息护手·壹型", "updatedAt": "2026-11-20T00:00:00Z"},
               "revision": {"contentJson": {"content": [
                   {"type": "endfieldCardEquipmentHero", "attrs": {
                       "name": "长息护手·壹型", "level": 70, "rarity": 5, "slotType": "护手", "suitName": "长息",
                       "groupName": "长息装备组", "flavor": "甲。\n乙。", "equipId": "item_a"}},
                   {"type": "endfieldCardEquipmentSuit", "attrs": {"hasSuit": True, "selfEquipId": "item_a"},
                    "content": [{"type": "wikiCardItem", "attrs": {"data": {
                        "equipId": "item_b", "name": "长息装甲", "slotType": "护甲", "rarity": 5}}}]},
                   {"type": "endfieldCardEquipmentStats", "attrs": {
                       "rows": [{"label": "防御力", "isPercent": False, "isBase": True, "modifierIndices": [0]},
                                {"label": "终结技充能效率", "isPercent": True, "isBase": False, "modifierIndices": [1]}],
                       "modifiers": [{"index": 0, "values": [42.0] * 4},
                                     {"index": 1, "values": [0.205, 0.226, 0.246, 0.267]}]}},
                   {"type": "endfieldCardEquipmentMaterials", "attrs": {"unlockType": "EquipFormulaChest"}},
               ]}}}
        view = build_fz_equipment_view(raw)
        self.assertEqual((view.equipment_id, view.max_level, view.acquisition), ("item_a", 70, "装备蓝图宝箱"))
        self.assertEqual([(s.label, s.is_base, s.values[-1]) for s in view.stats],
                         [("防御力", True, "42"), ("终结技充能效率", False, "26.7%")])
        self.assertEqual([(p.name, p.rarity) for p in view.suit_pieces], [("长息装甲", 5)])
        self.assertEqual(view.flavor, "甲。\n乙。")


if __name__ == "__main__":
    unittest.main()


class AllDamageTakenTests(unittest.IsolatedAsyncioTestCase):
    async def test_taken_damage_scalar_is_shown_as_the_reduction(self):
        from plugins.endfield.catalog.akedata import AkeCatalog
        from plugins.endfield.providers.repository import AkeSnapshot

        def text(value):
            return {"id": 0, "text": value}

        tables = {
            "EquipTable": {"e": {"partType": 0, "minWearLv": 10, "suitID": "",
                                 "displayBaseAttrModifier": {"attrType": 3, "modifierType": 5, "attrIndex": 0},
                                 "displayAttrModifiers": [{"compositeAttr": "AllDamageTakenScalar", "attrType": 0,
                                                           "modifierType": 8, "attrIndex": 1}],
                                 "equipAttrModifiers": [{"attrIndex": 0, "attrValues": [22.4]},
                                                        {"attrIndex": 1, "attrValues": [0.961]}]}},
            "ItemTable": {"e": {"name": text("集成化重甲"), "rarity": 1}},
            "EquipSuitTable": {}, "SkillPatchTable": {}, "SystemJumpTable": {}, "EquipFormulaTable": {},
            "AttributeShowConfigTable": {}, "I18nTextTable_CN": {"0": ""},
            "AttributeFilterTable": {"g": {"list": [{"compositeAttr": "AllDamageTakenScalar", "attributeModifier": 8,
                                                     "name": text("全伤害减免")}]}},
            "RichTextStyleTable": {}, "HyperlinkTextTable": {},
        }
        view = await AkeCatalog(AkeSnapshot("v", "x", "", tables)).equipment_view("e")
        self.assertEqual([(s.label, s.values[0]) for s in view.stats if not s.is_base], [("全伤害减免", "3.9%")])
