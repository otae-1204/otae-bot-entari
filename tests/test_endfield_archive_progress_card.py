"""档案库进度卡（Afterglow）：文档内容、完成率取整与封顶、口径异常提示、页签图标内联与缺图、一张图。"""

from __future__ import annotations

import base64
import io
import json
import unittest
from dataclasses import replace

from PIL import Image

from plugins.endfield.catalog.models import ArchiveProgressView
from plugins.endfield.rendering import archive_common, archive_progress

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


class ArchiveProgressDocumentTests(unittest.TestCase):


    def test_percent_is_floored_and_capped(self):
        self.assertEqual(archive_progress.percent(view(472)), 88)
        self.assertEqual(archive_progress.percent(view(535)), 99)  # 只有收齐才是 100%
        self.assertEqual(archive_progress.percent(view(536)), 100)
        self.assertEqual(archive_progress.percent(view(540)), 100)
        self.assertEqual(archive_progress.percent(view(0, 0)), 0)


    def test_over_total_is_noted_in_the_footer(self):
        content = texts(document(view(540)))
        self.assertIn("100", content)
        self.assertIn("540", content)
        self.assertEqual(content[content.index("尚缺") + 1], "0")
        self.assertIn("已获得：森空岛 · 全库参考：AKEData · 森空岛档案数超过快照总数，进度仅供参考", content)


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


if __name__ == "__main__":
    unittest.main()
