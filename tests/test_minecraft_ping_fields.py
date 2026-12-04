"""ping 结果字段整理：服务端核心名与游戏版本拆分、类型标签、JSON MOTD 展开。纯解析，不访问网络。"""

from __future__ import annotations

import asyncio
import importlib
import sys
import types
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

_PKG = "minecraft_plugin_ping_fields_test_pkg"
if _PKG not in sys.modules:
    _pkg = types.ModuleType(_PKG)
    _pkg.__path__ = [str(ROOT / "plugins/minecraft_plugin")]
    sys.modules[_PKG] = _pkg

ping_module = importlib.import_module(f"{_PKG}.ping")


class ServerVersionTests(unittest.TestCase):
    def test_core_name_and_version_are_split(self):
        cases = {
            "Paper 1.21.4": ("Paper", "1.21.4"),
            "Purpur 1.21.1": ("Purpur", "1.21.1"),
            "Spigot 1.8.8": ("Spigot", "1.8.8"),
            "CraftBukkit 1.12.2": ("CraftBukkit", "1.12.2"),
            "Paper 1.21.4-224-experimental": ("Paper", "1.21.4"),
            "Velocity 1.7.2-1.21.4": ("Velocity", "1.7.2-1.21.4"),
            "BungeeCord 1.8.x-1.21.x": ("BungeeCord", "1.8.x-1.21.x"),
            "Waterfall 1.8.x - 1.21.x": ("Waterfall", "1.8.x-1.21.x"),
            "1.21.4": ("", "1.21.4"),
            "1.8.x-1.21.x": ("", "1.8.x-1.21.x"),
            "§aPaper §71.20.6": ("Paper", "1.20.6"),
            "Requires MC 1.8 / 1.21": ("", "Requires MC 1.8 / 1.21"),
            "§c维护中": ("", "维护中"),
            "  ": ("", ""),
            None: ("", ""),
        }
        for raw, expected in cases.items():
            self.assertEqual(ping_module.split_server_version(raw), expected, raw)

    def test_type_label_is_never_a_lowercase_edition(self):
        def identity(edition, **status):
            return ping_module.server_identity(edition, status)

        self.assertEqual(
            identity("java", version={"name": "Paper 1.21.4", "protocol": 769}),
            {"software": "Paper", "game_version": "1.21.4", "server_type": "Paper"},
        )
        self.assertEqual(identity("java", version={"name": "1.21.4"})["server_type"], "Java 版")
        self.assertEqual(
            identity("java", version={"name": "1.20.1"}, forgeData={"mods": []}),
            {"software": "Forge", "game_version": "1.20.1", "server_type": "Forge"},
        )
        self.assertEqual(identity("java", version={"name": "1.12.2"}, modinfo={"type": "FML"})["software"], "Forge")
        self.assertEqual(identity("java")["server_type"], "Java 版")
        self.assertEqual(identity("bedrock", version={"name": "1.21.50", "brand": "MCPE"})["server_type"], "基岩版")
        self.assertEqual(identity("bedrock", version={"name": "1.21.50", "brand": "MCEE"})["server_type"], "教育版")

    def test_ping_reports_core_name_version_and_edition(self):
        status = {
            "version": {"name": "Paper 1.21.4", "protocol": 769},
            "players": {"online": 1, "max": 20, "sample": [{"name": "Notch", "id": "069a79f4-44e9-4726-a5be-fca90e38aaf5"}]},
            "description": "§aHello",
        }
        with mock.patch.object(
            ping_module, "_lookup_and_status", return_value={"server": None, "status": status, "latency": 12}
        ):
            data = asyncio.run(ping_module.ping("mc.example.net"))["data"]
        self.assertEqual(
            (data["software"], data["game_version"], data["server_type"], data["edition"]),
            ("Paper", "1.21.4", "Paper", "java"),
        )

    def test_bedrock_response_is_shaped_like_java_status(self):
        response = SimpleNamespace(
            version=SimpleNamespace(name="1.21.50", protocol=766, brand="MCPE"),
            players=SimpleNamespace(online=3, max=10),
            motd=SimpleNamespace(raw="§bBedrock Realm"),
        )
        raw = ping_module._bedrock_raw(response)
        self.assertEqual(raw["players"], {"online": 3, "max": 10})
        self.assertEqual(raw["description"], "§bBedrock Realm")
        self.assertEqual(
            ping_module.server_identity("bedrock", raw),
            {"software": "", "game_version": "1.21.50", "server_type": "基岩版"},
        )


class MotdFlattenTests(unittest.TestCase):
    flatten = staticmethod(ping_module.flatten_motd)

    def test_string_description_is_kept_as_is(self):
        self.assertEqual(self.flatten("§6生存服 §7| §a1.21.4\n§b欢迎回来"), "§6生存服 §7| §a1.21.4\n§b欢迎回来")
        self.assertEqual(self.flatten(None), "")
        self.assertEqual(self.flatten({}), "")

    def test_extra_is_flattened_with_inherited_colors_and_formats(self):
        description = {
            "text": "",
            "extra": [
                {"text": "My", "color": "gold", "bold": True},
                {"text": "Server", "color": "aqua"},
                {"text": " | ", "color": "dark_gray", "bold": False},
                {"color": "green", "extra": ["1.21", {"text": ".4", "italic": True}]},
                "\n",
                {"text": "Welcome", "color": "yellow"},
                " back",
            ],
        }
        self.assertEqual(
            self.flatten(description),
            "§6§lMy§bServer§8 | §a1.21§a§o.4\n§eWelcome§r back",
        )

    def test_top_level_text_extra_and_style_carry_into_children(self):
        description = {"text": "Hi ", "color": "red", "extra": [{"text": "there"}, {"text": "!", "color": "reset"}]}
        self.assertEqual(self.flatten(description), "§cHi there§r!")

    def test_hex_colors_snap_to_the_nearest_legacy_code(self):
        gradient = {"extra": [{"text": "A", "color": "#FF5555"}, {"text": "B", "color": "#ff5a50"}, {"text": "C", "color": "#5050F0"}]}
        self.assertEqual(self.flatten(gradient), "§cAB§9C")
        self.assertEqual(self.flatten({"text": "x", "color": "not-a-color"}), "x")

    def test_list_form_first_component_is_the_parent(self):
        self.assertEqual(self.flatten([{"text": "Lobby ", "color": "yellow"}, "Hub", {"text": "!", "color": "white"}]), "§eLobby Hub§f!")
        self.assertEqual(self.flatten(["plain", " text"]), "plain text")

    def test_style_is_reapplied_on_each_line(self):
        self.assertEqual(self.flatten({"text": "one\ntwo", "color": "aqua"}), "§bone\n§btwo")

    def test_legacy_codes_inside_components_and_reemitted_style(self):
        description = {"extra": [{"text": "§cHot", "color": "gold"}, {"text": "Cold", "color": "gold"}]}
        self.assertEqual(self.flatten(description), "§6§cHot§6Cold")

    def test_translate_only_when_it_can_be_resolved_here(self):
        self.assertEqual(
            self.flatten({"translate": "%s / %s", "with": [{"text": "A", "color": "green"}, "B"], "color": "gray"}),
            "§aA§7 / B",
        )
        self.assertEqual(self.flatten({"translate": "%2$s-%1$s 100%%", "with": ["x", "y"]}), "y-x 100%")
        self.assertEqual(self.flatten({"translate": "multiplayer.status.unknown"}), "")
        self.assertEqual(self.flatten({"translate": "menu.server", "fallback": "Fallback"}), "Fallback")

    def test_hostile_nesting_and_size_are_bounded(self):
        deep: dict = {"text": "x"}
        for _ in range(200):
            deep = {"text": "", "extra": [deep]}
        self.assertEqual(self.flatten(deep), "")
        huge = {"extra": [{"text": "y" * 100, "color": "red" if i % 2 else "blue"} for i in range(200)]}
        self.assertLessEqual(len(self.flatten(huge)), ping_module.MOTD_MAX_CHARS)

    def test_flattened_motd_renders_through_the_card_parser(self):
        mc_cards = importlib.import_module(f"{_PKG}.rendering.mc_cards")
        palette, default = mc_cards.MC_COLORS_DARK, "#default"
        motd = self.flatten({"text": "", "extra": [{"text": "Red", "color": "red", "bold": True}, {"text": " plain"}]})
        self.assertEqual(
            mc_cards.parse_motd(motd, palette, default),
            [("Red", palette["c"]), (" plain", default)],
        )


if __name__ == "__main__":
    unittest.main()
