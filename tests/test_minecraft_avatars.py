"""正版玩家皮肤头像：UUID 判定、sample 里的 UUID、素材通道取图（含超时回退）与卡片嵌图。

网络全走 httpx.MockTransport 与临时磁盘缓存，不访问外网。
"""

from __future__ import annotations

import asyncio
import importlib
import io
import sys
import tempfile
import types
import unittest
import uuid
from pathlib import Path
from typing import Any
from unittest import mock

import httpx
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from otae_bot.infrastructure.http import assets as http_assets
from otae_bot.infrastructure.http import client as http_client
from otae_bot.infrastructure.http.asset_policy import AssetFetchSettings, configure_asset_settings
from otae_bot.infrastructure.http.disk import PublicImageDiskCache, public_image_request

# Load the plugin modules without running the Entari command registration in __init__.py.
_PKG = "minecraft_plugin_avatars_test_pkg"
if _PKG not in sys.modules:
    _pkg = types.ModuleType(_PKG)
    _pkg.__path__ = [str(ROOT / "plugins/minecraft_plugin")]
    sys.modules[_PKG] = _pkg

avatars = importlib.import_module(f"{_PKG}.avatars")
mc_cards = importlib.import_module(f"{_PKG}.rendering.mc_cards")
ping_module = importlib.import_module(f"{_PKG}.ping")

NOTCH = "069a79f4-44e9-4726-a5be-fca90e38aaf5"
JEB = "853c80ef-3c37-49fd-aa49-938b674adae6"
OFFLINE_STEVE = str(uuid.uuid3(uuid.NAMESPACE_DNS, "OfflinePlayer:Steve"))
FLOODGATE = "00000000-0000-0000-0009-01f2a3b4c5d6"


def _head_png(color: tuple[int, int, int]) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGBA", (8, 8), (*color, 255)).save(buffer, "PNG")
    return buffer.getvalue()


def _image_srcs(node: Any) -> list[str]:
    out: list[str] = []
    if isinstance(node, dict):
        if isinstance(node.get("src"), str):
            out.append(node["src"])
        for value in node.values():
            out.extend(_image_srcs(value))
    elif isinstance(node, list):
        for item in node:
            out.extend(_image_srcs(item))
    return out


class UuidTests(unittest.TestCase):
    def test_only_version_4_uuids_count_as_online_mode(self):
        self.assertEqual(avatars.online_uuid(NOTCH), NOTCH.replace("-", ""))
        self.assertEqual(avatars.online_uuid(NOTCH.replace("-", "").upper()), NOTCH.replace("-", ""))
        for raw in (OFFLINE_STEVE, FLOODGATE, "00000000-0000-0000-0000-000000000000", "", "not-a-uuid", None, 42):
            self.assertIsNone(avatars.online_uuid(raw), raw)

    def test_targets_skip_offline_players_and_names_mojang_would_not_issue(self):
        targets = avatars.avatar_targets(
            {
                "Notch": NOTCH,
                "Steve": OFFLINE_STEVE,
                ".BedrockGuy": FLOODGATE,
                "§aWelcome to the server": JEB,
                "NameThatIsFarTooLong": JEB,
                "jeb_": JEB,
            }
        )
        self.assertEqual(
            targets,
            {
                "Notch": "https://mc-heads.net/avatar/069a79f444e94726a5befca90e38aaf5/8",
                "jeb_": "https://mc-heads.net/avatar/853c80ef3c3749fdaa49938b674adae6/8",
            },
        )

    def test_ping_keeps_sample_uuids_by_name(self):
        uuids = ping_module._extract_player_uuids(
            {
                "sample": [
                    {"name": "Anonymous Player", "id": "00000000-0000-0000-0000-000000000000"},
                    {"name": "Notch", "id": NOTCH},
                    {"name": "Notch", "id": JEB},
                    {"name": "Steve"},
                    {"name": "", "id": JEB},
                    "Alex",
                ]
            }
        )
        self.assertEqual(uuids, {"Notch": NOTCH})
        self.assertEqual(ping_module._extract_player_uuids({}), {})

    def test_public_image_policy_admits_avatar_paths_only(self):
        url = "https://mc-heads.net/avatar/069a79f444e94726a5befca90e38aaf5/8"
        self.assertTrue(public_image_request(url, avatars.AVATAR_NAMESPACE, None, None, "bytes"))
        self.assertFalse(public_image_request(url, "endfield-assets", None, None, "bytes"))
        self.assertFalse(public_image_request(url + "?x=1", avatars.AVATAR_NAMESPACE, None, None, "bytes"))
        self.assertFalse(
            public_image_request("https://mc-heads.net/skin/abc", avatars.AVATAR_NAMESPACE, None, None, "bytes")
        )


class FetchTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        await http_client.close_http_client()
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.disk = PublicImageDiskCache(Path(self.directory.name) / "images.sqlite3", 8 << 20)
        self.patches = [
            mock.patch.object(http_client, "public_images", self.disk),
            mock.patch.object(http_client, "DEADLINE_GRACE_SECONDS", 0.05),
            mock.patch.object(http_assets, "CLOSE_WAIT_SECONDS", 0.05),
        ]
        for patcher in self.patches:
            patcher.start()
        self.requests: list[str] = []

    async def asyncTearDown(self):
        await http_assets.broker.drain()
        await http_client.close_http_client()
        for patcher in self.patches:
            patcher.stop()
        self.disk.close()
        configure_asset_settings(AssetFetchSettings())

    def install(self, respond):
        async def handler(request):
            self.requests.append(request.url.path)
            return await respond(request)

        configure_asset_settings(AssetFetchSettings())
        for name in ("_asset_client", "_client"):
            setattr(http_client, name, httpx.AsyncClient(transport=httpx.MockTransport(handler)))

    async def test_slow_head_misses_the_budget_and_the_next_card_is_hot(self):
        notch_png, jeb_png = _head_png((200, 60, 60)), _head_png((60, 60, 200))

        async def respond(request):
            if "853c80ef" in request.url.path:
                await asyncio.sleep(0.4)
                body = jeb_png
            else:
                body = notch_png
            return httpx.Response(200, content=body, headers={"content-type": "image/png", "etag": '"x"'})

        self.install(respond)
        players = {"Notch": NOTCH, "jeb_": JEB, "Steve": OFFLINE_STEVE}
        loop = asyncio.get_running_loop()
        started = loop.time()
        heads = await avatars.fetch_player_heads(players, budget_seconds=0.1)
        self.assertLess(loop.time() - started, 0.35)
        self.assertEqual(heads, {"Notch": notch_png})

        await http_assets.broker.drain()  # the late download kept going in the background
        requested = len(self.requests)
        heads = await avatars.fetch_player_heads(players, budget_seconds=0.1)
        self.assertEqual(heads, {"Notch": notch_png, "jeb_": jeb_png})
        self.assertEqual(len(self.requests), requested)  # served from the cache, no new requests
        self.assertFalse(any("Steve" in path or OFFLINE_STEVE.replace("-", "") in path for path in self.requests))

    async def test_errors_and_offline_servers_yield_no_heads(self):
        async def respond(request):
            return httpx.Response(503)

        self.install(respond)
        self.assertEqual(await avatars.fetch_player_heads({"Notch": NOTCH}, budget_seconds=0.2), {})
        self.requests.clear()
        self.assertEqual(await avatars.fetch_player_heads({"Steve": OFFLINE_STEVE, "Alex": ""}), {})
        self.assertEqual(self.requests, [])

        with mock.patch.object(avatars, "fetch_many_resilient", side_effect=RuntimeError("boom")):
            self.assertEqual(await avatars.fetch_player_heads({"Notch": NOTCH}), {})


def _players_info(players: list[str], uuids: dict[str, str], *, hidden: bool = False) -> dict[str, Any]:
    return {
        "name": "Survival",
        "address": "survival.example.net",
        "status": "success",
        "data": {
            "game_version": "1.21.4",
            "server_type": "Paper",
            "online_players": len(players),
            "max_players": 20,
            "latency": 30,
            "motd": "§aHello",
            "favicon": None,
            "players": players,
            "player_uuids": uuids,
            "players_hidden": hidden,
        },
    }


class CardAvatarTests(unittest.IsolatedAsyncioTestCase):
    def test_fetched_heads_replace_pixel_heads_and_bad_bytes_fall_back(self):
        info = _players_info(["Notch", "Steve", "Broken"], {"Notch": NOTCH})
        pixel = mc_cards.players_document(info, biome="lush_night").model_dump(by_alias=True, exclude_none=True)
        real = mc_cards.players_document(
            info,
            biome="lush_night",
            heads={"Notch": _head_png((200, 60, 60)), "Broken": b"not a png"},
        ).model_dump(by_alias=True, exclude_none=True)
        pixel_srcs, real_srcs = _image_srcs(pixel), _image_srcs(real)
        self.assertEqual(len(pixel_srcs), len(real_srcs))
        changed = [src for src in real_srcs if src not in pixel_srcs]
        self.assertEqual(changed, [mc_cards.skin_head_icon(_head_png((200, 60, 60)), 28)])
        self.assertIn(mc_cards.player_head_icon("Broken", 28), real_srcs)
        self.assertIn(mc_cards.player_head_icon("Steve", 28), real_srcs)

    async def test_draw_fetches_heads_only_for_shown_players(self):
        fetch = mock.AsyncMock(return_value={})
        render = mock.AsyncMock(return_value=b"png")
        with mock.patch.object(mc_cards, "fetch_player_heads", fetch), mock.patch.object(mc_cards, "render", render):
            await mc_cards.draw_server_players(_players_info(["Notch", "Steve"], {"Notch": NOTCH, "Ghost": JEB}))
            fetch.assert_awaited_once_with({"Notch": NOTCH})

            fetch.reset_mock()
            await mc_cards.draw_server_players(_players_info([], {"Notch": NOTCH}, hidden=True))
            offline = _players_info(["Notch"], {"Notch": NOTCH})
            offline["status"] = "error"
            await mc_cards.draw_server_players(offline)
            fetch.assert_not_awaited()
        self.assertEqual(render.await_count, 3)


if __name__ == "__main__":
    unittest.main()
