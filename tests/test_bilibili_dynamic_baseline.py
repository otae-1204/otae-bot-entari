"""Dynamic subscription baselines must use the newest feed item, not items[0]."""

from __future__ import annotations

import sys
from types import SimpleNamespace

import pytest

from tests.support.bilibili import asyncio_test
from tests.support.loaders import _load_bili_new_module


@pytest.fixture(scope="module")
def bili():
    detect = _load_bili_new_module("detect")
    return SimpleNamespace(
        api=_load_bili_new_module("api"),
        detect=detect,
        models=sys.modules[detect.__package__ + ".models"],
    )


def _item(item_id: str, pub_ts: int, text: str) -> dict:
    return {
        "id_str": item_id,
        "type": "DYNAMIC_TYPE_WORD",
        "modules": {
            "module_author": {"pub_ts": pub_ts, "name": "UP"},
            "module_dynamic": {"desc": {"text": text}},
        },
    }


class _FakeApi:
    def __init__(self, items: list[dict]):
        self._items = items

    async def dynamic_items(self, uid: str, deadline=None):
        assert uid == "123"
        return self._items



@asyncio_test
async def test_latest_dynamic_keeps_first_item_when_feed_is_ordered(bili):
    items = [
        _item("newest", 300, "最新"),
        _item("older", 200, "旧"),
    ]
    card = await bili.api.space.latest_dynamic(_FakeApi(items), "123")
    assert card.item_id == "newest"
