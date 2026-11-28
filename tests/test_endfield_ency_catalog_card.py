"""图鉴目录卡（rendering.ency_catalog）：分页、占比、列数、文字格 / 图标格的选择。"""

import unittest

from plugins.endfield.encyclopedia.models import CatalogGroup, CatalogItem, EncyclopediaCatalogView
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

    def test_group_columns_follow_the_design(self):
        self.assertEqual([card.group_columns(n) for n in (1, 2, 3, 4, 5, 7, 8, 9, 12)], [1, 2, 3, 4, 3, 4, 4, 3, 4])

    def test_long_group_continues_on_pages_and_others_close_the_last(self):
        pages = card.paginate(_view())
        self.assertEqual([sum(len(g.items) for g in page.expanded) for page in pages], [144, 144, 27])
        self.assertEqual([page.expanded[0].name for page in pages], ["材料", "材料（续）", "材料（续）"])
        self.assertEqual([page.collapsed for page in pages], [False, False, True])
        self.assertEqual({(page.number, page.count) for page in pages}, {(1, 3), (2, 3), (3, 3)})
        first = pages[0].expanded[0].items
        self.assertEqual(first[0].rarity, 5)  # rarity first

    def test_overview_is_one_page_of_group_cells(self):
        view = _view(opened=0)
        view.groups = view.groups[1:]
        pages = card.paginate(view)
        self.assertEqual(len(pages), 1)
        self.assertTrue(pages[0].collapsed)
        self.assertEqual(pages[0].expanded, ())

    def test_subtitles_only_when_they_differ(self):
        self.assertFalse(card.shows_subtitles(_view().groups[0]))
        varied = CatalogGroup("g", "g", 2, (CatalogItem("a", "a", subtitle="甲"), CatalogItem("b", "b", subtitle="乙")))
        self.assertTrue(card.shows_subtitles(varied))

    def test_terms_and_iconless_groups_use_text_cells(self):
        art = cc.ChallengeArt({})
        view = _view()
        self.assertFalse(card.uses_icons(view, view.groups[0], art))
        term = _view("term")
        self.assertEqual(card.image_urls(term), [])
        self.assertFalse(card.uses_icons(term, term.groups[0], art))

    def test_documents_build_for_every_page(self):
        documents = card.catalog_documents(_view(), cc.ChallengeArt({}))
        self.assertEqual(len(documents), 3)


if __name__ == "__main__":
    unittest.main()
