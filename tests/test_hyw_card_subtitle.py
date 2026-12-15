import json
import unittest

from md2png.fonts import FontSet
from md2png.hyw import render_document
from md2png.model import Limits

from hyw_frontier.api import _used_search_provider
from hyw_frontier.pillow_card import (
    adapt_answer,
    format_answer_subtitle,
    format_model_name,
    format_search_provider,
    parse_protocol,
)


def _tool_result(tool_name: str, payload: dict, *, is_error: bool = False) -> dict:
    return {
        "role": "toolResult",
        "toolName": tool_name,
        "isError": is_error,
        "content": [{"type": "text", "text": json.dumps(payload, ensure_ascii=False)}],
    }


class HywCardSubtitleTests(unittest.TestCase):
    def test_format_model_name(self):
        cases = {
            "deepseek-flash": "DeepSeek Flash",
            "deepseek/deepseek-reasoner": "DeepSeek Reasoner",
            "deepseek-v3": "DeepSeek V3",
            "deepseek-r1": "DeepSeek R1",
            "gemini-3.8-flash": "Gemini 3.8 Flash",
            "gemini-2.5-pro": "Gemini 2.5 Pro",
            "gpt-5.4": "GPT-5.4",
            "gpt-4o-mini": "GPT-4o Mini",
            "glm-4.5-air": "GLM-4.5 Air",
            "o3-mini": "o3 Mini",
            "": "",
        }
        for raw, expected in cases.items():
            with self.subTest(raw=raw):
                self.assertEqual(format_model_name(raw), expected)

    def test_format_search_provider(self):
        self.assertEqual(format_search_provider("ddgs"), "DuckDuckGo")
        self.assertEqual(format_search_provider("jina"), "Jina")
        self.assertEqual(format_search_provider("parallel"), "Parallel")
        self.assertEqual(format_search_provider("custom"), "custom")
        self.assertEqual(format_search_provider(""), "")

    def test_format_answer_subtitle(self):
        self.assertEqual(
            format_answer_subtitle({"model": "deepseek-flash", "search_provider": "ddgs"}),
            "由 DeepSeek Flash 提供回答，搜索结果来自 DuckDuckGo",
        )
        self.assertEqual(
            format_answer_subtitle({"model": "deepseek-flash", "search_provider": ""}),
            "由 DeepSeek Flash 提供回答",
        )
        self.assertEqual(format_answer_subtitle({}), "")

    def test_used_search_provider_detection(self):
        ok_web = _tool_result("web_search", {"results": [{"ok": True, "results": []}]})
        failed_web = _tool_result("web_search", {"results": [{"ok": False, "error": "timeout"}]})
        error_web = _tool_result("web_search", {"results": [{"ok": True}]}, is_error=True)
        ok_img = _tool_result("search_images", {"results": [{"ok": True, "results": []}]})
        ok_read = _tool_result("jina_read_url", {"results": [{"ok": True, "url": "https://example.com"}]})

        self.assertEqual(_used_search_provider([], "ddgs"), "")
        self.assertEqual(_used_search_provider([failed_web, error_web, ok_read], "ddgs"), "")
        self.assertEqual(_used_search_provider([ok_web], "ddgs"), "ddgs")
        self.assertEqual(_used_search_provider([ok_web], "parallel"), "parallel")
        self.assertEqual(_used_search_provider([ok_img], "ddgs"), "ddgs")
        self.assertEqual(_used_search_provider([ok_img], "parallel"), "jina")

    def test_render_document_places_subtitle_under_title_with_card_gap(self):
        sample = "# 测试标题\n\n<summary>简短摘要。</summary>\n\n正文段落。"
        parsed = parse_protocol(sample)
        doc = adapt_answer(
            parsed,
            {"model": "deepseek-flash", "search_provider": "ddgs", "truncated": False},
            Limits(),
            reading=True,
        )
        self.assertEqual(doc.subtitle, "由 DeepSeek Flash 提供回答，搜索结果来自 DuckDuckGo")
        self.assertEqual(doc.metadata, "")

        result = render_document(doc, limits=Limits(), scale=1, reject_overflow=True, font_set=FontSet.bundled())
        by_kind = {component.kind: component for component in result.scene.components}
        self.assertIn("title", by_kind)
        self.assertIn("subtitle", by_kind)
        self.assertIn("summary", by_kind)
        title_box = by_kind["title"].box
        sub_box = by_kind["subtitle"].box
        summary_box = by_kind["summary"].box
        # Subtitle sits directly below title and leaves generous room above the floating badge.
        self.assertGreater(sub_box.y, title_box.y + title_box.height)
        self.assertGreaterEqual(summary_box.y - (sub_box.y + sub_box.height), 48)

    def test_empty_metadata_preserves_no_subtitle(self):
        sample = "# 测试标题\n\n正文段落。"
        parsed = parse_protocol(sample)
        doc = adapt_answer(parsed, {}, Limits(), reading=True)
        self.assertEqual(doc.subtitle, "")
        result = render_document(doc, limits=Limits(), scale=1, reject_overflow=True, font_set=FontSet.bundled())
        self.assertNotIn("subtitle", {c.kind for c in result.scene.components})


if __name__ == "__main__":
    unittest.main()
