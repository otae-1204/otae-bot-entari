"""缺章卡（Afterglow）：分组面板、古铜强调色、不加逐条色条、清理后的文案、图片内联、奖章墙与分页。"""

from __future__ import annotations

import asyncio
import json
import re
import unittest
from dataclasses import replace
from unittest import mock

from plugins.endfield.catalog import models
from plugins.endfield.catalog.models import MedalItemView, MedalMissingView, MedalWallItemView
from plugins.endfield.catalog.views.medals import plain_medal_text
from plugins.endfield.rendering import cards, medal_missing

ICON_BASE = "https://akedata.example/medal"
INLINE = "data:image/png;base64,AAAA"
WALL_INLINE = "data:image/png;base64,BBBB"
RAW_CONDITION = (
    "在「危机合约 浸蓝测试作战」中，成功达成指标总计20"
    '<image="Common/icon_contingency_contract_entry_black" width=30 height=30>及以上的挑战'
)
CLEAN_CONDITION = "在「危机合约 浸蓝测试作战」中，成功达成指标总计20及以上的挑战"


def medal(index: int, **changes) -> MedalItemView:
    base = MedalItemView(medal_id=f"achv_{index}", name=f"“奖章{index}”", category_name="建设奖章", max_level=3,
                         description=f"描述 {index}", condition=f"条件 {index}",
                         icon_url=f"{ICON_BASE}/achv_{index}_lv02.png")
    return replace(base, **changes)


def upgrade(index: int, **changes) -> MedalItemView:
    return medal(index, can_be_upgraded=True, next_description=f"下一档描述 {index}",
                 next_condition=f"下一档条件 {index}", next_icon_url=f"{ICON_BASE}/achv_{index}_lv03.png", **changes)


def plating(index: int, **changes) -> MedalItemView:
    return medal(index, can_be_plated=True, next_description=f"镀层描述 {index}", next_condition=f"镀层条件 {index}",
                 next_icon_url=f"{ICON_BASE}/achv_{index}_lv02_plating.png", **changes)


def wall(*slots: int) -> list[MedalWallItemView]:
    return [MedalWallItemView(slot=slot, name=f"章{slot}", icon_url=f"{ICON_BASE}/wall_{slot}.png") for slot in slots]


def view(obtained=(), maxed=(), plated=(), **changes) -> MedalMissingView:
    obtained, maxed, plated = list(obtained), list(maxed), list(plated)
    base = MedalMissingView(
        nickname="夜岚", uid="****1024", server_name="国服", snapshot_version="1.6", total_count=174,
        owned_count=166, level_counts={3: 59, 2: 78, 1: 29}, not_obtained=obtained, not_maxed=maxed,
        not_plated=plated, not_obtained_count=len(obtained), not_maxed_count=len(maxed),
        not_plated_count=len(plated), shown_count=len(obtained) + len(maxed) + len(plated),
    )
    return replace(base, **changes)


def document(card, page_entries=None, **kwargs):
    return medal_missing.medal_missing_document(card, page_entries, **kwargs).to_dict()


def dump(card, page_entries=None, **kwargs) -> str:
    return json.dumps(document(card, page_entries, **kwargs), ensure_ascii=False)


def walk(node):
    yield node
    for child in node.get("children", ()):
        yield from walk(child)


def texts(doc) -> list[str]:
    return [node["content"] for node in walk(doc["root"]) if node.get("type") == "Text"]


def panel_titles(doc) -> list[str]:
    """Section titles: the 28px texts."""
    return [node["content"] for node in walk(doc["root"])
            if node.get("type") == "Text" and node.get("style", {}).get("fontSize") == 28]


def wall_svg(doc) -> str:
    image = next(node for node in walk(doc["root"]) if node.get("type") == "Image" and node.get("alt") == "奖章墙")
    return image["src"]


class MedalMissingDocumentTests(unittest.TestCase):
    def test_header_stats_sections_and_footer(self):
        card = view([medal(1), medal(2)], [upgrade(3)], [plating(4)])
        doc = document(card)
        shown = texts(doc)
        for expected in ("ENDFIELD / SKLAND", "蚀刻章缺章", "夜岚 · 国服 · ****1024", "已拥有", "166", "/ 174",
                         "59", "78", "29", "2 枚", "1 枚", "“奖章1”", "描述 1", "条件 1",
                         "当前档位", "升级后", "下一档描述 3", "下一档条件 3", "镀层前", "镀层后", "镀层条件 4",
                         medal_missing.SOURCE_NOTE, "快照版本 1.6 · 已展示 4"):
            self.assertIn(expected, shown)
        self.assertEqual(panel_titles(doc), ["未获得", "未升满", "未镀层"])
        self.assertNotIn("1 / 1", " ".join(shown))

    def test_only_present_sections(self):
        doc = document(view(plated=[plating(1)]))
        self.assertEqual(panel_titles(doc), ["未镀层"])
        self.assertNotIn("统计口径内未发现缺漏，蚀刻章已全部集齐。", texts(doc))

    def test_nothing_missing(self):
        doc = document(view())
        self.assertEqual(panel_titles(doc), [])
        self.assertIn(medal_missing.EMPTY_NOTE, texts(doc))

    def test_bronze_accent_and_plate_tag(self):
        doc = document(view(plated=[plating(1)]))
        head = doc["root"]["children"][0]
        self.assertEqual(head["style"]["border"], {"bottom": {"width": 7, "color": "#b39a5e"}})
        plate = next(node for node in walk(doc["root"]) if node.get("type") == "Stack"
                     and [c.get("content") for c in node.get("children", ())] == ["可镀层"])
        self.assertEqual(plate["style"]["background"], "rgba(179,154,94,0.16)")
        self.assertEqual(plate["children"][0]["style"]["color"], "#7d6a3c")
        # Bronze replaces yellow: the card never uses the yellow accent token.
        self.assertNotIn('"accent"', json.dumps(doc))

    def test_grouped_items_have_no_colour_bars(self):
        """§4: the sections group the medals already, so no item carries a left bar."""
        doc = document(view([medal(1), medal(2), medal(3)], [upgrade(4)], [plating(5)]), wall_icons={})
        blocks = [node for node in walk(doc["root"]) if node.get("style", {}).get("background") == "block"
                  and node.get("style", {}).get("radius") == 14]
        self.assertGreaterEqual(len(blocks), 5)
        for node in blocks:
            self.assertNotIn("border", node["style"])

    def test_pair_cards_and_item_indent(self):
        doc = document(view([medal(1), medal(2)], [upgrade(3)]))
        items = [node for node in walk(doc["root"]) if node.get("style", {}).get("padding") == [16, 20, 16, 22]]
        # Two 未获得 tiles and the left card of the pair keep the design's 22px indent; the right card has 16.
        self.assertEqual(len(items), 3)
        self.assertTrue(any(node.get("style", {}).get("padding") == [16, 20, 16, 16] for node in walk(doc["root"])))
        rows = [node for node in walk(doc["root"]) if node.get("type") == "Stack"
                and node.get("style", {}).get("width") == medal_missing.PAIR_CARD]
        self.assertEqual(len(rows), 2)

    def test_obtained_two_columns_and_single_full_width(self):
        doc = document(view([medal(1), medal(2), medal(3)]))
        tiles = [node for node in walk(doc["root"]) if node.get("style", {}).get("padding") == [16, 20, 16, 22]]
        self.assertEqual({tile["style"].get("width") for tile in tiles}, {576})
        single = [node for node in walk(document(view([medal(1)]))["root"])
                  if node.get("style", {}).get("padding") == [16, 20, 16, 22]]
        self.assertEqual(len(single), 1)
        self.assertNotIn("width", single[0]["style"])

    def test_condition_markup_is_cleaned(self):
        item = medal(1, condition=plain_medal_text(RAW_CONDITION))
        self.assertEqual(item.condition, CLEAN_CONDITION)
        text = dump(view([item]))
        self.assertIn(CLEAN_CONDITION, text)
        self.assertNotIn("<image", text)
        self.assertNotIn("icon_contingency_contract_entry_black", text)

    def test_game_line_breaks_become_lines(self):
        shown = texts(document(view(maxed=[upgrade(1, description="第一行\n第二行")])))
        self.assertIn("第一行", shown)
        self.assertIn("第二行", shown)
        self.assertNotIn("第一行\n第二行", shown)

    def test_images_inline_only(self):
        card = view([medal(1), medal(2)], [upgrade(3)], wall=wall(1, 2))
        icons = {medal(1).icon_url: INLINE, upgrade(3).next_icon_url: INLINE}
        text = dump(card, icons=icons, wall_icons={wall(1)[0].icon_url: WALL_INLINE},
                    grades={3: INLINE, 2: INLINE, 1: INLINE})
        self.assertEqual(text.count(INLINE), 5)
        svg = wall_svg(document(card, wall_icons={wall(1)[0].icon_url: WALL_INLINE}))
        self.assertTrue(svg.startswith("data:image/svg+xml;base64,"))
        for scheme in ("http://", "https://", "file:"):
            self.assertNotIn(scheme, text)
        # No art: the 96px frame says so.
        self.assertIn("无图", texts(document(card)))

    def test_truncated_notice_and_page_counts(self):
        medals = [medal(index) for index in range(4)]
        doc = document(view(medals, truncated=True, not_obtained_count=30, shown_count=4))
        shown = texts(doc)
        self.assertIn(medal_missing.TRUNCATED_NOTE, shown)
        self.assertIn("本页 4 / 共 30 枚", shown)


class MedalWallTests(unittest.TestCase):
    @staticmethod
    def svg(card, icons) -> str:
        import base64

        return base64.b64decode(wall_svg(document(card, wall_icons=icons)).partition(",")[2]).decode()

    def test_odd_slots_upper_row_even_slots_lower_row(self):
        for slot in range(1, 11):
            x, y = medal_missing.slot_origin(slot)
            row, column = (slot - 1) % 2, (slot - 1) // 2
            self.assertEqual((x, y), (9 + 88 * column + 44 * row, 9 + 72 * row))
        self.assertEqual(medal_missing.WALL_SIZE, (494, 184))

    def test_states_of_all_ten_slots(self):
        items = wall(1, 2, 3, 11)
        icons = {items[0].icon_url: WALL_INLINE, items[1].icon_url: WALL_INLINE}
        slots = medal_missing.wall_slots(items, icons)
        self.assertEqual([slot.slot for slot in slots], list(range(1, 11)))
        self.assertEqual([slot.state for slot in slots], ["loaded", "loaded", "unavailable"] + ["empty"] * 7)
        self.assertEqual([slot.name for slot in slots[:3]], ["章1", "章2", "章3"])
        svg = self.svg(view(wall=items), icons)
        self.assertEqual(svg.count(f'href="{WALL_INLINE}"'), 2)
        self.assertEqual(svg.count('stroke-dasharray="4 3"'), 1)  # the art-less slot's dashed outline
        self.assertEqual(svg.count('stroke-dasharray=".5 1.4"'), 7)  # the unused slots' etching
        self.assertNotIn("<text", svg)

    def test_fallback_icon_when_the_first_failed(self):
        item = replace(wall(1)[0], fallback_icon_url=f"{ICON_BASE}/skland_1.png")
        slots = medal_missing.wall_slots([item], {item.fallback_icon_url: WALL_INLINE})
        self.assertEqual((slots[0].state, slots[0].src), ("loaded", WALL_INLINE))

    def test_wall_and_chips_only_on_the_first_page_with_a_wall(self):
        card = view([medal(1)], wall=wall(1))
        first = texts(document(card, page=1, pages=2))
        self.assertIn("未获得", first)
        for doc in (document(card, page=2, pages=2), document(replace(card, wall=[]))):
            self.assertFalse([node for node in walk(doc["root"]) if node.get("alt") == "奖章墙"])
            self.assertNotIn("未升满", texts(doc))

    def test_chips_count_the_totals_and_mute_zero(self):
        card = view(wall=wall(1), not_obtained_count=4, not_maxed_count=0, not_plated_count=2)
        doc = document(card)
        chips = [node for node in walk(doc["root"]) if node.get("style", {}).get("border", {}).get("left", {})
                 .get("width") == 4]
        self.assertEqual([[c["content"] for c in chip["children"]] for chip in chips],
                         [["未获得", "4"], ["未升满", "0"], ["未镀层", "2"]])
        self.assertEqual([chip["style"]["border"]["left"]["color"] for chip in chips],
                         ["#8b939a", medal_missing.CHIP_ZERO, "#b39a5e"])

    def test_wall_slot_limit_shared_with_model_layer(self):
        self.assertIs(medal_missing.MEDAL_WALL_MAX_SLOTS, models.MEDAL_WALL_MAX_SLOTS)


class MedalMissingPaginationTests(unittest.TestCase):
    def test_pairs_count_double_and_rows_stay_whole(self):
        listed = medal_missing.entries(view([medal(i) for i in range(41)], [upgrade(100 + i) for i in range(12)]))
        pages = medal_missing.paginate(listed)
        self.assertEqual([item for page in pages for item in page], listed)
        weights = [sum(1 if key == "not_obtained" else 2 for key, _ in page) for page in pages]
        self.assertEqual(len(pages), 2)
        self.assertTrue(all(weight <= 40 + 1 for weight in weights), weights)
        self.assertEqual(sum(1 for key, _ in pages[0] if key == "not_obtained") % 2, 0)
        self.assertEqual(medal_missing.paginate([]), [[]])
        self.assertEqual(len(medal_missing.paginate(medal_missing.entries(view([medal(i) for i in range(40)])))), 1)

    def test_page_number_and_section_counts(self):
        card = view([medal(i) for i in range(60)])
        pages = medal_missing.paginate(medal_missing.entries(card))
        shown = texts(document(card, pages[1], page=2, pages=len(pages)))
        self.assertIn(f"快照版本 1.6 · 已展示 60 · 2 / {len(pages)}", shown)
        self.assertIn(f"本页 {len(pages[1])} / 共 60 枚", shown)


class MedalMissingDrawTests(unittest.TestCase):
    def test_draw_renders_every_page_and_fetches_fallbacks_only_when_needed(self):
        items = [replace(item, fallback_icon_url=f"{ICON_BASE}/skland_{item.slot}.png") for item in wall(1, 2)]
        card = view([medal(i) for i in range(50)], wall=items)
        fetch = mock.AsyncMock(side_effect=[
            {medal(0).icon_url: INLINE, items[0].icon_url: WALL_INLINE, items[1].icon_url: ""},
            {items[1].fallback_icon_url: WALL_INLINE},
        ])
        render = mock.AsyncMock(side_effect=[b"p1", b"p2"])
        with (mock.patch.object(cards, "_image_data_urls", fetch),
              mock.patch.object(medal_missing.mc, "fitted_icons", side_effect=lambda downloaded, *_: downloaded),
              mock.patch.object(medal_missing.ef, "render", render)):
            self.assertEqual(asyncio.run(cards.draw_medal_missing_card(card)), (b"p1", b"p2"))
        self.assertEqual(fetch.await_count, 2)
        self.assertIn(items[0].icon_url, fetch.await_args_list[0].args[0])
        self.assertEqual(list(fetch.await_args_list[1].args[0]), [items[1].fallback_icon_url])
        first, second = (json.dumps(call.args[0].to_dict(), ensure_ascii=False) for call in render.await_args_list)
        self.assertIn(INLINE, first)
        self.assertIn("1 / 2", first)
        self.assertIn("2 / 2", second)
        self.assertIn("奖章墙", first)
        self.assertNotIn("奖章墙", second)
        self.assertEqual([call.kwargs["label"] for call in render.await_args_list],
                         ["medal-missing p1", "medal-missing p2"])

    def test_render_errors_propagate(self):
        with (mock.patch.object(cards, "_image_data_urls", mock.AsyncMock(return_value={})),
              mock.patch.object(medal_missing.ef, "render", mock.AsyncMock(side_effect=RuntimeError("render down"))),
              self.assertRaisesRegex(RuntimeError, "render down")):
            asyncio.run(cards.draw_medal_missing_card(view([medal(1)])))

    def test_no_playwright_markup_left_in_cards(self):
        source = open(cards.__file__, encoding="utf-8").read()
        for leftover in ("MEDAL_CARD_CSS", "_medal_wall_html", "medal-levelbar", "_medal_level_bar"):
            self.assertIsNone(re.search(leftover, source), leftover)


if __name__ == "__main__":
    unittest.main()
