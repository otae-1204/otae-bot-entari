"""蚀刻章统计卡（Afterglow）：文档内容、古铜强调色、清理后的条件文本、图片内联与分页。"""

from __future__ import annotations

import asyncio
import base64
import io
import json
import unittest
from dataclasses import replace
from unittest import mock

from PIL import Image

from plugins.endfield.catalog.models import (
    MedalDiffView,
    MedalItemView,
    MedalSnapshotView,
)
from plugins.endfield.catalog.service import build_akedata_medal_snapshot
from plugins.endfield.rendering import cards, medal_stats

ICON_BASE = "https://akedata.example/medal"
INLINE = "data:image/png;base64,AAAA"
RAW_CONDITION = (
    "在「危机合约 浸蓝测试作战」中，成功达成指标总计20"
    '<image="Common/icon_contingency_contract_entry_black" width=30 height=30>及以上的挑战'
)
CLEAN_CONDITION = "在「危机合约 浸蓝测试作战」中，成功达成指标总计20及以上的挑战"
SNAPSHOT = MedalSnapshotView(version="1.6", total_count=174, level_counts={3: 63, 2: 81, 1: 30},
                             platable_count=40, upgradable_count=22, source="akedata")


def medal(index: int, **changes) -> MedalItemView:
    base = MedalItemView(medal_id=f"achv_{index}", name=f"“奖章{index}”", category_name="章节奖章", max_level=2,
                         description=f"描述 {index}", condition=f"完成支线任务「{index}」",
                         icon_url=f"{ICON_BASE}/achv_{index}_lv02.png")
    return replace(base, **changes)


def xijin() -> MedalItemView:
    """「洗尽浊蓝」as the AKEData snapshot builder makes it from the raw tables."""
    i18n = {"1": "“洗尽浊蓝”", "2": "活动奖章", "3": "污秽的蓝色浸染了那份礼物，但有您在，重燃之火将永不熄灭。",
            "4": RAW_CONDITION}
    achievement = {"achv_event_contingency_contract_1": {
        "name": {"id": "1"}, "canBePlated": True, "initLevel": 3, "groupId": "g", "order": 1,
        "levelInfos": {"3": {"achieveLevel": 3, "completeDesc": {"id": "3"}, "conditions": [{"desc": {"id": "4"}}]}},
    }}
    types = {"t": {"categoryName": {"id": "2"}, "achievementGroupData": [{"groupId": "g", "groupName": {"id": "2"}}]}}
    return build_akedata_medal_snapshot(achievement, types, i18n).medals[0]


def view(medals, **changes) -> MedalDiffView:
    return MedalDiffView(current=replace(SNAPSHOT, **changes), previous_version="1.5", new_medals=list(medals))


def document(card, medals=None, **kwargs):
    return medal_stats.medal_stats_document(card, medals, **kwargs).to_dict()


def dump(card, medals=None, **kwargs) -> str:
    return json.dumps(document(card, medals, **kwargs), ensure_ascii=False)


def walk(node):
    yield node
    for child in node.get("children", ()):
        yield from walk(child)


def texts(doc) -> list[str]:
    return [node["content"] for node in walk(doc["root"]) if node.get("type") == "Text"]


def tiles(doc):
    return [node for node in walk(doc["root"])
            if node.get("style", {}).get("padding") == [16, 20, 16, 16] and node.get("type") == "Stack"]


class MedalStatsCardTests(unittest.TestCase):
    def test_header_stats_and_footer(self):
        shown = texts(document(view([medal(1), xijin()])))
        for expected in ("ENDFIELD / AKEDATA", "蚀刻章统计", "版本 1.6", "蚀刻章总数", "174", "63", "81", "30",
                         "可镀层", "40", "可升级", "22", "本版本新增", "2", "新增蚀刻章", "本页 2 枚",
                         "“奖章1”", "章节奖章", "描述 1", "完成支线任务「1」", medal_stats.SOURCE_NOTE):
            self.assertIn(expected, shown)
        # One page: no page number; the old VERSION block and page tag in the subtitle are gone.
        self.assertNotIn("1 / 1", shown)
        self.assertNotIn("VERSION", shown)

    def test_bronze_accent_and_plate_tag(self):
        doc = document(view([xijin()]))
        head = doc["root"]["children"][0]
        self.assertEqual(head["style"]["border"], {"bottom": {"width": 7, "color": "#b39a5e"}})
        self.assertEqual(head["style"]["padding"], [30, 36, 28, 36])
        self.assertTrue(head["background"][0]["src"].startswith("data:image/png;base64,"))
        # The tag, not the 可镀层 stat cell: the only 可镀层 text with a ground of its own.
        plate = next(node for node in walk(doc["root"]) if node.get("type") == "Stack"
                     and "background" in node.get("style", {})
                     and [c.get("content") for c in node.get("children", ())] == ["可镀层"])
        self.assertEqual(plate["style"]["background"], "rgba(179,154,94,0.16)")
        self.assertEqual(plate["children"][0]["style"]["color"], "#7d6a3c")
        # Bronze replaces yellow: the card never uses the yellow accent token.
        self.assertNotIn('"accent"', json.dumps(doc))

    def test_condition_markup_is_cleaned(self):
        item = xijin()
        self.assertEqual(item.condition, CLEAN_CONDITION)
        text = dump(view([item]))
        self.assertIn(CLEAN_CONDITION, text)
        self.assertNotIn("<image", text)
        self.assertNotIn("icon_contingency_contract_entry_black", text)

    def test_images_inline_only(self):
        card = view([medal(1), medal(2)])
        text = dump(card, icons={medal(1).icon_url: INLINE}, grades={3: INLINE, 2: INLINE, 1: INLINE})
        self.assertEqual(text.count(INLINE), 4)
        for scheme in ("http://", "https://", "file:"):
            self.assertNotIn(scheme, text)
        # No art: the 96px frame says so.
        self.assertIn("无图", texts(document(card)))

    def test_two_columns_from_six_medals(self):
        single = tiles(document(view([medal(index) for index in range(5)])))
        self.assertEqual(len(single), 5)
        self.assertTrue(all("width" not in tile["style"] for tile in single))
        double = tiles(document(view([medal(index) for index in range(7)])))
        self.assertEqual(len(double), 7)
        self.assertEqual({tile["style"]["width"] for tile in double}, {medal_stats.COLUMN})
        self.assertEqual(medal_stats.COLUMN, 576)

    def test_stat_cells_share_the_row_like_flex_one(self):
        self.assertEqual(medal_stats._cell_widths(4), [292.25, 293.25, 293.25, 293.25])
        self.assertEqual(medal_stats._cell_widths(3), [390, 391, 391])

    def test_upgrade_tag_and_next_copy(self):
        shown = texts(document(view([medal(1, can_be_upgraded=True, next_description="下一档描述",
                                           next_condition="下一档条件")])))
        for expected in ("可升级", "升级后", "下一档描述", "下一档条件"):
            self.assertIn(expected, shown)

    def test_empty_states(self):
        shown = texts(document(view([])))
        self.assertIn("本版本没有新增蚀刻章", shown)
        self.assertNotIn("本页 0 枚", shown)
        no_baseline = replace(view([]), previous_version="")
        self.assertIn("暂无更早版本可对比", texts(document(no_baseline)))

    def test_pagination(self):
        medals = [medal(index) for index in range(93)]
        pages = medal_stats.paginate(medals)
        self.assertEqual([len(page) for page in pages], [32, 32, 29])
        self.assertEqual([item for page in pages for item in page], medals)
        self.assertEqual(medal_stats.paginate([]), [[]])
        self.assertEqual(len(medal_stats.paginate(medals[:40])), 1)
        shown = texts(document(view(medals), pages[1], page=2, pages=3))
        self.assertIn("2 / 3", shown)
        self.assertIn("本页 32 枚", shown)
        self.assertIn("93", shown)  # 本版本新增 counts every page's medals


class MedalStatsDrawTests(unittest.TestCase):
    def test_icons_are_scaled_into_the_display_square(self):
        buffer = io.BytesIO()
        Image.new("RGBA", (400, 200), (200, 30, 30, 255)).save(buffer, "PNG")
        downloaded = {"a": "data:image/png;base64," + base64.b64encode(buffer.getvalue()).decode(),
                      "broken": "data:image/png;base64,bm90IGEgcG5n", "missing": ""}
        icons = medal_stats.fitted_icons(downloaded)
        self.assertEqual(list(icons), ["a"])
        with Image.open(io.BytesIO(base64.b64decode(icons["a"].partition(",")[2]))) as image:
            # 88px at the medal cards' 1.5x
            self.assertEqual(image.size, (132, 132))
            self.assertEqual(image.getchannel("A").getbbox(), (0, 33, 132, 99))

    def test_grade_icons_are_bundled(self):
        grades = medal_stats.grade_icons()
        self.assertEqual(sorted(grades), [1, 2, 3])
        with Image.open(io.BytesIO(base64.b64decode(grades[3].partition(",")[2]))) as image:
            self.assertEqual(image.size, (84, 99))          # 56 × 66 at 1.5x

    def test_draw_renders_every_page_in_order(self):
        medals = [medal(index) for index in range(50)]
        render = mock.AsyncMock(side_effect=[b"p1", b"p2"])
        fetch = mock.AsyncMock(return_value={medals[0].icon_url: INLINE})
        with (mock.patch.object(cards, "_image_data_urls", fetch),
              mock.patch.object(medal_stats, "fitted_icons", side_effect=lambda downloaded: downloaded),
              mock.patch.object(medal_stats.ef, "render", render)):
            self.assertEqual(asyncio.run(cards.draw_medal_stats_card(view(medals))), (b"p1", b"p2"))
        fetch.assert_awaited_once()
        self.assertEqual(list(fetch.await_args.args[0]), [item.icon_url for item in medals])
        first, second = (json.dumps(call.args[0].to_dict(), ensure_ascii=False) for call in render.await_args_list)
        self.assertIn(INLINE, first)
        self.assertIn("1 / 2", first)
        self.assertIn("2 / 2", second)
        self.assertEqual([call.kwargs["label"] for call in render.await_args_list],
                         ["medal-stats p1", "medal-stats p2"])

    def test_render_errors_propagate(self):
        with (mock.patch.object(cards, "_image_data_urls", mock.AsyncMock(return_value={})),
              mock.patch.object(medal_stats.ef, "render", mock.AsyncMock(side_effect=RuntimeError("render down"))),
              self.assertRaisesRegex(RuntimeError, "render down")):
            asyncio.run(cards.draw_medal_stats_card(view([medal(1)])))


if __name__ == "__main__":
    unittest.main()
