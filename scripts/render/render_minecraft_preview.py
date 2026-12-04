"""Render the Minecraft server cards (server list, online players, playtime leaderboard) offline.

Usage: .venv/bin/python scripts/render/render_minecraft_preview.py [--output-dir output/minecraft-cards]

Synthetic servers only (no network, no database); plugins/minecraft_plugin is loaded as a stand-alone package so
its command registration never runs. Needs the render-server with the ``Minecraft AE`` font (assets/font/mc.ttf).
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import importlib
import io
import sys
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
PACKAGE = "minecraft_cards_preview"
package = types.ModuleType(PACKAGE)
package.__path__ = [str(ROOT / "plugins/minecraft_plugin")]
sys.modules[PACKAGE] = package
cards = importlib.import_module(f"{PACKAGE}.rendering.mc_cards")
ping = importlib.import_module(f"{PACKAGE}.ping")

from otae_bot.infrastructure.rendering.afterglow import close_render_client


def favicon() -> str:
    """A 64x64 voxel grass block icon for synthetic previews."""
    from PIL import Image

    image = Image.new("RGBA", (16, 16), (132, 95, 65, 255))
    px = image.load()
    depths = [5, 4, 5, 6, 5, 4, 5, 6, 7, 5, 4, 5, 6, 5, 4, 5]
    for x in range(16):
        for y in range(16):
            if y < depths[x]:
                if y == 0:
                    c = (142, 224, 88)
                elif y == depths[x] - 1:
                    c = (68, 144, 38)
                else:
                    c = (104, 188, 58) if (x + y) % 2 == 0 else (88, 170, 48)
            else:
                h = (x * 17 + y * 31) % 11
                c = (100, 70, 48) if h == 0 else ((150, 110, 78) if h == 1 else (132, 95, 65))
            px[x, y] = (*c, 255)
    buffer = io.BytesIO()
    image.resize((64, 64), Image.NEAREST).save(buffer, "PNG")
    return base64.b64encode(buffer.getvalue()).decode("ascii")


def skin_head(skin, hair, eyes) -> bytes:
    """A synthetic 8x8 skin head, standing in for one fetched from mc-heads.net."""
    from PIL import Image

    image = Image.new("RGBA", (8, 8), (*skin, 255))
    px = image.load()
    for x in range(8):
        px[x, 0] = px[x, 1] = (*hair, 255)
    px[0, 2] = px[7, 2] = (*hair, 255)
    px[1, 4] = px[6, 4] = (255, 255, 255, 255)
    px[2, 4] = px[5, 4] = (*eyes, 255)
    px[3, 6] = px[4, 6] = (120, 70, 50, 255)
    buffer = io.BytesIO()
    image.save(buffer, "PNG")
    return buffer.getvalue()


SKIN_HEADS = {
    "Steve": skin_head((188, 132, 98), (60, 40, 26), (72, 92, 190)),
    "Alex": skin_head((236, 196, 160), (214, 120, 40), (62, 148, 70)),
    "Notch_": skin_head((196, 146, 110), (40, 30, 24), (80, 60, 160)),
    "jeb_": skin_head((230, 190, 160), (150, 90, 40), (40, 140, 170)),
}


PLAYERS = [
    "Steve", "Alex", "Notch_", "Herobrine", "Dinnerbone", "jeb_",
    "Grumm", "Kingbdogz", "Marc", "Agnes", "Cory", "苦力怕爱好者",
]


def server(name, motd, online, maximum, latency, players, *, icon=True, status="success", version="1.21.4", srv_type="Paper"):
    return {
        "name": name, "nickname": name, "address": f"{name.lower()}.example.net", "status": status,
        "data": {
            "game_version": version, "is_vanilla": srv_type == "Vanilla",
            "online_players": online, "max_players": maximum, "motd": motd,
            "favicon": favicon() if icon else None, "server_type": srv_type,
            "players": players, "latency": latency,
        },
    }


SURVIVAL = server("Survival", "§6生存服 §r§7| §a1.21.4 §7正式开放\n§b欢迎回来，今晚 8 点有建筑活动", 12, 50, 38, PLAYERS)
# game_version / server_type as ping.py reports them: core name split from version.name, else the edition label.
# A modern JSON-component MOTD (extra[], inherited styles, hex gradient), flattened the way ping.py does it.
CREATIVE_MOTD = ping.flatten_motd({
    "text": "",
    "extra": [
        {"text": "创造服", "color": "light_purple", "bold": True},
        {"text": " - ", "color": "dark_gray"},
        {"color": "white", "extra": ["建筑大赛", {"text": "进行中", "color": "#55FF55"}]},
        "\n",
        *({"text": ch, "color": color} for ch, color in zip("Build Together", (
            "#FF5555", "#FF7F3F", "#FFAA00", "#FFD42A", "#FFFF55", "#AAFF55", "#55FF55",
            "#55FFAA", "#55FFFF", "#55AAFF", "#5555FF", "#AA55FF", "#FF55FF", "#FF55AA",
        ))),
    ],
})
CREATIVE = server("Creative", CREATIVE_MOTD, 3, 20, 120, ["Alex", "Builder01", "Lumen"], icon=False, srv_type="Java 版")
LOBBY = server("Lobby", "§eLobby §7· §f主城大厅", 0, 100, 260, [], version="1.8.x-1.21.x", srv_type="BungeeCord")
MODDED = server("Modded", "", 0, 0, 0, [], icon=False, status="offline")


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--output-dir", type=Path, default=ROOT / "output/minecraft-cards")
    args = parser.parse_args()
    args.output_dir.mkdir(parents=True, exist_ok=True)
    leaderboard = dict(SURVIVAL)
    leaderboard["data"] = dict(
        SURVIVAL["data"],
        online_players=37,
        playtimes={name: f"{40 - index * 3}小时{index * 7 % 60:02d}分" for index, name in enumerate(PLAYERS)},
    )
    long_server = server(
        "我的超长名字科技魔法养老生存整合包服务器 Pro Max",
        "§6欢迎来到本群超长标题生存养老红石生电建筑模组综合服务器，今晚八点全服发放神秘大礼包！\n§b支持 1.20.4 - 1.21.4 全版本直连・死亡不掉落・防爆已开启・建筑大赛火热报名中",
        128, 500, 42,
        ["VeryLongMinecraftPlayer1", "SuperBuilder_2026", "红石生电养老建筑狂热爱好者", "苦力怕爱好者"],
        version="1.7.2-1.21.4",
        srv_type="Velocity",
    )
    cases = {
        "list-morning": cards.draw_server_list([SURVIVAL, CREATIVE, LOBBY, MODDED], "测试群", biome="cherry_morning"),
        "list-afternoon": cards.draw_server_list([SURVIVAL, CREATIVE, LOBBY, MODDED], "测试群", biome="plains_afternoon"),
        "list-dusk": cards.draw_server_list([SURVIVAL, CREATIVE, LOBBY, MODDED], "测试群", biome="forest_dusk"),
        "list-aurora": cards.draw_server_list([SURVIVAL, CREATIVE, LOBBY, MODDED], "测试群", biome="aurora_night"),
        "list-long": cards.draw_server_list([long_server, MODDED], "星际和平公司终末地分部・Minecraft 多人生存建筑养老联机大群 (二群)", biome="aurora_night"),
        "players-lush": cards.draw_server_players(SURVIVAL, biome="lush_night"),
        # Online-mode players with fetched skin heads; the rest keep local pixel heads.
        "players-skins": cards.render(cards.players_document(SURVIVAL, biome="cherry_morning", heads=SKIN_HEADS), label="players"),
        "players-empty": cards.draw_server_players(LOBBY, biome="plains_afternoon"),
        "players-offline": cards.draw_server_players(MODDED, biome="forest_dusk"),
        "leaderboard-dusk": cards.draw_player_leaderboard(leaderboard, biome="forest_dusk"),
    }
    try:
        for name, pending in cases.items():
            png = await pending
            (args.output_dir / f"{name}.png").write_bytes(png)
            print(f"{name}: {int.from_bytes(png[16:20], 'big')}x{int.from_bytes(png[20:24], 'big')}")
    finally:
        await close_render_client()


if __name__ == "__main__":
    asyncio.run(main())
