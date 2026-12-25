"""图鉴目录卡（rendering.ency_catalog）：分页、占比、列数、文字格 / 图标格的选择。"""

import unittest

from plugins.endfield.encyclopedia.models import (
    CatalogGroup,
    CatalogItem,
    EncyclopediaCatalogView,
)
from plugins.endfield.rendering import challenge_common as cc
from plugins.endfield.rendering import ency_catalog as card


def _view(kind="item", *, opened=315, others=(60, 2), icon="https://x/icon.png", subtitle="植物"):
    items = tuple(CatalogItem(f"i{n}", f"物品{n:03d}", icon, rarity=n % 5 + 1, subtitle=subtitle)
                  for n in range(opened))
    groups = [CatalogGroup("8", "材料", opened, items)]
    groups += [CatalogGroup(str(n), f"分组{n}", count) for n, count in enumerate(others)]
    return EncyclopediaCatalogView(kind, "物品目录", tuple(groups), opened + sum(others), revision="1.6.4@x|y")


class EncyclopediaCatalogCardTests(unittest.TestCase):
    def test_share_rounds_and_keeps_small_groups_visible(self):
        self.assertEqual(card.share_text(315, 548), "57%")
        self.assertEqual(card.share_text(2, 548), "<1%")
        self.assertEqual(card.share_text(0, 548), "0%")


    def test_long_group_continues_on_pages_and_others_close_the_last(self):
        pages = card.paginate(_view())
        self.assertEqual([sum(len(g.items) for g in page.expanded) for page in pages], [144, 144, 27])
        self.assertEqual([page.expanded[0].name for page in pages], ["材料", "材料（续）", "材料（续）"])
        self.assertEqual([page.collapsed for page in pages], [False, False, True])
        self.assertEqual({(page.number, page.count) for page in pages}, {(1, 3), (2, 3), (3, 3)})
        first = pages[0].expanded[0].items
        self.assertEqual(first[0].rarity, 5)  # rarity first


    def test_documents_build_for_every_page(self):
        documents = card.catalog_documents(_view(), cc.ChallengeArt({}))
        self.assertEqual(len(documents), 3)


if __name__ == "__main__":
    unittest.main()


class EncyclopediaFacetCatalogTests(unittest.TestCase):
    """敌人：强度（types）与阵营（facets）两种分组，任一种都能打开，展开的组按另一种分小节。"""

    def setUp(self):
        from plugins.endfield.encyclopedia.models import EncyclopediaIndex, IndexEntry

        rows = [("a", "大角天使", "0", "angel"), ("b", "岗哨天使", "1", "angel"), ("c", "碾骨射手", "1", "lb"),
                ("d", "靶标", "0", "faction_unlisted")]
        self.index = EncyclopediaIndex(
            kind="enemy", revision="r",
            entries=tuple(IndexEntry(kind="enemy", key=k, display_name=n, group=g, facet=f) for k, n, g, f in rows),
            types=(("0", "普通敌人"), ("1", "精英敌人")),
            facets=(("angel", "天使"), ("lb", "裂地者"), ("faction_unlisted", "图鉴未收录")),
            type_label="强度", facet_label="阵营",
        )

    def test_strength_group_is_sectioned_by_faction(self):
        from plugins.endfield.encyclopedia import service

        view = service.build_catalog_from_index(self.index, "1")
        opened = next(g for g in view.groups if g.items)
        self.assertEqual(opened.name, "精英敌人")
        self.assertEqual([(i.name, i.section) for i in opened.items], [("岗哨天使", "天使"), ("碾骨射手", "裂地者")])
        self.assertEqual([g.name for g in view.facet_groups], ["天使", "裂地者", "图鉴未收录"])
        self.assertEqual((view.group_label, view.facet_label), ("强度", "阵营"))

    def test_faction_group_is_sectioned_by_strength(self):
        from plugins.endfield.encyclopedia import service

        view = service.build_catalog_from_index(self.index, "angel")
        opened = next(g for g in view.groups if g.items)
        self.assertEqual([(i.name, i.section) for i in opened.items], [("大角天使", "普通敌人"), ("岗哨天使", "精英敌人")])
        self.assertEqual([g.name for g in view.groups], ["天使", "裂地者", "图鉴未收录"])
        self.assertEqual([g.name for g in view.facet_groups], ["普通敌人", "精英敌人"])
        self.assertEqual((view.group_label, view.facet_label), ("阵营", "强度"))

    def test_faction_names_are_query_targets(self):
        from plugins.endfield.encyclopedia import service

        catalog = [c for c in service.candidates(self.index, "enemy", "天使") if c.reason == "type"]
        self.assertEqual([(c.kind, c.key) for c in catalog], [("enemy_catalog", "angel")])



class ItemCatalogTests(unittest.TestCase):
    def test_filter_and_pages_cover_only_the_chosen_group(self):
        from plugins.endfield.encyclopedia import service
        from plugins.endfield.encyclopedia.models import EncyclopediaIndex, IndexEntry

        rows = tuple(IndexEntry(kind="item", key=str(i), display_name="很长的物品名称" * 4 + str(i),
                                group="72" if i < 150 else "8") for i in range(151))
        index = EncyclopediaIndex(kind="item", revision="r", entries=rows,
                                  types=(("72", "沉积具象物"), ("8", "材料"), ("1", "空分类")))
        overview = service.build_catalog_from_index(index)
        self.assertEqual((overview.total, len(overview.groups)), (151, 2))
        empty = service.build_catalog_from_index(index, "1")
        self.assertEqual((empty.total, empty.groups), (0, ()))
        view = service.build_catalog_from_index(index, "72")
        self.assertEqual((view.title, view.total, len(view.groups)), ("物品目录 · 沉积具象物", 150, 1))
        single = service.build_catalog_from_index(index, "8")
        self.assertIsNone(card.subtitle(single, card.paginate(single)[0]))
        self.assertEqual(len(card.catalog_documents(single, cc.ChallengeArt({}))), 1)
        self.assertNotIn("<分组名>", str(card.footer(single)))
        self.assertIn("查看全部分类", str(card.footer(single)))
        pages = card.paginate(view)
        self.assertEqual(len(pages), 2)
        self.assertCountEqual([i.key for p in pages for g in p.expanded for i in g.items], map(str, range(150)))
        for page in pages:
            self.assertIn(f"第 {page.number} / 2 张", card.subtitle(view, page))
        self.assertEqual(len(card.catalog_documents(view, cc.ChallengeArt({}))), 2)
