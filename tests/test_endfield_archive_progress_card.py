"""档案库进度卡（Afterglow）：文档内容、完成率取整与封顶、口径异常提示、页签图标内联与缺图、一张图。"""

from __future__ import annotations

import asyncio
import base64
import io
import json
import unittest
from dataclasses import replace
from unittest import mock

from PIL import Image

from plugins.endfield.catalog.models import ArchiveProgressView
from plugins.endfield.rendering import archive_common, archive_progress, cards

VIEW = ArchiveProgressView(
    nickname="夜岚", uid="****1024", server_name="国服", snapshot_version="1.6",
    collected=472, total_count=536, missing=64, over_total=False,
    page_counts={"见闻辑录": 429, "音像存档": 27, "中枢档案": 80},
    category_counts={"纸质记录": 315, "电子档案": 88, "藏品": 26, "多媒体": 27, "中枢档案": 61, "调查报告": 19},
)


def view(collected: int = 472, total: int = 536, **changes) -> ArchiveProgressView:
    return replace(VIEW, collected=collected, total_count=total, missing=max(total - collected, 0),
                   over_total=collected > total, **changes)


def png(width: int = 172, height: int = 132) -> str:
    buffer = io.BytesIO()
    Image.new("RGBA", (width, height), (240, 240, 240, 255)).save(buffer, "PNG")
    return "data:image/png;base64," + base64.b64encode(buffer.getvalue()).decode()


def walk(node):
    yield node
    for child in node.get("children", ()):
        yield from walk(child)


def document(card, **kwargs):
    return archive_progress.archive_progress_document(card, **kwargs).to_dict()


def texts(doc) -> list[str]:
    return [node["content"] for node in walk(doc["root"]) if node.get("type") == "Text"]


def bar_fill(doc) -> str | None:
    """The width of the progress bar's fill (the only node sized in percent), ``None`` without a fill."""
    widths = [node["style"]["width"] for node in walk(doc["root"])
              if isinstance(node.get("style", {}).get("width"), str)]
    return widths[0] if widths else None


class ArchiveProgressDocumentTests(unittest.TestCase):
    def test_header_stats_meter_overview_and_footer(self):
        content = texts(document(VIEW))
        for expected in ("ENDFIELD / SKLAND", "档案收集进度", "夜岚 · 国服 · ****1024", "完成率", "88", "%",
                         "已获得", "472", "全库总数", "536", "尚缺", "64", "收集进度", "/ 536",
                         "全库分类", "共 536 条", "见闻辑录", "429", "纸质记录", "315", "多媒体", "调查报告", "19",
                         "已获得：森空岛 · 全库参考：AKEData", "快照版本 1.6"):
            self.assertIn(expected, content)
        # 表头只有一个大数（完成率）；页脚不重复表头与统计块里的数（§6 页脚）。
        self.assertEqual(content.count("条"), 3)
        self.assertFalse(any(text.startswith("森空岛档案数超过") for text in content))
        self.assertEqual(bar_fill(document(VIEW)), "88.00%")

    def test_watermark_and_accent_line(self):
        doc = document(VIEW)
        header = doc["root"]["children"][0]
        self.assertEqual(header["style"]["border"]["bottom"], {"width": 7, "color": "accent"})
        self.assertEqual(len(header["background"]), 1)
        self.assertTrue(header["background"][0]["src"].startswith("data:image/png"))

    def test_percent_is_floored_and_capped(self):
        self.assertEqual(archive_progress.percent(view(472)), 88)
        self.assertEqual(archive_progress.percent(view(535)), 99)  # 只有收齐才是 100%
        self.assertEqual(archive_progress.percent(view(536)), 100)
        self.assertEqual(archive_progress.percent(view(540)), 100)
        self.assertEqual(archive_progress.percent(view(0, 0)), 0)

    def test_zero_progress_has_no_fill(self):
        doc = document(view(0))
        content = texts(doc)
        self.assertIn("0", content)
        self.assertIn("536", content)
        self.assertIsNone(bar_fill(doc))

    def test_complete(self):
        doc = document(view(536))
        content = texts(doc)
        self.assertIn("100", content)
        self.assertEqual(content[content.index("尚缺") + 1], "0")
        self.assertEqual(bar_fill(doc), "100.00%")

    def test_over_total_is_noted_in_the_footer(self):
        content = texts(document(view(540)))
        self.assertIn("100", content)
        self.assertIn("540", content)
        self.assertEqual(content[content.index("尚缺") + 1], "0")
        self.assertIn("已获得：森空岛 · 全库参考：AKEData · 森空岛档案数超过快照总数，进度仅供参考", content)

    def test_thousands_and_empty_snapshot(self):
        content = texts(document(view(1234, 2636)))
        for expected in ("1,234", "2,636", "1,402", "/ 2,636", "共 2,636 条"):
            self.assertIn(expected, content)
        empty = texts(document(view(0, 0, page_counts={}, category_counts={}, snapshot_version="")))
        self.assertIn("共 0 条", empty)
        self.assertFalse(any(text.startswith("快照版本") for text in empty))

    def test_subtitle_skips_missing_parts(self):
        content = texts(document(view(nickname="", server_name="")))
        self.assertIn("默认服务器 · ****1024", content)

    def test_page_icons_are_inline_and_missing_ones_are_left_out(self):
        downloaded = {url: png() for url in archive_common.page_icon_urls()[1:]}
        doc = archive_progress._build(VIEW, downloaded).to_dict()
        icons = [node for node in walk(doc["root"]) if node.get("type") == "Image"]
        self.assertEqual(len(icons), 2)
        self.assertTrue(all(node["src"].startswith("data:image/png") for node in icons))
        dumped = json.dumps(doc, ensure_ascii=False)
        self.assertNotIn("http://", dumped)
        self.assertNotIn("https://", dumped)
        self.assertNotIn("file:", dumped)


class ArchiveProgressDrawTests(unittest.TestCase):
    def test_draw_fetches_page_icons_once_and_renders_one_page(self):
        download = mock.AsyncMock(return_value={})
        render = mock.AsyncMock(return_value=b"png")
        with (
            mock.patch.object(archive_common, "download", download),
            mock.patch.object(archive_progress.ef, "render", render),
        ):
            self.assertEqual(asyncio.run(cards.draw_archive_progress_card(VIEW)), (b"png",))
        download.assert_awaited_once()
        self.assertEqual(list(download.await_args.args[0]), archive_common.page_icon_urls())
        render.assert_awaited_once()
        self.assertEqual(render.await_args.kwargs["label"], "archive-progress")


if __name__ == "__main__":
    unittest.main()
