"""Live card types: a room preview and the subscription transitions pick the right card.

The card rendering itself is covered by tests/test_bilibili_card_rendering.py.
"""

from __future__ import annotations

import asyncio
import sys
from unittest.mock import AsyncMock

import pytest

from tests.support.loaders import _bili_root_package, _load_bili_new_module


@pytest.mark.parametrize("status,kind", [(1, "live_on"), (2, "live_idle")])
def test_room_preview_does_not_claim_a_stream_just_ended(status, kind):
    api_module = _load_bili_new_module("api")
    models = sys.modules[_bili_root_package(api_module) + ".models"]
    client = api_module.BiliApi()
    client._live_room = AsyncMock(
        return_value={"live_status": status, "title": "同一直播间"}
    )
    target = models.TargetInfo("live", "123", name="主播", room_id="456")
    card = asyncio.run(client.live_card(target))
    assert card.card_type == kind


@pytest.mark.parametrize(
    "was_live,is_live,kind", [(False, True, "live_on"), (True, False, "live_off")]
)
def test_subscription_transitions_still_send_start_and_end_notifications(
    was_live, is_live, kind
):
    # The transition rule now lives in the pure detect layer (refactor phase 4);
    # the assertions are the ones the service-level test made before.
    detect_module = _load_bili_new_module("detect")
    models = sys.modules[detect_module.__package__ + ".models"]
    target = models.TargetInfo(
        "live",
        "123",
        name="主播",
        room_id="456",
        is_live=was_live,
        last_cover="https://example.test/previous-cover.png",
    )
    observation = models.LiveObservation("123", room_id="456", is_live=is_live)
    updated, events = detect_module.detect_live(target, observation, 1234)
    assert [event.card.card_type for event in events] == [kind]
    card = events[0].card
    assert card.cover_url == target.last_cover
    assert updated.is_live is is_live
