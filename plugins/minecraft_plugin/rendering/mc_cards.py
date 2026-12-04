"""Minecraft server cards (server list, online players, playtime leaderboard) rendered via Afterglow Frame.

Visual language:
- Seamless single-card layout crowned by a time-of-day Minecraft voxel biome landscape that dissolves smoothly into
  the card's matching tonal base (no detached header boxes or external network requests):
  - Morning (06:00-11:59): Cherry Grove -> soft warm blossom-cream (#f6eeef)
  - Afternoon (12:00-16:59): Sunlit Plains -> warm sunlit parchment (#f2ead7)
  - Dusk (17:00-19:59): Sunset Forest -> warm deep-moss charcoal (#151c18)
  - Night (20:00-05:59): Snowy Peaks Aurora (#111822) / Lush Caves (#121b19), alternating by hour
- 100% ``Minecraft AE`` (``assets/font/mc.ttf``) snapped to 16 / 24 / 32 logical px with exact PIL font-metric
  overflow protection (adaptive title downsizing, 2-line wrap, exact pixel ellipsis with ASCII ``...``).
- Server favicons, signal icons, biome backdrops, crowns, and deterministic pixel player heads are rendered locally
  and embedded as cached data URIs. The online-players card additionally shows real skin heads of online-mode
  players (fetched up front by ``draw_server_players`` within a short budget); any player without one keeps the
  local pixel head.
"""

from __future__ import annotations

import base64
import datetime
import hashlib
import io
import json
import re
from collections.abc import Mapping, Sequence
from functools import lru_cache
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFont
from afterglow_frame import BrandTheme, PortableDocument
from afterglow_frame import builders as b

from otae_bot.infrastructure.rendering.afterglow import data_uri, render_png

from ..avatars import fetch_player_heads

PROJECT_ROOT = Path(__file__).resolve().parents[3]
ASSETS = PROJECT_ROOT / "assets/image/minecraft_plugin"
BIOME_ASSETS = ASSETS / "biomes"
FONT_PATH = PROJECT_ROOT / "assets/font/mc.ttf"
THEME_PATH = Path(__file__).with_name("mc_theme.json")

CARD_WIDTH = 740
PIXEL_RATIO = 2
MAX_LEADERBOARD_ROWS = 80
MAX_PLAYER_CHIPS = 120

#: ``mc.ttf`` has a broken glyph for U+00B7 (draws like ``ü``); normalize to fullwidth middle dot.
_FIX_GLYPH = str.maketrans({"·": "・"})

MC_COLORS_DARK = {
    "0": "#66706a", "1": "#6a96ff", "2": "#58d668", "3": "#52dada",
    "4": "#e65a5a", "5": "#d46ee6", "6": "#ffbe42", "7": "#c5cfc8",
    "8": "#839188", "9": "#80a4ff", "a": "#7ef274", "b": "#70f0ff",
    "c": "#ff7878", "d": "#f58af5", "e": "#ffed70", "f": "#f4f8f5",
}

MC_COLORS_WARM = {
    "0": "#2c2218", "1": "#2c54a8", "2": "#287d3c", "3": "#1a7582",
    "4": "#a82c2c", "5": "#873296", "6": "#b5690e", "7": "#6e5d4b",
    "8": "#8f7d6a", "9": "#3d68c7", "a": "#2e8a42", "b": "#187a8c",
    "c": "#c73c3c", "d": "#a63aa0", "e": "#a66d08", "f": "#382b1e",
}

BIOMES: dict[str, dict[str, Any]] = {
    "cherry_morning": {
        "image": "cherry_morning.jpg",
        "base": "#f6eeef",
        "light": True,
        "accent": "#d45d8a",
        "motd_palette": MC_COLORS_WARM,
        "motd_default": "#59434b",
        "shadow": False,
        "title": "#302026",
        "sub": "#7a5f69",
        "stat_online": "#2f8545",
        "stat_players": "#bd4d78",
        "stat_label": "#735a63",
        "stat_div": "rgba(110, 68, 84, 0.22)",
        "card_bg": "#fdf8f9",
        "card_bg_alt": "#f7eef0",
        "card_bg_off": "#f9ebeb",
        "card_border": "#e8d6dc",
        "card_border_off": "#e6c3c6",
        "chip_bg": "#f3e7ea",
        "chip_border": "#e6d2d8",
        "icon_bg": "#f0e2e6",
        "icon_border": "#dfc7cf",
        "name": "#2e1f25",
        "name_off": "#856e77",
        "addr": "#8c747d",
        "count": "#2e1f25",
        "count_zero": "#8c747d",
        "tag_ver_bg": "#efe2e6",
        "tag_ver_fg": "#6b535c",
        "tag_type_bg": "#fae3ec",
        "tag_type_fg": "#b84472",
        "tag_off_bg": "#f7d9dc",
        "tag_off_fg": "#ba3840",
        "err": "#ba3840",
        "ping_good": "#2f8545",
        "ping_mid": "#b36c0a",
        "ping_high": "#bd4d35",
        "bar_track": "#eadce0",
        "bar_fill": "#d45d8a",
        "podium1_bg": "#fff7e3", "podium1_bd": "#ecd086", "podium1_fg": "#a86b00", "podium1_bar": "#e09d18",
        "podium2_bg": "#f3f5fa", "podium2_bd": "#d3dbe8", "podium2_fg": "#62748c", "podium2_bar": "#7c9dc2",
        "podium3_bg": "#fcf2eb", "podium3_bd": "#e8cbb6", "podium3_fg": "#b05f28", "podium3_bar": "#d4844a",
    },
    "plains_afternoon": {
        "image": "plains_golden.jpg",
        "base": "#f2ead7",
        "light": True,
        "accent": "#48993b",
        "motd_palette": MC_COLORS_WARM,
        "motd_default": "#594836",
        "shadow": False,
        "title": "#2e2216",
        "sub": "#735f4a",
        "stat_online": "#287d3c",
        "stat_players": "#a8670a",
        "stat_label": "#735f4a",
        "stat_div": "rgba(92, 68, 42, 0.22)",
        "card_bg": "#faf4e6",
        "card_bg_alt": "#f3ead6",
        "card_bg_off": "#f7ebe4",
        "card_border": "#dfd2b7",
        "card_border_off": "#e3c5bc",
        "chip_bg": "#efe6d1",
        "chip_border": "#dfd2b7",
        "icon_bg": "#efe5ce",
        "icon_border": "#d5c5a3",
        "name": "#2e2216",
        "name_off": "#7d6b58",
        "addr": "#8c7963",
        "count": "#2e2216",
        "count_zero": "#8c7963",
        "tag_ver_bg": "#ece2cc",
        "tag_ver_fg": "#665440",
        "tag_type_bg": "#e0edd9",
        "tag_type_fg": "#2c733a",
        "tag_off_bg": "#f5dcd6",
        "tag_off_fg": "#b83b3b",
        "err": "#b83b3b",
        "ping_good": "#2c7d3c",
        "ping_mid": "#a86a0c",
        "ping_high": "#b85525",
        "bar_track": "#e6dcc6",
        "bar_fill": "#48993b",
        "podium1_bg": "#fff6dc", "podium1_bd": "#e8c870", "podium1_fg": "#a36800", "podium1_bar": "#db9814",
        "podium2_bg": "#f2f4f7", "podium2_bd": "#cfd7e3", "podium2_fg": "#5f7085", "podium2_bar": "#7c9dc2",
        "podium3_bg": "#faefe6", "podium3_bd": "#e6c7b0", "podium3_fg": "#ad5d26", "podium3_bar": "#d18046",
    },
    "forest_dusk": {
        "image": "plains_golden.jpg",
        "base": "#151c18",
        "light": False,
        "accent": "#78e068",
        "motd_palette": MC_COLORS_DARK,
        "motd_default": "#c5cfc8",
        "shadow": True,
        "title": "#f4f8f5",
        "sub": "#9eb0a5",
        "stat_online": "#8ee87c",
        "stat_players": "#f5d76e",
        "stat_label": "rgba(235, 245, 238, 0.68)",
        "stat_div": "rgba(255, 255, 255, 0.16)",
        "card_bg": "rgba(255, 255, 255, 0.048)",
        "card_bg_alt": "rgba(255, 255, 255, 0.025)",
        "card_bg_off": "rgba(240, 110, 110, 0.055)",
        "card_border": "rgba(188, 224, 176, 0.11)",
        "card_border_off": "rgba(240, 110, 110, 0.22)",
        "chip_bg": "rgba(255, 255, 255, 0.052)",
        "chip_border": "rgba(188, 224, 176, 0.10)",
        "icon_bg": "#1e2722",
        "icon_border": "rgba(255, 255, 255, 0.16)",
        "name": "#f2f7f3",
        "name_off": "#8f9e95",
        "addr": "#809488",
        "count": "#e6efe9",
        "count_zero": "#7d8f84",
        "tag_ver_bg": "rgba(255, 255, 255, 0.075)",
        "tag_ver_fg": "#aebdb4",
        "tag_type_bg": "rgba(120, 224, 104, 0.14)",
        "tag_type_fg": "#8ce87c",
        "tag_off_bg": "rgba(240, 110, 110, 0.15)",
        "tag_off_fg": "#ff8585",
        "err": "#ff7a7a",
        "ping_good": "#7ee870",
        "ping_mid": "#f5ce5b",
        "ping_high": "#f2945c",
        "bar_track": "rgba(255, 255, 255, 0.10)",
        "bar_fill": "#78e068",
        "podium1_bg": "rgba(245, 200, 75, 0.12)", "podium1_bd": "rgba(245, 200, 75, 0.34)", "podium1_fg": "#ffd866", "podium1_bar": "#f5c445",
        "podium2_bg": "rgba(200, 220, 240, 0.09)", "podium2_bd": "rgba(200, 220, 240, 0.26)", "podium2_fg": "#d6e2f0", "podium2_bar": "#9cc0e6",
        "podium3_bg": "rgba(232, 148, 86, 0.10)", "podium3_bd": "rgba(232, 148, 86, 0.28)", "podium3_fg": "#f0a268", "podium3_bar": "#e08d50",
    },
    "aurora_night": {
        "image": "aurora_night.jpg",
        "base": "#111822",
        "light": False,
        "accent": "#64e8d8",
        "motd_palette": MC_COLORS_DARK,
        "motd_default": "#c4d1de",
        "shadow": True,
        "title": "#f0f7ff",
        "sub": "#95acc2",
        "stat_online": "#7af2b8",
        "stat_players": "#ffd970",
        "stat_label": "rgba(220, 238, 255, 0.66)",
        "stat_div": "rgba(180, 215, 250, 0.18)",
        "card_bg": "rgba(205, 230, 255, 0.052)",
        "card_bg_alt": "rgba(205, 230, 255, 0.025)",
        "card_bg_off": "rgba(240, 110, 110, 0.06)",
        "card_border": "rgba(130, 215, 225, 0.13)",
        "card_border_off": "rgba(240, 110, 110, 0.24)",
        "chip_bg": "rgba(205, 230, 255, 0.056)",
        "chip_border": "rgba(130, 215, 225, 0.12)",
        "icon_bg": "#1a2534",
        "icon_border": "rgba(180, 225, 255, 0.18)",
        "name": "#f0f7ff",
        "name_off": "#889cb0",
        "addr": "#7b91a8",
        "count": "#e6f2ff",
        "count_zero": "#7b91a8",
        "tag_ver_bg": "rgba(205, 230, 255, 0.08)",
        "tag_ver_fg": "#aec4d9",
        "tag_type_bg": "rgba(100, 232, 216, 0.14)",
        "tag_type_fg": "#7cf2e4",
        "tag_off_bg": "rgba(240, 110, 110, 0.16)",
        "tag_off_fg": "#ff8888",
        "err": "#ff7a7a",
        "ping_good": "#7af2b8",
        "ping_mid": "#ffd970",
        "ping_high": "#ff9966",
        "bar_track": "rgba(205, 230, 255, 0.11)",
        "bar_fill": "#64e8d8",
        "podium1_bg": "rgba(255, 212, 92, 0.12)", "podium1_bd": "rgba(255, 212, 92, 0.34)", "podium1_fg": "#ffe078", "podium1_bar": "#f7ca4d",
        "podium2_bg": "rgba(175, 215, 250, 0.10)", "podium2_bd": "rgba(175, 215, 250, 0.28)", "podium2_fg": "#d6ecff", "podium2_bar": "#8cc8f7",
        "podium3_bg": "rgba(235, 152, 92, 0.10)", "podium3_bd": "rgba(235, 152, 92, 0.28)", "podium3_fg": "#f5a970", "podium3_bar": "#e39154",
    },
    "lush_night": {
        "image": "lush_night.jpg",
        "base": "#121b19",
        "light": False,
        "accent": "#ffc85c",
        "motd_palette": MC_COLORS_DARK,
        "motd_default": "#c4d4ce",
        "shadow": True,
        "title": "#f2faf7",
        "sub": "#95ada6",
        "stat_online": "#7af09e",
        "stat_players": "#ffd26e",
        "stat_label": "rgba(225, 245, 238, 0.66)",
        "stat_div": "rgba(180, 230, 215, 0.18)",
        "card_bg": "rgba(210, 248, 235, 0.048)",
        "card_bg_alt": "rgba(210, 248, 235, 0.024)",
        "card_bg_off": "rgba(240, 110, 110, 0.06)",
        "card_border": "rgba(160, 224, 200, 0.12)",
        "card_border_off": "rgba(240, 110, 110, 0.24)",
        "chip_bg": "rgba(210, 248, 235, 0.054)",
        "chip_border": "rgba(160, 224, 200, 0.11)",
        "icon_bg": "#1b2926",
        "icon_border": "rgba(190, 238, 222, 0.16)",
        "name": "#f2faf7",
        "name_off": "#889e97",
        "addr": "#7b948c",
        "count": "#e6f5f0",
        "count_zero": "#7b948c",
        "tag_ver_bg": "rgba(210, 248, 235, 0.08)",
        "tag_ver_fg": "#aec7bf",
        "tag_type_bg": "rgba(255, 200, 92, 0.14)",
        "tag_type_fg": "#ffd980",
        "tag_off_bg": "rgba(240, 110, 110, 0.16)",
        "tag_off_fg": "#ff8888",
        "err": "#ff7a7a",
        "ping_good": "#7af09e",
        "ping_mid": "#ffd26e",
        "ping_high": "#ff9662",
        "bar_track": "rgba(210, 248, 235, 0.11)",
        "bar_fill": "#6be892",
        "podium1_bg": "rgba(255, 204, 88, 0.13)", "podium1_bd": "rgba(255, 204, 88, 0.35)", "podium1_fg": "#ffda75", "podium1_bar": "#f7c445",
        "podium2_bg": "rgba(190, 225, 220, 0.10)", "podium2_bd": "rgba(190, 225, 220, 0.26)", "podium2_fg": "#d6f0eb", "podium2_bar": "#8fd4c8",
        "podium3_bg": "rgba(235, 152, 92, 0.10)", "podium3_bd": "rgba(235, 152, 92, 0.28)", "podium3_fg": "#f5a970", "podium3_bar": "#e39154",
    },
}

_theme: BrandTheme | None = None


def theme() -> BrandTheme:
    global _theme
    if _theme is None:
        _theme = BrandTheme.model_validate(json.loads(THEME_PATH.read_text(encoding="utf-8")))
    return _theme


def profile(width: int = CARD_WIDTH) -> dict[str, Any]:
    return {
        "id": "minecraft-biomes",
        "logicalWidth": width,
        "maxWidth": width,
        "contentPadding": 0,
        "typographyScale": 1,
        "spacingScale": 1,
        "pixelRatio": PIXEL_RATIO,
    }


def select_biome(now: datetime.datetime | None = None) -> str:
    """Pick a Minecraft biome palette matching the current local time of day."""
    current = now if now is not None else datetime.datetime.now()
    hour = current.hour
    if 6 <= hour < 12:
        return "cherry_morning"
    if 12 <= hour < 17:
        return "plains_afternoon"
    if 17 <= hour < 20:
        return "forest_dusk"
    return "aurora_night" if (hour % 2 == 0) else "lush_night"


def _resolve_biome(biome: str | None, now: datetime.datetime | None) -> str:
    if biome and biome in BIOMES:
        return biome
    return select_biome(now)


# --- Font Measurement & Safe Truncation -------------------------------------------------------------------------------


@lru_cache(maxsize=8)
def _font(size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(str(FONT_PATH), size)


def measure_px(text: str, size: int) -> float:
    """Measured width of ``text`` in mc.ttf at ``size`` logical px (+2% safety margin for takumi)."""
    s = str(text).translate(_FIX_GLYPH)
    return float(_font(size).getlength(s)) * 1.02


def fit_text(text: str, size: int, max_px: float) -> str:
    """Truncate ``text`` to fit within ``max_px`` using ASCII ``...`` (always present in mc.ttf)."""
    s = str(text).translate(_FIX_GLYPH)
    if measure_px(s, size) <= max_px:
        return s
    dots = "..."
    budget = max(0.0, max_px - measure_px(dots, size))
    lo, hi = 0, len(s)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if measure_px(s[:mid], size) <= budget:
            lo = mid
        else:
            hi = mid - 1
    return s[:lo].rstrip() + dots


def wrap_lines(text: str, size: int, max_px: float, max_lines: int = 2) -> list[str]:
    """Greedy character-level wrap using exact mc.ttf metrics, ellipsizing the final line if overflow."""
    s = str(text).translate(_FIX_GLYPH).strip()
    if not s:
        return [""]
    lines: list[str] = []
    rest = s
    for idx in range(max_lines):
        if measure_px(rest, size) <= max_px:
            lines.append(rest)
            return lines
        if idx == max_lines - 1:
            lines.append(fit_text(rest, size, max_px))
            return lines
        lo, hi = 1, len(rest)
        while lo < hi:
            mid = (lo + hi + 1) // 2
            if measure_px(rest[:mid], size) <= max_px:
                lo = mid
            else:
                hi = mid - 1
        lines.append(rest[:lo].rstrip())
        rest = rest[lo:].lstrip()
        if not rest:
            return lines
    return lines


# --- Local Pixel & Backdrop Assets ------------------------------------------------------------------------------------


def _to_png_uri(img: Image.Image) -> str:
    buf = io.BytesIO()
    img.save(buf, "PNG", optimize=True)
    return data_uri(buf.getvalue(), "image/png")


@lru_cache(maxsize=64)
def nearest_asset(path_or_bytes: str | bytes, w: int, h: int) -> str:
    src = Image.open(io.BytesIO(path_or_bytes) if isinstance(path_or_bytes, bytes) else path_or_bytes)
    img = src.convert("RGBA").resize((w * PIXEL_RATIO, h * PIXEL_RATIO), Image.NEAREST)
    return _to_png_uri(img)


@lru_cache(maxsize=16)
def seamless_top_panorama(biome_key: str, width: int = CARD_WIDTH, height: int = 230) -> str:
    """Pre-fade the biome panorama smoothly into the card's base color so header & body form one seamless canvas."""
    cfg = BIOMES[biome_key]
    pw, ph = width * PIXEL_RATIO, height * PIXEL_RATIO
    src = Image.open(BIOME_ASSETS / cfg["image"]).convert("RGB")
    src_ar, dst_ar = src.width / src.height, pw / ph
    if src_ar > dst_ar:
        crop_w = int(src.height * dst_ar)
        x0 = (src.width - crop_w) // 2
        cropped = src.crop((x0, 0, x0 + crop_w, src.height))
    else:
        crop_h = int(src.width / dst_ar)
        y0 = int((src.height - crop_h) * 0.36)
        cropped = src.crop((0, y0, src.width, y0 + crop_h))
    img = cropped.resize((pw, ph), Image.Resampling.LANCZOS).convert("RGBA")

    v = cfg["base"].lstrip("#")
    tr, tg, tb = int(v[0:2], 16), int(v[2:4], 16), int(v[4:6], 16)
    overlay = Image.new("RGBA", (pw, ph), (tr, tg, tb, 0))
    draw = ImageDraw.Draw(overlay)
    for y in range(ph):
        t = y / (ph - 1)
        if cfg["light"]:
            if t < 0.28:
                alpha = 0.04 * (t / 0.28)
            else:
                u = (t - 0.28) / 0.72
                alpha = 0.04 + 0.96 * (u * (1.4 - 0.4 * u))
        else:
            u = max(0.0, (t - 0.14) / 0.86)
            alpha = 0.08 + 0.92 * (u * u * (3 - 2 * u))
        a = int(round(max(0.0, min(1.0, alpha)) * 255))
        draw.line([(0, y), (pw - 1, y)], fill=(tr, tg, tb, a))

    out = Image.alpha_composite(img, overlay).convert("RGB")
    buf = io.BytesIO()
    out.save(buf, "JPEG", quality=92, optimize=True)
    return data_uri(buf.getvalue(), "image/jpeg")


@lru_cache(maxsize=16)
def rank_crown_icon(rank: int, size: int = 20) -> str:
    art = [
        "............", ".O...OO...O.", "OHO.OHHO.OHO", "OHMOOMMOOMHO",
        "OMMMMMMMMMMO", "OMMJMMMMJMMO", "OMMMMMMMMMMO", "OSSSSSSSSSSO",
        "OSSSSSSSSSSO", ".OOOOOOOOOO.", "............", "............",
    ]
    schemes = {
        1: {"H": (255, 245, 160, 255), "M": (245, 182, 34, 255), "S": (196, 128, 16, 255), "J": (235, 64, 86, 255)},
        2: {"H": (255, 255, 255, 255), "M": (196, 208, 224, 255), "S": (124, 138, 158, 255), "J": (66, 188, 232, 255)},
        3: {"H": (255, 210, 166, 255), "M": (214, 130, 68, 255), "S": (148, 78, 34, 255), "J": (84, 196, 86, 255)},
    }
    sc = schemes.get(rank, schemes[3])
    palette = {".": (0, 0, 0, 0), "O": (26, 24, 22, 255), **sc}
    img = Image.new("RGBA", (12, 12), (0, 0, 0, 0))
    px = img.load()
    for y, r in enumerate(art):
        for x, ch in enumerate(r):
            px[x, y] = palette[ch]
    return _to_png_uri(img.resize((size * PIXEL_RATIO, size * PIXEL_RATIO), Image.NEAREST))


@lru_cache(maxsize=256)
def player_head_icon(name: str, size: int = 28) -> str:
    """Deterministic local 8x8 pixel Minecraft character head (zero network I/O)."""
    img = Image.new("RGBA", (8, 8), (0, 0, 0, 0))
    px = img.load()
    if "苦力怕" in name or "creeper" in name.lower():
        greens = [(96, 198, 66), (80, 176, 54), (118, 216, 84), (66, 154, 44)]
        face = ["01201201", "12012012", "0XX11XX0", "1XX20XX1", "201XX201", "01XXXX12", "12XXXX01", "01X02X12"]
        for y, r in enumerate(face):
            for x, ch in enumerate(r):
                px[x, y] = (24, 30, 24, 255) if ch == "X" else (*greens[int(ch)], 255)
        return _to_png_uri(img.resize((size * PIXEL_RATIO, size * PIXEL_RATIO), Image.NEAREST))

    digest = hashlib.md5(name.encode("utf-8")).digest()
    skins = [
        ((236, 196, 162), (214, 172, 138)), ((246, 216, 188), (224, 190, 162)),
        ((204, 154, 114), (178, 130, 92)), ((240, 202, 174), (218, 178, 148)),
    ]
    hairs = [
        ((82, 54, 34), (60, 38, 24)), ((216, 122, 48), (178, 92, 32)),
        ((46, 52, 66), (32, 36, 48)), ((226, 188, 82), (188, 150, 54)),
        ((72, 150, 214), (50, 116, 174)), ((152, 90, 202), (116, 62, 164)),
        ((198, 72, 82), (154, 48, 58)), ((74, 174, 124), (52, 136, 94)),
    ]
    eyes = [(60, 92, 182), (62, 148, 70), (128, 76, 180), (46, 144, 170), (158, 76, 58), (52, 58, 68)]
    skin, skin_d = skins[digest[0] % len(skins)]
    hair, hair_d = hairs[digest[1] % len(hairs)]
    eye = eyes[digest[2] % len(eyes)]
    style = digest[3] % 3

    for y in range(8):
        for x in range(8):
            px[x, y] = (*(skin_d if (y == 7 or x in (0, 7)) else skin), 255)
    for y in range(2):
        for x in range(8):
            px[x, y] = (*(hair if (x + y) % 2 == 0 else hair_d), 255)
    if style == 0:
        px[0, 2] = px[7, 2] = (*hair_d, 255)
    elif style == 1:
        for x in (0, 1, 2, 7):
            px[x, 2] = (*hair, 255)
        px[0, 3] = (*hair_d, 255)
    else:
        for x in range(8):
            px[x, 2] = (*hair_d, 255)

    px[1, 4] = px[6, 4] = (246, 248, 252, 255)
    px[2, 4] = px[5, 4] = (*eye, 255)
    mouth = skin_d if digest[4] % 2 == 0 else hair_d
    px[3, 5] = px[4, 5] = (*skin_d, 255)
    px[3, 6] = px[4, 6] = (*mouth, 255)
    return _to_png_uri(img.resize((size * PIXEL_RATIO, size * PIXEL_RATIO), Image.NEAREST))


# A skin head is 8x8 (mc-heads.net ``/avatar/<uuid>/8``); anything far larger is not one.
_MAX_HEAD_EDGE = 512


@lru_cache(maxsize=256)
def skin_head_icon(raw: bytes, size: int = 28) -> str:
    """Real skin head bytes, nearest-scaled to stay crisp. Raises OSError/ValueError on bad images."""
    with Image.open(io.BytesIO(raw)) as src:
        if max(src.size) > _MAX_HEAD_EDGE or min(src.size) < 1:
            raise ValueError("not a skin head")
        img = src.convert("RGBA")
    return _to_png_uri(img.resize((size * PIXEL_RATIO, size * PIXEL_RATIO), Image.NEAREST))


def player_avatar(name: str, size: int, heads: Mapping[str, bytes] | None = None) -> str:
    """The player's real skin head when one was fetched, else the local pixel head."""
    raw = heads.get(name) if heads else None
    if raw:
        try:
            return skin_head_icon(raw, size)
        except (OSError, ValueError, Image.DecompressionBombError):
            pass
    return player_head_icon(name, size)


def _data(info: dict) -> dict:
    raw = info.get("data")
    return raw if isinstance(raw, dict) else {}


def _online(info: dict) -> bool:
    return info.get("status") == "success"


def display_server_name(info: dict) -> str:
    name = str(info.get("name") or "").strip()
    nick = info.get("nickname")
    if isinstance(nick, list):
        nick_str = ", ".join(str(x).strip() for x in nick if str(x).strip() and str(x).strip() != name)
    elif isinstance(nick, str) and nick.strip() and nick.strip() != name:
        nick_str = nick.strip()
    else:
        nick_str = ""
    if name and nick_str:
        return f"{name} ({nick_str})"
    return name or nick_str or "未知服务器"


def server_icon_uri(info: dict, size: int = 64) -> str:
    data = _data(info)
    fav = data.get("favicon") if _online(info) else None
    if isinstance(fav, str) and fav:
        try:
            raw = base64.b64decode(fav.split(",", 1)[-1])
            return nearest_asset(raw, size, size)
        except (ValueError, OSError):
            pass
    return nearest_asset(str(ASSETS / "unknown_server.png"), size, size)


def latency_level(info: dict) -> str:
    if not _online(info):
        return "unknown"
    ms = _data(info).get("latency") or 0
    for limit, lvl in ((50, "5"), (100, "4"), (150, "3"), (200, "2")):
        if ms < limit:
            return lvl
    return "1"


def latency_icon(info: dict, w: int = 20, h: int = 16):
    src = nearest_asset(str(ASSETS / f"latency_{latency_level(info)}.png"), w, h)
    return b.image(src, alt="", fit="fill", style={"width": w, "height": h, "shrink": 0})


# --- Text, MOTD & Layout Primitives -----------------------------------------------------------------------------------


def _has_cjk(text: str) -> bool:
    return any(ord(c) >= 0x2E80 for c in text)


def mc_text(
    content: str,
    size: int = 16,
    color: str = "#ffffff",
    *,
    shadow: bool = False,
    shadow_color: str = "rgba(0,0,0,0.48)",
    **extra: Any,
):
    s = str(content).translate(_FIX_GLYPH)
    base = {"fontSize": size, "color": color, "fontWeight": 400, "lineHeight": 1.0, "wrap": False}
    if not shadow:
        return b.text(s, style={**base, **extra})
    off = 1 if (_has_cjk(s) or size <= 16) else 2
    return b.stack(
        b.text(s, style={**base, "color": shadow_color, "margin": [off, 0, 0, off]}),
        b.text(s, style={**base, "margin": [-(size + off), off, 0, 0]}),
        style={"gap": 0, "shrink": 0, **extra},
    )


def parse_motd(text: str, palette: dict[str, str], default: str) -> list[tuple[str, str]]:
    """Parse Minecraft ``§`` formatting codes into (text, hex_color) runs."""
    out: list[tuple[str, str]] = []
    color, buf, i = default, "", 0
    while i < len(text):
        if text[i] == "§" and i + 1 < len(text):
            code = text[i + 1].lower()
            if code in palette or code == "r":
                if buf:
                    out.append((buf, color))
                    buf = ""
                color = palette.get(code, default)
                i += 2
                continue
            if code in "klmno":
                i += 2
                continue
        buf += text[i]
        i += 1
    if buf:
        out.append((buf, color))
    return out


def motd_lines(info: dict, palette: dict[str, str], default: str) -> list[str]:
    motd = _data(info).get("motd")
    if not isinstance(motd, str):
        return []
    lines = [ln.strip() for ln in motd.replace("\r", "").split("\n")]
    return [ln for ln in lines if parse_motd(ln, palette, default)][:2]


def fit_motd_row(line: str, palette: dict[str, str], default: str, max_px: float, *, shadow: bool = False):
    """Render one MOTD line preserving ``§`` colors and truncating cleanly at ``max_px``."""
    segs = parse_motd(line, palette, default)
    plain = "".join(t for t, _ in segs)
    if measure_px(plain, 16) <= max_px:
        runs = [
            mc_text(t.translate(_FIX_GLYPH).replace(" ", "\u00a0"), size=16, color=c, shadow=shadow)
            for t, c in segs
            if t
        ]
        return b.stack(*runs, direction="row", style={"gap": 0, "align": "start"})

    dots = "..."
    budget = max(0.0, max_px - measure_px(dots, 16))
    acc_w = 0.0
    runs = []
    last_col = default
    for t, c in segs:
        if not t:
            continue
        last_col = c
        seg_s = t.translate(_FIX_GLYPH)
        seg_w = measure_px(seg_s, 16)
        if acc_w + seg_w <= budget:
            runs.append(mc_text(seg_s.replace(" ", "\u00a0"), size=16, color=c, shadow=shadow))
            acc_w += seg_w
        else:
            rem = max(0.0, budget - acc_w)
            lo, hi = 0, len(seg_s)
            while lo < hi:
                mid = (lo + hi + 1) // 2
                if measure_px(seg_s[:mid], 16) <= rem:
                    lo = mid
                else:
                    hi = mid - 1
            if lo > 0:
                runs.append(mc_text(seg_s[:lo].replace(" ", "\u00a0"), size=16, color=c, shadow=shadow))
            break
    runs.append(mc_text(dots, size=16, color=last_col, shadow=shadow))
    return b.stack(*runs, direction="row", style={"gap": 0, "align": "start"})


def row(*children: Any, gap: float = 0, align: str = "center", **style: Any):
    return b.stack(*children, direction="row", style={"gap": gap, "align": align, **style})


def col(*children: Any, gap: float = 0, **style: Any):
    return b.stack(*children, style={"gap": gap, **style})


def spacer():
    return b.stack(style={"grow": 1, "gap": 0})


def pill(text: str, *, bg: str, color: str):
    return b.stack(
        mc_text(text, size=16, color=color, shadow=False),
        style={"background": bg, "radius": 8, "padding": [3, 9], "shrink": 0},
    )


def soft_bar(ratio: float, *, width: int, height: int = 6, fill: str, track: str):
    r = max(0.0, min(1.0, ratio))
    fw = int(round(width * r))
    if r > 0 and fw < 6:
        fw = 6
    return b.stack(
        b.stack(style={"width": fw, "height": height, "background": fill, "radius": 999}) if fw > 0 else None,
        style={"width": width, "height": height, "background": track, "radius": 999, "shrink": 0},
    )


def icon_box(info: dict, cfg: dict[str, Any], size: int = 64):
    return b.stack(
        b.image(server_icon_uri(info, size), alt="", fit="fill", style={"width": size, "height": size, "radius": 10}),
        style={
            "padding": 2,
            "background": cfg["icon_bg"],
            "radius": 12,
            "border": {"width": 1, "color": cfg["icon_border"]},
            "shrink": 0,
        },
    )


def responsive_title(text: str, max_px: float, *, color: str, shadow: bool):
    """32px single line when it fits; otherwise 24px wrapped cleanly up to 2 lines."""
    if measure_px(text, 32) <= max_px:
        return mc_text(text, size=32, color=color, shadow=shadow)
    lines = wrap_lines(text, 24, max_px, max_lines=2)
    return col(*[mc_text(ln, size=24, color=color, shadow=shadow) for ln in lines], gap=6)


def seamless_hero(biome_key: str, *bottom_children: Any, width: int = CARD_WIDTH, height: int = 230):
    pano_uri = seamless_top_panorama(biome_key, width=width, height=height)
    return b.stack(
        b.stack(style={"height": 92}),
        *bottom_children,
        style={"gap": 10, "padding": [20, 26, 20, 26]},
        background=[b.image_layer(pano_uri, fit="cover", focus={"x": 0.5, "y": 0.5})],
    )


# --- Card 1: Server List ----------------------------------------------------------------------------------------------


def server_list_document(
    infos: Sequence[dict],
    group_name: str,
    *,
    biome: str | None = None,
    now: datetime.datetime | None = None,
) -> PortableDocument:
    biome_key = _resolve_biome(biome, now)
    cfg = BIOMES[biome_key]
    online = [s for s in infos if _online(s)]
    total_players = sum(int(_data(s).get("online_players") or 0) for s in online)

    online_str = f"{len(online)}/{len(infos)}"
    players_str = str(total_players)
    stats_w = (
        max(measure_px(online_str, 24), measure_px("在线服", 16))
        + max(measure_px(players_str, 24), measure_px("在线玩家", 16))
        + 37
    )
    stats = row(
        col(
            mc_text(online_str, size=24, color=cfg["stat_online"], shadow=cfg["shadow"]),
            mc_text("在线服", size=16, color=cfg["stat_label"], shadow=cfg["shadow"]),
            gap=4,
            align="end",
        ),
        b.stack(style={"width": 1, "height": 36, "background": cfg["stat_div"]}),
        col(
            mc_text(players_str, size=24, color=cfg["stat_players"], shadow=cfg["shadow"]),
            mc_text("在线玩家", size=16, color=cfg["stat_label"], shadow=cfg["shadow"]),
            gap=4,
            align="end",
        ),
        gap=18,
        align="center",
        shrink=0,
    )

    title_budget = max(220.0, CARD_WIDTH - 52 - stats_w - 24)
    hero = seamless_hero(
        biome_key,
        row(
            responsive_title(group_name or "服务器列表", title_budget, color=cfg["title"], shadow=cfg["shadow"]),
            spacer(),
            stats,
            gap=20,
            align="end",
        ),
        width=CARD_WIDTH,
        height=230,
    )

    # Inner row content width: 740 - 48 outer pad - 36 card pad - 2 border - 68 icon - 16 gap = 570px
    content_w = 568
    rows = []
    for info in infos:
        is_on = _online(info)
        data = _data(info)
        name = display_server_name(info)
        address = str(info.get("address") or "")
        cur = int(data.get("online_players") or 0)
        cap = int(data.get("max_players") or 0)
        ver = fit_text(str(data.get("game_version") or ""), 16, 120) if data.get("game_version") else ""
        srv_type = fit_text(str(data.get("server_type") or ""), 16, 130) if data.get("server_type") else ""
        ms = int(data.get("latency") or 0)

        if is_on:
            count_str = f"{cur}/{cap}"
            right_w = measure_px(count_str, 16) + 8 + 20 + 14
            right_top = row(
                mc_text(count_str, size=16, color=cfg["count"] if cur > 0 else cfg["count_zero"]),
                latency_icon(info, 20, 16),
                gap=8,
                align="center",
                shrink=0,
            )
        else:
            right_w = 20 + 14
            right_top = latency_icon(info, 20, 16)

        tags_inline: list[Any] = []
        tags_w = 0.0
        if is_on and ver:
            tags_inline.append(pill(ver, bg=cfg["tag_ver_bg"], color=cfg["tag_ver_fg"]))
            tags_w += measure_px(ver, 16) + 18 + 8
        if is_on and srv_type:
            tags_inline.append(pill(srv_type, bg=cfg["tag_type_bg"], color=cfg["tag_type_fg"]))
            tags_w += measure_px(srv_type, 16) + 18 + 8
        if not is_on:
            tags_inline.append(pill("离线", bg=cfg["tag_off_bg"], color=cfg["tag_off_fg"]))
            tags_w += measure_px("离线", 16) + 18 + 8

        inline_budget = content_w - right_w - tags_w
        tags_on_bottom = False
        if is_on and measure_px(name, 24) > inline_budget and tags_inline:
            tags_on_bottom = True
            name_display = fit_text(name, 24, max(120.0, content_w - right_w))
            top_tags: list[Any] = []
        else:
            name_display = fit_text(name, 24, max(120.0, inline_budget))
            top_tags = tags_inline

        top_line = row(
            mc_text(name_display, size=24, color=cfg["name"] if is_on else cfg["name_off"], shadow=cfg["shadow"]),
            *top_tags,
            spacer(),
            right_top,
            gap=8,
            align="center",
        )

        if is_on:
            m_lines = motd_lines(info, cfg["motd_palette"], cfg["motd_default"])
            motd_node = (
                col(*[fit_motd_row(ln, cfg["motd_palette"], cfg["motd_default"], content_w, shadow=cfg["shadow"]) for ln in m_lines], gap=6)
                if m_lines
                else mc_text("A Minecraft Server", size=16, color=cfg["addr"])
            )
        else:
            motd_node = mc_text("无法连接到服务器", size=16, color=cfg["err"])

        ping_col = cfg["ping_good"] if ms < 60 else (cfg["ping_mid"] if ms < 150 else cfg["ping_high"])
        bot_right_nodes: list[Any] = []
        bot_right_w = 0.0
        if tags_on_bottom:
            meta_str = "・".join(x for x in (ver, srv_type) if x)
            if meta_str:
                bot_right_nodes.append(mc_text(meta_str, size=16, color=cfg["sub"]))
                bot_right_w += measure_px(meta_str, 16) + 10
        if is_on and ms:
            ping_str = f"{ms}ms"
            bot_right_nodes.append(mc_text(ping_str, size=16, color=ping_col))
            bot_right_w += measure_px(ping_str, 16) + 10

        addr_budget = max(120.0, content_w - bot_right_w - 12)
        bot_line = row(
            mc_text(fit_text(address, 16, addr_budget), size=16, color=cfg["addr"]) if address else spacer(),
            spacer(),
            row(*bot_right_nodes, gap=10, align="center", shrink=0) if bot_right_nodes else None,
            gap=10,
            align="center",
        )

        rows.append(
            row(
                icon_box(info, cfg, 64),
                col(top_line, motd_node, bot_line, gap=8, grow=1, minWidth=0),
                gap=16,
                align="start",
                padding=[16, 18],
                background=cfg["card_bg"] if is_on else cfg["card_bg_off"],
                radius=14,
                border={"width": 1, "color": cfg["card_border"] if is_on else cfg["card_border_off"]},
            )
        )

    if not rows:
        rows.append(
            b.stack(
                mc_text("当前还没有添加服务器", size=16, color=cfg["addr"]),
                style={
                    "padding": [28, 16],
                    "align": "center",
                    "background": cfg["card_bg"],
                    "radius": 14,
                    "border": {"width": 1, "color": cfg["card_border"]},
                },
            )
        )

    return b.document(
        col(hero, col(*rows, gap=12, padding=[4, 24, 26, 24]), gap=0),
        title=f"{group_name} 服务器列表",
        locale="zh-CN",
        background=[b.color_layer(cfg["base"])],
    )


# --- Card 2: Online Players -------------------------------------------------------------------------------------------


def players_document(
    info: dict,
    *,
    biome: str | None = None,
    now: datetime.datetime | None = None,
    heads: Mapping[str, bytes] | None = None,
) -> PortableDocument:
    biome_key = _resolve_biome(biome, now)
    cfg = BIOMES[biome_key]
    is_on = _online(info)
    data = _data(info)
    name = display_server_name(info)
    address = str(info.get("address") or "")
    ver = fit_text(str(data.get("game_version") or ""), 16, 120) if data.get("game_version") else ""
    srv_type = fit_text(str(data.get("server_type") or ""), 16, 130) if data.get("server_type") else ""
    cur = int(data.get("online_players") or 0)
    cap = int(data.get("max_players") or 0)
    ms = int(data.get("latency") or 0)
    players_hidden = bool(data.get("players_hidden"))
    raw_names = [str(n) for n in (data.get("players") or [])]
    extra_players = max(0, len(raw_names) - MAX_PLAYER_CHIPS)
    names = raw_names[:MAX_PLAYER_CHIPS]

    if is_on:
        count_str = f"{cur}/{cap}"
        right_w = max(108.0, measure_px(count_str, 24) + 8 + 20)
        right_stat = col(
            row(mc_text(count_str, size=24, color=cfg["title"], shadow=cfg["shadow"]), latency_icon(info, 20, 16), gap=8, align="center"),
            soft_bar((cur / cap) if cap > 0 else 0.0, width=int(min(132, max(108, right_w))), height=6, fill=cfg["accent"], track=cfg["bar_track"]),
            gap=8,
            align="end",
            shrink=0,
        )
    else:
        right_w = measure_px("离线", 16) + 8 + 20
        right_stat = col(
            row(mc_text("离线", size=16, color=cfg["err"], shadow=cfg["shadow"]), latency_icon(info, 20, 16), gap=8, align="center"),
            align="end",
            shrink=0,
        )

    hero_mid_w = max(240.0, CARD_WIDTH - 52 - 68 - 16 - right_w - 20)
    name_node = responsive_title(name, hero_mid_w, color=cfg["title"], shadow=cfg["shadow"])

    tail_parts = [p for p in ((ver, srv_type, f"{ms}ms" if ms else "") if is_on else ()) if p]
    tail_str = "・".join(tail_parts)
    tail_w = measure_px(tail_str, 16) + (20 if tail_str else 0)
    addr_fit = fit_text(address, 16, max(110.0, hero_mid_w - tail_w)) if address else ""
    sub_parts = [p for p in (addr_fit, *tail_parts) if p]
    sub_nodes: list[Any] = []
    for i, part in enumerate(sub_parts):
        if i > 0:
            sub_nodes.append(mc_text("・", size=16, color=cfg["addr"]))
        sub_nodes.append(mc_text(part, size=16, color=cfg["sub"], shadow=cfg["shadow"]))

    hero = seamless_hero(
        biome_key,
        row(
            icon_box(info, cfg, 64),
            col(name_node, row(*sub_nodes, gap=4, align="center") if sub_nodes else None, gap=8, grow=1, minWidth=0),
            right_stat,
            gap=16,
            align="center",
        ),
        width=CARD_WIDTH,
        height=235,
    )

    motd_w = 640
    motd_strip = None
    if is_on:
        m_lines = motd_lines(info, cfg["motd_palette"], cfg["motd_default"])
        if m_lines:
            motd_strip = row(
                b.stack(style={"width": 4, "radius": 999, "background": cfg["accent"], "shrink": 0}),
                col(*[fit_motd_row(ln, cfg["motd_palette"], cfg["motd_default"], motd_w, shadow=cfg["shadow"]) for ln in m_lines], gap=6, grow=1, minWidth=0),
                gap=12,
                align="stretch",
                padding=[12, 16],
                background=cfg["card_bg"],
                radius=12,
                border={"width": 1, "color": cfg["card_border"]},
            )
    else:
        motd_strip = b.stack(
            mc_text("无法连接到服务器，请稍后再试", size=16, color=cfg["err"]),
            style={"background": cfg["card_bg_off"], "radius": 12, "padding": [12, 16], "border": {"width": 1, "color": cfg["card_border_off"]}},
        )

    badge_text = f"{len(raw_names)} 人" if (is_on and not players_hidden) else ("隐藏" if (is_on and players_hidden) else "离线")
    sec_head = row(
        mc_text("在线玩家", size=24, color=cfg["name"], shadow=cfg["shadow"]),
        pill(badge_text, bg=cfg["tag_type_bg"] if is_on else cfg["tag_off_bg"], color=cfg["tag_type_fg"] if is_on else cfg["tag_off_fg"]),
        b.divider(line={"width": 1, "color": cfg["card_border"]}),
        gap=10,
        align="center",
    )

    if not is_on:
        grid_node = b.stack(
            mc_text("服务器当前离线", size=16, color=cfg["addr"]),
            style={"padding": [28, 16], "align": "center", "background": cfg["card_bg"], "radius": 12, "border": {"width": 1, "color": cfg["card_border"]}},
        )
    elif players_hidden:
        grid_node = b.stack(
            mc_text(f"服务器隐藏了玩家列表（当前 {cur} 人在线）", size=16, color=cfg["sub"]),
            style={"padding": [28, 16], "align": "center", "background": cfg["card_bg"], "radius": 12, "border": {"width": 1, "color": cfg["card_border"]}},
        )
    elif not names:
        grid_node = b.stack(
            mc_text("当前还没有玩家在线", size=16, color=cfg["addr"]),
            style={"padding": [28, 16], "align": "center", "background": cfg["card_bg"], "radius": 12, "border": {"width": 1, "color": cfg["card_border"]}},
        )
    else:
        long_cnt = sum(1 for n in names if measure_px(n, 16) > 152)
        if len(names) <= 2:
            cols = 1
        elif len(names) <= 6 or long_cnt >= 3:
            cols = 2
        else:
            cols = 3
        chip_w = (692 - (cols - 1) * 10) / cols
        name_budget = max(80.0, chip_w - 24 - 28 - 10 - 6)
        chips = [
            row(
                b.image(player_avatar(p_name, 28, heads), alt="", fit="fill", style={"width": 28, "height": 28, "radius": 6, "shrink": 0}),
                mc_text(fit_text(p_name, 16, name_budget), size=16, color=cfg["name"], shadow=cfg["shadow"], grow=1, minWidth=0),
                gap=10,
                align="center",
                padding=[9, 12],
                background=cfg["chip_bg"],
                radius=10,
                border={"width": 1, "color": cfg["chip_border"]},
            )
            for p_name in names
        ]
        grid_node = b.grid(*chips, columns=cols, style={"gap": 10})

    more_note = (
        b.stack(mc_text(f"其余 {extra_players} 名玩家已省略", size=16, color=cfg["addr"]), style={"align": "center", "padding": [4, 0, 0, 0]})
        if extra_players > 0
        else None
    )

    body = col(motd_strip, col(sec_head, grid_node, more_note, gap=14), gap=18, padding=[4, 24, 26, 24])
    return b.document(
        col(hero, body, gap=0),
        title=f"{name} 在线玩家",
        locale="zh-CN",
        background=[b.color_layer(cfg["base"])],
    )


# --- Card 3: Playtime Leaderboard -------------------------------------------------------------------------------------


def _parse_minutes(dur: str) -> float:
    """Parse Chinese or English formatted playtime (e.g. ``40小时0分``, ``1h 30m``, ``2天3小时``, ``45秒``) into minutes."""
    s = str(dur or "")
    days = re.search(r"(\d+)\s*(?:天|d\b)", s, re.IGNORECASE)
    hours = re.search(r"(\d+)\s*(?:小时|时|h\b)", s, re.IGNORECASE)
    mins = re.search(r"(\d+)\s*(?:分钟|分|m\b)", s, re.IGNORECASE)
    secs = re.search(r"(\d+)\s*(?:秒|s\b)", s, re.IGNORECASE)
    total = (
        (int(days.group(1)) * 1440 if days else 0)
        + (int(hours.group(1)) * 60 if hours else 0)
        + (int(mins.group(1)) if mins else 0)
        + (int(secs.group(1)) / 60.0 if secs else 0.0)
    )
    return total


def leaderboard_document(
    info: dict,
    *,
    biome: str | None = None,
    now: datetime.datetime | None = None,
) -> PortableDocument:
    biome_key = _resolve_biome(biome, now)
    cfg = BIOMES[biome_key]
    data = _data(info)
    name = str(info.get("name") or "未知服务器").strip() or "未知服务器"
    address = str(info.get("address") or "")
    ver = fit_text(str(data.get("game_version") or ""), 16, 110) if data.get("game_version") else ""
    ms = int(data.get("latency") or 0)
    raw_names = [str(n) for n in (data.get("players") or [])]
    extra_rows = max(0, len(raw_names) - MAX_LEADERBOARD_ROWS)
    names = raw_names[:MAX_LEADERBOARD_ROWS]
    times = data.get("playtimes") or data.get("durations") or {}
    total_hist = int(data.get("online_players") or len(raw_names))

    hist_str = str(total_hist)
    right_w = max(measure_px(hist_str, 24), measure_px("历史玩家", 16))
    hero_mid_w = max(260.0, CARD_WIDTH - 52 - 68 - 16 - right_w - 20)

    full_title = f"{name}・在线时长排行"
    title_lines = wrap_lines(full_title, 24, hero_mid_w, max_lines=2)
    title_node = col(*[mc_text(ln, size=24, color=cfg["title"], shadow=cfg["shadow"]) for ln in title_lines], gap=6)

    tail_parts = [p for p in (ver, f"{ms}ms" if ms else "") if p]
    tail_str = "・".join(tail_parts)
    tail_w = measure_px(tail_str, 16) + (20 if tail_str else 0)
    addr_fit = fit_text(address, 16, max(110.0, hero_mid_w - tail_w)) if address else ""
    sub_parts = [p for p in (addr_fit, *tail_parts) if p]
    sub_nodes: list[Any] = []
    for i, part in enumerate(sub_parts):
        if i > 0:
            sub_nodes.append(mc_text("・", size=16, color=cfg["addr"]))
        sub_nodes.append(mc_text(part, size=16, color=cfg["sub"], shadow=cfg["shadow"]))

    hero = seamless_hero(
        biome_key,
        row(
            icon_box(info, cfg, 64),
            col(title_node, row(*sub_nodes, gap=4, align="center") if sub_nodes else None, gap=8, grow=1, minWidth=0),
            col(
                mc_text(hist_str, size=24, color=cfg["stat_players"], shadow=cfg["shadow"]),
                mc_text("历史玩家", size=16, color=cfg["stat_label"], shadow=cfg["shadow"]),
                gap=4,
                align="end",
                shrink=0,
            ),
            gap=16,
            align="center",
        ),
        width=CARD_WIDTH,
        height=230,
    )

    mins = [_parse_minutes(str(times.get(n, ""))) for n in names]
    max_m = max(mins) if mins and max(mins) > 0 else 1.0

    col_hdr = row(
        mc_text("排名", size=16, color=cfg["addr"], width=64),
        mc_text("玩家", size=16, color=cfg["addr"], width=210),
        mc_text("占比", size=16, color=cfg["addr"]),
        spacer(),
        mc_text("总在线时长", size=16, color=cfg["addr"]),
        gap=12,
        padding=[0, 15, 4, 15],
    )

    items = []
    for idx, (p_name, m) in enumerate(zip(names, mins), 1):
        dur = fit_text(str(times.get(p_name, "-")), 16, 128)
        ratio = (m / max_m) if max_m > 0 else 0.0
        if idx in (1, 2, 3):
            bg, bd, fg, bar_col = cfg[f"podium{idx}_bg"], cfg[f"podium{idx}_bd"], cfg[f"podium{idx}_fg"], cfg[f"podium{idx}_bar"]
            rank_node = row(
                b.image(rank_crown_icon(idx, 20), alt="", fit="fill", style={"width": 20, "height": 20, "shrink": 0}),
                mc_text(f"#{idx}", size=16, color=fg, shadow=cfg["shadow"]),
                gap=6,
                width=64,
                shrink=0,
                align="center",
            )
        else:
            bg, bd, fg, bar_col = (cfg["card_bg"] if idx % 2 == 0 else cfg["card_bg_alt"]), None, cfg["addr"], cfg["bar_fill"]
            rank_node = row(mc_text(f"{idx:02d}", size=16, color=fg), width=64, shrink=0, align="center", padding=[0, 0, 0, 6])

        st: dict[str, Any] = {"gap": 12, "align": "center", "padding": [10, 14], "background": bg, "radius": 10}
        if bd:
            st["border"] = {"width": 1, "color": bd}

        items.append(
            b.stack(
                rank_node,
                b.image(player_head_icon(p_name, 26), alt="", fit="fill", style={"width": 26, "height": 26, "radius": 6, "shrink": 0}),
                mc_text(fit_text(p_name, 16, 168), size=16, color=cfg["name"], shadow=cfg["shadow"], width=172, shrink=0),
                soft_bar(ratio, width=180, height=6, fill=bar_col, track=cfg["bar_track"]),
                spacer(),
                mc_text(dur, size=16, color=fg if idx == 1 else cfg["sub"], shadow=cfg["shadow"]),
                direction="row",
                style=st,
            )
        )

    if not items:
        items = [b.stack(mc_text("暂无在线记录", size=16, color=cfg["addr"]), style={"padding": [28, 16], "align": "center"})]

    more_note = (
        b.stack(mc_text(f"其余 {extra_rows} 名玩家已省略", size=16, color=cfg["addr"]), style={"align": "center", "padding": [4, 0, 0, 0]})
        if extra_rows > 0
        else None
    )

    body = col(
        col_hdr,
        b.divider(line={"width": 1, "color": cfg["card_border"]}),
        col(*items, gap=6),
        more_note,
        gap=10,
        padding=[4, 24, 26, 24],
    )
    return b.document(
        col(hero, body, gap=0),
        title=full_title,
        locale="zh-CN",
        background=[b.color_layer(cfg["base"])],
    )


# --- Async Render Entry Points ----------------------------------------------------------------------------------------


async def render(document: PortableDocument, *, label: str, width: int = CARD_WIDTH) -> bytes:
    return await render_png(document, theme=theme(), profile=profile(width), label=f"minecraft {label}")


async def draw_server_list(
    infos: Sequence[dict],
    group_name: str,
    *,
    biome: str | None = None,
    now: datetime.datetime | None = None,
) -> bytes:
    return await render(server_list_document(infos, group_name, biome=biome, now=now), label="server_list")


async def draw_server_players(
    info: dict,
    *,
    biome: str | None = None,
    now: datetime.datetime | None = None,
) -> bytes:
    data = _data(info)
    heads: dict[str, bytes] = {}
    if _online(info) and not data.get("players_hidden"):
        shown = [str(n) for n in (data.get("players") or [])][:MAX_PLAYER_CHIPS]
        uuids = data.get("player_uuids") if isinstance(data.get("player_uuids"), dict) else {}
        heads = await fetch_player_heads({n: uuids[n] for n in shown if n in uuids})
    return await render(players_document(info, biome=biome, now=now, heads=heads), label="players")


async def draw_player_leaderboard(
    info: dict,
    *,
    biome: str | None = None,
    now: datetime.datetime | None = None,
) -> bytes:
    return await render(leaderboard_document(info, biome=biome, now=now), label="leaderboard")
