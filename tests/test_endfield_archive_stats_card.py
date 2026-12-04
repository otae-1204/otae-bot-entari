"""情报档案库统计卡（Afterglow）：文档内容、分节与并排、图片内联、去掉游戏行内标记、一张图。"""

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
    ArchiveDiffView,
    ArchiveItemView,
    ArchiveSnapshotView,
)
from plugins.endfield.rendering import archive_common, archive_stats, cards

ICON_BASE = "https://akedata.example/prts/icon"
SNAPSHOT = ArchiveSnapshotView(
    version="1.6", total_count=536, group_count=483,
    page_counts={"见闻辑录": 429, "音像存档": 27, "中枢档案": 80},
    category_counts={"纸质记录": 315, "电子档案": 88, "藏品": 26, "多媒体": 27, "中枢档案": 61, "调查报告": 19},
)
PAGES = {"见闻辑录": ("text", "paper"), "音像存档": ("multi_media", "media"), "中枢档案": ("document", "report")}


def item(index: int, page: str = "见闻辑录", **changes) -> ArchiveItemView:
    page_id, category = PAGES[page]
    base = ArchiveItemView(item_id=f"nar_{page_id}_{index}", name=f"档案{index}", page_id=page_id, page_name=page,
                           category_id=category, icon_url=f"{ICON_BASE}/prts_{index}.png")
    return replace(base, **changes)


def mockup_items() -> list[ArchiveItemView]:
    """The approved design's shape: 30 new in 见闻辑录 (18 shown), 1 in 音像存档, 4 in 中枢档案."""
    return ([item(index) for index in range(30)] + [item(30, "音像存档")]
            + [item(31 + index, "中枢档案") for index in range(4)])


def view(items, *, previous: str = "1.5", **changes) -> ArchiveDiffView:
    return ArchiveDiffView(current=replace(SNAPSHOT, **changes), previous_version=previous, new_items=list(items))


def png(width: int = 256, height: int = 256) -> str:
    buffer = io.BytesIO()
    Image.new("RGBA", (width, height), (120, 90, 60, 255)).save(buffer, "PNG")
    return "data:image/png;base64," + base64.b64encode(buffer.getvalue()).decode()


def walk(node):
    yield node
    for child in node.get("children", ()):
        yield from walk(child)


def document(card, items=None, **kwargs):
    return archive_stats.archive_stats_document(card, items, **kwargs).to_dict()


def texts(doc) -> list[str]:
    return [node["content"] for node in walk(doc["root"]) if node.get("type") == "Text"]


def images(doc) -> list[str]:
    srcs = [node["src"] for node in walk(doc["root"]) if node.get("type") == "Image"]
    for node in walk(doc["root"]):
        srcs.extend(layer["src"] for layer in node.get("background", ()) if layer.get("kind") == "image")
    srcs.extend(layer["src"] for layer in doc.get("background", ()) if layer.get("kind") == "image")
    return srcs


class ArchiveStatsDocumentTests(unittest.TestCase):
    def test_header_overview_and_footer(self):
        content = texts(document(view(mockup_items())))
        for expected in ("ENDFIELD / AKEDATA", "情报档案库", "游戏版本 1.6 · 相较 1.5 版本", "档案总数", "536",
                         "本版本新增", "35", "见闻辑录", "429", "纸质记录", "315", "藏品", "26", "多媒体",
                         "调查报告", "19", "新增档案", "展示 23 / 35 条", "数据来源 AKEData", "档案组 483"):
            self.assertIn(expected, content)
        # 页脚不重复表头已有的版本与总数（§6 页脚）。
        self.assertNotIn("版本 1.6 · 共 536 条 · 档案组 483", content)
        self.assertEqual(content.count("条"), 2 + 3)  # 表头两个、概览三格各一个

    def test_new_count_is_the_highlighted_number(self):
        doc = document(view(mockup_items()))
        nodes = [node for node in walk(doc["root"]) if node.get("type") == "Text"]
        new = next(node for node in nodes if node["content"] == "35")
        total = next(node for node in nodes if node["content"] == "536")
        self.assertEqual(new["style"]["color"], "accent")
        self.assertEqual(total["style"]["color"], "headText")
        self.assertEqual(new["style"]["fontSize"], 56)

    def test_sections_follow_the_game_pages_with_counts_and_note(self):
        content = texts(document(view(mockup_items())))
        heads = [text for text in content if text in archive_common.PAGE_NAMES]
        self.assertEqual(heads[-3:], ["见闻辑录", "音像存档", "中枢档案"])  # 前面是概览格与分类名
        self.assertIn("新增 30 条 · 展示 18 条", content)
        self.assertIn("新增 1 条 · 展示 1 条", content)
        self.assertIn("新增 4 条 · 展示 4 条", content)
        self.assertIn("本版本共新增 35 条，选取 23 条预览；其余 12 条未展示，已计入上方总数。", content)
        shown = archive_stats.preview_items(mockup_items())
        self.assertEqual(sum(text.startswith("档案") and text[2:].isdigit() for text in content), len(shown))

    def test_everything_shown_has_no_note(self):
        content = texts(document(view(mockup_items()[30:])))
        self.assertIn("展示 5 / 5 条", content)
        self.assertFalse(any(text.startswith("本版本共新增") for text in content))

    def test_layout_rows_and_widths(self):
        rows = archive_stats.sections(archive_stats.preview_items(mockup_items()), mockup_items())
        self.assertEqual([[section.name for section in row] for row in rows], [["见闻辑录"], ["音像存档", "中枢档案"]])
        full, (audio, central) = rows[0][0], rows[1]
        self.assertEqual((full.span, full.columns, full.item_width), (6, 6, 184))
        # 1164 宽的 6 列网格、列距 28：音像占 2 列（列表 2 格），中枢占 4 列，和定稿测得的一致。
        self.assertAlmostEqual(audio.width, 369.33, places=2)
        self.assertAlmostEqual(audio.item_width, 178.67, places=2)
        self.assertAlmostEqual(central.width, 766.67, places=2)
        self.assertAlmostEqual(central.item_width, 182.67, places=2)
        # 放不下就另起一行，不回填。
        wide = [item(index, "音像存档") for index in range(5)] + [item(10 + index, "中枢档案") for index in range(4)]
        rows = archive_stats.sections(wide, wide)
        self.assertEqual([[section.span for section in row] for row in rows], [[5], [4]])

    def test_no_baseline(self):
        content = texts(document(view([], previous="")))
        self.assertIn("游戏版本 1.6", content)
        self.assertNotIn("本版本新增", content)
        self.assertIn("暂无版本对比基线，暂不能判断新增档案。", content)
        self.assertFalse(any(text.startswith("展示") for text in content))

    def test_no_new_items(self):
        content = texts(document(view([])))
        self.assertIn("本版本暂无新增档案。", content)
        self.assertIn("0", content)
        self.assertFalse(any(text.startswith("本版本共新增") for text in content))

    def test_game_markup_is_stripped_from_names(self):
        raw = "<@nar.mark>\u200b■\u200b■\u200b</>文明<@nar.mark>\u200b■\u200b</>保护协定"
        dumped = json.dumps(document(view([item(0, name=raw)])), ensure_ascii=False)
        self.assertIn("■■文明■保护协定", dumped)
        self.assertNotIn("<@", dumped)
        self.assertNotIn("</>", dumped)
        self.assertNotIn("\u200b", dumped)

    def test_images_are_inline_and_missing_ones_say_so(self):
        items = mockup_items()
        shown = archive_stats.preview_items(items)
        downloaded = {url: png(172, 132) for url in archive_common.page_icon_urls()}
        downloaded.update({entry.icon_url: png() for entry in shown[1:]})
        downloaded[shown[0].icon_url] = ""  # failed download
        doc = archive_stats._build(view(items), shown, downloaded).to_dict()
        srcs = images(doc)
        self.assertTrue(srcs)
        self.assertTrue(all(src.startswith("data:image/") for src in srcs), srcs[:3])
        dumped = json.dumps(doc, ensure_ascii=False)
        self.assertNotIn("http://", dumped)
        self.assertNotIn("https://", dumped)
        self.assertNotIn("file:", dumped)
        art = [node for node in walk(doc["root"]) if node.get("type") == "Image" and node["style"].get("height") == 148]
        self.assertEqual(len(art), len(shown) - 1)
        self.assertEqual(texts(doc).count("暂无图像"), 1)
        page_icons = [node for node in walk(doc["root"])
                      if node.get("type") == "Image" and node["style"].get("height") == 76]
        self.assertEqual(len(page_icons), 3)

    def test_art_is_placed_like_the_design(self):
        # Measured in the approved HTML: a 256px square in a 184 × 148 cell draws 162.56 square at (10.72, 5.19).
        x, y, width, height = archive_stats._art_box(184, 256, 256)
        self.assertAlmostEqual(width, 162.56, places=1)
        self.assertAlmostEqual(height, 162.56, places=1)
        self.assertAlmostEqual(x, 10.72, places=1)
        self.assertAlmostEqual(y, 5.19, places=1)
        art = archive_stats._art(Image.new("RGBA", (256, 256), (0, 0, 0, 255)), 184)
        with Image.open(io.BytesIO(base64.b64decode(art.split(",", 1)[1]))) as image:
            self.assertEqual(image.size, (276, 222))  # 184 × 148 at the card's 1.5x
            self.assertEqual(image.getpixel((0, 0))[3], 0)  # rounded top corner


class ArchiveStatsDrawTests(unittest.TestCase):
    def test_draw_fetches_previewed_images_once_and_renders_one_page(self):
        items = mockup_items()
        shown = archive_stats.preview_items(items)
        download = mock.AsyncMock(return_value={})
        render = mock.AsyncMock(return_value=b"png")
        with (
            mock.patch.object(archive_common, "download", download),
            mock.patch.object(archive_stats.ef, "render", render),
        ):
            self.assertEqual(asyncio.run(cards.draw_archive_stats_card(view(items))), (b"png",))
        download.assert_awaited_once()
        requested = list(download.await_args.args[0])
        self.assertEqual(requested[:len(shown)], [entry.icon_url for entry in shown])
        self.assertEqual(requested[len(shown):], archive_common.page_icon_urls())
        self.assertNotIn(items[29].icon_url, requested)
        render.assert_awaited_once()
        self.assertEqual(render.await_args.kwargs["label"], "archive-stats")

    def test_many_new_items_stay_one_page(self):
        many = [item(index) for index in range(200)] + [item(300 + index, "中枢档案") for index in range(50)]
        render = mock.AsyncMock(return_value=b"png")
        with (
            mock.patch.object(archive_common, "download", mock.AsyncMock(return_value={})),
            mock.patch.object(archive_stats.ef, "render", render),
        ):
            self.assertEqual(asyncio.run(archive_stats.draw_archive_stats_card(view(many))), (b"png",))
        doc = render.await_args.args[0].to_dict()
        self.assertLessEqual(texts(doc).count("暂无图像"), archive_stats.PREVIEW_LIMIT)
        self.assertIn("本版本共新增 250 条，选取 24 条预览；其余 226 条未展示，已计入上方总数。", texts(doc))


if __name__ == "__main__":
    unittest.main()
