from __future__ import annotations

import asyncio
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from otae_bot.config.settings import Config as GlobalConfig
from plugins.tibo_radar.client import (
    classify_raw_tweet_relevance,
    parse_codex_reset_feed,
    parse_codex_reset_timeline,
    parse_codexradar_html,
    parse_x_rss_feed,
)
from plugins.tibo_radar.handlers import _is_subscription_manager
from plugins.tibo_radar.models import (
    EVENT_CONFIRMED,
    EVENT_EXPECTED_WINDOW,
    EVENT_OBSERVED,
    EVENT_REJECTED,
    RELEVANCE_DIRECT,
    RELEVANCE_INDIRECT,
    RELEVANCE_NONE,
    SENSITIVITY_ALL,
    SENSITIVITY_DIRECT,
    SOURCE_X_RSS,
    RadarAlertItem,
    ResetEvent,
    SourceState,
    TiboPost,
)
from plugins.tibo_radar.rendering import (
    build_alert_document,
    build_feed_document,
    build_history_document,
    build_overview_document,
    build_status_document,
    format_alert_text,
    format_overview_text,
)
from plugins.tibo_radar.service import TiboRadarService
from plugins.tibo_radar.store import TiboStore


def _html_fixture(*, split_sections: bool = False) -> str:
    prefix = (
        '<section class="desktop-tibo-radar" id="reset-radar" aria-label="重置雷达">'
        '<div class="tibo-radar-panel">月度统计面板</div></section>'
        if split_sections
        else ""
    )
    section_id = ' id="tibo-updates"' if split_sections else ""
    return f"""
    <html><body>{prefix}<section class="desktop-tibo-radar"{section_id}
      data-tibo-post-ids="101,102"
      data-tibo-posts-updated-at="2026-08-21T03:16:14+08:00"
      data-tibo-posts-fingerprint="fixture-fingerprint">
      <ol class="reset-tibo-posts">
        <li class="reset-tibo-post" data-tibo-post-id="101" data-reset-relevance="direct">
          <div class="reset-tibo-post-head"><a href="https://x.com/thsottiaux/status/101">Tibo X</a><time datetime="2026-08-21T03:00:00+08:00">time</time></div>
          <p class="reset-tibo-post-original"><b>英文原文</b>Reset limits for everyone.</p>
          <p class="reset-tibo-post-translation"><b>中文翻译</b>所有人的额度都重置了。</p>
          <p class="reset-tibo-post-analysis"><b>模型语境解读</b>这是完成确认。</p>
          <p class="reset-tibo-post-phrases"><b>关键词句</b>reset limits</p>
        </li>
        <li class="reset-tibo-post" data-tibo-post-id="102" data-reset-relevance="none">
          <div class="reset-tibo-post-head"><a href="https://x.com/thsottiaux/status/102">Tibo X</a><time datetime="2026-08-21T02:00:00+08:00">time</time></div>
          <p class="reset-tibo-post-original"><b>英文原文</b>More context, better help.</p>
          <p class="reset-tibo-post-translation"><b>中文翻译</b>更多上下文，更好的帮助。</p>
        </li>
      </ol>
    </section></body></html>
    """


def _feed_fixture() -> dict:
    return {
        "version": 1,
        "fetched_at": "2026-08-21T01:35:03.905Z",
        "stale": False,
        "profile": {"handle": "thsottiaux"},
        "signal": {"tweet_id": "105", "summary": "We will reset again tomorrow"},
        "tweets": [
            {"id": "101", "url": "https://x.com/thsottiaux/status/101", "text": "Reset limits for everyone.", "localized_text": "所有人的额度都重置了。", "at": "2026-08-21T03:00:00+08:00", "tibo_lane": "reset_announcement", "explicit_reset_claim": True},
            {"id": "105", "url": "https://x.com/thsottiaux/status/105", "text": "We will reset again tomorrow", "localized_text": "我们明天会再次重置", "at": "2026-08-21T05:00:00+08:00", "tibo_lane": "reset_related", "kind": "signal", "explicit_reset_claim": False},
            {"id": "103", "url": "https://x.com/thsottiaux/status/103", "text": "A fancy reset button joke", "localized_text": "一个重置按钮玩笑", "at": "2026-08-20T03:00:00Z", "tibo_lane": "reset_related", "explicit_reset_claim": False},
            {"id": "106", "url": "https://x.com/thsottiaux/status/106", "text": "I need to reset my sleep schedule", "localized_text": "我需要调整作息", "at": "2026-08-20T01:00:00Z", "tibo_lane": "reset_related", "explicit_reset_claim": False},
            {"id": "104", "url": "https://x.com/thsottiaux/status/104", "text": "Zero Data Retention preview", "localized_text": "数据保留预览", "at": "2026-08-19T03:00:00Z", "tibo_lane": "reset_related", "explicit_reset_claim": False},
        ],
    }


def _timeline_fixture() -> dict:
    return {
        "updated_at": "2026-08-21T01:35:03.905Z",
        "stats": {"reset": 69, "credits": 21, "preview": 1},
        "events": [
            {"id": "201", "url": "https://x.com/thsottiaux/status/201", "type": "reset", "group": "reset", "summary": "It is done.", "localized_summary": "完成了。", "announced_at": "2026-08-21T00:00:00Z", "preview": False, "source": "archive", "confidence": "high", "reset_verification_status": "confirmed", "scope": "global", "audience": ["codex"]},
            {"id": "203", "url": "https://x.com/thsottiaux/status/203", "type": "reset", "group": "reset", "summary": "Ship a reset by 4pm PST.", "localized_summary": "下午 4 点前推送重置。", "announced_at": "2026-08-22T00:00:00Z", "effective_at": None, "preview": False, "source": "operator-observed", "observation_result": "reset_observed", "confidence": "medium", "reset_verification_status": "pending", "scope": "global"},
            {"id": "204", "url": "https://x.com/thsottiaux/status/204", "type": "reset", "group": "reset", "summary": "We will reset again tomorrow", "localized_summary": "明天再次重置", "announced_at": "2026-08-23T00:00:00Z", "effective_at": None, "preview": True, "official_window": {"label": "end of Tuesday", "start_at": "2026-08-23T08:00:00Z", "end_at": "2026-08-24T08:00:00Z"}, "source": "live", "confidence": "medium", "reset_verification_status": "pending", "scope": "global"},
            {"id": "202", "url": "https://x.com/thsottiaux/status/202", "type": "reset", "group": "reset", "summary": "Landing within an hour", "localized_summary": "一小时内到达", "announced_at": "2026-08-20T00:00:00Z", "preview": True, "official_window": {"label": "within an hour", "start_at": "2026-08-20T00:00:00Z", "end_at": "2026-08-20T01:00:00Z"}, "source": "live", "confidence": "high", "reset_verification_status": "rejected", "scope": "global", "audience": []},
        ],
    }


class TiboRadarTests(unittest.TestCase):
    def test_codexradar_html_parser_supports_legacy_and_split_sections(self):
        for split in (False, True):
            collection = parse_codexradar_html(_html_fixture(split_sections=split))
            self.assertEqual(collection.source_name, "codexradar")
            self.assertEqual([post.post_id for post in collection.posts], ["101", "102"])
            self.assertEqual(collection.posts[0].relevance, RELEVANCE_DIRECT)
            self.assertEqual(collection.posts[0].translation, "所有人的额度都重置了。")
            self.assertEqual(collection.posts[1].relevance, RELEVANCE_NONE)

    def test_feed_classifier_promotes_strong_signals_and_excludes_false_wording(self):
        collection = parse_codex_reset_feed(_feed_fixture())
        by_id = {post.post_id: post for post in collection.posts}
        self.assertEqual(by_id["101"].relevance, RELEVANCE_DIRECT)
        self.assertEqual(by_id["105"].relevance, RELEVANCE_DIRECT)
        self.assertEqual(by_id["103"].relevance, RELEVANCE_INDIRECT)
        self.assertEqual(by_id["106"].relevance, RELEVANCE_NONE)
        self.assertEqual(by_id["104"].relevance, RELEVANCE_NONE)
        self.assertEqual(collection.metadata["active_signal"]["tweet_id"], "105")

    def test_timeline_maps_confirmed_observed_window_and_rejected(self):
        collection = parse_codex_reset_timeline(_timeline_fixture())
        by_id = {event.event_id: event for event in collection.events}
        self.assertEqual(by_id["201"].status, EVENT_CONFIRMED)
        self.assertEqual(by_id["203"].status, EVENT_OBSERVED)
        self.assertEqual(by_id["204"].status, EVENT_EXPECTED_WINDOW)
        self.assertEqual(by_id["202"].status, EVENT_REJECTED)

    def test_x_rss_parser_supports_rss_atom_json_and_rejects_html_error(self):
        rss_xml = """<?xml version="1.0" encoding="UTF-8"?>
        <rss version="2.0"><channel>
          <title>Twitter @thsottiaux</title>
          <item>
            <title>We will reset again tomorrow</title>
            <description><![CDATA[We will reset again tomorrow<br/>Stay tuned!]]></description>
            <pubDate>Tue, 29 Dec 2026 00:58:05 GMT</pubDate>
            <link>https://twitter.com/thsottiaux/status/9001</link>
          </item>
          <item>
            <title>Another guy</title>
            <description><![CDATA[RT @other: hello]]></description>
            <link>https://twitter.com/other/status/9999</link>
          </item>
          <item>
            <title>Coffee</title>
            <description><![CDATA[Morning coffee in SF]]></description>
            <pubDate>Tue, 29 Dec 2026 00:10:00 GMT</pubDate>
            <link>https://x.com/thsottiaux/status/9002</link>
          </item>
        </channel></rss>"""
        col = parse_x_rss_feed(rss_xml)
        self.assertEqual(col.source_name, SOURCE_X_RSS)
        self.assertEqual([p.post_id for p in col.posts], ["9001", "9002"])
        self.assertEqual(col.posts[0].url, "https://x.com/thsottiaux/status/9001")
        self.assertEqual(col.posts[0].relevance, RELEVANCE_DIRECT)
        self.assertEqual(col.posts[1].relevance, RELEVANCE_NONE)

        atom_xml = """<?xml version="1.0" encoding="UTF-8"?>
        <feed xmlns="http://www.w3.org/2005/Atom">
          <entry>
            <title>Usage limits note</title>
            <link href="https://x.com/thsottiaux/status/9003"/>
            <updated>2026-12-29T01:00:00Z</updated>
            <summary>Checking usage limits today</summary>
          </entry>
        </feed>"""
        atom_col = parse_x_rss_feed(atom_xml)
        self.assertEqual(atom_col.posts[0].post_id, "9003")
        self.assertEqual(atom_col.posts[0].relevance, RELEVANCE_INDIRECT)

        json_feed = '{"version":"https://jsonfeed.org/version/1.1","items":[{"id":"https://x.com/thsottiaux/status/9004","url":"https://x.com/thsottiaux/status/9004","content_text":"Plus reset is live now","date_published":"2026-12-29T02:00:00Z"}]}'
        json_col = parse_x_rss_feed(json_feed)
        self.assertEqual(json_col.posts[0].relevance, RELEVANCE_DIRECT)

        with self.assertRaises(Exception):
            parse_x_rss_feed("<html><body>Welcome to RSSHub 503</body></html>")
        self.assertEqual(classify_raw_tweet_relevance("I need to reset my sleep schedule"), RELEVANCE_NONE)

    def test_store_deduplicates_prioritizes_sources_and_fixes_empty_effective_at_sorting(self):
        with TemporaryDirectory() as tmp:
            store = TiboStore(Path(tmp) / "radar.db")
            try:
                # x-rss arrives first, then codex-reset, then codexradar
                store.upsert_post(
                    TiboPost(
                        "101",
                        "Reset limits for everyone.",
                        "https://x.com/thsottiaux/status/101",
                        relevance=RELEVANCE_DIRECT,
                        source_names=(SOURCE_X_RSS,),
                    )
                )
                for post in parse_codex_reset_feed(_feed_fixture()).posts:
                    store.upsert_post(post)
                for post in parse_codexradar_html(_html_fixture(split_sections=True)).posts:
                    store.upsert_post(post)

                merged = store.post_by_id("101")
                self.assertIsNotNone(merged)
                self.assertEqual(merged.analysis, "这是完成确认。")
                self.assertIn("codexradar", merged.source_names)
                self.assertIn("codex-reset", merged.source_names)
                self.assertIn("x-rss", merged.source_names)

                # Events without effective_at must still sort newest first by announced_at!
                for ev in parse_codex_reset_timeline(_timeline_fixture()).events:
                    store.upsert_event(ev)
                ordered = store.events(limit=10)
                self.assertEqual([e.event_id for e in ordered[:3]], ["204", "203", "201"])
                self.assertEqual(store.latest_completed().event_id, "203")
                self.assertEqual(store.latest_confirmed().event_id, "201")
            finally:
                store.close()

    def test_reset_only_subscription_filtering_sensitivity_and_event_merging(self):
        with TemporaryDirectory() as tmp:
            store = TiboStore(Path(tmp) / "radar.db")
            service = TiboRadarService(store, None)  # type: ignore[arg-type]
            try:
                base = datetime.now(timezone.utc) - timedelta(minutes=10)
                store.upsert_post(
                    TiboPost("100", "Seed", "https://x.com/thsottiaux/status/100", source_time=base, first_seen_at=base, relevance=RELEVANCE_DIRECT)
                )
                already, sub = store.subscribe("10001", "10001")
                self.assertFalse(already)
                self.assertEqual(sub.sensitivity, SENSITIVITY_ALL)

                # Insert: one irrelevant post, one indirect post, one direct post with matching event
                store.upsert_post(
                    TiboPost("101", "Coffee time", "https://x.com/thsottiaux/status/101", source_time=base + timedelta(minutes=1), first_seen_at=base + timedelta(minutes=1), relevance=RELEVANCE_NONE)
                )
                store.upsert_post(
                    TiboPost("102", "Checking rate limits", "https://x.com/thsottiaux/status/102", source_time=base + timedelta(minutes=2), first_seen_at=base + timedelta(minutes=2), relevance=RELEVANCE_INDIRECT)
                )
                store.upsert_post(
                    TiboPost("103", "We will reset again tomorrow", "https://x.com/thsottiaux/status/103", source_time=base + timedelta(minutes=3), first_seen_at=base + timedelta(minutes=3), relevance=RELEVANCE_DIRECT)
                )
                store.upsert_event(
                    ResetEvent("103", "We will reset again tomorrow", "https://x.com/thsottiaux/status/103", announced_at=base + timedelta(minutes=3), status=EVENT_EXPECTED_WINDOW, first_seen_at=base + timedelta(minutes=3))
                )

                # Default sensitivity ("all"): excludes "101" (none), includes "102" (indirect) and merged "103" (direct+event)
                items, posts, events = service.pending_alerts_for_subscription(sub)
                self.assertEqual([it.item_id for it in items], ["102", "103"])
                self.assertIsNotNone(items[1].post)
                self.assertIsNotNone(items[1].event)
                self.assertEqual([p.post_id for p in posts], ["102", "103"])
                self.assertEqual([e.event_id for e in events], ["103"])

                # Switch sensitivity to "direct": excludes both "101" and "102", keeps only "103"
                updated = store.set_subscription_sensitivity("10001", SENSITIVITY_DIRECT)
                self.assertIsNotNone(updated)
                self.assertEqual(updated.sensitivity, SENSITIVITY_DIRECT)
                items2, _, _ = service.pending_alerts_for_subscription(updated)
                self.assertEqual([it.item_id for it in items2], ["103"])
            finally:
                store.close()

    def test_legacy_event_baseline_and_late_archive(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "legacy.db"
            now = datetime.now(timezone.utc)
            store = TiboStore(path)
            store.upsert_event(ResetEvent("old", "old", "", announced_at=now, status=EVENT_CONFIRMED))
            store.subscribe("g", "g")
            store.conn.execute("DROP TABLE tibo_subscription_event_marks")
            store.conn.commit()
            store.close()
            store = TiboStore(path)
            try:
                store.upsert_event(ResetEvent(
                    "archive", "archive", "", announced_at=now - timedelta(days=400),
                    status=EVENT_CONFIRMED, first_seen_at=now,
                ))
                store.upsert_event(ResetEvent("new", "new", "", announced_at=now, status=EVENT_CONFIRMED))
                store.init_schema()
                pending = store.pending_events_for_subscription(
                    "g", [EVENT_CONFIRMED], since=now - timedelta(hours=1)
                )
                self.assertEqual([e.event_id for e in pending], ["new"])
            finally:
                store.close()

    def test_subscription_manager_permissions(self):
        group_event = SimpleNamespace(
            guild=SimpleNamespace(id="10001"),
            channel=SimpleNamespace(id="10001"),
            user=SimpleNamespace(id="20001"),
            member=SimpleNamespace(roles=[SimpleNamespace(id="admin", name="admin")]),
        )
        regular_event = SimpleNamespace(
            guild=SimpleNamespace(id="10001"),
            channel=SimpleNamespace(id="10001"),
            user=SimpleNamespace(id="20002"),
            member=SimpleNamespace(roles=[SimpleNamespace(id="member", name="member")]),
        )
        bot = SimpleNamespace(platform="onebot", self_id="bot1")
        with patch.object(GlobalConfig, "SUPERUSERS", set()):
            self.assertTrue(asyncio.run(_is_subscription_manager(bot, group_event, "10001", "20001")))
            self.assertFalse(asyncio.run(_is_subscription_manager(bot, regular_event, "10001", "20002")))
        with patch.object(GlobalConfig, "SUPERUSERS", {"20002"}):
            self.assertTrue(asyncio.run(_is_subscription_manager(bot, regular_event, "10001", "20002")))

    def test_service_status_does_not_promote_old_rejected_window(self):
        with TemporaryDirectory() as tmp:
            store = TiboStore(Path(tmp) / "radar.db")
            try:
                for event in parse_codex_reset_timeline(_timeline_fixture()).events:
                    store.upsert_event(event)
                service = TiboRadarService(store, None)  # type: ignore[arg-type]
                status = service.status(now=datetime(2026, 8, 26, 0, 0, tzinfo=timezone.utc))
                self.assertFalse(status.active)
                self.assertIn("暂无进行中", status.label)
            finally:
                store.close()

    def test_afterglow_documents_and_text_fallbacks_build_cleanly(self):
        now = datetime(2026, 12, 29, 2, 0, tzinfo=timezone.utc)
        post = TiboPost(
            "101",
            "We will reset again tomorrow",
            "https://x.com/thsottiaux/status/101",
            source_time=now - timedelta(hours=1),
            translation="我们明天会再次重置",
            analysis="预计新一轮全局额度重置将在次日落地。",
            relevance=RELEVANCE_DIRECT,
            phrases="reset again · tomorrow",
            source_names=("codexradar", "codex-reset"),
        )
        event = ResetEvent(
            "101",
            "We will reset again tomorrow",
            "https://x.com/thsottiaux/status/101",
            announced_at=now - timedelta(hours=1),
            window_start=now + timedelta(hours=6),
            window_end=now + timedelta(hours=30),
            window_label="end of Tuesday",
            status=EVENT_EXPECTED_WINDOW,
        )
        completed = ResetEvent(
            "100",
            "Ship a reset by 4pm PST.",
            "https://x.com/thsottiaux/status/100",
            announced_at=now - timedelta(hours=4),
            status=EVENT_OBSERVED,
            source_label="Operator observed",
        )
        states = [
            SourceState("codexradar", last_success_at=now, last_attempt_at=now),
            SourceState("codex-reset", last_success_at=now, last_attempt_at=now),
            SourceState("x-rss", last_attempt_at=now, last_error="503"),
        ]
        stats = {
            "sample_count": 69,
            "confirmed_count": 56,
            "observed_count": 13,
            "count_7d": 4,
            "count_30d": 8,
            "median_interval_hours": 31.6,
            "latest_interval_hours": 23.5,
            "beijing_hour_counts": {7: 7, 8: 6, 12: 6},
            "daily_28d": [{"date": f"2026-12-{d:02d}", "count": 1 if d in (26, 28) else 0, "confirmed": 0, "observed": 1 if d in (26, 28) else 0} for d in range(2, 30)],
        }
        status = TiboRadarService(TiboStore(Path("/tmp/tibo_doc_dummy.db")), None).status(now=now)  # type: ignore[arg-type]

        doc1 = build_overview_document(status=status, latest_completed=completed, stats=stats, posts=[post], source_states=states, now=now)
        doc2 = build_feed_document(posts=[post], mode_label="重置相关", source_states=states)
        doc3 = build_status_document(status=status, latest_completed=completed, latest_confirmed=None, source_states=states, now=now)
        doc4 = build_history_document(events=[event, completed], stats=stats, source_states=states, now=now)
        doc5 = build_alert_document(items=[RadarAlertItem("101", post=post, event=event)], sensitivity_label="全部重置信号（含疑似/间接）", source_states=states, now=now)

        for doc in (doc1, doc2, doc3, doc4, doc5):
            self.assertTrue(doc.version)
            self.assertIsNotNone(doc.root)

        overview_txt = format_overview_text(status=status, latest_completed=completed, stats=stats, posts=[post], source_health_lines=["CodexRadar：正常"], now=now)
        self.assertIn("Tibo 重置雷达总览", overview_txt)
        alert_txt = format_alert_text([RadarAlertItem("101", post=post, event=event)], sensitivity_label="全部重置信号（含疑似/间接）")
        self.assertIn("我们明天会再次重置", alert_txt)
        self.assertIn("https://x.com/thsottiaux/status/101", alert_txt)



    def test_quoted_link_book_lookup_and_hyw_yield(self):
        from otae_bot.messaging.link_book import LinkBook, LinkEntry

        book = LinkBook(ttl=60)
        ch = ("onebot", "3525876051", "183643844", "183643844")
        book.put(ch, "msg-99", [LinkEntry("我们明天会再次重置", "https://x.com/thsottiaux/status/101")], owner="tibo_radar")
        self.assertTrue(book.has(ch, "msg-99"))
        rec = book.get(ch, "msg-99", owner="tibo_radar")
        self.assertIsNotNone(rec)
        self.assertEqual(rec.items[0].url, "https://x.com/thsottiaux/status/101")
        # Fallback match even if guild_id omitted
        rec2 = book.get(("onebot", "3525876051", "", "183643844"), "msg-99", owner="tibo_radar")
        self.assertIsNotNone(rec2)
        self.assertIsNone(book.get(ch, "msg-99", owner="other_plugin"))



    def test_llm_response_parser_and_cryptic_x_rss_enrichment(self):
        from plugins.tibo_radar.client import CollectionResult, SourceCollection
        from plugins.tibo_radar.llm import LlmEnrichment, parse_llm_response

        parsed = parse_llm_response(
            '```json\n{"relevance":"direct","translation":"今天 PST 下午 4 点按下了按钮。","analysis":"Tibo 用按下按钮暗指新一轮重置已触发。","phrases":["4pm PST","something was pressed"]}\n```'
        )
        self.assertEqual(parsed.relevance, RELEVANCE_DIRECT)
        self.assertEqual(parsed.translation, "今天 PST 下午 4 点按下了按钮。")
        self.assertEqual(parsed.phrases, "4pm PST · something was pressed")

        # Invalid relevance gracefully falls back
        parsed2 = parse_llm_response('{"relevance":"bogus","translation":"测试","analysis":"解读"}', fallback_relevance=RELEVANCE_INDIRECT)
        self.assertEqual(parsed2.relevance, RELEVANCE_INDIRECT)

        class FakeClient:
            async def collect(self, *, force: bool = False):
                now = datetime.now(timezone.utc)
                return CollectionResult(
                    [
                        SourceCollection(
                            SOURCE_X_RSS,
                            [
                                TiboPost(
                                    "88801",
                                    "At 4pm PST today, something was pressed. It takes 10-15 minutes for the world to notice.",
                                    "https://x.com/thsottiaux/status/88801",
                                    source_time=now,
                                    relevance=RELEVANCE_NONE,
                                    source_names=(SOURCE_X_RSS,),
                                )
                            ],
                            [],
                            SourceState(SOURCE_X_RSS, last_success_at=now, last_attempt_at=now),
                        )
                    ]
                )

        class FakeLlm:
            enabled = True
            max_per_refresh = 6
            calls = 0

            async def analyze_post(self, post: TiboPost):
                self.calls += 1
                return LlmEnrichment(
                    relevance=RELEVANCE_DIRECT,
                    translation="今天太平洋时间下午 4 点按下了开关，10–15 分钟后生效。",
                    analysis="Tibo 以按下开关暗指本轮重置已触发。",
                    phrases="4pm PST · something was pressed",
                )

        with TemporaryDirectory() as tmp:
            store = TiboStore(Path(tmp) / "llm.db")
            llm = FakeLlm()
            svc = TiboRadarService(store, FakeClient(), llm=llm)  # type: ignore[arg-type]
            try:
                store.subscribe("g1", "g1")
                # First refresh: x-rss cryptic post is analyzed by LLM and promoted to direct!
                self.assertTrue(asyncio.run(svc.refresh()))
                self.assertEqual(llm.calls, 1)
                saved = store.post_by_id("88801")
                self.assertEqual(saved.relevance, RELEVANCE_DIRECT)
                self.assertIn("按下开关", saved.analysis)
                self.assertIn("4 点", saved.translation)

                # Eligible for reset-only subscription push immediately!
                sub = store.subscription("g1")
                items, _, _ = svc.pending_alerts_for_subscription(sub)
                self.assertEqual([it.item_id for it in items], ["88801"])

                # Second refresh: same post from x-rss does NOT call LLM again and does NOT downgrade relevance!
                self.assertTrue(asyncio.run(svc.refresh()))
                self.assertEqual(llm.calls, 1)
                self.assertEqual(store.post_by_id("88801").relevance, RELEVANCE_DIRECT)
            finally:
                store.close()

        from plugins.tibo_radar.llm import TiboLlmAnalyzer, _completions_url

        sample_post = TiboPost("500", "We will reset again tomorrow", "https://x.com/thsottiaux/status/500")
        mistral = TiboLlmAnalyzer(api_key="test", base_url="https://api.mistral.ai/v1", model="mistral-5-flash")
        m_payload = mistral._build_payload(sample_post, url=_completions_url(mistral.base_url))
        self.assertNotIn("metadata", m_payload)
        self.assertEqual(m_payload.get("prompt_cache_key"), "tibo-radar-v2")

        deepseek = TiboLlmAnalyzer(api_key="test", base_url="https://api.deepseek.com", model="deepseek-v4-flash")
        d_payload = deepseek._build_payload(sample_post, url=_completions_url(deepseek.base_url))
        self.assertNotIn("metadata", d_payload)
        self.assertNotIn("prompt_cache_key", d_payload)


TIBO_SCENARIOS = r"""
import io
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import AsyncMock, patch
from PIL import Image as PILImage
from satori import Member, Role, User
from otae_bot.infrastructure.rendering.afterglow import RenderUnavailable
from plugins.tibo_radar.models import EVENT_CONFIRMED, EVENT_OBSERVED, RELEVANCE_DIRECT, RELEVANCE_INDIRECT, ResetEvent, TiboPost
from plugins.tibo_radar.store import TiboStore

tibo = plugin('plugins.tibo_radar.handlers')
buf = io.BytesIO()
PILImage.new('RGB', (2, 2)).save(buf, format='PNG')
PNG = buf.getvalue()
NOW = datetime(2026, 8, 21, 1, 0, tzinfo=timezone.utc)
ADMIN = Member(user=User('admin-1'), roles=[Role('admin', '群管理员')])
REGULAR = Member(user=User('member-1'), roles=[])

def posts(n):
    return [TiboPost(str(i), f'Reset post {i}', f'https://x.com/thsottiaux/status/{i}', NOW, f'译文 {i}', f'解读 {i}', RELEVANCE_DIRECT if i % 2 == 0 else RELEVANCE_INDIRECT) for i in range(n)]

def events(n):
    return [ResetEvent(str(i), f'Reset {i}', f'https://x.com/thsottiaux/status/{i}', NOW, NOW, status=EVENT_OBSERVED if i == 0 else EVENT_CONFIRMED) for i in range(n)]

def is_img(msg, link_contains=''):
    return msg.startswith('<img') and (not link_contains or link_contains in msg)

async def main():
    td = tempfile.TemporaryDirectory()
    tmp_store = TiboStore(Path(td.name) / 'tibo.db')
    tibo.store = tmp_store
    tibo.service.store = tmp_store
    tibo._last_manual_refresh_monotonic = 0.0
    service = tibo.service

    # 帮助与未知命令
    for text in ('/tibo 帮助', '/tibo help', '/雷达 帮助'):
        out = await say(text)
        assert len(out) == 1 and 'Tibo 重置雷达使用说明' in out[0], out
    out = await say('/tibo 瞎写的')
    assert len(out) == 1 and out[0].startswith('未识别的子命令'), out

    renders = []
    async def fake_overview(**kw): renders.append(('overview',)); return PNG
    async def fake_feed(**kw): renders.append(('feed', kw.get('mode_label', ''), kw.get('page', ''))); return PNG
    async def fake_status(**kw): renders.append(('status',)); return PNG
    async def fake_history(**kw): renders.append(('history', kw.get('page', ''))); return PNG

    with patch.object(tibo, 'render_overview_card', fake_overview), \
         patch.object(tibo, 'render_feed_card', fake_feed), \
         patch.object(tibo, 'render_status_card', fake_status), \
         patch.object(tibo, 'render_history_card', fake_history), \
         patch.object(service, 'is_cache_stale', lambda *_a, **_kw: False), \
         patch.object(service, 'refresh', AsyncMock(return_value=True)):

        # 总览别名
        for text in ('/tibo', '/雷达', '/tibo overview', '/tibo 概览'):
            sent = await say(text)
            assert len(sent) == 1 and is_img(sent[0]) and renders[-1] == ('overview',), (text, sent, renders)

        # 动态（参数校验、模式筛选、分页）
        err = await say('/tibo 动态 abc')
        assert len(err) == 1 and '用法：/tibo 动态' in err[0], err
        asked = []
        with patch.object(service, 'latest_posts', lambda limit=5, mode='relevant': asked.append((limit, mode)) or posts(limit)):
            sent = await say('/tibo 动态')
            assert asked[-1] == (5, 'relevant') and len(sent) == 1 and is_img(sent[0]), sent
            sent = await say('/tibo 动态 直接 7')
            assert asked[-1] == (7, 'direct') and len(sent) == 2 and renders[-2:] == [('feed', '仅直接信号', '1/2'), ('feed', '仅直接信号', '2/2')], (sent, renders)
            sent = await say('/tibo 动态 全部 3')
            assert asked[-1] == (3, 'all') and renders[-1] == ('feed', '全部动态', ''), renders

        # 状态与最近
        with patch.object(service, 'latest_completed', lambda: events(1)[0]):
            for text in ('/tibo 状态', '/tibo reset', '/tibo 最近', '/tibo last'):
                sent = await say(text)
                assert len(sent) == 1 and is_img(sent[0]) and 'https://x.com/' not in sent[0] and renders[-1] == ('status',), (text, sent)

        # 历史
        err = await say('/tibo 历史 0')
        assert len(err) == 1 and '用法：/tibo 历史' in err[0], err
        with patch.object(service, 'history', lambda limit=6: events(limit)):
            sent = await say('/tibo 历史 7')
            assert len(sent) == 2 and renders[-2:] == [('history', '1/2'), ('history', '2/2')], (sent, renders)

        # 手动刷新 + 冷却
        sent = await say('/tibo 刷新')
        assert len(sent) == 1 and is_img(sent[0]) and renders[-1] == ('overview',), sent
        cd = await say('/tibo refresh')
        assert len(cd) == 1 and '刚刚已刷新过' in cd[0], cd

    # Afterglow 不可用时平滑降级为纯文本
    with patch.object(tibo, 'render_overview_card', AsyncMock(side_effect=RenderUnavailable('offline'))), \
         patch.object(service, 'is_cache_stale', lambda *_a, **_kw: False):
        sent = await say('/tibo')
        assert len(sent) == 1 and isinstance(sent[0], str) and 'Tibo 重置雷达总览' in sent[0], sent

    # 订阅 & 灵敏度切换
    for text in ('/tibo 订阅', '/tibo 取消订阅', '/tibo 订阅状态', '/tibo 灵敏度 直接'):
        out = await say(text, private=True, user='admin-1')
        assert len(out) == 1 and '群聊' in out[0], (text, out)
    for text in ('/tibo subscribe', '/tibo unsub', '/tibo 灵敏度 直接'):
        out = await say(text, user='member-1', member=REGULAR)
        assert len(out) == 1 and '群主' in out[0], (text, out)

    from otae_bot.config import settings
    with settings.override({'otae': {'accounts': [{'id': 'qq:test-bot', 'proactive': False}]}}):
        assert '本群无法开启自动推送' in (await say('/tibo 订阅', group='300', user='admin-1', member=ADMIN))[0]
        assert tibo.store.subscription('300') is None

    out = await say('/tibo 订阅', group='300', user='admin-1', member=ADMIN)
    assert len(out) == 1 and '含疑似/间接' in out[0], out
    assert tibo.store.subscription('300').sensitivity == 'all'

    out = await say('/tibo 灵敏度 直接', group='300', user='admin-1', member=ADMIN)
    assert len(out) == 1 and '仅直接与明确重置信号' in out[0], out
    assert tibo.store.subscription('300').sensitivity == 'direct'

    out = await say('/tibo 订阅 状态', group='300')
    assert len(out) == 1 and '推送灵敏度：仅直接与明确重置信号' in out[0], out

    out = await say('/tibo 退订', group='300', user='admin-1', member=ADMIN)
    assert len(out) == 1 and '已关闭' in out[0], out
    print('ALL-OK')

run(main())
"""


class TiboDispatchTests(unittest.TestCase):
    def test_tibo_command_through_the_real_event_path(self):
        from tests.support.dispatch import run_scenarios

        result = run_scenarios(TIBO_SCENARIOS)
        output = result.stdout + result.stderr
        self.assertEqual(result.returncode, 0, output[-6000:])
        self.assertIn("ALL-OK", result.stdout)


if __name__ == "__main__":
    unittest.main()
