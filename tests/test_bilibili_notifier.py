from __future__ import annotations

import asyncio
import json
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Callable

import pytest
from loguru import logger

from otae_bot.config import settings
from tests.support.loaders import _load_bili_new_module


CLOCK_START = 1_800_000_000
HOUR = 3600


@dataclass(slots=True)
class OutboxRow:
    """Mirror of the row shape agreed with the store (refactor plan 5.3)."""

    id: int
    event_key: str
    kind: str
    uid: str
    card_type: str
    subscriber_type: str
    subscriber_id: str
    card_json: str
    created_at: int
    attempts: int
    next_attempt_at: int
    last_error: str = ""


class FakeClock:
    """Injected clock; tests advance it instead of patching time.time."""

    def __init__(self, start: int = CLOCK_START) -> None:
        self.now = float(start)

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


class FakeStore:
    """In-memory stand-in for the outbox half of BiliStore.

    Only the six async methods the notifier is allowed to call are provided.
    Rows are kept in the order the poller would have written them, and
    due_outbox keeps the documented rule: for every recipient only the lowest
    id is a candidate, and a recipient whose head record is still waiting for
    its retry does not hand out any later record.
    """

    def __init__(
        self, rows: dict[int, dict[str, Any]] | None = None, next_id: int = 1
    ) -> None:
        self.rows: dict[int, dict[str, Any]] = dict(rows or {})
        self._next_id = next_id

    # -- test helpers ------------------------------------------------------

    def add(
        self,
        card: Any,
        *,
        event_key: str | None = None,
        subscriber_type: str = "group",
        subscriber_id: str = "900",
        kind: str = "live",
        uid: str = "123",
        created_at: int | None = None,
        attempts: int = 0,
        next_attempt_at: int | None = None,
        last_error: str = "",
    ) -> int:
        row_id = self._next_id
        self._next_id += 1
        created = CLOCK_START if created_at is None else int(created_at)
        self.rows[row_id] = {
            "id": row_id,
            "event_key": event_key or f"{kind}:{uid}:{card.card_type}",
            "kind": kind,
            "uid": uid,
            "card_type": card.card_type,
            "subscriber_type": subscriber_type,
            "subscriber_id": subscriber_id,
            "card_json": json.dumps(asdict(card), ensure_ascii=False),
            "created_at": created,
            "attempts": int(attempts),
            "next_attempt_at": created
            if next_attempt_at is None
            else int(next_attempt_at),
            "last_error": last_error,
        }
        return row_id

    def snapshot(self, row_id: int) -> dict[str, Any] | None:
        row = self.rows.get(row_id)
        return dict(row) if row is not None else None

    def dump(self) -> tuple[dict[int, dict[str, Any]], int]:
        return ({key: dict(value) for key, value in self.rows.items()}, self._next_id)

    @classmethod
    def reload(cls, dumped: tuple[dict[int, dict[str, Any]], int]) -> FakeStore:
        """Simulates closing the database and opening it again."""
        rows, next_id = dumped
        return cls(rows, next_id)

    # -- BiliStore outbox API ---------------------------------------------

    async def due_outbox(self, now: int, limit: int) -> list[OutboxRow]:
        """Same rule as the real store: at most one record per recipient.

        The head record is the lowest id of that recipient, whether or not it
        is due yet; a recipient whose head is still backing off yields nothing.
        """
        heads: dict[tuple[str, str], dict[str, Any]] = {}
        for row in sorted(self.rows.values(), key=lambda item: item["id"]):
            heads.setdefault((row["subscriber_type"], row["subscriber_id"]), row)
        due = [row for row in heads.values() if row["next_attempt_at"] <= now]
        due.sort(key=lambda item: item["id"])
        return [OutboxRow(**row) for row in due[:limit]]

    async def outbox_done(self, row_id: int) -> None:
        self.rows.pop(row_id, None)

    async def outbox_retry(
        self, row_id: int, *, attempts: int, next_attempt_at: int, error: str
    ) -> None:
        row = self.rows[row_id]
        row["attempts"] = int(attempts)
        row["next_attempt_at"] = int(next_attempt_at)
        row["last_error"] = error

    async def outbox_drop(self, row_id: int) -> None:
        self.rows.pop(row_id, None)

    async def outbox_expire(self, now: int, max_age: dict[str, int]) -> int:
        expired = [
            row
            for row in self.rows.values()
            if now - row["created_at"] >= int(max_age.get(row["card_type"], 24 * HOUR))
        ]
        for row in expired:
            del self.rows[row["id"]]
        return len(expired)

    async def outbox_count(self) -> int:
        return len(self.rows)

    async def outbox_backlog_leader(self) -> tuple[str, str, int] | None:
        held: dict[tuple[str, str], int] = {}
        for row in self.rows.values():
            key = (row["subscriber_type"], row["subscriber_id"])
            held[key] = held.get(key, 0) + 1
        if not held:
            return None
        (subscriber_type, subscriber_id), count = max(
            held.items(), key=lambda item: (item[1], item[0])
        )
        return (subscriber_type, subscriber_id, count)


def _models():
    return _load_bili_new_module("models")


def _notifier_module():
    return _load_bili_new_module("notifier")


def _card(card_type: str = "live_on", **kwargs: Any):
    models = _models()
    payload = {"title": card_type, "uid": "123", "url": "https://live.bilibili.com/1"}
    payload.update(kwargs)
    return models.BiliCard(card_type, **payload)


class Recorder:
    """Injectable send/render pair that records what the notifier did."""

    def __init__(
        self,
        *,
        fail: Callable[[Any], bool] | None = None,
        delay: float = 0.0,
        render_delay: float = 0.0,
    ) -> None:
        self.sent: list[tuple[int, str]] = []
        self.renders: list[str] = []
        self.attempts: list[tuple[int, str]] = []
        self.inflight = 0
        self.max_inflight = 0
        self._fail = fail
        self._delay = delay
        self._render_delay = render_delay

    async def render(self, card: Any) -> bytes:
        self.renders.append(card.card_type)
        if self._render_delay:
            await asyncio.sleep(self._render_delay)
        return f"png:{card.card_type}".encode()

    async def send(self, row: Any, png: bytes) -> None:
        self.attempts.append((row.id, row.subscriber_id))
        self.inflight += 1
        self.max_inflight = max(self.max_inflight, self.inflight)
        try:
            if self._delay:
                await asyncio.sleep(self._delay)
            if self._fail is not None and self._fail(row):
                raise RuntimeError(f"send failed for {row.subscriber_id}")
            self.sent.append((row.id, row.subscriber_id))
        finally:
            self.inflight -= 1


def _build(store: FakeStore, recorder: Recorder, clock: FakeClock, **kwargs: Any):
    module = _notifier_module()
    return module.Notifier(
        store, render=recorder.render, send=recorder.send, clock=clock, **kwargs
    )


async def _wait_until(predicate: Callable[[], bool], *, timeout: float = 10.0) -> None:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while loop.time() < deadline:
        if predicate():
            return
        await asyncio.sleep(0.005)
    raise AssertionError("condition was not met in time")


class LogCapture:
    """Collects loguru messages so retry/drop logging can be asserted."""

    def __init__(self, level: str = "DEBUG") -> None:
        self.records: list[dict[str, Any]] = []

        def sink(message: Any) -> None:
            record = message.record
            self.records.append(
                {"level": record["level"].name, "message": record["message"]}
            )

        self._sink_id = logger.add(sink, level=level, format="{message}")

    def close(self) -> None:
        logger.remove(self._sink_id)

    def messages(self, level: str | None = None) -> list[str]:
        return [
            item["message"]
            for item in self.records
            if level is None or item["level"] == level
        ]


@pytest.fixture
def logs():
    capture = LogCapture()
    try:
        yield capture
    finally:
        capture.close()


# ---------------------------------------------------------------------------
# retry / give up
# ---------------------------------------------------------------------------


def test_retry_backoff_grows_to_the_cap_then_drops_the_record(logs):
    async def scenario() -> None:
        clock = FakeClock()
        store = FakeStore()
        row_id = store.add(_card("live_on"), subscriber_id="900")
        recorder = Recorder(fail=lambda row: True)
        notifier = _build(store, recorder, clock, concurrency=1)
        await notifier.start()
        try:
            await _wait_until(
                lambda: (store.snapshot(row_id) or {}).get("attempts") == 1
            )
            delays = []
            for expected_attempts in range(2, 4):
                row = store.snapshot(row_id)
                assert row is not None
                delays.append(row["next_attempt_at"] - int(clock()))
                assert row["last_error"].startswith("RuntimeError")
                clock.advance(delays[-1] + 1)
                notifier.wake()
                await _wait_until(
                    lambda: (store.snapshot(row_id) or {}).get("attempts")
                    == expected_attempts
                )
            row = store.snapshot(row_id)
            assert row is not None
            delays.append(row["next_attempt_at"] - int(clock()))
            clock.advance(delays[-1] + 1)
            notifier.wake()
            await _wait_until(lambda: store.snapshot(row_id) is None)
        finally:
            await notifier.stop()

        # 30 and 60, then the record is dropped and the queue moves on.
        assert delays == [30, 60, 120]
        assert store.rows == {}
        assert len(recorder.attempts) == 4
        assert recorder.sent == []
        dropped = [
            text for text in logs.messages("ERROR") if "dropping notification" in text
        ]
        assert len(dropped) == 1
        assert "group:900" in dropped[0]
        assert "live:123:live_on" in dropped[0]

    asyncio.run(scenario())


def test_bot_unavailable_does_not_consume_a_retry(logs):
    async def scenario() -> None:
        module = _notifier_module()
        clock = FakeClock()
        store = FakeStore()
        row_id = store.add(_card("live_on"), subscriber_id="900")
        attempts_seen: list[int] = []

        async def send(row: Any, _png: bytes) -> None:
            attempts_seen.append(row.attempts)
            raise module.SenderUnavailable("bot is offline")

        notifier = module.Notifier(
            store, render=Recorder().render, send=send, clock=clock, concurrency=1
        )
        await notifier.start()
        try:
            # Three rounds in a row: the record is still there, still at
            # attempts = 0, and only postponed by the fixed 10 s delay.
            for round_index in range(3):
                await _wait_until(lambda: len(attempts_seen) >= round_index + 1)
                row = store.snapshot(row_id)
                assert row is not None
                assert row["attempts"] == 0
                assert row["next_attempt_at"] == int(clock()) + 10
                if round_index < 2:
                    clock.advance(11)
                    notifier.wake()
                    await asyncio.sleep(0.05)
        finally:
            await notifier.stop()

        assert attempts_seen == [0, 0, 0]
        row = store.snapshot(row_id)
        assert row is not None
        assert row["attempts"] == 0
        assert logs.messages("DEBUG"), (
            "expected a debug log while the bot is unavailable"
        )

    asyncio.run(scenario())


# ---------------------------------------------------------------------------
# ordering inside one recipient
# ---------------------------------------------------------------------------


def test_same_recipient_keeps_order_while_the_head_record_retries():
    async def scenario() -> None:
        clock = FakeClock()
        store = FakeStore()
        live_on = store.add(
            _card("live_on"), event_key="live:123:live_on:1", subscriber_id="900"
        )
        live_off = store.add(
            _card("live_off"), event_key="live:123:live_off:2", subscriber_id="900"
        )
        failures = {"left": 2}

        def should_fail(row: Any) -> bool:
            if row.id != live_on or failures["left"] == 0:
                return False
            failures["left"] -= 1
            return True

        recorder = Recorder(fail=should_fail)
        notifier = _build(store, recorder, clock, concurrency=2)
        await notifier.start()
        try:
            await _wait_until(lambda: len(recorder.attempts) == 1)
            clock.advance(31)
            notifier.wake()
            await _wait_until(lambda: len(recorder.attempts) == 2)
            # The head record is still retrying: the later record must wait.
            assert [row_id for row_id, _ in recorder.attempts] == [live_on, live_on]
            assert recorder.sent == []
            clock.advance(61)
            notifier.wake()
            await _wait_until(lambda: len(recorder.sent) == 2)
        finally:
            await notifier.stop()

        assert recorder.sent == [(live_on, "900"), (live_off, "900")]
        assert recorder.attempts == [
            (live_on, "900"),
            (live_on, "900"),
            (live_on, "900"),
            (live_off, "900"),
        ]
        assert store.rows == {}

    asyncio.run(scenario())


# ---------------------------------------------------------------------------
# expiry
# ---------------------------------------------------------------------------


def test_expired_live_notification_is_dropped_but_a_fresh_video_is_sent(logs):
    async def scenario() -> None:
        clock = FakeClock()
        store = FakeStore()
        now = int(clock())
        stale = store.add(
            _card("live_on"),
            event_key="live:123:live_on:stale",
            subscriber_id="900",
            created_at=now - 2 * HOUR - 1,
        )
        video = store.add(
            _card("video", url="https://www.bilibili.com/video/BV1extE6LEKB"),
            event_key="video:123:BV1extE6LEKB",
            subscriber_id="901",
            kind="video",
            created_at=now - 23 * HOUR,
        )
        recorder = Recorder()
        notifier = _build(store, recorder, clock)
        await notifier.start()
        try:
            await _wait_until(lambda: store.snapshot(video) is None)
        finally:
            await notifier.stop()

        assert store.snapshot(stale) is None
        assert store.rows == {}
        assert [row_id for row_id, _ in recorder.sent] == [video]
        expired_logs = [text for text in logs.messages("WARNING") if "expired" in text]
        assert expired_logs, "expected a warning about the expired record"

    asyncio.run(scenario())


# ---------------------------------------------------------------------------
# rendering cache and concurrency
# ---------------------------------------------------------------------------


def test_one_event_rendered_once_for_three_recipients():
    async def scenario() -> None:
        clock = FakeClock()
        store = FakeStore()
        event_key = "live:123:live_on:1"
        for recipient in ("900", "901", "902"):
            store.add(_card("live_on"), event_key=event_key, subscriber_id=recipient)
        # Rendering is slow and all three records are due at once: the event
        # must still be rendered exactly once.
        recorder = Recorder(render_delay=0.02)
        notifier = _build(store, recorder, clock, concurrency=3)
        await notifier.start()
        try:
            await _wait_until(lambda: store.rows == {})
        finally:
            await notifier.stop()

        assert sorted(recipient for _, recipient in recorder.sent) == [
            "900",
            "901",
            "902",
        ]
        assert recorder.renders == ["live_on"]

    asyncio.run(scenario())


def test_sends_to_different_recipients_are_bounded_by_concurrency():
    async def scenario() -> None:
        clock = FakeClock()
        store = FakeStore()
        for recipient in ("900", "901", "902", "903"):
            store.add(
                _card("live_on"),
                event_key=f"live:123:live_on:{recipient}",
                subscriber_id=recipient,
            )
        recorder = Recorder(delay=0.02)
        notifier = _build(store, recorder, clock, concurrency=2)
        await notifier.start()
        try:
            await _wait_until(lambda: store.rows == {})
        finally:
            await notifier.stop()

        assert len(recorder.sent) == 4
        # Two at a time: the bound is respected and actually used.
        assert recorder.max_inflight == 2

    asyncio.run(scenario())


# ---------------------------------------------------------------------------
# backlog
# ---------------------------------------------------------------------------


def test_backlog_wait_blocks_until_the_outbox_drops_below_the_limit(logs):
    async def scenario() -> None:
        module = _notifier_module()
        clock = FakeClock()
        store = FakeStore()
        for recipient in ("900", "901", "902"):
            store.add(
                _card("live_on"),
                event_key=f"live:123:live_on:{recipient}",
                subscriber_id=recipient,
            )

        async def send(_row: Any, _png: bytes) -> None:
            raise module.SenderUnavailable("bot is offline")

        notifier = module.Notifier(
            store, render=Recorder().render, send=send, clock=clock, high_watermark=3
        )
        await notifier.start()
        waiter = asyncio.create_task(notifier.wait_backlog_below())
        try:
            await asyncio.sleep(0.05)
            assert not waiter.done()
            assert await store.outbox_count() == 3
            # A record expires or is dropped elsewhere; the notifier notices
            # after its next batch and releases the waiting poller.
            del store.rows[min(store.rows)]
            notifier.wake()
            await asyncio.wait_for(waiter, timeout=10)
        finally:
            if not waiter.done():
                waiter.cancel()
                await asyncio.gather(waiter, return_exceptions=True)
            await notifier.stop()

        assert await store.outbox_count() == 2
        messages = logs.messages("INFO")
        assert any("pausing the poll" in text for text in messages)
        assert any("resuming the poll" in text for text in messages)

    asyncio.run(scenario())


def test_one_broken_recipient_does_not_silence_the_others():
    """The reported bug: A group got its notification while B group got none.

    A head record that can never be delivered used to hold every later record
    of that recipient for the whole retry budget. The budget is now short
    enough that the queue advances, so the healthy recipient keeps working and
    the broken one is reported.
    """

    async def scenario() -> None:
        clock = FakeClock()
        store = FakeStore()
        for index in range(3):
            for recipient in ("A", "B"):
                store.add(
                    _card("live_on"),
                    event_key=f"live:123:live_on:{index}",
                    subscriber_id=recipient,
                )
        # Only the first record of B can never be sent; the rest would succeed.
        recorder = Recorder(
            fail=lambda row: row.subscriber_id == "B" and row.id == 2
        )
        notifier = _build(store, recorder, clock, concurrency=2)
        await notifier.start()
        try:
            # Walk past the whole retry budget of the poisoned head record.
            for _ in range(6):
                clock.advance(200)
                notifier.wake()
                await asyncio.sleep(0.05)
            await _wait_until(lambda: store.rows == {})
        finally:
            await notifier.stop()

        delivered_a = sorted(row_id for row_id, who in recorder.sent if who == "A")
        delivered_b = sorted(row_id for row_id, who in recorder.sent if who == "B")
        assert delivered_a == [1, 3, 5]
        # B loses only the poisoned record; its queue still advances.
        assert delivered_b == [4, 6]

    asyncio.run(scenario())


def test_a_broken_recipient_is_reported_instead_of_failing_silently(logs):
    async def scenario() -> None:
        clock = FakeClock()
        store = FakeStore()
        for index in range(4):
            store.add(
                _card("live_on"),
                event_key=f"live:123:live_on:{index}",
                subscriber_id="900",
            )
        recorder = Recorder(fail=lambda row: True)
        notifier = _build(store, recorder, clock, concurrency=1)
        await notifier.start()
        try:
            # Each record needs 30 s + 60 s + 120 s before it is dropped.
            for _ in range(30):
                if store.rows == {}:
                    break
                clock.advance(200)
                notifier.wake()
                await asyncio.sleep(0.05)
            await _wait_until(lambda: store.rows == {})
        finally:
            await notifier.stop()

        alerts = [
            text
            for text in logs.messages("ERROR")
            if "check that the bot is still in that chat" in text
        ]
        assert len(alerts) == 1, "the unreachable chat must be reported exactly once"
        assert "group:900" in alerts[0]
        assert "lost 3 notifications in a row" in alerts[0]

    asyncio.run(scenario())


def test_backlog_concentrated_on_one_recipient_does_not_pause_the_poll(logs):
    """One unreachable chat must not starve every healthy recipient."""

    async def scenario() -> None:
        module = _notifier_module()
        clock = FakeClock()
        store = FakeStore()
        # Five records for the broken chat, one for a healthy one.
        for index in range(5):
            store.add(
                _card("live_on"),
                event_key=f"live:123:live_on:{index}",
                subscriber_id="broken",
            )
        store.add(_card("live_on"), event_key="live:123:live_on:ok", subscriber_id="ok")

        async def send(_row: Any, _png: bytes) -> None:
            raise module.SenderUnavailable("bot is offline")

        notifier = module.Notifier(
            store, render=Recorder().render, send=send, clock=clock, high_watermark=3
        )
        await notifier.start()
        try:
            # The waiter must return by itself instead of blocking the poller.
            await asyncio.wait_for(notifier.wait_backlog_below(), timeout=5)
        finally:
            await notifier.stop()

        messages = logs.messages("WARNING")
        assert any("is concentrated on" in text for text in messages)
        assert not any("pausing the poll" in text for text in logs.messages("INFO"))

    asyncio.run(scenario())


def test_backlog_wait_returns_immediately_when_the_outbox_is_small():
    async def scenario() -> None:
        store = FakeStore()
        store.add(_card("live_on"), subscriber_id="900")
        recorder = Recorder()
        notifier = _build(store, recorder, FakeClock(), high_watermark=5)
        await asyncio.wait_for(notifier.wait_backlog_below(), timeout=1)

    asyncio.run(scenario())


# ---------------------------------------------------------------------------
# crash recovery
# ---------------------------------------------------------------------------


def test_records_left_behind_are_resent_once_per_recipient_after_a_restart():
    async def scenario() -> None:
        clock = FakeClock()
        first = FakeStore()
        first.add(_card("live_on"), event_key="live:123:live_on:1", subscriber_id="900")
        first.add(_card("live_on"), event_key="live:123:live_on:1", subscriber_id="901")
        first.add(
            _card("live_off"), event_key="live:123:live_off:2", subscriber_id="900"
        )
        # The process dies before the notifier ever starts.
        reopened = FakeStore.reload(first.dump())

        recorder = Recorder()
        notifier = _build(reopened, recorder, clock)
        await notifier.start()
        try:
            await _wait_until(lambda: reopened.rows == {})
        finally:
            await notifier.stop()

        assert recorder.sent == [(1, "900"), (2, "901"), (3, "900")]
        assert recorder.renders == ["live_on", "live_off"]

    asyncio.run(scenario())


# ---------------------------------------------------------------------------
# integration with the real store
# ---------------------------------------------------------------------------


async def _commit_event(
    store: Any, event: Any, created_at: int, recipients: tuple[str, ...]
) -> int:
    """One poller transaction: the event becomes one outbox row per recipient."""
    return await store.apply_poll_result(
        [],
        [],
        [event],
        created_at,
        expand=lambda _event: [("group", recipient) for recipient in recipients],
        event_key=lambda item: f"{item.kind}:{item.uid}:{item.card.card_type}",
    )


def test_outbox_left_in_a_real_database_is_delivered_after_a_restart(tmp_path: Path):
    module = _load_bili_new_module("store")
    db_path = tmp_path / "bilibili.db"
    legacy_path = tmp_path / "legacy.db"
    models = _models()
    event = models.BiliEvent(
        kind="live",
        uid="123",
        card=models.BiliCard(
            "live_on", "已开播", uid="123", url="https://live.bilibili.com/1"
        ),
    )

    async def scenario() -> None:
        # The poller commits the event, then the process dies before sending it.
        first = module.BiliStore(db_path, legacy_path)
        await first.open()
        try:
            assert await _commit_event(first, event, CLOCK_START, ("900", "901")) == 2
            assert await first.outbox_count() == 2
        finally:
            await first.close()

        reopened = module.BiliStore(db_path, legacy_path)
        await reopened.open()
        recorder = Recorder()
        notifier = _notifier_module().Notifier(
            reopened, render=recorder.render, send=recorder.send, clock=FakeClock()
        )
        await notifier.start()
        try:
            await _wait_until(lambda: len(recorder.sent) == 2)
            assert await reopened.outbox_count() == 0
        finally:
            await notifier.stop()
            await reopened.close()
        # Exactly one delivery per recipient, and one render for the event.
        assert sorted(recipient for _, recipient in recorder.sent) == ["900", "901"]
        assert recorder.renders == ["live_on"]

    asyncio.run(scenario())


def test_real_store_expiry_drops_a_stale_live_notification(tmp_path: Path):
    module = _load_bili_new_module("store")
    db_path = tmp_path / "bilibili.db"
    legacy_path = tmp_path / "legacy.db"
    models = _models()
    clock = FakeClock()
    stale = models.BiliEvent(
        kind="live", uid="123", card=models.BiliCard("live_on", "已开播", uid="123")
    )
    video = models.BiliEvent(
        kind="video", uid="123", card=models.BiliCard("video", "新视频", uid="123")
    )

    async def scenario() -> None:
        store = module.BiliStore(db_path, legacy_path)
        await store.open()
        try:
            await _commit_event(store, stale, int(clock()) - 3 * HOUR, ("900",))
            await _commit_event(store, video, int(clock()) - 23 * HOUR, ("901",))
            recorder = Recorder()
            notifier = _notifier_module().Notifier(
                store, render=recorder.render, send=recorder.send, clock=clock
            )
            await notifier.start()
            try:
                await _wait_until(lambda: len(recorder.sent) == 1)
            finally:
                await notifier.stop()
            assert [recipient for _, recipient in recorder.sent] == ["901"]
            assert await store.outbox_count() == 0
        finally:
            await store.close()

    asyncio.run(scenario())

# ---------------------------------------------------------------------------
# lottery filter recheck on persisted rows
# ---------------------------------------------------------------------------


def test_queued_official_lottery_is_dropped_before_render_or_send():
    """A lottery dynamic queued before the filter existed must not be sent."""

    async def scenario() -> None:
        clock = FakeClock()
        store = FakeStore()
        lottery = store.add(
            _card(
                "dynamic",
                uid="1265652806",
                title="互动抽奖",
                description="恭喜中奖，已私信通知。",
            ),
            event_key="dynamic:1265652806:lottery",
            subscriber_id="900",
            kind="dynamic",
            uid="1265652806",
        )
        keeper = store.add(
            _card(
                "dynamic",
                uid="1265652806",
                title="「融合！山团团！」趣味活动说明",
                description="活动期间完成任务，可获得活动奖励。",
            ),
            event_key="dynamic:1265652806:activity",
            subscriber_id="901",
            kind="dynamic",
            uid="1265652806",
        )
        recorder = Recorder()
        notifier = _build(store, recorder, clock)
        await notifier.start()
        try:
            await _wait_until(lambda: store.snapshot(keeper) is None)
        finally:
            await notifier.stop()

        assert store.snapshot(lottery) is None, "the lottery row must be resolved"
        assert [row_id for row_id, _ in recorder.sent] == [keeper]
        assert recorder.renders == ["dynamic"], "the lottery card is never rendered"

    asyncio.run(scenario())


def test_other_accounts_lottery_row_is_dropped_by_default():
    """The default scope covers every account, not just the official one."""

    async def scenario() -> None:
        clock = FakeClock()
        store = FakeStore()
        row = store.add(
            _card("dynamic", uid="999", title="互动抽奖", description="恭喜中奖"),
            event_key="dynamic:999:lottery",
            subscriber_id="900",
            kind="dynamic",
            uid="999",
        )
        recorder = Recorder()
        notifier = _build(store, recorder, clock)
        await notifier.start()
        try:
            await _wait_until(lambda: store.snapshot(row) is None)
        finally:
            await notifier.stop()

        assert store.snapshot(row) is None, "the lottery row must be resolved"
        assert recorder.sent == []
        assert recorder.renders == [], "the lottery card is never rendered"

    asyncio.run(scenario())


def test_narrowed_scope_still_delivers_other_accounts_lottery_row(monkeypatch):
    """Explicitly narrowing the scope leaves other accounts untouched."""

    async def scenario() -> None:
        clock = FakeClock()
        store = FakeStore()
        row = store.add(
            _card("dynamic", uid="999", title="互动抽奖", description="恭喜中奖"),
            event_key="dynamic:999:lottery",
            subscriber_id="900",
            kind="dynamic",
            uid="999",
        )
        recorder = Recorder()
        notifier = _build(store, recorder, clock)
        await notifier.start()
        try:
            await _wait_until(lambda: store.snapshot(row) is None)
        finally:
            await notifier.stop()

        assert [row_id for row_id, _ in recorder.sent] == [row]

    with settings.override({"plugins": {"plugins.bilibilibot": {"lottery_filter_uids": "1265652806"}}}):
        asyncio.run(scenario())

        asyncio.run(scenario())



# ---------------------------------------------------------------------------
# a card that cannot be rendered still goes out (as text)
# ---------------------------------------------------------------------------


class _RenderDown(Exception):
    """Stands in for RenderUnavailable: the render-server is down for now."""


class FailingRender(Recorder):
    """Recorder whose render raises; ``send`` records the png it was handed."""

    def __init__(self, error: Exception) -> None:
        super().__init__()
        self.error = error
        self.payloads: list[bytes | None] = []

    async def render(self, card: Any) -> bytes:
        self.renders.append(card.card_type)
        raise self.error

    async def send(self, row: Any, png: bytes | None) -> None:
        self.payloads.append(png)
        await super().send(row, png)


def test_a_broken_card_goes_out_as_text_at_once(logs):
    async def scenario() -> None:
        clock = FakeClock()
        store = FakeStore()
        store.add(_card("video"), subscriber_id="900")
        recorder = FailingRender(ValueError("document refused"))
        notifier = _build(store, recorder, clock, transient_render_errors=(_RenderDown,))
        await notifier.start()
        try:
            await _wait_until(lambda: not store.rows)
        finally:
            await notifier.stop()
        assert recorder.payloads == [None]
        assert recorder.sent == [(1, "900")]
        assert any("sending text instead" in text for text in logs.messages("WARNING"))

    asyncio.run(scenario())


def test_render_server_down_is_retried_once_then_sent_as_text():
    async def scenario() -> None:
        clock = FakeClock()
        store = FakeStore()
        row_id = store.add(_card("live_on"), subscriber_id="900")
        recorder = FailingRender(_RenderDown("connection refused"))
        notifier = _build(store, recorder, clock, transient_render_errors=(_RenderDown,))
        await notifier.start()
        try:
            await _wait_until(lambda: (store.snapshot(row_id) or {}).get("attempts") == 1)
            assert recorder.payloads == []
            row = store.snapshot(row_id)
            assert row["last_error"].startswith("_RenderDown")
            clock.advance(row["next_attempt_at"] - int(clock()) + 1)
            notifier.wake()
            await _wait_until(lambda: not store.rows)
        finally:
            await notifier.stop()
        assert recorder.payloads == [None]
        assert recorder.renders == ["live_on", "live_on"]

    asyncio.run(scenario())


def test_recipients_behind_a_failed_render_do_not_render_again():
    async def scenario() -> None:
        store = FakeStore()
        for subscriber in ("900", "901", "902"):
            store.add(_card("video"), subscriber_id=subscriber, event_key="video:123:BV1")
        recorder = FailingRender(ValueError("document refused"))
        notifier = _build(store, recorder, FakeClock())
        await notifier.start()
        try:
            await _wait_until(lambda: not store.rows)
        finally:
            await notifier.stop()
        assert recorder.renders == ["video"]
        assert recorder.payloads == [None, None, None]

    asyncio.run(scenario())
