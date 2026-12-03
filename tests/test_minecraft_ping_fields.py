"""ping 结果字段整理：服务端核心名与游戏版本拆分、类型标签。纯解析，不访问网络。"""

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


if __name__ == "__main__":
    unittest.main()
