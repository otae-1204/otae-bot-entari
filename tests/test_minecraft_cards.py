"""Unit tests for the Afterglow Minecraft cards (plugins/minecraft_plugin/rendering/mc_cards.py)."""

from __future__ import annotations

import datetime
import importlib
import sys
import types
import unittest
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# Load rendering module without triggering Entari plugin command registration in __init__.py
_PKG = "minecraft_plugin_cards_test_pkg"
if _PKG not in sys.modules:
    _pkg = types.ModuleType(_PKG)
    _pkg.__path__ = [str(ROOT / "plugins/minecraft_plugin")]
    sys.modules[_PKG] = _pkg

mc_cards = importlib.import_module(f"{_PKG}.rendering.mc_cards")


def _walk_texts(node: Any) -> list[str]:
    out: list[str] = []
    if isinstance(node, dict):
        if node.get("type") == "Text":
            content = node.get("content")
            if isinstance(content, str):
                out.append(content)
            for span in node.get("spans") or []:
                if isinstance(span, str):
                    out.append(span)
                elif isinstance(span, dict) and isinstance(span.get("text"), str):
                    out.append(span["text"])
        for value in node.values():
            out.extend(_walk_texts(value))
    elif isinstance(node, list):
        for item in node:
            out.extend(_walk_texts(item))
    return out


def _walk_image_srcs(node: Any) -> list[str]:
    out: list[str] = []
    if isinstance(node, dict):
        src = node.get("src")
        if isinstance(src, str):
            out.append(src)
        for value in node.values():
            out.extend(_walk_image_srcs(value))
    elif isinstance(node, list):
        for item in node:
            out.extend(_walk_image_srcs(item))
    return out


def _sample_server(
    name: str = "Survival",
    *,
    online: bool = True,
    players: list[str] | None = None,
    motd: str = "§6生存服 §7| §a1.21.4\n§b欢迎回来",
    players_hidden: bool = False,
) -> dict[str, Any]:
    return {
        "name": name,
        "nickname": name,
        "address": f"{name.lower()}.example.net",
        "status": "success" if online else "offline",
        "data": {
            "game_version": "1.21.4",
            "server_type": "Paper",
            "online_players": len(players or []),
            "max_players": 50,
            "latency": 38,
            "motd": motd,
            "favicon": None,
            "players": players or [],
            "players_hidden": players_hidden,
        }
        if online
        else "DNS lookup timed out",
    }


class MinecraftCardsTests(unittest.TestCase):
    def test_select_biome_covers_all_24_hours(self):
        seen: set[str] = set()
        for hour in range(24):
            biome = mc_cards.select_biome(datetime.datetime(2026, 12, 3, hour, 30))
            self.assertIn(biome, mc_cards.BIOMES)
            seen.add(biome)
        self.assertEqual(
            seen,
            {"cherry_morning", "plains_afternoon", "forest_dusk", "aurora_night", "lush_night"},
        )
        self.assertEqual(mc_cards.select_biome(datetime.datetime(2026, 12, 3, 8, 0)), "cherry_morning")
        self.assertEqual(mc_cards.select_biome(datetime.datetime(2026, 12, 3, 14, 0)), "plains_afternoon")
        self.assertEqual(mc_cards.select_biome(datetime.datetime(2026, 12, 3, 18, 0)), "forest_dusk")
        self.assertIn(mc_cards.select_biome(datetime.datetime(2026, 12, 3, 2, 0)), {"aurora_night", "lush_night"})

    def test_parse_minutes_handles_chinese_and_english_durations(self):
        self.assertEqual(mc_cards._parse_minutes("40小时0分"), 2400.0)
        self.assertEqual(mc_cards._parse_minutes("1h 30m"), 90.0)
        self.assertEqual(mc_cards._parse_minutes("2天3小时15分"), 2 * 1440 + 180 + 15)
        self.assertAlmostEqual(mc_cards._parse_minutes("30秒"), 0.5)
        self.assertEqual(mc_cards._parse_minutes("-"), 0.0)

    def test_server_list_document_handles_online_offline_empty_and_long_text(self):
        long_group = "星际和平公司终末地分部・Minecraft 多人生存建筑养老联机大群 (二群)"
        s1 = _sample_server(
            "我的超长名字科技魔法养老生存整合包服务器 Pro Max",
            players=["Steve", "Alex"],
            motd="§6欢迎来到超长标题服务器，今晚八点全服发放神秘大礼包请各位玩家准时上线参与活动！",
        )
        s2 = _sample_server("Modded", online=False)
        doc = mc_cards.server_list_document([s1, s2], long_group, biome="aurora_night")
        wire = doc.model_dump(by_alias=True, exclude_none=True)
        texts = _walk_texts(wire)
        srcs = _walk_image_srcs(wire)

        self.assertTrue(any("1/2" in t for t in texts))
        self.assertTrue(any("无法连接到服务器" in t for t in texts))
        self.assertTrue(any("..." in t for t in texts))
        self.assertFalse(any("·" in t for t in texts))
        self.assertTrue(srcs)
        self.assertTrue(all(src.startswith("data:") for src in srcs))

        empty_doc = mc_cards.server_list_document([], "空群", biome="cherry_morning")
        empty_texts = _walk_texts(empty_doc.model_dump(by_alias=True, exclude_none=True))
        self.assertTrue(any("当前还没有添加服务器" in t for t in empty_texts))

    def test_players_document_handles_normal_hidden_empty_offline_and_overflow(self):
        normal = _sample_server("Survival", players=["Steve", "苦力怕爱好者"])
        wire = mc_cards.players_document(normal, biome="lush_night").model_dump(by_alias=True, exclude_none=True)
        texts = _walk_texts(wire)
        self.assertIn("Steve", texts)
        self.assertIn("苦力怕爱好者", texts)

        hidden = _sample_server("Survival", players=[], players_hidden=True)
        hidden["data"]["online_players"] = 5
        h_texts = _walk_texts(mc_cards.players_document(hidden, biome="forest_dusk").model_dump(by_alias=True, exclude_none=True))
        self.assertTrue(any("隐藏了玩家列表" in t for t in h_texts))

        offline = _sample_server("Modded", online=False)
        o_texts = _walk_texts(mc_cards.players_document(offline, biome="forest_dusk").model_dump(by_alias=True, exclude_none=True))
        self.assertTrue(any("服务器当前离线" in t for t in o_texts))

        huge = _sample_server("BigServer", players=[f"Player_{i}" for i in range(135)])
        huge_texts = _walk_texts(mc_cards.players_document(huge, biome="plains_afternoon").model_dump(by_alias=True, exclude_none=True))
        self.assertTrue(any("其余 15 名玩家已省略" in t for t in huge_texts))

    def test_leaderboard_document_handles_podium_and_large_roster(self):
        players = [f"VeryLongPlayerName_{i:02d}" for i in range(90)]
        info = _sample_server("Survival", players=players)
        info["data"]["online_players"] = 90
        info["data"]["playtimes"] = {p: f"{100 - idx}小时10分" for idx, p in enumerate(players)}
        wire = mc_cards.leaderboard_document(info, biome="forest_dusk").model_dump(by_alias=True, exclude_none=True)
        texts = _walk_texts(wire)
        srcs = _walk_image_srcs(wire)

        self.assertIn("#1", texts)
        self.assertIn("#2", texts)
        self.assertIn("#3", texts)
        self.assertTrue(any("其余 10 名玩家已省略" in t for t in texts))
        self.assertTrue(all(src.startswith("data:") for src in srcs))
        self.assertFalse(any("·" in t for t in texts))


if __name__ == "__main__":
    unittest.main()
