"""Outbox consumer for bilibilibot notifications.

The poller writes one outbox row per recipient inside the same transaction as
the state change (refactor plan, section 5.3). This module only drains that
table: it renders each event once, sends it per recipient and retries with
backoff. Delivery is "at least once": unsent rows stay in the database and are
picked up again after a restart.
"""

from __future__ import annotations

import asyncio
import time
from collections import OrderedDict
from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING, Any

from arclet.letoderea import ExitState
from loguru import logger

from otae_bot.delivery import DeliverySuppressed

from .lottery_filter import suppress_dynamic
from .models import BiliCard

if TYPE_CHECKING:  # pragma: no cover - typing only
    from .store import BiliStore


# Live notifications are worthless once the stream is long over; feed items
# (videos and dynamics) can wait much longer.
LIVE_NOTIFICATION_MAX_AGE = 2 * 60 * 60
FEED_NOTIFICATION_MAX_AGE = 24 * 60 * 60
OUTBOX_MAX_AGE: dict[str, int] = {
    "live_on": LIVE_NOTIFICATION_MAX_AGE,
    "live_off": LIVE_NOTIFICATION_MAX_AGE,
    "live_idle": LIVE_NOTIFICATION_MAX_AGE,
    "video": FEED_NOTIFICATION_MAX_AGE,
    "dynamic": FEED_NOTIFICATION_MAX_AGE,
}

# A recipient's records are delivered in order, so a head record that keeps
# failing holds up every later record of that same recipient. The retry budget
# is therefore deliberately small: 30 s + 60 s + 120 s = 3.5 minutes of blocking
# before the record is dropped and the queue moves on. The previous budget
# (8 attempts, 600 s cap) kept one broken recipient silent for ~45 minutes.
MAX_ATTEMPTS = 4
RETRY_BASE_SECONDS = 30
RETRY_MAX_SECONDS = 120
SENDER_UNAVAILABLE_DELAY_SECONDS = 10
# A transient render failure (render-server down or busy) is retried this many
# times in total before the notification goes out as text; any other render
# failure falls back to text at once. A push is never dropped for its picture.
RENDER_ATTEMPTS_BEFORE_TEXT = 2
# Recipients of the same event that queue up behind a failed render reuse the
# failure instead of waiting on the render-server again. Shorter than the first
# retry delay, so a retried row really renders again.
RENDER_FAILURE_REUSE_SECONDS = 20
DISPATCH_BATCH_LIMIT = 50
IDLE_INTERVAL_SECONDS = 5.0
BACKLOG_RECHECK_SECONDS = 5.0
RENDER_CACHE_SIZE = 32
MAX_ERROR_CHARS = 500
# A backlog owned by a single recipient means that recipient's send path is
# broken. Pausing the poll would then starve every healthy recipient too, so a
# concentrated backlog is reported instead of stopping the poll.
BACKLOG_SINGLE_RECIPIENT_RATIO = 0.5
# Consecutive dropped records for one recipient before it is reported loudly.
RECIPIENT_ALERT_DROPS = 3


class SenderUnavailable(Exception):
    """The bot cannot send anything right now (not connected).

    Such a failure does not consume a retry attempt: the whole bot is offline,
    so every queued record would otherwise burn its attempts at once.
    """


class _RenderCache:
    """Small LRU cache keyed by the outbox event_key.

    One event usually fans out to several recipients; the card image only has
    to be rendered once. The cache is lost on restart, which is fine.
    """

    def __init__(self, capacity: int = RENDER_CACHE_SIZE) -> None:
        self.capacity = max(1, int(capacity))
        self._items: OrderedDict[str, bytes] = OrderedDict()

    def get(self, key: str) -> bytes | None:
        if key not in self._items:
            return None
        self._items.move_to_end(key)
        return self._items[key]

    def put(self, key: str, value: bytes) -> None:
        self._items[key] = value
        self._items.move_to_end(key)
        while len(self._items) > self.capacity:
            self._items.popitem(last=False)

    def __len__(self) -> int:
        return len(self._items)


def _error_text(exc: BaseException) -> str:
    return f"{type(exc).__name__}: {exc}"[:MAX_ERROR_CHARS]


def _card_from_row(row: Any) -> BiliCard:
    """Recover the card of an outbox row.

    The store normally deserializes card_json for us; the raw column is
    accepted as a fallback so the notifier does not depend on that detail.
    """
    data = getattr(row, "card_json", None)
    if isinstance(data, (bytes, bytearray)):
        data = data.decode("utf-8")
    if isinstance(data, str) and data:
        return BiliCard.from_json(data)
    card = getattr(row, "card", None)
    if callable(card):  # OutboxRow exposes a card() helper.
        card = card()
    if isinstance(card, BiliCard):
        return card
    raise ValueError(f"outbox row {getattr(row, 'id', '?')} carries no card payload")


def _head_rows(rows: list[Any]) -> list[Any]:
    """Keep only the lowest id per recipient.

    A chat must keep the order in which its events were produced (a live_on
    always precedes its live_off), and while the head record is waiting for a
    retry every later record of that chat has to wait too.
    """
    heads: dict[tuple[str, str], Any] = {}
    for row in sorted(rows, key=lambda item: item.id):
        heads.setdefault((row.subscriber_type, row.subscriber_id), row)
    return list(heads.values())


class Notifier:
    """Drains the outbox table: renders once per event, sends per recipient."""

    def __init__(
        self,
        store: BiliStore,
        *,
        render: Callable[[BiliCard], Awaitable[bytes]],
        send: Callable[[Any, bytes | None], Awaitable[None]],
        concurrency: int = 2,
        high_watermark: int = 500,
        clock: Callable[[], float] = time.time,
        transient_render_errors: tuple[type[BaseException], ...] = (),
    ) -> None:
        self.store = store
        self.render = render
        # send(row, png) gets None when the card could not be rendered: it then
        # delivers the notification as text.
        self.send = send
        self.transient_render_errors = tuple(transient_render_errors)
        # The render-server is shared with every other card; two at a time is plenty.
        self.concurrency = max(1, int(concurrency))
        self.high_watermark = int(high_watermark)
        self.clock = clock
        self._render_cache = _RenderCache()
        # One lock per event key so a burst of recipients for the same event
        # still renders the card only once. Bounded like the cache itself.
        self._render_locks: OrderedDict[str, asyncio.Lock] = OrderedDict()
        # event_key -> (clock time, error) of the latest failed render.
        self._render_failures: OrderedDict[str, tuple[float, Exception]] = OrderedDict()
        self._dispatcher: asyncio.Task[None] | None = None
        self._wakeup: asyncio.Event | None = None
        self._stopping = False
        self._backlog_waiters: list[asyncio.Event] = []
        # Consecutive drops per recipient, so an unreachable chat is reported
        # once instead of once per lost record. Cleared by a successful send.
        self._dropped_per_recipient: dict[tuple[str, str], int] = {}

    # -- lifecycle ---------------------------------------------------------

    @property
    def running(self) -> bool:
        return self._dispatcher is not None and not self._dispatcher.done()

    def wake(self) -> None:
        """Called by the poller once a batch of outbox rows is committed."""
        event = self._wakeup
        if event is not None:
            event.set()

    async def start(self) -> None:
        """Start the dispatcher; records left over by the last run go first."""
        if self.running:
            return
        self._stopping = False
        self._wakeup = asyncio.Event()
        self._dispatcher = asyncio.create_task(self._run(), name="bilibilibot-notifier")

    async def stop(self, drain_timeout: float = 10) -> None:
        """Finish the batch in flight; unsent records stay in the outbox."""
        task = self._dispatcher
        self._stopping = True
        self._release_backlog_waiters()
        if task is None:
            return
        event = self._wakeup
        if event is not None:
            event.set()
        try:
            await asyncio.wait_for(task, timeout=drain_timeout)
        except TimeoutError:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            logger.warning(
                "[bilibilibot] notifier drain timed out; unsent records stay in the outbox"
            )
        finally:
            self._dispatcher = None
            self._wakeup = None

    # -- backlog -----------------------------------------------------------

    async def wait_backlog_below(self, limit: int | None = None) -> None:
        """Block while the outbox holds at least the given number of records.

        Called by the poller before it fetches new data, so a long bot outage
        cannot pile up unbounded notifications.
        """
        threshold = self.high_watermark if limit is None else int(limit)
        if threshold <= 0:
            return
        count = await self.store.outbox_count()
        if count < threshold:
            return
        leader = await self._backlog_leader()
        if leader is not None:
            subscriber_type, subscriber_id, held = leader
            if held >= max(2, int(count * BACKLOG_SINGLE_RECIPIENT_RATIO)):
                logger.warning(
                    f"[bilibilibot] notification backlog {count} is concentrated on "
                    f"{subscriber_type}:{subscriber_id} ({held} records); keeping the poll "
                    "running so healthy recipients are not starved"
                )
                return
        logger.info(
            f"[bilibilibot] notification backlog {count} >= {threshold}, pausing the poll"
        )
        waiter = asyncio.Event()
        self._backlog_waiters.append(waiter)
        try:
            while True:
                if not self.running:
                    # Nothing drains the outbox, waiting here would deadlock.
                    logger.warning(
                        f"[bilibilibot] notifier is not running, backlog wait skipped at {count} records"
                    )
                    return
                try:
                    await asyncio.wait_for(
                        waiter.wait(), timeout=BACKLOG_RECHECK_SECONDS
                    )
                except TimeoutError:
                    pass
                waiter.clear()
                count = await self.store.outbox_count()
                if count < threshold:
                    break
        finally:
            if waiter in self._backlog_waiters:
                self._backlog_waiters.remove(waiter)
        logger.info(
            f"[bilibilibot] notification backlog {count} < {threshold}, resuming the poll"
        )

    def _release_backlog_waiters(self) -> None:
        """Let waiting pollers re-check the outbox after a batch (or on stop)."""
        for waiter in self._backlog_waiters:
            waiter.set()

    async def _backlog_leader(self) -> tuple[str, str, int] | None:
        """The recipient holding the most pending records, when the store knows."""
        getter = getattr(self.store, "outbox_backlog_leader", None)
        if getter is None:
            return None
        return await getter()

    # -- dispatcher --------------------------------------------------------

    async def _run(self) -> None:
        while not self._stopping:
            try:
                handled = await self._dispatch_once()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.exception(f"[bilibilibot] notifier dispatch failed: {exc}")
                handled = 0
            self._release_backlog_waiters()
            if self._stopping:
                break
            if handled:
                # A full batch: keep draining, but let other tasks run.
                await asyncio.sleep(0)
                continue
            await self._wait_for_wakeup(IDLE_INTERVAL_SECONDS)

    async def _wait_for_wakeup(self, timeout: float) -> None:
        event = self._wakeup
        if event is None:
            await asyncio.sleep(timeout)
            return
        try:
            await asyncio.wait_for(event.wait(), timeout=timeout)
        except TimeoutError:
            return
        # The dispatcher always re-reads the outbox, so a wake that arrives
        # while a batch runs is safely coalesced into the next one.
        event.clear()

    async def _dispatch_once(self) -> int:
        """Send one batch; returns the number of records handled."""
        now = int(self.clock())
        expired = await self.store.outbox_expire(now, dict(OUTBOX_MAX_AGE))
        if expired:
            logger.warning(
                f"[bilibilibot] dropped {expired} expired notification(s) from the outbox"
            )
        rows = await self.store.due_outbox(now, DISPATCH_BATCH_LIMIT)
        if not rows:
            return 0
        heads = _head_rows(rows)
        semaphore = asyncio.Semaphore(self.concurrency)

        async def run(row: Any) -> None:
            async with semaphore:
                await self._handle_row(row)

        results = await asyncio.gather(
            *(run(row) for row in heads), return_exceptions=True
        )
        for result in results:
            if isinstance(result, asyncio.CancelledError):
                raise result
            if isinstance(result, BaseException):
                logger.error(
                    f"[bilibilibot] notifier failed to handle a record: {result}"
                )
        return len(heads)

    async def _handle_row(self, row: Any) -> None:
        recipient = f"{row.subscriber_type}:{row.subscriber_id}"
        try:
            # 过滤器装上之前入队的抽奖动态也要在这里丢掉，不再渲染或发送。
            card = _card_from_row(row)
            if suppress_dynamic(card, uid=getattr(row, "uid", "") or card.uid):
                await self.store.outbox_done(row.id)
                return
            png = await self._render_or_text(row)
            await self.send(row, png)
        except (ExitState, asyncio.CancelledError):
            raise
        except DeliverySuppressed:
            await self.store.outbox_drop(row.id)
            logger.debug("[bilibilibot] notification skipped for {}", recipient)
        except SenderUnavailable as exc:
            now = int(self.clock())
            await self.store.outbox_retry(
                row.id,
                attempts=int(row.attempts or 0),
                next_attempt_at=now + SENDER_UNAVAILABLE_DELAY_SECONDS,
                error=_error_text(exc),
            )
            logger.debug(
                f"[bilibilibot] notifier paused, bot unavailable for {recipient}: {exc}"
            )
        except Exception as exc:
            await self._record_failure(row, recipient, exc)
        else:
            self._dropped_per_recipient.pop(
                (row.subscriber_type, row.subscriber_id), None
            )
            await self.store.outbox_done(row.id)

    async def _record_failure(self, row: Any, recipient: str, exc: Exception) -> None:
        attempts = int(row.attempts or 0) + 1
        if attempts >= MAX_ATTEMPTS:
            await self.store.outbox_drop(row.id)
            logger.error(
                f"[bilibilibot] dropping notification for {recipient} after {attempts} attempts "
                f"(event {row.event_key}): {exc}"
            )
            self._report_repeated_drops(row, recipient, exc)
            return
        delay = min(RETRY_BASE_SECONDS * 2 ** (attempts - 1), RETRY_MAX_SECONDS)
        await self.store.outbox_retry(
            row.id,
            attempts=attempts,
            next_attempt_at=int(self.clock()) + delay,
            error=_error_text(exc),
        )
        logger.warning(
            f"[bilibilibot] notification for {recipient} failed ({attempts}/{MAX_ATTEMPTS}), "
            f"retry in {delay}s: {exc}"
        )

    def _report_repeated_drops(self, row: Any, recipient: str, exc: Exception) -> None:
        """Say it once when a chat keeps losing notifications.

        One dropped record is a transient failure; several in a row mean the
        bot cannot deliver to that chat at all, and the operator has to know
        instead of silently losing every notification for that group.
        """
        key = (row.subscriber_type, row.subscriber_id)
        count = self._dropped_per_recipient.get(key, 0) + 1
        self._dropped_per_recipient[key] = count
        if count == RECIPIENT_ALERT_DROPS:
            logger.error(
                f"[bilibilibot] {recipient} has lost {count} notifications in a row; "
                f"check that the bot is still in that chat and allowed to speak there "
                f"(last error: {exc})"
            )

    def _render_lock(self, event_key: str) -> asyncio.Lock:
        lock = self._render_locks.get(event_key)
        if lock is None:
            lock = asyncio.Lock()
            self._render_locks[event_key] = lock
            while len(self._render_locks) > RENDER_CACHE_SIZE:
                self._render_locks.popitem(last=False)
        else:
            self._render_locks.move_to_end(event_key)
        return lock

    async def _render_or_text(self, row: Any) -> bytes | None:
        """The card image, or None to send the notification as text.

        A transient failure (the render-server is down or busy) raises on the
        first attempt so the row is retried with backoff; after that, and for
        any other failure at once, the notification falls back to text.
        """
        try:
            return await self._render(row)
        except (asyncio.CancelledError, ExitState):
            raise
        except Exception as exc:
            transient = isinstance(exc, self.transient_render_errors)
            if transient and int(row.attempts or 0) + 1 < RENDER_ATTEMPTS_BEFORE_TEXT:
                raise
            logger.warning(
                f"[bilibilibot] card for {row.subscriber_type}:{row.subscriber_id} "
                f"(event {row.event_key}) not rendered, sending text instead: {_error_text(exc)}"
            )
            return None

    def _recent_render_failure(self, event_key: str) -> Exception | None:
        entry = self._render_failures.get(event_key)
        if entry is None:
            return None
        failed_at, error = entry
        if self.clock() - failed_at > RENDER_FAILURE_REUSE_SECONDS:
            del self._render_failures[event_key]
            return None
        return error

    def _remember_render_failure(self, event_key: str, error: Exception) -> None:
        self._render_failures[event_key] = (self.clock(), error)
        self._render_failures.move_to_end(event_key)
        while len(self._render_failures) > RENDER_CACHE_SIZE:
            self._render_failures.popitem(last=False)

    async def _render(self, row: Any) -> bytes:
        cached = self._render_cache.get(row.event_key)
        if cached is not None:
            return cached
        async with self._render_lock(row.event_key):
            cached = self._render_cache.get(row.event_key)
            if cached is not None:
                return cached
            failure = self._recent_render_failure(row.event_key)
            if failure is not None:
                raise failure
            try:
                png = await self.render(_card_from_row(row))
            except (asyncio.CancelledError, ExitState):
                raise
            except Exception as exc:
                self._remember_render_failure(row.event_key, exc)
                raise
            self._render_failures.pop(row.event_key, None)
            self._render_cache.put(row.event_key, png)
            return png
