"""终末地接入 AssetBroker：card_detail 后预取、持有率快照后台写、清缓存与状态行。"""

from __future__ import annotations

import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from otae_bot.infrastructure.http.client import HttpResource
import plugins.endfield.account.handlers as account_handlers
from plugins.endfield import handlers
from plugins.endfield.rendering import cards
from plugins.endfield.account import prefetch
from plugins.endfield.rendering.account_detail import image_urls as _account_detail_icon_urls
from plugins.endfield.account.detail.service import build_account_detail_view
from plugins.endfield.cold_start import (
    REMOTE_ASSET_NAMESPACE,
    shared_image_namespaces,
)
from plugins.endfield.providers.assets import sprite_png

HYCDN = "https://bbs.hycdn.cn/image/{}.png"


def _detail() -> dict:
    def equip(name: str) -> dict:
        return {"equipData": {"name": name, "iconUrl": HYCDN.format(name)}}

    return {
        "base": {"name": "测试管理员", "avatarUrl": HYCDN.format("avatar")},
        "chars": [
            {
                "charData": {
                    "id": "chr_a",
                    "name": "甲",
                    "profession": {"key": "profession_guard"},
                    "property": {"key": "char_property_cryst"},
                    "avatarSqUrl": HYCDN.format("a-square"),
                    "avatarRtUrl": HYCDN.format("a-rect"),
                    "skills": [{"id": "s1", "iconUrl": HYCDN.format("skill-1")}, {"id": "s2", "iconUrl": ""}],
                },
                "weapon": {"weaponData": {"name": "剑", "iconUrl": HYCDN.format("weapon")}},
                "bodyEquip": equip("body"),
                "secondAccessory": equip("accessory"),
                "tacticalItem": {"tacticalItemData": {"name": "饮料", "iconUrl": HYCDN.format("tactical")}},
            },
            {
                "charData": {
                    "id": "chr_b",
                    "name": "乙",
                    "profession": {"key": "profession_caster"},
                    "property": {"key": "char_property_fire"},
                    "avatarSqUrl": HYCDN.format("b-square"),
                    "skills": [{"id": "s1", "iconUrl": HYCDN.format("skill-1")}],
                },
            },
            "not-a-character",
        ],
    }


class DetailAssetUrlTests(unittest.TestCase):
    def test_urls_match_the_detail_card_plus_class_and_element_icons(self):
        detail = _detail()
        card = set(_account_detail_icon_urls(build_account_detail_view(detail, uid="x")))
        semantic = {
            sprite_png("charprofessionicon", "icon_profession_0_s"),
            sprite_png("elementicon", "icon_charattrtype_cold"),
            sprite_png("charprofessionicon", "icon_profession_5_s"),
            sprite_png("elementicon", "icon_charattrtype_fire"),
        }
        urls = prefetch.detail_asset_urls(detail)
        self.assertEqual(len(urls), len(set(urls)))
        self.assertEqual(set(urls), card | semantic)
        self.assertNotIn(HYCDN.format("a-rect"), urls)  # the detail card never draws it

    def test_empty_or_odd_payloads_give_no_urls(self):
        self.assertEqual(prefetch.detail_asset_urls({}), ())
        self.assertEqual(prefetch.detail_asset_urls({"chars": None, "base": "x"}), ())


class CardDetailSnapshotTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        await handlers._CARD_DETAIL_CACHE.clear()


    async def test_failed_snapshot_write_is_swallowed_and_cleanup_cancels_pending_writes(self):
        role = SimpleNamespace(role_id="r2", server_id="1")
        blocked = asyncio.Event()

        async def never(_role, _detail):
            await blocked.wait()

        with (
            patch.object(handlers.official_client, "card_detail", AsyncMock(return_value={})),
            patch.object(handlers.ownership_stats_service, "persist_detail", AsyncMock(side_effect=RuntimeError)),
            patch.object(account_handlers, "prefetch_detail_assets"),
        ):
            await account_handlers._card_detail_with_snapshot("token", role)
            await asyncio.sleep(0.01)  # the failing write ran and was swallowed
        # A reused detail writes no snapshot; start the second round from a real fetch.
        await handlers._CARD_DETAIL_CACHE.clear()
        with (
            patch.object(handlers.official_client, "card_detail", AsyncMock(return_value={})),
            patch.object(handlers.ownership_stats_service, "persist_detail", side_effect=never),
            patch.object(account_handlers, "prefetch_detail_assets"),
        ):
            await account_handlers._card_detail_with_snapshot("token", role)
        pending = list(handlers._background_tasks)
        self.assertEqual(len(pending), 1)
        with (
            patch.object(handlers, "close_challenge_locale", AsyncMock()),
            patch.object(handlers.official_client, "close", AsyncMock()),
        ):
            await handlers._close_ownership_startup_task()
        self.assertTrue(pending[0].cancelled())
        self.assertEqual(handlers._background_tasks, set())


class BrokerWiringTests(unittest.IsolatedAsyncioTestCase):


    async def test_card_assets_borrow_other_namespaces_and_report_network_counts(self):
        from otae_bot.infrastructure.http.assets import BatchResult, BatchStats
        from plugins.endfield.rendering.health import track_render_health

        url = "https://bbs.hycdn.cn/image/overview.png"

        async def fake_fetch(urls, **kwargs):
            self.assertEqual(kwargs["disk_aliases"], shared_image_namespaces(REMOTE_ASSET_NAMESPACE))
            return BatchResult(
                {url: HttpResource(b"img", "image/png", 200, url)},
                {},
                BatchStats(requested=1, network=1, revalidated=1, refill=0),
            )

        with track_render_health() as health, patch.object(cards, "fetch_many_resilient", fake_fetch):
            prepared = await cards._prepare_assets([url], inline=True)
        self.assertTrue(prepared.urls[url].startswith("data:image/png;base64,"))
        self.assertEqual((health.network, health.revalidated, health.refill), (1, 1, 0))


if __name__ == "__main__":
    unittest.main()
