"""验证版本查询、卡片和文字回复，以及出图与投递行为。"""

from __future__ import annotations

import asyncio
import io
import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from arclet.entari import Image, MessageChain

from otae_bot.infrastructure import git
from otae_bot.infrastructure.changelog import (
    DATA_FILE,
    ChangelogDataError,
    Highlight,
    current_version,
    load_changelog,
    parse_changelog,
    parse_tag_notes,
)
from otae_bot.infrastructure.rendering import art_card, art_frame
from otae_bot.infrastructure.rendering.afterglow import RenderUnavailable
from plugins.changelog import formatters
from plugins.changelog import handlers as changelog_handlers
from plugins.changelog import presentation as views
from plugins.changelog import rendering as changelog_rendering
from plugins.changelog.rendering import CARD_WIDTH, DEVICE_SCALE_FACTOR
from tests.support.dispatch import run_scenarios


def _png() -> bytes:
    """一张 1x1 的合法 PNG：``Image(raw=...)`` 要靠魔数探测 mime。"""
    from PIL import Image

    buffer = io.BytesIO()
    Image.new("RGB", (1, 1), "white").save(buffer, format="PNG")
    return buffer.getvalue()


def _changelog():
    return parse_changelog(json.loads(DATA_FILE.read_text(encoding="utf-8")))

class ReleaseTagTests(unittest.TestCase):
    def test_published_versions_follow_the_checkout_and_keep_archived_details(self):
        executable = shutil.which("git")
        if not executable:
            self.skipTest("Git is not installed")
        self.addCleanup(load_changelog.cache_clear)
        load_changelog.cache_clear()
        with tempfile.TemporaryDirectory() as directory, patch.object(git, "PROJECT_ROOT", Path(directory)):
            def run(*args):
                subprocess.run(
                    [executable, "-c", "user.name=test", "-c", "user.email=test@example.org",
                     "-c", "commit.gpgSign=false", "-c", "tag.gpgSign=false", *args],
                    cwd=directory, check=True, capture_output=True,
                )

            run("init", "-b", "main")
            run("commit", "--allow-empty", "-m", "base")
            run("tag", "v8.0.0")
            run("tag", "-a", "v2.3.0", "-m", "duplicate")
            run("tag", "-a", "v2.9.0", "-m", "Previous release")
            run("tag", "-a", "v2.10.0", "-m", "New release", "-m", "First change", "-m", "Second change")
            run("tag", "-a", "v3.0.0-rc1", "-m", "preview")
            run("checkout", "-b", "other")
            run("commit", "--allow-empty", "-m", "other")
            run("tag", "-a", "v9.0.0", "-m", "unmerged")
            run("checkout", "main")

            log = load_changelog()
            archive = _changelog()
            self.assertEqual(current_version(), "v2.10.0")
            self.assertEqual(log.releases[2:], archive.releases)
            self.assertEqual(log.search("Second change"), (log.latest,))
            self.assertEqual(log.highlight_count, archive.highlight_count + 3)
            self.assertEqual(log.commit_count, archive.commit_count)
            text = "\n".join(formatters.format_latest(log))
            self.assertIn("First change", text)
            self.assertNotIn("0 个提交", text)

    def test_tag_notes_parse_metadata_and_kind_prefixes_with_fallback(self):
        self.assertIsNone(parse_tag_notes("   \n\n "))
        self.assertEqual(parse_tag_notes("仅标题"), ("仅标题", "", (), ()))

        parsed = parse_tag_notes(
            "\n".join([
                "终末地与雷达更新",
                "标签：终末地、Tibo 雷达 · 性能，终末地",
                "摘要：新增资源统计并重构 Tibo 雷达。",
                "新功能：新增 /ef 版本资源，支持 A：B。",
                "fix: 修复网关重连异常。",
                "[性能] 客户端预栅格化 SVG。",
                "重构：重绘 Tibo 雷达监测卡片。",
                "Minecraft：保留未知前缀原文。",
                "未加前缀的普通说明。",
            ])
        )
        self.assertEqual(
            parsed,
            (
                "终末地与雷达更新",
                "新增资源统计并重构 Tibo 雷达。",
                ("终末地", "Tibo 雷达", "性能"),
                (
                    Highlight("feat", "新增 /ef 版本资源，支持 A：B。"),
                    Highlight("fix", "修复网关重连异常。"),
                    Highlight("perf", "客户端预栅格化 SVG。"),
                    Highlight("refactor", "重绘 Tibo 雷达监测卡片。"),
                    Highlight("update", "Minecraft：保留未知前缀原文。"),
                    Highlight("update", "未加前缀的普通说明。"),
                ),
            ),
        )

    def test_git_annotated_tag_preserves_kinds_summary_and_tags(self):
        executable = shutil.which("git")
        if not executable:
            self.skipTest("Git is not installed")
        self.addCleanup(load_changelog.cache_clear)
        load_changelog.cache_clear()
        with tempfile.TemporaryDirectory() as directory, patch.object(git, "PROJECT_ROOT", Path(directory)):
            def run(*args):
                subprocess.run(
                    [executable, "-c", "user.name=test", "-c", "user.email=test@example.org",
                     "-c", "commit.gpgSign=false", "-c", "tag.gpgSign=false", *args],
                    cwd=directory, check=True, capture_output=True,
                )

            run("init", "-b", "main")
            run("commit", "--allow-empty", "-m", "base")
            run(
                "tag", "-a", "v2.11.0",
                "-m", "结构化附注版本",
                "-m", "标签：终末地、Tibo 雷达\n摘要：版本核心概览。",
                "-m", "新功能：支持资源统计。\n修复：修复重连等待。",
            )

            log = load_changelog()
            latest = log.latest
            self.assertEqual(latest.version, "v2.11.0")
            self.assertEqual(latest.title, "结构化附注版本")
            self.assertEqual(latest.tags, ("终末地", "Tibo 雷达"))
            self.assertEqual(latest.summary, "版本核心概览。")
            self.assertEqual(latest.counts(), {"feat": 1, "fix": 1})
            self.assertEqual(log.search("Tibo 雷达")[0].version, "v2.11.0")
            text = "\n".join(formatters.format_latest(log))
            self.assertIn("（终末地/Tibo 雷达）", text)
            self.assertIn("版本核心概览。", text)
            self.assertIn("[新功能] 支持资源统计。", text)
            self.assertIn("[修复] 修复重连等待。", text)

class DataIntegrityTests(unittest.TestCase):
    def test_corrupt_payloads_are_rejected(self):
        cases = [
            {},
            {"releases": []},
            {"releases": [{"version": "v1", "date": "2026-01-01"}]},
            {"releases": [{"version": "v1", "date": "2026-01-01", "title": "x", "highlights": []}]},
            {
                "releases": [
                    {
                        "version": "v1",
                        "date": "2026-01-01",
                        "title": "x",
                        "highlights": [{"kind": "nope", "text": "t", "commits": ["abc"]}],
                    }
                ]
            },
            {
                "releases": [
                    {
                        "version": "v1",
                        "date": "2026-01-01",
                        "title": "x",
                        "highlights": [{"kind": "feat", "text": "  ", "commits": ["abc"]}],
                    }
                ]
            },
            {
                "releases": [
                    {
                        "version": "v1",
                        "date": "2026-01-01",
                        "title": "x",
                        "highlights": [{"kind": "feat", "text": "t", "commits": []}],
                    }
                ]
            },
        ]
        for payload in cases:
            with self.subTest(payload=payload):
                with self.assertRaises(ChangelogDataError):
                    parse_changelog(payload)

    def test_duplicate_versions_and_ascending_order_are_rejected(self):
        def release(version, start, end):
            return {
                "version": version,
                "date": end,
                "from": start,
                "to": end,
                "title": "t",
                "highlights": [{"kind": "feat", "text": "t", "commits": [version]}],
            }

        with self.assertRaises(ChangelogDataError):
            parse_changelog({"releases": [release("v1", "2026-01-01", "2026-01-02"),
                                          release("v1", "2026-01-03", "2026-01-04")]})
        with self.assertRaises(ChangelogDataError):
            parse_changelog({"releases": [release("v1", "2026-01-01", "2026-01-02"),
                                          release("v2", "2026-01-03", "2026-01-04")]})
        with self.assertRaises(ChangelogDataError):
            parse_changelog({"releases": [release("v1", "2026-01-01", "2026-01-05"),
                                          release("v2", "2026-01-04", "2026-01-06")]})


class QueryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.changelog = _changelog()

    def test_number_lookup_starts_at_the_latest_version(self):
        self.assertEqual(self.changelog.by_number(1), self.changelog.latest)
        self.assertEqual(
            self.changelog.by_number(len(self.changelog.releases)), self.changelog.releases[-1]
        )
        self.assertIsNone(self.changelog.by_number(0))
        self.assertIsNone(self.changelog.by_number(999))

    def test_version_lookup_accepts_prefixes(self):
        latest = self.changelog.latest
        self.assertEqual(self.changelog.by_version(latest.version), latest)
        self.assertEqual(self.changelog.by_version(latest.version.lstrip("v")), latest)
        self.assertEqual(self.changelog.by_version(latest.version.upper()), latest)
        self.assertIsNone(self.changelog.by_version("v99.9.9"))

    def test_version_lookup_matches_major_minor_prefix(self):
        """``1.24`` 这类前缀定位到该系列补丁号最大的版本，不依赖它在列表里的位置。"""
        series: dict[str, list] = {}
        for release in self.changelog.releases:
            parts = release.version.lstrip("v").split(".")
            series.setdefault(".".join(parts[:2]), []).append(release)
        self.assertTrue(any(len(members) > 1 for members in series.values()))
        for prefix, members in series.items():
            newest = max(
                members, key=lambda r: tuple(int(n) for n in r.version.lstrip("v").split("."))
            )
            with self.subTest(prefix=prefix):
                self.assertEqual(self.changelog.by_version(prefix), newest)

    def test_digit_query_is_an_index_not_a_version(self):
        self.assertEqual(self.changelog.search("1"), (self.changelog.latest,))

    def test_date_prefix_lookup_matches_a_version_window(self):
        target = self.changelog.releases[2]
        found = self.changelog.search(target.end_date[:7])
        self.assertIn(target, found)
        self.assertTrue(all(item.end_date.startswith(target.end_date[:7])
                            or item.start_date.startswith(target.end_date[:7])
                            or any(h.date.startswith(target.end_date[:7]) for h in item.highlights)
                            for item in found))

    def test_keyword_lookup_searches_titles_summaries_and_highlights(self):
        found = self.changelog.search("雷达")
        self.assertTrue(found)
        for release in found:
            haystack = " ".join(
                [release.version, release.date, release.date_range, release.title,
                 release.summary, *release.tags]
                + [f"{item.label} {item.text} {item.date}" for item in release.highlights]
            )
            self.assertIn("雷达", haystack)

    def test_empty_query_returns_everything_and_unknown_returns_nothing(self):
        self.assertEqual(self.changelog.search(""), self.changelog.releases)
        self.assertEqual(self.changelog.search("绝不可能出现的关键词xyzzy"), ())

    def test_keyword_lookup_is_case_insensitive(self):
        self.assertEqual(len(self.changelog.search("RADAR")), len(self.changelog.search("radar")))


class TextFormatterTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.changelog = _changelog()

    def test_latest_text_contains_version_title_and_commit_count_but_no_hashes(self):
        text = "\n".join(formatters.format_latest(self.changelog))
        latest = self.changelog.latest
        self.assertIn(latest.version, text)
        self.assertIn(latest.date_range, text)
        self.assertIn(latest.title, text)
        self.assertIn(f"{latest.commit_count} 个提交", text)
        for short in latest.commits:
            self.assertNotIn(short, text)

    def test_release_text_labels_every_highlight_and_keeps_dates(self):
        release = self.changelog.releases[1]
        text = "\n".join(formatters.format_release(release, number=2, total=9))
        for item in release.highlights:
            self.assertIn(item.label, text)
            self.assertIn(item.text, text)
            self.assertIn(item.date, text)


    def test_stats_text_counts_match_the_data(self):
        text = "\n".join(formatters.format_stats(self.changelog))
        self.assertIn(str(len(self.changelog.releases)), text)
        self.assertIn(str(self.changelog.highlight_count), text)
        self.assertIn(str(self.changelog.commit_count), text)


class PresentationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.changelog = _changelog()


    def test_index_pages_carry_page_identity(self):
        pages = views.index_pages(self.changelog, page=2, page_size=5)
        self.assertEqual(pages[0].number, 2)
        self.assertEqual(pages[0].total, max(1, -(-len(self.changelog.releases) // 5)))


class ArtworkChoiceTests(unittest.TestCase):
    """插画和 help 一样随机挑；渲染出的高度让立牌露不出主体时换一张重出（逻辑在 art_card，经更新日志验证）。"""

    def setUp(self):
        art_card._heights.clear()
        self.gallery = art_frame.shared_gallery()
        self.page = views.help_pages()[0]

    def _png_of_height(self, height: int) -> bytes:
        from PIL import Image

        buffer = io.BytesIO()
        Image.new("RGB", (CARD_WIDTH, height), "white").save(buffer, format="PNG")
        return buffer.getvalue()

    def test_unknown_height_draws_from_the_whole_gallery(self):
        self.assertEqual(
            {art.id for art in art_card.candidates(None)},
            set(self.gallery.artworks),
        )

    def test_tall_cards_drop_artwork_the_standee_cannot_show(self):
        short = art_card.candidates(600)
        tall = art_card.candidates(2000)
        self.assertEqual(len(short), len(self.gallery.artworks))
        self.assertLess(len(tall), len(short))
        self.assertTrue(tall)

    def test_misfit_artwork_is_redrawn_once_and_height_is_remembered(self):
        tall = art_card.candidates(2000)
        misfit = next(art for art in self.gallery.artworks.values() if art not in tall)
        shots = []

        async def fake_shoot(page, art):
            shots.append(art)
            return self._png_of_height(2000)

        class Picker:
            """候选里有那张不合适的插画就挑它，模拟运气最差的随机结果。"""

            def choice(self, options):
                return misfit if misfit in options else options[0]

        with patch.object(art_card, "_shoot", fake_shoot):
            asyncio.run(changelog_rendering.render_page(self.page, rng=Picker()))
            self.assertEqual(shots[0], misfit)
            self.assertEqual(len(shots), 2)
            self.assertIn(shots[1], tall)

            shots.clear()
            asyncio.run(changelog_rendering.render_page(self.page, rng=Picker()))
            # 第二次已知高度，首选就落在合适的插画里，不再重出。
            self.assertEqual(len(shots), 1)


class _Session:
    """最小会话替身：_reply 只调用 session.send。"""

    def __init__(self, on_send=None):
        self.sent: list[object] = []
        self.on_send = on_send

    async def send(self, message):
        if self.on_send is not None:
            self.on_send(message)
        self.sent.append(message)
        return []


class DeliveryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.changelog = _changelog()

    def _reply(self):
        return views.ChangelogReply(
            formatters.format_latest(self.changelog), views.latest_pages(self.changelog)
        )

    def test_reply_renders_before_sending_and_sends_image_segments(self):
        events: list[str] = []

        async def fake_render(page):
            events.append("render")
            return _png()

        session = _Session(lambda message: events.append("send"))
        with patch.object(changelog_handlers, "render_page", fake_render):
            asyncio.run(changelog_handlers._reply(session, self._reply()))

        self.assertEqual(events, ["render", "send"])
        self.assertIsInstance(session.sent[0], MessageChain)
        self.assertIsInstance(session.sent[0][0], Image)

    def test_all_pages_render_before_the_first_send(self):
        order: list[str] = []

        async def fake_render(page):
            order.append("render")
            return _png()

        reply = views.ChangelogReply(
            ["a"], views.index_pages(self.changelog, page=1, page_size=5)
        )
        session = _Session(lambda message: order.append("send"))
        with patch.object(changelog_handlers, "render_page", fake_render):
            asyncio.run(changelog_handlers._reply(session, reply))

        self.assertEqual(order.count("render"), len(reply.pages))
        self.assertLess(max(i for i, v in enumerate(order) if v == "render"),
                        min(i for i, v in enumerate(order) if v == "send"))

    def test_render_failure_delivers_the_original_text(self):
        async def broken_render(page):
            raise RuntimeError("render boom")

        session = _Session()
        with patch.object(changelog_handlers, "render_page", broken_render):
            asyncio.run(changelog_handlers._reply(session, self._reply()))

        self.assertTrue(session.sent)
        self.assertTrue(all(isinstance(message, str) for message in session.sent))
        joined = "\n".join(session.sent)
        self.assertIn(self.changelog.latest.version, joined)
        self.assertIn(self.changelog.latest.title, joined)

    def test_second_page_failure_does_not_repeat_the_report_as_text(self):
        from unittest.mock import AsyncMock

        pages = self._reply().pages * 2
        reply = views.ChangelogReply(["完整文本"], pages)
        session = _Session()
        def reject_second_page(message):
            if len(session.sent) == 1 and isinstance(message, MessageChain):
                raise RuntimeError("second page failed")
        session.on_send = reject_second_page
        with patch.object(changelog_handlers, "render_page", AsyncMock(return_value=_png())):
            asyncio.run(changelog_handlers._reply(session, reply))
        self.assertEqual(len(session.sent), 1)
        self.assertIsInstance(session.sent[0][0], Image)

    def test_cancellation_never_sends_fallback(self):
        async def cancelled_render(page):
            raise asyncio.CancelledError

        session = _Session()
        with patch.object(changelog_handlers, "render_page", cancelled_render):
            with self.assertRaises(asyncio.CancelledError):
                asyncio.run(changelog_handlers._reply(session, self._reply()))
        self.assertEqual(session.sent, [])

    def test_chunks_never_split_a_line(self):
        text = "\n".join(["x" * 50] * 200)
        chunks = changelog_handlers._chunks(text, size=200)
        self.assertTrue(all(len(chunk) <= 200 for chunk in chunks))
        self.assertEqual("\n".join(chunks), text)


CHANGELOG_SCENARIOS = r"""
import io
from unittest.mock import AsyncMock, patch
from PIL import Image as PILImage
from otae_bot.infrastructure.changelog import ChangelogDataError

buffer = io.BytesIO()
PILImage.new('RGB', (1, 1), 'white').save(buffer, format='PNG')
PNG = buffer.getvalue()
changelog = plugin('plugins.changelog.handlers')


async def main():
    with patch.object(changelog, 'render_page', AsyncMock(return_value=PNG)) as render:
        # 每个入口（四个指令名、各子命令、序号、版本号、日期、关键词、查无）都只回一张卡片
        cases = ('/更新日志', '/更新 帮助', '/changelog 统计', '/版本 列表', '/更新日志 列表 2', '/更新日志 1',
                 '/更新日志 2', '/更新日志 雷达', '/更新日志 v1.13.0', '/更新日志 2026-09', '/更新日志 不存在xyzzy')
        for text in cases:
            sent = await say(text)
            assert len(sent) == 1 and sent[0].startswith('<img src="data:image/png;base64,'), (text, sent)
        assert render.await_count == len(cases)
    with patch.object(changelog, 'render_page', AsyncMock(side_effect=RuntimeError('no browser'))):
        # 渲染失败回退为文本
        sent = await say('/更新日志 绝不可能出现的关键词xyzzy')
        assert len(sent) == 1 and '未查到' in sent[0], sent
        latest = changelog.load_changelog().latest
        sent = await say('/更新日志')
        assert sent and latest.version in sent[0], sent
    with patch.object(changelog, 'load_changelog', side_effect=ChangelogDataError('broken')):
        assert await say('/更新日志') == ['更新日志暂不可用，请稍后再试。']
    print('ALL-OK')

run(main())
"""


class HandlerTests(unittest.TestCase):
    def test_every_entry_point_through_the_real_event_path(self):
        result = run_scenarios(CHANGELOG_SCENARIOS)
        output = result.stdout + result.stderr
        self.assertEqual(result.returncode, 0, output[-6000:])
        self.assertIn("ALL-OK", result.stdout)

    def test_version_query_returns_that_version_not_a_search_list(self):
        changelog = _changelog()
        reply = changelog_handlers._search(changelog, changelog.latest.version)
        self.assertEqual(len(reply.pages), 1)
        self.assertIn(changelog.latest.title, "\n".join(reply))

    def test_index_page_is_capped_at_the_last_page(self):
        reply = changelog_handlers._index(_changelog(), 999)
        self.assertEqual(reply.pages[0].number, reply.pages[0].total)


class RealRenderTests(unittest.TestCase):
    def test_real_render_server_produces_png(self):
        """经 render-server 真渲染一次；本机没起 render-server 时跳过。"""
        from PIL import Image

        from otae_bot.infrastructure.rendering.afterglow import close_render_client

        changelog = _changelog()
        page = views.latest_pages(changelog)[0]

        async def run():
            try:
                return await changelog_handlers.render_page(page)
            finally:
                await close_render_client()

        try:
            png = asyncio.run(run())
        except RenderUnavailable:
            self.skipTest("render-server is not running")
        with Image.open(io.BytesIO(png)) as image:
            self.assertEqual(image.format, "PNG")
            self.assertEqual(image.width, CARD_WIDTH * DEVICE_SCALE_FACTOR)
            self.assertGreater(image.height, 200)


if __name__ == "__main__":
    unittest.main()
