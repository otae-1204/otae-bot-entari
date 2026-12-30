from __future__ import annotations

import asyncio
import sqlite3
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from plugins.tibo_radar import handlers
from plugins.tibo_radar.delivery import fallback_text
from plugins.tibo_radar.models import (
    EVENT_CONFIRMED,
    EVENT_EXPECTED_WINDOW,
    RELEVANCE_DIRECT,
    RELEVANCE_INDIRECT,
    RELEVANCE_NONE,
    SENSITIVITY_DIRECT,
    RadarAlertItem,
    ResetEvent,
    TiboPost,
)
from plugins.tibo_radar.store import TiboStore


PNG = b"\x89PNG\r\n\x1a\nfixture"
START = datetime(2026, 1, 1, tzinfo=timezone.utc)


def post(index: int, *, relevance: str = RELEVANCE_DIRECT) -> TiboPost:
    return TiboPost(
        str(index).zfill(5),
        f"Public sample {index}",
        f"https://x.com/thsottiaux/status/{index}",
        source_time=START + timedelta(seconds=index),
        first_seen_at=START + timedelta(seconds=index),
        translation="中文样例",
        analysis="仅为测试",
        relevance=relevance,
    )


def account():
    return SimpleNamespace(
        adapter="test",
        config=SimpleNamespace(timeout=30),
        protocol=SimpleNamespace(
            send_message=AsyncMock(return_value=[SimpleNamespace(id="receipt")]),
        ),
    )


@pytest.fixture
def radar(tmp_path, monkeypatch):
    store = TiboStore(tmp_path / "radar.db")
    store.upsert_post(post(0))
    store.subscribe("group", "channel")
    monkeypatch.setattr(handlers, "store", store)
    monkeypatch.setattr(handlers.service, "store", store)
    monkeypatch.setattr(handlers, "render_alert_card", AsyncMock(return_value=PNG))
    monkeypatch.setattr(handlers, "_notification_lock", asyncio.Lock())
    monkeypatch.setattr(handlers, "_refresh_notify_lock", asyncio.Lock())
    monkeypatch.setattr(handlers, "_delivery_accounts", {})
    monkeypatch.setattr(handlers, "SUBSCRIPTION_BATCH", 20)
    monkeypatch.setattr(handlers, "SUBSCRIPTION_MAX_PAGES", 1)

    async def in_every_group(group_id, preferred):
        return preferred

    monkeypatch.setattr(handlers, "_unbound_account", in_every_group)
    yield store
    store.close()


def notify(bot):
    asyncio.run(handlers._notify_subscriptions(bot))


def test_irrelevant_posts_are_never_pushed(radar):
    bot = account()
    radar.upsert_post(post(1, relevance=RELEVANCE_NONE))
    notify(bot)
    assert bot.protocol.send_message.await_count == 0
    assert radar.subscription("group").last_notified_post_id == post(0).post_id


def test_sensitivity_default_includes_indirect_and_direct_mode_filters_it_out(radar):
    bot = account()
    radar.upsert_post(post(1, relevance=RELEVANCE_INDIRECT))
    notify(bot)
    assert bot.protocol.send_message.await_count == 1
    assert radar.subscription("group").last_notified_post_id == post(1).post_id

    radar.set_subscription_sensitivity("group", SENSITIVITY_DIRECT)
    radar.upsert_post(post(2, relevance=RELEVANCE_INDIRECT))
    notify(bot)
    assert bot.protocol.send_message.await_count == 1  # indirect filtered out in direct mode

    radar.upsert_post(post(3, relevance=RELEVANCE_DIRECT))
    notify(bot)
    assert bot.protocol.send_message.await_count == 2
    assert radar.subscription("group").last_notified_post_id == post(3).post_id


def test_event_status_upgrade_triggers_new_alert_without_duplicating_same_post(radar):
    bot = account()
    now = datetime.now(timezone.utc)
    p = TiboPost(
        "50001",
        "We will reset again tomorrow",
        "https://x.com/thsottiaux/status/50001",
        source_time=now,
        first_seen_at=now,
        translation="明天会再次重置",
        relevance=RELEVANCE_DIRECT,
    )
    ev_window = ResetEvent(
        "50001",
        "We will reset again tomorrow",
        "https://x.com/thsottiaux/status/50001",
        announced_at=now,
        status=EVENT_EXPECTED_WINDOW,
        first_seen_at=now,
    )
    radar.upsert_post(p)
    radar.upsert_event(ev_window)
    notify(bot)
    # Post + event with same ID merged into ONE message
    assert bot.protocol.send_message.await_count == 1

    # Next cycle: no change -> no duplicate push
    notify(bot)
    assert bot.protocol.send_message.await_count == 1

    # Event upgrades from expected_window -> confirmed -> triggers a fresh push!
    ev_done = ResetEvent(
        "50001",
        "We will reset again tomorrow",
        "https://x.com/thsottiaux/status/50001",
        announced_at=now,
        effective_at=now + timedelta(minutes=30),
        status=EVENT_CONFIRMED,
        first_seen_at=now,
    )
    radar.upsert_event(ev_done)
    notify(bot)
    assert bot.protocol.send_message.await_count == 2


def test_suppression_preserves_cursor_without_retry_or_text_fallback(radar, monkeypatch):
    from otae_bot.delivery import DeliveryResult, SUPPRESSED
    from plugins.tibo_radar import delivery

    bot = account()
    send = AsyncMock(return_value=DeliveryResult(SUPPRESSED, bot, feature_off=True))
    monkeypatch.setattr(delivery, "deliver", send)
    radar.upsert_post(post(1))
    notify(bot)
    send.assert_awaited_once()
    saved = radar.subscription("group")
    assert saved.last_notified_post_id == post(0).post_id
    assert saved.delivery_failures == 0 and saved.retry_after is None


def test_repeated_updates_deliver_without_restart(radar):
    bot = account()
    for index in range(1, 6):
        radar.upsert_post(post(index))
        notify(bot)
        assert radar.subscription("group").last_notified_post_id == post(index).post_id
    assert bot.protocol.send_message.await_count == 5
    notify(bot)
    assert bot.protocol.send_message.await_count == 5


@pytest.mark.parametrize("failure", ["render", "image_send"])
def test_image_failure_delivers_text_then_advances_cursor(radar, monkeypatch, failure):
    bot = account()
    if failure == "render":
        monkeypatch.setattr(handlers, "render_alert_card", AsyncMock(side_effect=RuntimeError("render failed")))
    else:
        bot.protocol.send_message.side_effect = [RuntimeError("media rejected"), [SimpleNamespace(id="text")]]
    radar.upsert_post(post(1))
    notify(bot)
    saved = radar.subscription("group")
    assert saved.last_notified_post_id == post(1).post_id
    assert saved.last_delivery_mode == "text"
    sent = str(bot.protocol.send_message.await_args.args[1])
    assert "中文样例" in sent and post(1).url in sent and "Tibo 重置信号推送" in sent
    count = bot.protocol.send_message.await_count
    notify(bot)
    assert bot.protocol.send_message.await_count == count


def test_no_receipt_keeps_cursor_and_does_not_bypass_send_hook(radar):
    bot = account()
    bot.protocol.send_message.return_value = []
    radar.upsert_post(post(1))
    notify(bot)
    assert radar.subscription("group").last_notified_post_id == post(0).post_id
    assert radar.subscription("group").last_delivery_error == "DeliveryNotAcknowledged"
    assert bot.protocol.send_message.await_count == 1


def test_all_sends_fail_and_backoff_survives_restart(radar, monkeypatch):
    bot = account()
    bot.protocol.send_message.side_effect = RuntimeError("offline")
    radar.upsert_post(post(1))
    notify(bot)
    saved = radar.subscription("group")
    assert saved.last_notified_post_id == post(0).post_id
    assert saved.delivery_failures == 1 and saved.retry_after is not None
    assert bot.protocol.send_message.await_count == 2
    reopened = TiboStore(radar.db_path)
    try:
        monkeypatch.setattr(handlers, "store", reopened)
        monkeypatch.setattr(handlers.service, "store", reopened)
        notify(bot)
        assert bot.protocol.send_message.await_count == 2
    finally:
        reopened.close()


def test_retry_recovers_and_clears_failure_state(radar):
    bot = account()
    radar.upsert_post(post(1))
    radar.mark_subscription_failed("group", "TimeoutError", now=START - timedelta(hours=2))
    notify(bot)
    saved = radar.subscription("group")
    assert saved.last_notified_post_id == post(1).post_id
    assert saved.delivery_failures == 0 and saved.retry_after is None and saved.last_delivery_error == ""


def test_backlog_is_bounded_and_unsent_posts_are_not_discarded(radar):
    bot = account()
    for index in range(1, 8):
        radar.upsert_post(post(index))
    notify(bot)
    assert bot.protocol.send_message.await_count == 1
    assert radar.subscription("group").last_notified_post_id == post(3).post_id
    notify(bot)
    assert radar.subscription("group").last_notified_post_id == post(6).post_id
    notify(bot)
    assert radar.subscription("group").last_notified_post_id == post(7).post_id


def test_successful_cursor_survives_restart(radar, monkeypatch):
    bot = account()
    radar.upsert_post(post(1))
    notify(bot)
    reopened = TiboStore(radar.db_path)
    try:
        monkeypatch.setattr(handlers, "store", reopened)
        monkeypatch.setattr(handlers.service, "store", reopened)
        notify(bot)
        assert bot.protocol.send_message.await_count == 1
    finally:
        reopened.close()


def test_partial_batch_keeps_acknowledged_progress(radar, monkeypatch):
    monkeypatch.setattr(handlers, "SUBSCRIPTION_MAX_PAGES", 2)
    bot = account()
    bot.protocol.send_message.side_effect = [[SimpleNamespace(id="p1")], RuntimeError("img2"), RuntimeError("txt2")]
    for index in range(1, 7):
        radar.upsert_post(post(index))
    notify(bot)
    saved = radar.subscription("group")
    assert saved.last_notified_post_id == post(3).post_id
    assert saved.delivery_failures == 1


def test_overlapping_notifications_send_once(radar, monkeypatch):
    bot = account()
    radar.upsert_post(post(1))
    gate = asyncio.Event()

    async def slow_render(**kwargs):
        await gate.wait()
        return PNG

    monkeypatch.setattr(handlers, "render_alert_card", slow_render)

    async def run():
        first = asyncio.create_task(handlers._notify_subscriptions(bot))
        await asyncio.sleep(0)
        second = asyncio.create_task(handlers._notify_subscriptions(bot))
        gate.set()
        await asyncio.gather(first, second)

    asyncio.run(run())
    assert bot.protocol.send_message.await_count == 1


@pytest.mark.parametrize("failure", ["false", "exception"])
def test_pending_delivery_survives_source_outage(radar, monkeypatch, failure):
    bot = account()
    radar.upsert_post(post(1))
    refresh = AsyncMock(return_value=False) if failure == "false" else AsyncMock(side_effect=RuntimeError("down"))
    monkeypatch.setattr(handlers.service, "refresh", refresh)
    asyncio.run(handlers._refresh_and_notify(bot))
    assert radar.subscription("group").last_notified_post_id == post(1).post_id


def test_source_outage_does_not_initialize_empty_subscription(tmp_path, monkeypatch):
    store = TiboStore(tmp_path / "empty.db")
    store.subscribe("empty")
    monkeypatch.setattr(handlers, "store", store)
    monkeypatch.setattr(handlers.service, "store", store)
    try:
        asyncio.run(handlers._notify_subscriptions(account(), initialize_baselines=False))
        assert store.subscription("empty").baseline_pending is True
    finally:
        store.close()


def test_outbound_media_protocol_across_three_cycles(radar, monkeypatch):
    from arclet.entari.session import EntariProtocol
    from arclet.letoderea import Scope, use

    from otae_bot.pipeline import outbound_media

    bot = account()
    sent = []
    uploads = []

    async def api(action, params, **kwargs):
        if kwargs.get("multipart"):
            (key, payload), = [(k, v) for k, v in params.items() if isinstance(v, dict)]
            assert payload["value"].startswith(b"\x89PNG\r\n\x1a\n")
            uploads.append(params["channel_id"])
            return {key: f"internal:tibo/{len(sent)}.png"}
        assert 'src="internal:tibo/' in params["content"]
        sent.append(params["content"])
        return [{"id": str(len(sent)), "content": params["content"]}]

    async def run():
        from arclet.letoderea import utils as events

        monkeypatch.setattr(events._EventSystem, "loop", asyncio.get_running_loop())
        scope = Scope.of("test-tibo-outbound-media")
        with scope.context():
            use(outbound_media.publisher, outbound_media.rewrite_outbound_media)
        bot.self_info = SimpleNamespace(features=["message.create", "upload.create"])
        bot.protocol = EntariProtocol(bot)
        bot.protocol.call_api = api
        try:
            for index in range(1, 4):
                radar.upsert_post(post(index))
                await handlers._notify_subscriptions(bot)
                assert radar.subscription("group").last_notified_post_id == post(index).post_id
        finally:
            await scope.cleanup()
            await bot.protocol.session.close()

    asyncio.run(run())
    assert len(sent) == 3
    assert uploads == ["channel"] * 3


def test_cycle_lock_covers_startup_and_scheduler(radar, monkeypatch):
    bot = account()
    radar.upsert_post(post(1))
    gate = asyncio.Event()

    async def slow_refresh():
        await gate.wait()
        return True

    monkeypatch.setattr(handlers.service, "refresh", slow_refresh)

    async def run():
        first = asyncio.create_task(handlers._refresh_and_notify(bot))
        await asyncio.sleep(0)
        second = asyncio.create_task(handlers._refresh_and_notify(bot))
        gate.set()
        await asyncio.gather(first, second)

    asyncio.run(run())
    assert bot.protocol.send_message.await_count == 1


def test_cancellation_never_falls_back_or_advances(radar, monkeypatch):
    radar.upsert_post(post(1))
    bot = account()
    monkeypatch.setattr(handlers, "render_alert_card", AsyncMock(side_effect=asyncio.CancelledError))
    with pytest.raises(asyncio.CancelledError):
        notify(bot)
    assert bot.protocol.send_message.await_count == 0
    assert radar.subscription("group").last_notified_post_id == post(0).post_id
    assert radar.subscription("group").delivery_failures == 0


def test_fallback_text_is_bounded_and_keeps_each_source():
    items = [RadarAlertItem(str(i), post=post(i)) for i in range(3)]
    for item in items:
        item.post.text = item.post.translation = item.post.analysis = "长文本" * 2000
    text = fallback_text(items, sensitivity_label="全部重置信号（含疑似/间接）")
    assert len(text) < 3500
    assert all(item.url in text for item in items)


def test_cursor_cannot_move_backwards(radar):
    radar.mark_subscription_delivered("group", (START + timedelta(seconds=3)).isoformat(), post(3).post_id)
    radar.mark_subscription_delivered("group", (START + timedelta(seconds=1)).isoformat(), post(1).post_id)
    assert radar.subscription("group").last_notified_post_id == post(3).post_id


def test_schema_migration_preserves_subscription_cursor(tmp_path):
    path = tmp_path / "legacy.db"
    with sqlite3.connect(path) as connection:
        connection.execute(
            "CREATE TABLE tibo_subscriptions (group_id TEXT PRIMARY KEY,channel_id TEXT NOT NULL,enabled INTEGER NOT NULL,last_notified_at TEXT NOT NULL,last_notified_post_id TEXT NOT NULL,subscribed_at TEXT NOT NULL,updated_at TEXT NOT NULL)"
        )
        connection.execute(
            "INSERT INTO tibo_subscriptions VALUES ('g','c',1,?,'00001',?,'')",
            (START.isoformat(), START.isoformat()),
        )
    store = TiboStore(path)
    try:
        saved = store.subscription("g")
        assert saved.last_notified_post_id == "00001"
        assert saved.last_notified_at == START
        assert saved.sensitivity == "all"
        assert saved.delivery_failures == 0 and saved.retry_after is None
    finally:
        store.close()
