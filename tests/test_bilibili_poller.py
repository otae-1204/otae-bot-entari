"""Poller integration tests: fake api, real temporary database, recording send.

These cover the parts the pure detector tests cannot: the single write
transaction, outbox fan-out, crash replay and backlog back-pressure.
"""

from __future__ import annotations

import asyncio
import json
import sys
from types import SimpleNamespace

import pytest


from tests.support.bilibili import asyncio_test, open_store
from tests.support.loaders import _load_bili_new_module, _load_bili_subpackage, _load_in_package


@pytest.fixture
def bili():
    poller = _load_bili_new_module("poller")
    package = poller.__package__
    return SimpleNamespace(
        poller=poller,
        notifier=_load_in_package(package, "notifier"),
        store=sys.modules[package + ".store"],
        models=sys.modules[package + ".models"],
        # The real transport, for the loop-stall regression test.
        api=_load_bili_subpackage(package, "api"),
    )


class FakeApi:
    """Records calls and replays canned observations."""

    def __init__(self, observations=None, cards=None, items=None):
        self.observations = observations or {}
        self.cards = cards or {}
        self.items = items or {}
        self.batch_calls = []
        self.room_calls = []
        self.video_calls = []
        self.dynamic_calls = []
        self.dynamic_enrich_calls = []

    async def batch_live_status(self, uids):
        self.batch_calls.append(list(uids))
        return {uid: self.observations[uid] for uid in uids if uid in self.observations}

    async def live_observation(self, target):
        self.room_calls.append(target.uid)
        return self.observations.get(target.uid)

    async def latest_video(self, uid, *, deadline=None):
        self.video_calls.append(uid)
        return self.cards[uid]

    async def dynamic_items(self, uid, *, deadline=None):
        self.dynamic_calls.append(uid)
        return self.items.get(uid, [])

    async def enrich_empty_dynamic_items(
        self,
        items,
        *,
        deadline=None,
        after_ts=0,
        limit=5,
        release_ids=None,
        skip_ids=None,
    ):
        # No shells in these fixtures: record the scope and leave the window alone.
        self.dynamic_enrich_calls.append((after_ts, limit, len(items)))
        return items


def subscription(bili, kind, uid, subscriber_type="group", subscriber_id="900"):
    return bili.models.Subscription(kind, uid, subscriber_type, subscriber_id)


# --- outbox fan-out and ordering --------------------------------------------


@asyncio_test
async def test_event_is_written_once_per_recipient(bili, tmp_path):
    store = await open_store(bili, tmp_path)
    try:
        await store.upsert_target(bili.models.TargetInfo("live", "1"))
        await store.add_subscription("live", "1", "group", "900")
        await store.add_subscription("live", "1", "group", "901")
        await store.add_subscription("live", "1", "user", "7")
        api = FakeApi(observations={"1": bili.models.LiveObservation("1", is_live=True)})
        poller = bili.poller.Poller(api, store)
        await poller.tick_live()
        rows = await store.outbox_rows()
        assert {(row.subscriber_type, row.subscriber_id) for row in rows} == {
            ("group", "900"),
            ("group", "901"),
            ("user", "7"),
        }
        # Same event_key for every recipient: the render cache depends on it.
        assert len({row.event_key for row in rows}) == 1
        assert all(row.card_type == "live_on" for row in rows)
    finally:
        await store.close()


@asyncio_test
async def test_repeat_ticks_do_not_duplicate_the_same_event(bili, tmp_path):
    store = await open_store(bili, tmp_path)
    try:
        await store.upsert_target(bili.models.TargetInfo("live", "1"))
        await store.add_subscription("live", "1", "group", "900")
        api = FakeApi(observations={"1": bili.models.LiveObservation("1", is_live=True)})
        # A frozen clock makes the event_key identical across both rounds.
        poller = bili.poller.Poller(api, store, clock=lambda: 1000)
        await poller.tick_live()
        await poller.tick_live()
        assert await store.outbox_count() == 1
    finally:
        await store.close()


@asyncio_test
async def test_live_on_then_off_keeps_per_recipient_order(bili, tmp_path):
    store = await open_store(bili, tmp_path)
    try:
        await store.upsert_target(bili.models.TargetInfo("live", "1"))
        await store.add_subscription("live", "1", "group", "900")
        api = FakeApi(observations={"1": bili.models.LiveObservation("1", is_live=True)})
        clock = [1000]
        poller = bili.poller.Poller(api, store, clock=lambda: clock[0])
        await poller.tick_live()
        clock[0] = 1100
        api.observations = {"1": bili.models.LiveObservation("1", is_live=False)}
        await poller.tick_live()
        due = await store.due_outbox(1100)
        # Only the head row of the recipient is due; live_on precedes live_off.
        assert [row.card_type for row in due] == ["live_on"]
        await store.outbox_done(due[0].id)
        assert [row.card_type for row in await store.due_outbox(1100)] == ["live_off"]
    finally:
        await store.close()


# --- crash replay -----------------------------------------------------------


@asyncio_test
async def test_crash_before_delivery_replays_every_recipient(bili, tmp_path):
    store = await open_store(bili, tmp_path)
    try:
        await store.upsert_target(bili.models.TargetInfo("live", "1"))
        await store.add_subscription("live", "1", "group", "900")
        await store.add_subscription("live", "1", "user", "7")
        api = FakeApi(observations={"1": bili.models.LiveObservation("1", is_live=True)})
        await bili.poller.Poller(api, store).tick_live()
    finally:
        await store.close()

    # Reopen as a fresh process would: the pending notifications are still there.
    store = await open_store(bili, tmp_path)
    try:
        sent = []

        async def send(row, png):
            sent.append((row.subscriber_type, row.subscriber_id))

        notifier = bili.notifier.Notifier(
            store, render=lambda card: asyncio.sleep(0, result=b"png"), send=send
        )
        await notifier.start()
        await asyncio.sleep(0.1)
        await notifier.stop()
        assert sorted(sent) == [("group", "900"), ("user", "7")]
        assert await store.outbox_count() == 0
    finally:
        await store.close()


# --- backlog back-pressure --------------------------------------------------


@asyncio_test
async def test_backlog_above_the_watermark_stops_the_poll(bili, tmp_path):
    store = await open_store(bili, tmp_path)
    try:
        await store.upsert_target(bili.models.TargetInfo("live", "1"))
        await store.add_subscription("live", "1", "group", "900")
        api = FakeApi(observations={"1": bili.models.LiveObservation("1", is_live=True)})

        class BlockingNotifier:
            def __init__(self):
                self.woken = 0
                self.waits = 0

            def wake(self):
                self.woken += 1

            async def wait_backlog_below(self, limit=None):
                self.waits += 1
                raise AssertionError("poll must wait here")

        notifier = BlockingNotifier()
        poller = bili.poller.Poller(api, store, notifier)
        with pytest.raises(AssertionError, match="poll must wait here"):
            await poller.tick_live()
        # The wait happens before any request is issued.
        assert api.batch_calls == []
        assert notifier.waits == 1
    finally:
        await store.close()


# --- overlap and failure isolation -----------------------------------------


@asyncio_test
async def test_same_kind_tick_is_singleflighted(bili, tmp_path):
    store = await open_store(bili, tmp_path)
    try:
        await store.upsert_target(bili.models.TargetInfo("live", "1"))
        await store.add_subscription("live", "1", "group", "900")
        started = asyncio.Event()
        release = asyncio.Event()
        calls = 0

        class SlowApi(FakeApi):
            async def batch_live_status(self, uids):
                nonlocal calls
                calls += 1
                started.set()
                await release.wait()
                return {}

        api = SlowApi()
        poller = bili.poller.Poller(api, store)
        first = asyncio.create_task(poller.tick_live())
        await started.wait()
        await poller.tick_live()
        assert calls == 1
        release.set()
        await first
    finally:
        await store.close()


@asyncio_test
async def test_one_failing_target_does_not_block_the_others(bili, tmp_path):
    store = await open_store(bili, tmp_path)
    try:
        for uid in ("1", "2", "3"):
            await store.upsert_target(bili.models.TargetInfo("video", uid))
            await store.add_subscription("video", uid, "group", "900")
        cards = {
            uid: bili.models.BiliCard("video", "标题", uid=uid, item_id=f"BV{uid}", published_at=1000)
            for uid in ("1", "2", "3")
        }

        class FlakyApi(FakeApi):
            async def latest_video(self, uid, *, deadline=None):
                if uid == "2":
                    raise RuntimeError("boom")
                return cards[uid]

        api = FlakyApi()
        poller = bili.poller.Poller(api, store, intervals={"video": 0})
        await poller.tick_video()
        # Two targets still produced notifications.
        assert await store.outbox_count() == 2
        assert {row.uid for row in await store.outbox_rows()} == {"1", "3"}
    finally:
        await store.close()


# --- scheduling -------------------------------------------------------------


@asyncio_test
async def test_failures_grow_the_interval_and_success_resets_it(bili, tmp_path):
    store = await open_store(bili, tmp_path)
    try:
        await store.upsert_target(bili.models.TargetInfo("video", "1"))
        await store.add_subscription("video", "1", "group", "900")

        class FailingApi(FakeApi):
            async def latest_video(self, uid, *, deadline=None):
                raise RuntimeError("boom")

        poller = bili.poller.Poller(FailingApi(), store, intervals={"video": 60})
        poller._is_due("video", "1", 0)
        poller._fail("video", "1", 0)
        assert poller._next_due[("video", "1")] == min(60 * 2, 30 * 60)
        poller._fail("video", "1", 0)
        assert poller._next_due[("video", "1")] == min(60 * 4, 30 * 60)
        poller._succeed("video", "1", 0)
        assert poller._next_due[("video", "1")] == 60
        assert poller._failures[("video", "1")] == 0
    finally:
        await store.close()


@asyncio_test
async def test_backoff_is_capped(bili, tmp_path):
    store = await open_store(bili, tmp_path)
    try:
        poller = bili.poller.Poller(FakeApi(), store, intervals={"video": 60})
        for _ in range(20):
            poller._fail("video", "1", 0)
        assert poller._next_due[("video", "1")] == bili.poller.MAX_BACKOFF_SECONDS
    finally:
        await store.close()


# --- event-loop stall regression (plan section 7) ---------------------------


# --- dynamic path -----------------------------------------------------------


@asyncio_test
async def test_dynamic_tick_writes_seen_marks_and_events(bili, tmp_path):
    store = await open_store(bili, tmp_path)
    try:
        await store.upsert_target(bili.models.TargetInfo("dynamic", "1"))
        await store.add_subscription("dynamic", "1", "group", "900")
        items = [
            {
                "id_str": "100",
                "modules": {
                    "module_author": {"name": "作者", "face": "f.png", "pub_ts": 1000},
                    "module_dynamic": {"desc": {"text": "第一条"}},
                },
            }
        ]
        api = FakeApi(items={"1": items})
        poller = bili.poller.Poller(api, store, intervals={"dynamic": 0})
        await poller.tick_dynamic()
        assert await store.outbox_count() == 1
        # Enrichment is scoped to the target's own baseline and a request cap
        # that always covers the selected window.
        assert api.dynamic_enrich_calls == [
            (0, max(bili.poller.DYNAMIC_CARD_LIMIT, len(items)), len(items))
        ]
        assert await store.seen_ids("dynamic", "1", ["100"]) == {"100"}
        # The second round sees the same item as already handled.
        await poller.tick_dynamic()
        assert await store.outbox_count() == 1
    finally:
        await store.close()

@asyncio_test
async def test_dynamic_first_poll_uses_newest_published_item(bili, tmp_path):
    store = await open_store(bili, tmp_path)
    try:
        items = [
            {
                "id_str": "pinned-old",
                "modules": {
                    "module_author": {"pub_ts": 1000},
                    "module_dynamic": {"desc": {"text": "旧置顶"}},
                },
            },
            {
                "id_str": "newest",
                "modules": {
                    "module_author": {"pub_ts": 3000},
                    "module_dynamic": {"desc": {"text": "最新"}},
                },
            },
        ]
        latest = await bili.api.space.latest_dynamic(FakeApi(items={"1": items}), "1")
        assert latest.item_id == "newest"
        await store.upsert_target(
            bili.models.TargetInfo(
                "dynamic", "1", latest_id=latest.item_id, latest_ts=latest.published_at
            )
        )
        await store.add_subscription("dynamic", "1", "group", "900")
        poller = bili.poller.Poller(
            FakeApi(items={"1": items}), store, intervals={"dynamic": 0}
        )
        await poller.tick_dynamic()
        assert await store.outbox_count() == 0

        items.append(
            {
                "id_str": "after-subscribe",
                "modules": {
                    "module_author": {"pub_ts": 4000},
                    "module_dynamic": {"desc": {"text": "订阅后的新动态"}},
                },
            }
        )
        await poller.tick_dynamic()
        assert await store.outbox_count() == 1
    finally:
        await store.close()


# --- live-recommendation dynamics --------------------------------------------


LIVE_RCMD_ID = "1269827911680000004"


def _live_rcmd_item(room_id: int | None, item_id: str = LIVE_RCMD_ID):
    """A top-level live-recommendation feed entry, in the real feed shape."""
    live_info = {"title": "试试新麦"}
    if room_id is not None:
        live_info["room_id"] = room_id
    return {
        "id_str": item_id,
        "type": "DYNAMIC_TYPE_LIVE_RCMD",
        "modules": {
            "module_author": {"pub_ts": 1794493250, "name": "UP"},
            "module_dynamic": {
                "desc": None,
                "major": {
                    "type": "MAJOR_TYPE_LIVE_RCMD",
                    "live_rcmd": {"content": json.dumps({"live_play_info": live_info})},
                },
            },
        },
    }


async def _open_live_and_dynamic_subscription(bili, tmp_path, room_id: str):
    """The real wiring: live target + subscription, plus a dynamic subscription."""
    store = await open_store(bili, tmp_path)
    await store.upsert_target(
        bili.models.TargetInfo("live", "341368", room_id=room_id)
    )
    await store.add_subscription("live", "341368", "group", "900")
    await store.upsert_target(bili.models.TargetInfo("dynamic", "341368"))
    await store.add_subscription("dynamic", "341368", "group", "900")
    return store


@asyncio_test
async def test_live_recommendation_for_the_subscribed_room_is_seen_not_pushed(
    bili, tmp_path
):
    store = await _open_live_and_dynamic_subscription(bili, tmp_path, "544803")
    try:
        api = FakeApi(items={"341368": [_live_rcmd_item(544803)]})
        poller = bili.poller.Poller(api, store, intervals={"dynamic": 0})
        await poller.tick_dynamic()
        # 开播卡已经由直播订阅推送，动态副本只记录已读，不进 outbox。
        assert await store.outbox_count() == 0
        assert await store.seen_ids("dynamic", "341368", [LIVE_RCMD_ID]) == {
            LIVE_RCMD_ID
        }
    finally:
        await store.close()


@asyncio_test
async def test_live_recommendation_for_a_foreign_room_is_pushed(bili, tmp_path):
    store = await _open_live_and_dynamic_subscription(bili, tmp_path, "544803")
    try:
        api = FakeApi(items={"341368": [_live_rcmd_item(999999)]})
        poller = bili.poller.Poller(api, store, intervals={"dynamic": 0})
        await poller.tick_dynamic()
        # 推的是别的直播间，不是订阅开播的重复副本，照常推送。
        rows = await store.outbox_rows()
        assert len(rows) == 1
        card = json.loads(rows[0].card_json)
        assert card["url"] == "https://live.bilibili.com/999999"
        assert card["room_id"] == "999999"
    finally:
        await store.close()


@asyncio_test
async def test_live_recommendation_is_skipped_when_the_room_was_never_seen(
    bili, tmp_path
):
    store = await _open_live_and_dynamic_subscription(bili, tmp_path, "")
    try:
        api = FakeApi(items={"341368": [_live_rcmd_item(544803)]})
        poller = bili.poller.Poller(api, store, intervals={"dynamic": 0})
        await poller.tick_dynamic()
        # 订阅的直播间号还没采到：排除不了是重复副本，按重复处理。
        assert await store.outbox_count() == 0
        assert await store.seen_ids("dynamic", "341368", [LIVE_RCMD_ID]) == {
            LIVE_RCMD_ID
        }
    finally:
        await store.close()


@asyncio_test
async def test_live_recommendation_is_pushed_without_a_live_subscription(
    bili, tmp_path
):
    store = await open_store(bili, tmp_path)
    try:
        await store.upsert_target(bili.models.TargetInfo("dynamic", "341368"))
        await store.add_subscription("dynamic", "341368", "group", "900")
        api = FakeApi(items={"341368": [_live_rcmd_item(544803)]})
        poller = bili.poller.Poller(api, store, intervals={"dynamic": 0})
        await poller.tick_dynamic()
        # 只订阅动态、没订阅直播：不存在开播卡重复，推荐卡按普通动态推送。
        rows = await store.outbox_rows()
        assert len(rows) == 1
        card = json.loads(rows[0].card_json)
        assert card["live_dynamic"] is True
        assert card["url"] == "https://live.bilibili.com/544803"
    finally:
        await store.close()


# --- official account lottery filter ----------------------------------------


def _official_samples() -> dict[str, dict]:
    import json
    from pathlib import Path

    fixtures = Path(__file__).parent / "fixtures/bilibili/endfield_official"
    return {
        name: json.loads((fixtures / f"{name}.json").read_text(encoding="utf-8"))["item"]
        for name in ("activity", "livestream", "lottery_start", "lottery_result")
    }


@asyncio_test
async def test_official_lottery_dynamics_never_reach_the_outbox(bili, tmp_path):
    """Four verified official samples: two are queued, two are skipped."""
    import json

    uid = "1265652806"
    samples = _official_samples()
    items = [
        samples[name]
        for name in ("lottery_start", "lottery_result", "activity", "livestream")
    ]
    store = await open_store(bili, tmp_path)
    try:
        await store.upsert_target(bili.models.TargetInfo("dynamic", uid))
        await store.add_subscription("dynamic", uid, "group", "900")
        poller = bili.poller.Poller(
            FakeApi(items={uid: items}), store, intervals={"dynamic": 0}
        )
        await poller.tick_dynamic()

        rows = await store.outbox_rows()
        titles = [json.loads(row.card_json)["title"] for row in rows]
        assert len(rows) == 2, titles
        assert any("趣味活动说明" in title for title in titles)
        assert any("前瞻特别节目" in title for title in titles)
        assert not any("抽奖" in title or "中奖" in title for title in titles)
        # Every sample is marked as read: a restart cannot replay the filtered ones.
        marked = await store.seen_ids(
            "dynamic", uid, [item["id_str"] for item in items]
        )
        assert marked == {item["id_str"] for item in items}

        await poller.tick_dynamic()
        assert await store.outbox_count() == 2
    finally:
        await store.close()


@asyncio_test
async def test_official_page_is_not_limited_to_five_items(bili, tmp_path):
    """Lottery posts must not push a valid post out of the five-card window."""
    import json

    uid = "1265652806"
    samples = _official_samples()
    items = []
    for index in range(5):
        clone = json.loads(json.dumps(samples["lottery_start"]))
        clone["id_str"] = f"90000{index}"
        items.append(clone)
    items.append(samples["activity"])
    store = await open_store(bili, tmp_path)
    try:
        await store.upsert_target(bili.models.TargetInfo("dynamic", uid))
        await store.add_subscription("dynamic", uid, "group", "900")
        poller = bili.poller.Poller(
            FakeApi(items={uid: items}), store, intervals={"dynamic": 0}
        )
        await poller.tick_dynamic()

        rows = await store.outbox_rows()
        assert len(rows) == 1
        assert "趣味活动说明" in json.loads(rows[0].card_json)["title"]
    finally:
        await store.close()

