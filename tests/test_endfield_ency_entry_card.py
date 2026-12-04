"""图鉴条目卡（rendering.ency_entry）：富文本、抗性标题、配方与下游用途、各类卡都能出文档。"""

import unittest

from plugins.endfield.catalog.models import TermStyleView
from plugins.endfield.encyclopedia.models import (
    ArchiveEntryView,
    EnemyAbilityView,
    EnemyResistanceView,
    EnemyStatView,
    EnemyView,
    ItemUseView,
    ItemView,
    PropView,
    RecipeItemView,
    RecipeView,
    TermValueRow,
    TermView,
)
from plugins.endfield.rendering import ency_entry as card


def _json(view) -> str:
    return card.entry_document(view).model_dump_json(by_alias=True)


class EncyclopediaEntryCardTests(unittest.TestCase):
    def test_rich_spans_bold_tags_and_colour_known_terms(self):
        styles = {"ba.heal": TermStyleView("ba.heal", "7ad65c", "")}
        spans = card.rich_spans("造成<@ba.key>冻结</>与<#ba.heal>治疗</>", styles)
        self.assertEqual(spans[0], "造成")
        self.assertEqual((spans[1].text, spans[1].font_weight, spans[1].color), ("冻结", 700, None))
        self.assertEqual(spans[3].text, "治疗")
        self.assertTrue(spans[3].color.startswith("#"))

    def test_resist_headlines(self):
        self.assertEqual(card.resist_headline(EnemyResistanceView("Fire", "灼热", 100.0)), ("标准", "std"))
        self.assertEqual(card.resist_headline(EnemyResistanceView("Fire", "灼热", 80.0)), ("抗 20%", "res"))
        self.assertEqual(card.resist_headline(EnemyResistanceView("Fire", "灼热", 120.0)), ("易伤 20%", "weak"))
        self.assertEqual(card.resist_headline(EnemyResistanceView("Fire", "灼热", None)), ("未提供", "std"))

    def test_item_with_recipes_has_no_obtain_panel_and_counts_uses(self):
        stack = RecipeItemView("item_a", "息壤气", 1, "https://x/a.png", 3)
        product = RecipeItemView("item_b", "息壤", 1, "https://x/b.png", 2)
        view = ItemView("item_b", "息壤", type_name="材料", rarity=2,
                        recipes=(RecipeView("固气转化机", 2.0, (stack,), (product,)),),
                        uses=tuple(ItemUseView(RecipeItemView(f"p{n}", f"产物{n}"), "封装机") for n in range(14)))
        document = _json(view)
        for expected in ("生产配方", "2s / 轮", "下游用途", "前 12 / 共 14 项", "×1"):
            self.assertIn(expected, document)
        self.assertNotIn("获取途径", document)
        self.assertEqual(card.image_urls(view)[:2], ["https://x/a.png", "https://x/b.png"])

    def test_item_without_recipes_or_ways_says_so(self):
        document = _json(ItemView("item_x", "某物", no_obtain_hint="活动中获取"))
        self.assertIn("获取途径", document)
        self.assertIn("活动中获取", document)

    def test_every_kind_builds(self):
        views = [
            EnemyView("eny_1", "罗丹", nickname="碾骨之拳", display_type_name="领袖敌人", poise=30,
                      stats=(EnemyStatView(1, 100, 10, 100),), stat_node_count=100,
                      resistances=(EnemyResistanceView("Fire", "灼热", 100.0, "FF623D"),),
                      abilities=(EnemyAbilityView("", "重型敌人。"), EnemyAbilityView("火焰", "喷射火焰。")),
                      distributions=("谷地通道",)),
            TermView("ba.frozen", "冻结", family="寒冷", summary="<@ba.key>冻结</>的敌人无法行动",
                     values=(TermValueRow("冻结持续时间", ("6 秒", "7 秒", "8 秒", "9 秒")),
                             TermValueRow("固定值", ("10%",))), related=("ba.a",), related_names=("破防",)),
            PropView("item_p", "药膏", type_name="药剂", effect_lines=("恢复<@ba.heal>120</>点",), duration=10),
            ArchiveEntryView("nar_1", "终末地物资", page_name="中枢档案", version="1.6"),
        ]
        for view in views:
            with self.subTest(kind=type(view).__name__):
                self.assertIn("数据来源 AKEData · 终末地图鉴档案", _json(view))
        enemy = _json(views[0])
        for expected in ("敌人档案 · 别名 · 碾骨之拳", "领袖敌人", "等级成长", "1 / 100 个节点", "元素抗性",
                         "敌人能力", "01", "02"):
            self.assertIn(expected, enemy)
        # The header no longer prints internal ids (eny_… / ba.…).
        self.assertNotIn("eny_1", enemy)
        self.assertNotIn("ba.frozen", _json(views[1]))


if __name__ == "__main__":
    unittest.main()


class ArchiveBodyCardTests(unittest.TestCase):
    def test_archive_looks(self):
        spans = card.rich_spans("<@nar.mark>■■</>月<@strike>胡</><@nar.key>庄方宜</>", looks=card.ARCHIVE_LOOKS)
        self.assertEqual((spans[0].text, spans[0].color, spans[0].font_weight), ("■■", "#444444", None))
        self.assertEqual(spans[1], "月")
        self.assertTrue(spans[2].strikethrough)
        self.assertEqual((spans[3].color, spans[3].font_weight), ("#a67c00", 700))

    def test_archive_body_panel_and_plain_title(self):
        from plugins.endfield.encyclopedia.models import ArchiveContentBlock

        view = ArchiveEntryView("nar_1", "<@nar.mark>■■</>保护协定", content_title="协定全文",
                                content=(ArchiveContentBlock("text", "第一条", "center"), ArchiveContentBlock("break")))
        document = _json(view)
        self.assertIn("协定全文", document)
        self.assertIn("■■保护协定", document)
        self.assertNotIn("<@nar.mark>", document)


class DefaultLookTests(unittest.TestCase):
    def test_figures_are_blue_and_notes_grey_without_term_styles(self):
        spans = card.rich_spans("伤害增加<@ba.vup>13%</>，<@ba.info>重新定义你的双眼</>")
        self.assertEqual((spans[1].text, spans[1].color, spans[1].font_weight), ("13%", card.BLUE, 700))
        self.assertEqual((spans[3].color, spans[3].font_weight), (card.NOTE, None))
