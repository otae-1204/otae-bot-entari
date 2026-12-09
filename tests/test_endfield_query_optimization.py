from __future__ import annotations

import asyncio
import unittest
from collections import Counter
from dataclasses import asdict, replace
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import plugins.endfield.catalog.handlers as catalog_handlers
import plugins.endfield.handlers as endfield
from plugins.endfield import caches
from plugins.endfield.catalog import commands
from plugins.endfield.catalog.models import (
    LoadoutEffectView,
    LoadoutEquipmentView,
    LoadoutPanelStatView,
    LoadoutView,
    WeaponView,
)
from plugins.endfield.catalog.service import EndfieldService


#: a 1×1 transparent PNG
PNG = bytes.fromhex(
    "89504e470d0a1a0a0000000d4948445200000001000000010806000000"
    "1f15c4890000000d4944415478da63f8ffff3f0005fe02fe0def46b80000000049454e44ae426082"
)


def loadout_view():
    return LoadoutView("莱万汀", "熔铸火焰", 90, 5, 90, 5, "力量", "智识", "单手剑")


class SearchKeyTests(unittest.TestCase):
    def setUp(self):
        commands._cached_search_keys.cache_clear()
        commands._cached_pinyin_syllables.cache_clear()


    def test_scoring_is_identical_with_and_without_cache(self):
        queries = (
            "莱万汀",
            "lwt",
            "laiwanting",
            "莱玩汀",
            "长息充能甲",
            "chixi",
            "Red Blade",
        )
        names = ("莱万汀", "长息轻护甲", "赤缨", "长息护手", "Red Blade")
        cached = [commands.score_candidate(query, *names) for query in queries]
        with (
            patch.object(commands, "_search_keys", commands._build_search_keys),
            patch.object(
                commands, "_pinyin_syllables", commands._build_pinyin_syllables
            ),
        ):
            uncached = [commands.score_candidate(query, *names) for query in queries]
        self.assertEqual(cached, uncached)


    def test_alias_changes_apply_immediately(self):
        with patch.object(commands, "aliases_for", return_value=()):
            before = commands.score_entity_candidate(
                "operator", "new-alias-xyz", "莱万汀"
            )
        with patch.object(commands, "aliases_for", return_value=("new-alias-xyz",)):
            after = commands.score_entity_candidate(
                "operator", "new-alias-xyz", "莱万汀"
            )
        self.assertLess(before, 100)
        self.assertEqual(after, 100)


class EquipmentDirectoryTests(unittest.IsolatedAsyncioTestCase):
    async def test_light_directory_preserves_items_without_fetching_suit_details(self):
        entries = [
            {
                "name": "长息轻护甲",
                "title": "装备/长息轻护甲",
                "group": "长息装备组",
                "rarity": 5,
            },
            {
                "name": "长息护手",
                "title": "装备/长息护手",
                "group": "长息装备组",
                "rarity": 5,
            },
            {
                "name": "巡行信使护甲",
                "title": "装备/巡行信使护甲",
                "group": "巡行信使装备组",
                "rarity": 4,
            },
        ]
        raw = {
            "revision": {
                "contentJson": {
                    "content": [{"attrs": {"roster": {"entries": entries}}}]
                }
            }
        }
        client = SimpleNamespace(fz_article_by_title=AsyncMock(return_value=raw))
        service = EndfieldService(client)
        for rarity in ("gold", "all"):
            with self.subTest(rarity=rarity):
                client.fz_article_by_title.reset_mock()
                light = await service.get_equipment_catalog_view_from_fz(
                    rarity_filter=rarity, include_details=False
                )
                client.fz_article_by_title.assert_awaited_once_with("装备")
                self.assertGreater(light.total_count, 0)
                client.fz_article_by_title.reset_mock()
                full = await service.get_equipment_catalog_view_from_fz(rarity_filter=rarity)
                self.assertEqual(
                    client.fz_article_by_title.await_count, 1 + len(full.groups)
                )
                self.assertEqual(asdict(light), asdict(full))


class RelationClient:
    def __init__(self):
        self.calls = Counter()
        self.fail = set()
        self.records = [
            {"name": "甲", "slug": "a", "weaponType": 3},
            {"name": "乙", "slug": "b", "weaponType": 3},
            {"name": "丙", "slug": "c", "weaponType": 3},
            {"name": "不同武器", "slug": "other", "weaponType": 1},
        ]
        self.details = {
            "a": {
                "data": {
                    "characterTable": {"defaultWeaponId": "sword-a"},
                    "charWpnRecommendTable": {
                        "weaponIds1": ["sword-a", "sword-b", "sword-c"]
                    },
                }
            },
            "b": {
                "data": {
                    "characterTable": {"defaultWeaponId": "sword-b"},
                    "charWpnRecommendTable": {"weaponIds1": ["sword-a", "sword-c"]},
                }
            },
            "c": {"data": {"characterTable": {"defaultWeaponId": "sword-a"}}},
        }

    async def weapons(self):
        return {
            "data": [
                {"id": f"sword-{key}", "name": key, "weaponType": 3} for key in "abc"
            ]
        }

    async def operators(self):
        return {"data": self.records}

    async def operator_detail(self, slug):
        self.calls[slug] += 1
        await asyncio.sleep(0)
        if slug in self.fail:
            raise RuntimeError("temporary upstream failure")
        return self.details[slug]


class WeaponRelationTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.client = RelationClient()
        self.service = EndfieldService(self.client)

    async def lookup(self, name="a"):
        return await self.service.find_weapon_operator_names(
            WeaponView(name, name, name, weapon_id=f"sword-{name}")
        )

    async def test_one_index_serves_multiple_weapons_with_default_precedence(self):
        self.assertEqual(await self.lookup("a"), ["甲", "丙"])
        self.assertEqual(await self.lookup("b"), ["乙"])
        self.assertEqual(await self.lookup("c"), ["甲", "乙"])
        self.assertEqual(self.client.calls, {"a": 1, "b": 1, "c": 1})

    async def test_callers_cannot_mutate_cached_names(self):
        names = await self.lookup()
        names.clear()
        self.assertEqual(await self.lookup(), ["甲", "丙"])

    async def test_concurrent_queries_build_one_index(self):
        outputs = await asyncio.gather(*(self.lookup() for _ in range(8)))
        self.assertEqual(outputs, [["甲", "丙"]] * 8)
        self.assertEqual(self.client.calls, {"a": 1, "b": 1, "c": 1})

    async def test_failed_detail_returns_partial_but_is_not_cached(self):
        self.client.fail.add("c")
        self.assertEqual(await self.lookup(), ["甲"])
        self.assertEqual((await self.service._weapon_relations.stats()).entries, 0)
        self.client.fail.clear()
        self.assertEqual(await self.lookup(), ["甲", "丙"])
        self.assertEqual(self.client.calls["c"], 2)


    async def test_catalog_change_invalidates_index_immediately(self):
        await self.lookup()
        self.client.records[0]["name"] = "甲改名"
        self.assertEqual(await self.lookup(), ["甲改名", "丙"])
        self.assertEqual(self.client.calls["a"], 2)

    async def test_ttl_expiry_refreshes_details(self):
        now = [100.0]
        self.service._weapon_relations._clock = lambda: now[0]
        self.assertEqual(await self.lookup(), ["甲", "丙"])
        self.client.details["a"]["data"]["characterTable"]["defaultWeaponId"] = (
            "sword-b"
        )
        now[0] += 61
        self.assertEqual(await self.lookup(), ["丙"])
        self.assertEqual(self.client.calls["a"], 2)

    async def test_manual_clear_invalidates_index(self):
        await self.lookup()
        self.assertEqual(await self.service.clear_query_caches(), 1)
        await self.lookup()
        self.assertEqual(self.client.calls["a"], 2)

    async def test_unknown_weapon_and_catalog_failure_still_return_empty(self):
        self.assertEqual(await self.lookup("missing"), [])
        with patch.object(
            self.client, "weapons", AsyncMock(side_effect=RuntimeError("offline"))
        ):
            self.assertEqual(await self.lookup(), [])
        self.assertEqual(self.client.calls, {})


class LoadoutCacheTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        await endfield._LOADOUT_CACHE.clear()

    async def asyncTearDown(self):
        await endfield._LOADOUT_CACHE.clear()

    async def test_repeated_and_concurrent_views_render_once(self):
        renderer = AsyncMock(return_value=(b"png", True))
        with patch.object(catalog_handlers, "draw_loadout_card_with_status", renderer):
            outputs = await asyncio.gather(
                *(catalog_handlers._render_loadout_view(loadout_view()) for _ in range(8))
            )
            self.assertEqual(outputs, [b"png"] * 8)
            self.assertEqual(
                await catalog_handlers._render_loadout_view(loadout_view()), b"png"
            )
        renderer.assert_awaited_once()

    async def test_any_rendered_view_change_invalidates_cache(self):
        view = loadout_view()
        changes = (
            {"operator_level": 80},
            {"operator_potential": 1},
            {"weapon_level": 80},
            {"weapon_potential": 1},
            {"source_version": "new"},
            {"operator_icon_url": "new-icon"},
            {"equipment": [LoadoutEquipmentView("长息护手", "护手", (3, 2, 1))]},
            {"primary_stats": [LoadoutPanelStatView("atk", "攻击力", "999")]},
            {"effects": [LoadoutEffectView("套装", "新效果", True)]},
        )
        renderer = AsyncMock(return_value=(b"png", True))
        with patch.object(catalog_handlers, "draw_loadout_card_with_status", renderer):
            await catalog_handlers._render_loadout_view(view)
            for change in changes:
                with self.subTest(change=change):
                    changed = replace(view, **change)
                    await catalog_handlers._render_loadout_view(changed)
                    await catalog_handlers._render_loadout_view(changed)
            await catalog_handlers._render_loadout_view(view)
        self.assertEqual(renderer.await_count, 1 + len(changes))

    async def test_renderer_version_invalidates_cache(self):
        renderer = AsyncMock(return_value=(b"png", True))
        with patch.object(catalog_handlers, "draw_loadout_card_with_status", renderer):
            await catalog_handlers._render_loadout_view(loadout_view())
            with patch.object(catalog_handlers, "CARD_RENDER_VERSION", "next-render-version"):
                await catalog_handlers._render_loadout_view(loadout_view())
        self.assertEqual(renderer.await_count, 2)

    async def test_incomplete_image_is_returned_but_not_cached(self):
        renderer = AsyncMock(
            side_effect=[(b"missing-icon", False), (b"complete", True)]
        )
        with patch.object(catalog_handlers, "draw_loadout_card_with_status", renderer):
            self.assertEqual(
                await catalog_handlers._render_loadout_view(loadout_view()), b"missing-icon"
            )
            self.assertEqual((await endfield._LOADOUT_CACHE.stats()).entries, 0)
            self.assertEqual(
                await catalog_handlers._render_loadout_view(loadout_view()), b"complete"
            )
            self.assertEqual(
                await catalog_handlers._render_loadout_view(loadout_view()), b"complete"
            )
        self.assertEqual(renderer.await_count, 2)

    async def test_failed_render_is_not_cached(self):
        renderer = AsyncMock(
            side_effect=[RuntimeError("browser unavailable"), (b"png", True)]
        )
        with patch.object(catalog_handlers, "draw_loadout_card_with_status", renderer):
            with self.assertRaisesRegex(RuntimeError, "browser unavailable"):
                await catalog_handlers._render_loadout_view(loadout_view())
            self.assertEqual(
                await catalog_handlers._render_loadout_view(loadout_view()), b"png"
            )
        self.assertEqual(renderer.await_count, 2)

    async def test_loadout_cache_expires_and_is_bounded(self):
        now = [100.0]
        renderer = AsyncMock(return_value=(b"png", True))
        with (
            patch.object(endfield._LOADOUT_CACHE, "_clock", lambda: now[0]),
            patch.object(catalog_handlers, "draw_loadout_card_with_status", renderer),
        ):
            await catalog_handlers._render_loadout_view(loadout_view())
            now[0] += 61
            await catalog_handlers._render_loadout_view(loadout_view())
            self.assertEqual(renderer.await_count, 1)  # the content-keyed PNG outlives a minute
            now[0] += caches.RENDER_CACHE_TTL_SECONDS
            await catalog_handlers._render_loadout_view(loadout_view())
        self.assertEqual(renderer.await_count, 2)
        self.assertEqual(endfield._LOADOUT_CACHE.max_entries, 32)
        self.assertEqual(endfield._LOADOUT_CACHE.max_bytes, 24 * 1024 * 1024)


    async def test_missing_required_assets_mark_image_incomplete(self):
        from plugins.endfield.rendering import challenge_common as cc
        from plugins.endfield.rendering import loadout

        view = replace(loadout_view(), operator_id="char_test")
        self.assertFalse(loadout.complete(view, cc.ChallengeArt()))
        # Nothing to load (no ids, no equipment) is complete.
        self.assertTrue(loadout.complete(loadout_view(), cc.ChallengeArt()))

    async def test_successful_fallback_asset_is_complete(self):
        from plugins.endfield.rendering import challenge_common as cc
        from plugins.endfield.rendering import loadout

        view = replace(loadout_view(), operator_id="char_test")
        fallback = loadout.operator_urls(view)[-1]
        art = cc.ChallengeArt({fallback: PNG})
        self.assertEqual(loadout.first_url(art, loadout.operator_urls(view)), fallback)
        self.assertTrue(loadout.complete(view, art))


