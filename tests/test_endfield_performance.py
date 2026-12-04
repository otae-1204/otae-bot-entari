from __future__ import annotations

import asyncio
import importlib
import unittest
from unittest.mock import AsyncMock, patch

import plugins.endfield.catalog.handlers as catalog_handlers
import plugins.endfield.handlers as endfield
from plugins.endfield.rendering import cards as draw
from plugins.endfield.providers.warfarin import WarfarinAPIError
from plugins.endfield.catalog.commands import EndfieldCandidate, ParsedEndfieldCommand
from plugins.endfield.catalog.models import (
    EquipmentCatalogGroupView,
    EquipmentCatalogItemView,
    EquipmentCatalogView,
    EquipmentView,
    OperatorView,
)
from otae_bot.infrastructure.http.client import HttpResource, clear_http_cache


service_module = importlib.import_module("plugins.endfield.catalog.service")


class EndfieldPerformanceBehaviorTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        await endfield._CARD_CACHE.clear()
        await clear_http_cache("endfield-")

    async def test_fz_summary_hit_skips_search_request(self):
        class FakeClient:
            search_calls = 0

            async def fz_article_summaries(self, prefix):
                return {"articles": [{"title": "干员/莱万汀"}]}

            async def fz_search(self, query):
                self.search_calls += 1
                return {"hits": []}

        fake = FakeClient()
        with patch.object(catalog_handlers, "client", fake):
            candidates = await catalog_handlers._resolve_operator_candidates_fz("lwt")
        self.assertEqual(fake.search_calls, 0)
        self.assertEqual(candidates[0].key, "干员/莱万汀")
        self.assertEqual(candidates[0].score, 100)

    async def test_fz_equipment_candidates_prefer_group_then_exact_item(self):
        catalog = EquipmentCatalogView(
            "全部装备套组",
            groups=[
                EquipmentCatalogGroupView(
                    "长息装备组",
                    [
                        EquipmentCatalogItemView(
                            "长息轻护甲",
                            "装备/长息轻护甲",
                            "长息装备组",
                            rarity=5,
                        )
                    ],
                )
            ],
            total_count=1,
        )
        with patch.object(
            endfield.service,
            "get_equipment_catalog_view_from_fz",
            AsyncMock(return_value=catalog),
        ) as loader:
            group_candidates = await catalog_handlers._resolve_equipment_candidates_fz("长息")
            item_candidates = await catalog_handlers._resolve_equipment_candidates_fz("长息轻护甲")
            alias_candidates = await catalog_handlers._resolve_equipment_candidates_fz("长息充能甲")

        loader.assert_awaited()
        selected_group, _ = endfield.choose_candidate(group_candidates)
        selected_item, _ = endfield.choose_candidate(item_candidates)
        selected_alias, _ = endfield.choose_candidate(alias_candidates)
        self.assertEqual(selected_group.kind, "equipment_catalog")
        self.assertEqual(selected_group.key, "gold::长息装备组")
        self.assertEqual(selected_item.kind, "equipment")
        self.assertEqual(selected_item.key, "装备/长息轻护甲")
        self.assertEqual(selected_alias.key, "装备/长息轻护甲")

    async def test_fz_equipment_catalog_defaults_gold_and_accepts_all_filter(self):
        catalog = EquipmentCatalogView("全部装备套组")
        loader = AsyncMock(return_value=catalog)
        with patch.object(endfield.service, "get_equipment_catalog_view", loader):
            default = await catalog_handlers._resolve_equipment_candidates_fz("__all__")
            all_items = await catalog_handlers._resolve_equipment_candidates_fz("__all__", "all")

        self.assertEqual(default[0].key, "gold::")
        self.assertEqual(all_items[0].key, "all::")

    async def test_fz_article_and_richtext_start_concurrently(self):
        article_started = asyncio.Event()
        richtext_started = asyncio.Event()
        release = asyncio.Event()

        class FakeClient:
            async def fz_article_by_title(self, title):
                article_started.set()
                await release.wait()
                return {"article": {"title": title}}

            async def fz_game_richtext(self):
                richtext_started.set()
                await release.wait()
                return {"styles": {}}

        task = asyncio.create_task(service_module._fz_article_and_richtext(FakeClient(), "干员/莱万汀"))
        await asyncio.wait_for(asyncio.gather(article_started.wait(), richtext_started.wait()), timeout=1)
        release.set()
        article, richtext = await task
        self.assertEqual(article["article"]["title"], "干员/莱万汀")
        self.assertEqual(richtext, {"styles": {}})

    async def test_fz_richtext_failure_still_returns_article(self):
        class FakeClient:
            async def fz_article_by_title(self, title):
                return {"article": {"title": title}}

            async def fz_game_richtext(self):
                raise WarfarinAPIError("offline")

        article, richtext = await service_module._fz_article_and_richtext(FakeClient(), "干员/莱万汀")
        self.assertEqual(article["article"]["title"], "干员/莱万汀")
        self.assertEqual(richtext, {})

    async def test_remote_image_batch_deduplicates_urls(self):
        seen = []

        async def fake_fetch_many(urls, **kwargs):
            seen.extend(urls)
            return {
                url: HttpResource(b"image", "image/png", 200, url)
                for url in urls
            }

        with patch.object(draw, "fetch_many_resilient", fake_fetch_many):
            results = await draw._image_data_urls(["https://asset/a.png", "https://asset/a.png"])
        self.assertEqual(seen, ["https://asset/a.png"])
        self.assertTrue(results["https://asset/a.png"].startswith("data:image/png;base64,"))

    async def test_rendered_card_cache_singleflights_and_dev_clear_works(self):
        calls = 0

        rendered_sources = []

        async def renderer(key, source):
            nonlocal calls
            calls += 1
            rendered_sources.append(source)
            await asyncio.sleep(0.02)
            return b"png-data"

        candidate = EndfieldCandidate("operator", "干员/莱万汀", "莱万汀", 100, "fz")
        with patch.dict(catalog_handlers.CONTENT_RENDERERS, {"operator": renderer}, clear=False):
            first, second = await asyncio.gather(
                catalog_handlers._render_candidate(candidate, "fz"),
                catalog_handlers._render_candidate(candidate, "fz"),
            )
            third = await catalog_handlers._render_candidate(candidate, "fz")
        self.assertEqual((first, second, third), ((b"png-data",), (b"png-data",), (b"png-data",)))
        self.assertEqual(calls, 1)
        self.assertEqual(rendered_sources, ["fz"])

        command = ParsedEndfieldCommand("dev", dev_action="cache", args=("clear", "operator"))
        message = await catalog_handlers._handle_dev_command(command)
        self.assertIn("operator", message)
        self.assertIn("缓存", message)
        self.assertEqual((await endfield._CARD_CACHE.stats()).entries, 0)

    async def test_requested_source_skips_other_candidate_resolvers(self):
        calls = []

        async def fz_resolver(query):
            calls.append(("fz", query))
            return [EndfieldCandidate("operator", "干员/莱万汀", "莱万汀", 100, "fz")]

        async def warfarin_resolver(query):
            calls.append(("warfarin", query))
            return [EndfieldCandidate("operator", "laevatain", "莱万汀", 100, "warfarin")]

        resolvers = {"operator": {"fz": fz_resolver, "warfarin": warfarin_resolver}}
        with patch.dict(catalog_handlers.SOURCE_CANDIDATE_RESOLVERS, resolvers, clear=True):
            candidates = await catalog_handlers._resolve_candidates_from_sources(
                "operator", "莱万汀", "warfarin"
            )

        self.assertEqual(calls, [("warfarin", "莱万汀")])
        self.assertEqual([candidate.source for candidate in candidates], ["warfarin"])

    async def test_render_operator_uses_candidate_source_without_fallback(self):
        view = OperatorView("莱万汀", "laevatain", "Warfarin/laevatain")
        with (
            patch.object(endfield.service, "get_operator_view_from_warfarin", AsyncMock(return_value=view)) as selected,
            patch.object(endfield.service, "get_operator_view", AsyncMock()) as fallback,
            patch.object(catalog_handlers, "draw_operator_card", AsyncMock(return_value=b"png-data")),
        ):
            output = await catalog_handlers._render_operator("laevatain", "warfarin")

        self.assertEqual(output, b"png-data")
        selected.assert_awaited_once_with("laevatain")
        fallback.assert_not_awaited()

    async def test_render_equipment_uses_fz_source(self):
        view = EquipmentView("长息轻护甲", "装备/长息轻护甲")
        with (
            patch.object(endfield.service, "get_equipment_view_from_fz", AsyncMock(return_value=view)) as selected,
            patch.object(endfield.service, "get_equipment_view", AsyncMock()) as fallback,
            patch.object(catalog_handlers, "draw_equipment_card", AsyncMock(return_value=b"png-data")),
        ):
            output = await catalog_handlers._render_equipment("装备/长息轻护甲", "fz")

        self.assertEqual(output, b"png-data")
        selected.assert_awaited_once_with("装备/长息轻护甲")
        fallback.assert_not_awaited()

    async def test_render_equipment_catalog_uses_group_and_rarity_key(self):
        view = EquipmentCatalogView("长息装备组", rarity_filter="purple")
        with (
            patch.object(endfield.service, "get_equipment_catalog_view", AsyncMock(return_value=view)) as selected,
            patch.object(catalog_handlers, "draw_equipment_catalog_card", AsyncMock(return_value=b"png-data")),
        ):
            output = await catalog_handlers._render_equipment_catalog("purple::长息装备组", "fz")

        self.assertEqual(output, b"png-data")
        selected.assert_awaited_once_with("长息装备组", "purple", source="fz")


if __name__ == "__main__":
    unittest.main()
