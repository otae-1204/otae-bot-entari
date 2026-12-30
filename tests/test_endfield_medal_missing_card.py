"""缺章卡（Afterglow）：分组面板、古铜强调色、不加逐条色条、清理后的文案、图片内联、奖章墙与分页。"""

from __future__ import annotations

import asyncio
import base64
import io
import json
import unittest
from dataclasses import replace
from unittest import mock

from PIL import Image

from plugins.endfield.catalog.models import MedalItemView, MedalMissingView, MedalWallItemView
from plugins.endfield.catalog.views.medals import plain_medal_text
from plugins.endfield.rendering import cards, medal_missing

ICON_BASE = "https://akedata.example/medal"
INLINE = "data:image/png;base64,AAAA"
# An opaque red medal makes its location on the grey wall unambiguous.
_wall_icon = io.BytesIO()
Image.new("RGB", (4, 4), "red").save(_wall_icon, format="PNG")
WALL_INLINE = "data:image/png;base64," + base64.b64encode(_wall_icon.getvalue()).decode()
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


def wall_src(doc) -> str:
    image = next(node for node in walk(doc["root"]) if node.get("type") == "Image" and node.get("alt") == "奖章墙")
    return image["src"]


class MedalMissingDocumentTests(unittest.TestCase):


    def test_nothing_missing(self):
        doc = document(view())
        self.assertEqual(panel_titles(doc), [])
        self.assertIn(medal_missing.EMPTY_NOTE, texts(doc))


    def test_condition_markup_is_cleaned(self):
        item = medal(1, condition=plain_medal_text(RAW_CONDITION))
        self.assertEqual(item.condition, CLEAN_CONDITION)
        text = dump(view([item]))
        self.assertIn(CLEAN_CONDITION, text)
        self.assertNotIn("<image", text)
        self.assertNotIn("icon_contingency_contract_entry_black", text)


    def test_images_inline_only(self):
        card = view([medal(1), medal(2)], [upgrade(3)], wall=wall(1, 2))
        icons = {medal(1).icon_url: INLINE, upgrade(3).next_icon_url: INLINE}
        text = dump(card, icons=icons, wall_icons={wall(1)[0].icon_url: WALL_INLINE},
                    grades={3: INLINE, 2: INLINE, 1: INLINE})
        self.assertEqual(text.count(INLINE), 5)
        self.assertNotIn("data:image/svg+xml", text)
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

    def test_states_of_all_ten_slots(self):
        items = wall(1, 2, 3, 11)
        icons = {items[0].icon_url: WALL_INLINE, items[1].icon_url: WALL_INLINE}
        slots = medal_missing.wall_slots(items, icons)
        self.assertEqual([slot.slot for slot in slots], list(range(1, 11)))
        self.assertEqual([slot.state for slot in slots], ["loaded", "loaded", "unavailable"] + ["empty"] * 7)
        self.assertEqual([slot.name for slot in slots[:3]], ["章1", "章2", "章3"])
        src = wall_src(document(view(wall=items), wall_icons=icons))
        header, payload = src.split(",", 1)
        self.assertEqual(header, "data:image/png;base64")
        with Image.open(io.BytesIO(base64.b64decode(payload))) as image:
            scale = medal_missing.mc.PIXEL_RATIO
            self.assertEqual(image.size, tuple(round(n * scale) for n in medal_missing.WALL_SIZE))
            for slot in slots:
                x, y = medal_missing.slot_origin(slot.slot)
                center = (round((x + medal_missing.SLOT_WIDTH / 2) * scale),
                          round((y + medal_missing.SLOT_HEIGHT / 2 + medal_missing.WALL_EDGE) * scale))
                self.assertEqual(image.getpixel(center)[:3] == (255, 0, 0), slot.state == "loaded")

    def test_fallback_icon_when_the_first_failed(self):
        item = replace(wall(1)[0], fallback_icon_url=f"{ICON_BASE}/skland_1.png")
        slots = medal_missing.wall_slots([item], {item.fallback_icon_url: WALL_INLINE})
        self.assertEqual((slots[0].state, slots[0].src), ("loaded", WALL_INLINE))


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


if __name__ == "__main__":
    unittest.main()
