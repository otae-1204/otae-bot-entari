from __future__ import annotations

import asyncio
import hashlib
import io
import json
import threading
import unittest
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import plugins.endfield.account.handlers as account_handlers
from plugins.endfield import handlers
from plugins.endfield.account.client import EndfieldAPIError
from plugins.endfield.account.exploration import artwork, thumbnails, version
from plugins.endfield.account.exploration.models import (
    CollectionProgress,
    ExplorationRegion,
)
from plugins.endfield.account.exploration.service import build_exploration_view
from plugins.endfield.account.exploration.thumbnails import (
    match_thumbnails,
)
from plugins.endfield.account.store import EndfieldRole, EndfieldStore
from plugins.endfield.catalog.commands import parse_command
from plugins.endfield.providers.akedata import AKEDATA_TIMEOUT_SECONDS
from plugins.endfield.rendering import exploration as card
from plugins.endfield.rendering.account_base import region_color

FIXTURE = Path(__file__).parent / "fixtures/endfield/exploration/screenshot.json"


def detail_fixture():
    return json.loads(FIXTURE.read_text(encoding="utf-8"))["detail"]


def build(detail=None):
    return build_exploration_view(
        detail_fixture() if detail is None else detail, uid="****4321", server_name="1"
    )


def production_detail():
    """Simulate card/detail as served: domain_N IDs, English or bare-ID names."""

    def level(level_id, name):
        return {
            "levelId": level_id,
            "name": name,
            "trchestCount": {"count": 1, "total": 2},
        }

    return {
        "domain": [
            {
                "domainId": "domain_1",
                "name": "Valley IV",
                "levels": [
                    level("map01_lv001", "The Hub"),
                    level("map01_lv002", "Valley Pass"),
                ],
            },
            {
                "domainId": "domain_2",
                "name": {"en": "Wuling"},
                "levels": [
                    level("indie_dg007", "indie_dg007"),
                    level("map02_lv005", "Test Area"),
                    level("indie_dg016", "indie_dg016"),
                    level("map02_lv099", "Frontier Pass"),
                ],
            },
            {
                "domainId": "domain_3",
                "name": "New Domain",
                "levels": [level("map03_lv001", "New Level")],
            },
        ]
    }


class ExplorationParsingTests(unittest.TestCase):
    def test_aliases_and_account_selectors(self):
        for text in (
            "探索",
            "地区探索",
            "探索统计",
            "explore",
            "EXPLORATION",
            "账号 探索",
        ):
            with self.subTest(text=text):
                command = parse_command(text)
                self.assertEqual(
                    (command.action, command.account_selector), ("exploration", "")
                )
        for selector in ("2", "4321", "测试 管理员"):
            command = parse_command(f"探索 {selector}")
            self.assertEqual(
                (command.action, command.account_selector), ("exploration", selector)
            )
        self.assertEqual(parse_command("账号 探索 2").account_selector, "2")

    def test_screenshot_keeps_all_regions_and_six_column_order(self):
        view = build()
        # The API lists the oldest map first; the card reverses that, newest on top,
        # and keeps each region's own level order.
        domains = detail_fixture()["domain"]
        self.assertEqual([domain["name"] for domain in domains], ["四号谷地", "武陵"])
        self.assertEqual([region.name for region in view.regions], ["武陵", "四号谷地"])
        for region, domain in zip(view.regions, reversed(domains)):
            self.assertEqual(
                [level.level_id for level in region.levels],
                [level["levelId"] for level in domain["levels"]],
            )
        self.assertEqual(view.level_count, 13)
        self.assertEqual(view.regions[0].levels[3].name, "应龙关")
        self.assertEqual(
            [value.count for value in view.regions[0].levels[3].collections],
            [26, 16, 4, 0, 2, 8],
        )
        self.assertEqual(
            [value.total for value in view.regions[0].levels[3].collections],
            [26, 16, 4, 0, 2, 8],
        )
        self.assertEqual(view.regions[-1].levels[-1].name, "矿脉源区")

    def test_production_ids_take_packaged_chinese_names_newest_map_first(self):
        view = build(production_detail())
        self.assertEqual(
            [(region.region_id, region.name) for region in view.regions],
            [
                ("domain_3", "New Domain"),
                ("domain_2", "武陵"),
                ("domain_1", "四号谷地"),
            ],
        )
        self.assertEqual(
            [[level.name for level in region.levels] for region in view.regions],
            [
                # Absent from the packaged artwork: the API's own text stays.
                ["New Level"],
                ["首墩内部", "试验园区", "遂明", "Frontier Pass"],
                ["枢纽区", "谷地通道"],
            ],
        )
        # A parent without a known ID still takes the one map its levels share.
        detail = production_detail()
        detail["domain"][1]["domainId"] = "domain_wuling"
        self.assertEqual(build(detail).regions[1].name, "武陵")
        # Levels from two different maps name no parent.
        detail["domain"][1]["levels"].append({"levelId": "map01_lv003"})
        self.assertEqual(build(detail).regions[1].name, "Wuling")
        self.assertEqual(build(detail).regions[1].levels[-1].name, "阿伯莉采石场")
        # Region bars take the theme colour by domain ID; unknown maps fall back to the theme's neutral grey.
        self.assertEqual(
            [region_color(region) for region in build(production_detail()).regions],
            ["#848b91", "#51b8ba", "#8cb847"],
        )

    def test_future_regions_and_names_are_not_hardcoded(self):
        detail = {
            "domain": [
                {
                    "domainId": "future",
                    "name": {"zh": "新地区", "en": "New"},
                    "levels": [
                        {
                            "levelId": "new",
                            "name": {"zh-CN": "新区域"},
                            "trchestCount": {"count": "4", "total": "12"},
                        },
                    ],
                }
            ]
        }
        view = build(detail)
        self.assertEqual(view.regions[0].name, "新地区")
        self.assertEqual(view.regions[0].levels[0].name, "新区域")
        self.assertEqual(
            view.regions[0].levels[0].collections[0], CollectionProgress(4, 12)
        )

    def test_zero_total_missing_field_and_zero_collected_remain_distinct(self):
        detail = {
            "domain": [
                {
                    "levels": [
                        {
                            "levelId": "a",
                            "trchestCount": {"count": 0, "total": 10},
                            "puzzleCount": {"count": 0, "total": 0},
                            "pieceCount": {"total": 2},
                            "equipTrchestCount": {"count": 1},
                        }
                    ]
                }
            ]
        }
        values = build(detail).regions[0].levels[0].collections
        self.assertFalse(values[0].absent)
        self.assertTrue(values[1].absent)
        self.assertEqual(values[2], CollectionProgress())
        self.assertEqual(values[3], CollectionProgress(None, 2))
        self.assertEqual(values[4], CollectionProgress(1, None))
        self.assertFalse(any(value.complete for value in values))

    def test_invalid_numbers_are_unknown_and_overcollection_is_not_clamped(self):
        for invalid in (-1, True, 2.5, "-1", "2.5", {}, [], "not-a-number"):
            with self.subTest(invalid=invalid):
                detail = {
                    "domain": [
                        {"levels": [{"trchestCount": {"count": invalid, "total": 10}}]}
                    ]
                }
                self.assertIsNone(
                    build(detail).regions[0].levels[0].collections[0].count
                )
        detail = {
            "domain": [
                {
                    "levels": [
                        {
                            "trchestCount": {"count": 12, "total": 10},
                            "trstarCount": {"count": 1, "total": 0},
                        }
                    ]
                }
            ]
        }
        view = build(detail)
        self.assertEqual(
            view.regions[0].levels[0].collections[0], CollectionProgress(12, 10)
        )
        self.assertTrue(view.regions[0].levels[0].collections[5].inconsistent)
        self.assertFalse(view.regions[0].levels[0].collections[5].absent)
        self.assertTrue(view.warnings)

    def test_legacy_counts_join_by_level_id_not_array_position(self):
        detail = {
            "domain": [
                {
                    "levels": [
                        {"levelId": "b", "trchestCount": {"total": 12}},
                        {"levelId": "a", "trchestCount": {"count": 3, "total": 9}},
                    ],
                    "collections": [
                        {"levelId": "a", "trchestCount": 99},
                        {"levelId": "b", "trchestCount": 4},
                        {"levelId": "c", "trchestCount": 5},
                    ],
                }
            ]
        }
        levels = build(detail).regions[0].levels
        self.assertEqual([level.level_id for level in levels], ["b", "a", "c"])
        self.assertEqual(
            [level.collections[0] for level in levels],
            [
                CollectionProgress(4, 12),
                CollectionProgress(3, 9),
                CollectionProgress(5, None),
            ],
        )

    def test_duplicate_level_ids_are_local_to_each_region(self):
        detail = {
            "domain": [
                {"name": "甲", "levels": [{"levelId": "same"}, {"levelId": "same"}]},
                {"name": "乙", "levels": [{"levelId": "same"}]},
            ]
        }
        view = build(detail)
        self.assertEqual([len(region.levels) for region in view.regions], [1, 1])
        self.assertTrue(view.warnings)

    def test_empty_and_malformed_data_degrade_without_fabricated_totals(self):
        for value in (
            None,
            {},
            {"domain": None},
            {"domain": []},
            {"domain": "invalid"},
        ):
            with self.subTest(value=value):
                self.assertEqual(
                    build(value if value is not None else {"domain": None}).level_count,
                    0,
                )
        view = build(
            {
                "domain": [
                    None,
                    {"name": "尚未开放", "levels": None},
                    {"levels": [None, {"levelId": "ok"}]},
                ]
            }
        )
        self.assertEqual(len(view.regions), 2)
        self.assertEqual(view.level_count, 1)
        self.assertTrue(view.warnings)

    def test_snapshot_timestamp_is_beijing_save_time_not_request_time(self):
        view = build({"base": {"saveTime": "1"}, "currentTs": 999999})
        self.assertEqual(view.saved_at, "1970-01-01 08:00")
        self.assertEqual(build({"currentTs": 999999}).saved_at, "")
        self.assertEqual(
            build({"base": {"saveTime": "999999999999999999999"}}).saved_at, ""
        )


class ExplorationVersionTests(unittest.IsolatedAsyncioTestCase):
    async def test_manifest_game_version_and_missing_or_invalid_labels(self):
        for latest, expected in (
            ("1.5.3@10506507-7", "1.5"),
            ("2.0.1@next", "2.0"),
            (None, ""),
            ("invalid", ""),
        ):
            with (
                self.subTest(latest=latest),
                patch.object(
                    version,
                    "fetch_akedata_manifest",
                    AsyncMock(return_value={"latest": latest}),
                ),
            ):
                self.assertEqual(await version.fetch_exploration_version(), expected)

    async def test_cold_manifest_lookup_is_not_cut_short_of_its_http_timeout(self):
        bounds = []
        real_timeout = asyncio.timeout

        def recorded_timeout(delay):
            bounds.append(delay)
            return real_timeout(delay)

        async def cold_manifest():
            await asyncio.sleep(0.01)
            return {"latest": "1.5.3@10506507-7"}

        with (
            patch.object(version.asyncio, "timeout", recorded_timeout),
            patch.object(version, "fetch_akedata_manifest", cold_manifest),
        ):
            self.assertEqual(await version.fetch_exploration_version(), "1.5")
        # A 5 s bound used to turn a slow but healthy fetch into "版本未知".
        self.assertEqual(len(bounds), 1)
        self.assertGreater(bounds[0], AKEDATA_TIMEOUT_SECONDS)

    async def test_lookup_failure_keeps_exploration_available(self):
        for error in (RuntimeError("invalid manifest"), TimeoutError()):
            with (
                self.subTest(error=error),
                patch.object(
                    version, "fetch_akedata_manifest", AsyncMock(side_effect=error)
                ),
            ):
                self.assertEqual(await version.fetch_exploration_version(), "")


class ExplorationAsyncTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        artwork = patch.object(
            card, "fetch_exploration_thumbnails", AsyncMock(return_value={})
        )
        artwork.start()
        self.addCleanup(artwork.stop)
        await handlers._ACCOUNT_PAGE_CACHE.clear()
        self.roles = [
            EndfieldRole(
                1, 1, "caller", "binding", "12344321", "1", "甲", "China", False
            ),
            EndfieldRole(
                2, 1, "caller", "binding", "12348765", "1", "乙", "China", True
            ),
        ]

    async def asyncTearDown(self):
        await handlers._ACCOUNT_PAGE_CACHE.clear()
        await handlers._CARD_DETAIL_CACHE.clear()

    async def run_command(
        self,
        text="探索",
        *,
        group=True,
        roles=None,
        response=None,
        error=None,
        repeat=1,
        game_version="1.5",
        between=None,
    ):
        # Every call stands for a fresh query; the 60 s card/detail reuse is
        # exercised explicitly through ``repeat``.
        await handlers._CARD_DETAIL_CACHE.clear()
        roles = self.roles if roles is None else roles
        store = Mock()
        store.list_roles.side_effect = lambda user: roles if user == "caller" else []
        store.resolve_role.side_effect = lambda user, selector: (
            EndfieldStore.resolve_role(store, user, selector)
        )
        store.decrypt_token.return_value = "fake-token"
        fetch = AsyncMock(
            return_value=detail_fixture() if response is None else response,
            side_effect=error,
        )
        render = AsyncMock(return_value=(b"page1", b"page2"))
        send = AsyncMock()
        session = AsyncMock()
        with (
            patch.object(handlers, "account_store", store),
            patch.object(account_handlers, "account_store", store),
            patch.object(handlers, "event_user_id", return_value="caller"),
            patch.object(handlers, "is_group", return_value=group),
            patch.object(handlers.CredentialCipher, "from_settings", return_value=Mock()),
            patch.object(handlers.official_client, "card_detail", fetch),
            patch.object(
                handlers.ownership_stats_service, "persist_detail", AsyncMock()
            ),
            patch.object(account_handlers, "draw_exploration_cards", render),
            patch.object(
                account_handlers,
                "fetch_exploration_version",
                AsyncMock(return_value=game_version),
            ),
            patch.object(account_handlers, "_finish_pngs", send),
        ):
            for index in range(repeat):
                if index and between is not None:
                    between()
                await handlers._handle_command(
                    session, SimpleNamespace(), parse_command(text)
                )
        return session, store, fetch, render, send

    async def test_packaged_artwork_is_read_off_event_loop(self):
        # 清单与地区 PNG 都是本地同步读取（带缓存，进程首次查询才真读）；
        # 建视图与配官方缩略图都要放在线程里，不能占住事件循环。
        loop_thread = threading.get_ident()
        reads = []

        class SpyPath(type(artwork.ARTWORK_DIR)):
            def read_text(self, *args, **kwargs):
                reads.append(threading.get_ident())
                return super().read_text(*args, **kwargs)

            def read_bytes(self):
                reads.append(threading.get_ident())
                return super().read_bytes()

        def clear():
            for cached in (artwork.artwork_manifest, artwork.artwork_levels, artwork.artwork_url):
                cached.cache_clear()

        clear()
        self.addCleanup(clear)
        with patch.object(artwork, "ARTWORK_DIR", SpyPath(artwork.ARTWORK_DIR)):
            _, _, _, render, _ = await self.run_command()
            self.assertTrue(reads)  # the view build loaded the manifest
            before = len(reads)
            with patch.object(thumbnails, "fetch_json", AsyncMock()):
                result = await thumbnails.fetch_exploration_thumbnails(render.await_args.args[0])
        self.assertTrue(result)
        self.assertGreater(len(reads), before)  # the official thumbnails loaded PNGs
        self.assertNotIn(loop_thread, reads)

    async def test_full_dispatch_uses_primary_account_and_one_detail_fetch(self):
        _, store, fetch, render, send = await self.run_command()
        store.resolve_role.assert_called_once_with("caller", "")
        fetch.assert_awaited_once_with("fake-token", self.roles[1])
        self.assertEqual(render.await_args.args[0].level_count, 13)
        self.assertEqual(render.await_args.args[0].uid, "****8765")
        self.assertEqual(render.await_args.args[0].version, "1.5")
        self.assertEqual(send.await_args.args[1], (b"page1", b"page2"))

    async def test_selected_account_and_private_uid(self):
        _, _, fetch, render, _ = await self.run_command("账号 探索 1", group=False)
        self.assertEqual(fetch.await_args.args[1], self.roles[0])
        self.assertEqual(render.await_args.args[0].uid, "12344321")

    async def test_binding_and_invalid_selector_do_not_fetch(self):
        for text, roles, keyword in (
            ("探索", [], "绑定"),
            ("探索 99", self.roles, "编号"),
            ("探索 不属于我的账号", self.roles, "编号"),
        ):
            with self.subTest(text=text):
                session, _, fetch, render, send = await self.run_command(
                    text, roles=roles
                )
                self.assertIn(keyword, session.send.await_args.args[0])
                fetch.assert_not_awaited()
                render.assert_not_awaited()
                send.assert_not_awaited()

    async def test_api_failure_returns_existing_error_path(self):
        error = EndfieldAPIError("查询终末地档案", message="凭据失效")
        session, _, _, render, send = await self.run_command(error=error)
        self.assertIn("凭据失效", session.send.await_args.args[0])
        render.assert_not_awaited()
        send.assert_not_awaited()

    async def test_same_snapshot_reuses_images_and_data_for_a_minute_only(self):
        now = [1000.0]

        def a_minute_later():
            now[0] += 61

        with patch.object(handlers._CARD_DETAIL_CACHE, "_clock", lambda: now[0]):
            _, _, fetch, render, send = await self.run_command(repeat=2)
            self.assertEqual(fetch.await_count, 1)  # within 60 s: reused
            self.assertEqual(render.await_count, 1)
            self.assertEqual(send.await_count, 2)
            _, _, fetch, render, send = await self.run_command(
                repeat=2, between=a_minute_later
            )
        self.assertEqual(fetch.await_count, 2)  # after 60 s: current data again
        render.assert_not_awaited()  # unchanged data keeps the first round's images
        self.assertEqual(send.await_count, 2)

    async def test_changed_counts_and_chat_visibility_do_not_reuse_old_images(self):
        await self.run_command()
        modified = deepcopy(detail_fixture())
        modified["domain"][0]["levels"][0]["trchestCount"]["count"] = 4
        _, _, _, render, _ = await self.run_command(response=modified)
        render.assert_awaited_once()
        _, _, _, private_render, _ = await self.run_command(group=False)
        private_render.assert_awaited_once()

    async def test_changed_or_unavailable_version_does_not_reuse_old_images(self):
        await self.run_command()
        _, _, _, render, _ = await self.run_command(game_version="2.0")
        render.assert_awaited_once()
        self.assertEqual(render.await_args.args[0].version, "2.0")
        _, _, _, render, _ = await self.run_command(game_version="")
        render.assert_awaited_once()
        self.assertEqual(render.await_args.args[0].version, "")


class ExplorationThumbnailTests(unittest.TestCase):
    def metadata(self):
        tree = {
            "code": 0,
            "data": {
                "maps": [
                    {
                        "id": "map02",
                        "name": "武陵",
                        "levels": [{"id": "map02_lv006", "name": "藏剑谷"}],
                    }
                ]
            },
        }
        prefix = "assets/beyond/dynamicassets/gameplay/ui/textures/levelmap/levelmapchunks/map02lv006/l_map02_lv006_"
        files = {f"{prefix}{x}_{y}.png": {} for x in (1, 2) for y in (1, 2)}
        return tree, {"datasets": {"images": {"files": files}}}

    def test_scoped_name_matching_and_all_tiles_in_bottom_up_coordinates(self):
        tree, index = self.metadata()
        view = build()
        result = match_thumbnails(view, tree, index)
        key = (view.regions[0].region_id, view.regions[0].levels[4].level_id)
        self.assertEqual(list(result), [key])
        thumb = result[key]
        self.assertEqual((thumb.columns, thumb.rows, len(thumb.tiles)), (2, 2, 4))
        self.assertEqual(
            [(tile.column, tile.row) for tile in thumb.tiles],
            [(0, 1), (0, 0), (1, 1), (1, 0)],
        )
        self.assertEqual(view, build())  # Artwork never changes official statistics.

    def test_exact_id_can_match_renamed_level(self):
        tree, index = self.metadata()
        region = build().regions[0]
        level = replace(region.levels[4], level_id="map02_lv006", name="新名称")
        view = replace(build(), regions=(replace(region, levels=(level,)),))
        self.assertEqual(len(match_thumbnails(view, tree, index)), 1)

    def test_region_id_takes_priority_over_conflicting_region_name(self):
        tree, index = self.metadata()
        tree["data"]["maps"].append({"id": "other", "name": "武陵", "levels": []})
        region = replace(build().regions[0], region_id="map02")
        view = replace(build(), regions=(region,))
        self.assertEqual(len(match_thumbnails(view, tree, index)), 1)

    def test_domain_ids_reach_their_map_tree_parent_without_guessing(self):
        tree, index = self.metadata()
        level = replace(build().regions[0].levels[4], level_id="x", name="藏剑谷")
        # English parent names as card/detail sends them; only the ID alias links.
        for region_id, expected in (("domain_2", 1), ("domain_1", 0)):
            with self.subTest(region_id=region_id):
                region = ExplorationRegion(region_id, "Wuling", (level,))
                view = replace(build(), regions=(region,))
                self.assertEqual(len(match_thumbnails(view, tree, index)), expected)
        # The alias finds the parent; a duplicated level name still never guesses.
        tree["data"]["maps"][0]["levels"].append({"id": "another", "name": "藏剑谷"})
        region = ExplorationRegion("domain_2", "Wuling", (level,))
        view = replace(build(), regions=(region,))
        self.assertEqual(match_thumbnails(view, tree, index), {})

    def test_sprite_only_maps_and_complete_texture_fallback(self):
        tree, index = self.metadata()
        textures = index["datasets"]["images"]["files"]
        sprites = {path.replace("/textures/", "/sprites/"): {} for path in textures}
        files = index["datasets"]["images"]["files"] = dict(sprites)
        for mode in ("sprites-only", "both", "incomplete-sprites"):
            with self.subTest(mode=mode):
                if mode == "both":
                    files.update(textures)
                elif mode == "incomplete-sprites":
                    files.pop(next(iter(sprites)))
                result = match_thumbnails(build(), tree, index)
                self.assertEqual(len(result), 1)
                thumb = next(iter(result.values()))
                self.assertEqual(len(thumb.tiles), 4)
                family = "textures" if mode == "incomplete-sprites" else "sprites"
                self.assertTrue(all(f"/{family}/" in tile.url for tile in thumb.tiles))

    def test_partial_sprite_and_texture_sets_are_never_combined(self):
        tree, index = self.metadata()
        files = index["datasets"]["images"]["files"]
        missing = list(files)[-1]
        files.pop(missing)
        files[missing.replace("/textures/", "/sprites/")] = {}
        self.assertEqual(match_thumbnails(build(), tree, index), {})

    def test_ambiguous_names_and_wrong_parent_never_guess(self):
        tree, index = self.metadata()
        parent = tree["data"]["maps"][0]
        parent["levels"].append({"id": "another", "name": "藏剑谷"})
        self.assertEqual(match_thumbnails(build(), tree, index), {})
        parent["levels"].pop()
        parent["name"] = "另一个地区"
        self.assertEqual(match_thumbnails(build(), tree, index), {})

    def test_incomplete_grid_and_untrusted_paths_are_ignored(self):
        tree, index = self.metadata()
        files = index["datasets"]["images"]["files"]
        files.pop(next(iter(files)))
        files["https://evil.test/map02_lv006_1_1.png"] = {}
        self.assertEqual(match_thumbnails(build(), tree, index), {})

    def test_complete_art_is_stitched_and_a_missing_tile_falls_back(self):
        from PIL import Image

        tree, index = self.metadata()
        view = build()
        thumbs = match_thumbnails(view, tree, index)
        buffer = io.BytesIO()
        Image.new("RGBA", (8, 8), (90, 90, 90, 255)).save(buffer, format="PNG")
        contents = {tile.url: buffer.getvalue() for thumb in thumbs.values() for tile in thumb.tiles}
        key = (view.regions[0].region_id, view.regions[0].levels[4].level_id)
        art = card.prepare_art(thumbs, contents)
        self.assertEqual(list(art.thumbnails), [key])
        self.assertEqual(art.official, set())
        contents.pop(next(iter(contents)))
        self.assertEqual(card.prepare_art(thumbs, contents).thumbnails, {})


class ExplorationThumbnailAsyncTests(unittest.IsolatedAsyncioTestCase):
    async def test_all_reference_regions_use_official_icons_without_network(self):
        from plugins.endfield.account.exploration import thumbnails

        with patch.object(thumbnails, "fetch_json", AsyncMock()) as fetch:
            result = await thumbnails.fetch_exploration_thumbnails(build())
        self.assertEqual(len(result), 13)
        self.assertTrue(all(thumb.official for thumb in result.values()))
        self.assertTrue(
            all(
                thumb.tiles[0].url.startswith("data:image/png;base64,")
                for thumb in result.values()
            )
        )
        fetch.assert_not_awaited()

    async def test_production_ids_use_official_icons_without_network(self):
        from plugins.endfield.account.exploration import thumbnails
        from plugins.endfield.account.exploration.artwork import artwork_url

        view = build(production_detail())
        known = replace(
            view,
            regions=tuple(
                replace(
                    region,
                    levels=tuple(
                        level
                        for level in region.levels
                        if not level.level_id.startswith(("map03", "map02_lv099"))
                    ),
                )
                for region in view.regions
            ),
        )
        with patch.object(thumbnails, "fetch_json", AsyncMock()) as fetch:
            result = await thumbnails.fetch_exploration_thumbnails(known)
        fetch.assert_not_awaited()
        self.assertEqual(
            list(result),
            [
                ("domain_2", "indie_dg007"),
                ("domain_2", "map02_lv005"),
                ("domain_2", "indie_dg016"),
                ("domain_1", "map01_lv001"),
                ("domain_1", "map01_lv002"),
            ],
        )
        self.assertTrue(all(thumb.official for thumb in result.values()))
        # 首墩内部 shares 首墩's artwork, as in the official component.
        self.assertEqual(
            result["domain_2", "indie_dg007"].tiles[0].url,
            artwork_url("regions/map02_lv004.png"),
        )
        # Raw English names under an unknown parent: the unique level ID still hits.
        raw = replace(
            known,
            regions=(
                ExplorationRegion(
                    "domain_9",
                    "Wuling",
                    tuple(
                        replace(level, name=level.level_id)
                        for level in known.regions[1].levels
                    ),
                ),
            ),
        )
        self.assertEqual(
            list(thumbnails.match_official_thumbnails(raw)),
            [
                ("domain_9", "indie_dg007"),
                ("domain_9", "map02_lv005"),
                ("domain_9", "indie_dg016"),
            ],
        )

    async def test_new_region_falls_back_without_replacing_official_artwork(self):
        from plugins.endfield.account.exploration import thumbnails

        original = build()
        parent = original.regions[0]
        future = replace(parent.levels[0], level_id="map02_lv099", name="未来谷")
        view = replace(
            original,
            regions=(
                replace(parent, levels=(*parent.levels, future)),
                *original.regions[1:],
            ),
        )
        tree, index = ExplorationThumbnailTests().metadata()
        tree["data"]["maps"][0]["levels"] = [{"id": "map02_lv099", "name": "未来谷"}]
        index["datasets"]["images"]["root"] = "public/Images V2"
        index["datasets"]["images"]["files"] = {
            path.replace("map02lv006", "map02lv099").replace(
                "map02_lv006", "map02_lv099"
            ): {}
            for path in index["datasets"]["images"]["files"]
        }
        with (
            patch.object(thumbnails, "fetch_json", AsyncMock(return_value=tree)) as fetch,
            patch.object(thumbnails, "fetch_akedata_asset_index", AsyncMock(return_value=index)) as load_index,
        ):
            result = await thumbnails.fetch_exploration_thumbnails(view)
        self.assertEqual(len(result), 14)
        self.assertEqual(sum(thumb.official for thumb in result.values()), 13)
        future_thumbnail = result[parent.region_id, future.level_id]
        self.assertFalse(future_thumbnail.official)
        self.assertTrue(all("/public/Images%20V2/" in tile.url for tile in future_thumbnail.tiles))
        fetch.assert_awaited_once()
        load_index.assert_awaited_once_with()

    async def test_metadata_outage_returns_placeholders_without_cacheable_success(self):
        from plugins.endfield.account.exploration import thumbnails
        from plugins.endfield.rendering.health import track_render_health

        with (
            patch.object(thumbnails, "match_official_thumbnails", return_value={}),
            patch.object(thumbnails, "fetch_json", AsyncMock(side_effect=TimeoutError)),
            patch.object(thumbnails, "fetch_akedata_asset_index", AsyncMock(return_value={})),
            track_render_health() as health,
        ):
            self.assertEqual(await thumbnails.fetch_exploration_thumbnails(build()), {})
            self.assertFalse(health.complete)

    async def test_malformed_metadata_does_not_break_statistics_rendering(self):
        from plugins.endfield.account.exploration import thumbnails
        from plugins.endfield.rendering.health import track_render_health

        for payload in (
            [],
            {"code": 0, "data": None},
            {"code": 0, "data": {"maps": []}},
        ):
            with (
                self.subTest(payload=payload),
                patch.object(thumbnails, "match_official_thumbnails", return_value={}),
                patch.object(thumbnails, "fetch_json", AsyncMock(return_value=payload)),
                patch.object(thumbnails, "fetch_akedata_asset_index", AsyncMock(return_value={})),
                track_render_health() as health,
            ):
                self.assertEqual(
                    await thumbnails.fetch_exploration_thumbnails(build()), {}
                )
                self.assertFalse(health.complete)

    async def test_empty_view_does_not_request_metadata(self):
        from plugins.endfield.account.exploration import thumbnails

        with patch.object(thumbnails, "fetch_json", AsyncMock()) as fetch:
            self.assertEqual(
                await thumbnails.fetch_exploration_thumbnails(build({})), {}
            )
            fetch.assert_not_awaited()

class ExplorationOfficialArtworkTests(unittest.TestCase):
    def test_packaged_images_keep_source_hashes_and_all_six_headers(self):
        from plugins.endfield.account.exploration.artwork import (
            ARTWORK_DIR,
            artwork_manifest,
        )
        from plugins.endfield.account.exploration.models import COLLECTION_COLUMNS

        manifest = artwork_manifest()
        self.assertEqual(
            list(manifest["collections"]), [key for key, _ in COLLECTION_COLUMNS]
        )
        for filename, info in manifest["files"].items():
            with self.subTest(filename=filename):
                self.assertEqual(
                    hashlib.sha256((ARTWORK_DIR / filename).read_bytes()).hexdigest(),
                    info["sha256"],
                )
        # Six in the summary, then six in each of the two region bars, baked as PNG silhouettes.
        doc = card.exploration_document(build()).to_dict()

        def walk(node):
            yield node
            for child in node.get("children", ()):
                yield from walk(child)

        icons = [node for node in walk(doc["root"]) if node.get("type") == "Image"]
        self.assertEqual(len(icons), 18)
        self.assertTrue(all(node["src"].startswith("data:image/png;base64,") for node in icons))


if __name__ == "__main__":
    unittest.main()
