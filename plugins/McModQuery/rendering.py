"""McModQuery Afterglow Frame 渲染器（方案 B：Minecraft 群系融合风）。

- 列表卡：昼夜自动切换 Minecraft 群系顶图（复用 assets/image/minecraft_plugin/biomes/）无缝融底 +
  清晰 HarmonyOS Sans SC 排版 + 彩色加载器标签 + MC 版本区间 + 下载量 + 来源标识。
- 详情卡：优先取模组自带画廊精选图无缝融底（无画廊图或拉图失败时回退昼夜群系顶图），
  包含中英双语一句话摘要、核心数据三栏、模组介绍区块、兼容矩阵、实机截图预览与项目地址。
"""

from __future__ import annotations

import asyncio
import datetime
import io
from functools import lru_cache
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw
from afterglow_frame import BrandTheme, PortableDocument
from afterglow_frame import builders as b

from otae_bot.infrastructure.http.client import fetch_many_resilient
from otae_bot.infrastructure.rendering.afterglow import data_uri, render_png

from .models import ModDetail, ModQueryResult, ModSummary

PROJECT_ROOT = Path(__file__).resolve().parents[2]
BIOME_ASSETS = PROJECT_ROOT / "assets/image/minecraft_plugin/biomes"

CARD_WIDTH = 740
PIXEL_RATIO = 2

LOADER_LABELS: dict[str, str] = {
    "fabric": "Fabric",
    "forge": "Forge",
    "neoforge": "NeoForge",
    "quilt": "Quilt",
    "liteloader": "LiteLoader",
    "rift": "Rift",
}

CATEGORY_ZH: dict[str, str] = {
    "adventure": "冒险",
    "cursed": "整活",
    "decoration": "装饰",
    "economy": "经济",
    "equipment": "装备",
    "food": "食物",
    "game-mechanics": "机制",
    "library": "前置库",
    "magic": "魔法",
    "management": "管理",
    "minigame": "小游戏",
    "mobs": "生物",
    "optimization": "优化",
    "social": "社交",
    "storage": "存储",
    "technology": "科技",
    "transportation": "交通",
    "utility": "实用",
    "worldgen": "世界生成",
    "world-generation": "世界生成",
    "world-biomes": "生物群系",
    "world-structures": "世界结构",
    "world-dimensions": "维度",
    "world-mobs": "生物",
    "world-ores-resources": "矿物资源",
    "adventure-rpg": "冒险 RPG",
    "armor-weapons-tools": "装备工具",
    "cosmetic": "装饰",
    "redstone": "红石",
    "server-utility": "服务端实用",
    "mc-miscellaneous": "综合",
    "technology-automation": "自动化",
    "technology-processing": "工业加工",
    "technology-energy": "能源",
    "technology-farming": "农业",
    "library-api": "前置库",
    "map-information": "地图信息",
    "magic-dimension": "魔法维度",
}

SIDE_ZH: dict[str, str] = {
    "required": "必需",
    "optional": "可选",
    "unsupported": "不支持",
    "unknown": "--",
}

_LOADERS_LIGHT = {
    "fabric": ("#f2e5cb", "#7d5210", "#deca9f"),
    "forge": ("#e4ebf0", "#2c4a66", "#c2d1de"),
    "neoforge": ("#f9e5d8", "#a84214", "#eac3aa"),
    "quilt": ("#eee4f7", "#6138b8", "#d3bfe8"),
    "liteloader": ("#e6eef5", "#35536e", "#c9d7e3"),
    "rift": ("#ece8f2", "#554475", "#d4cce0"),
}

_LOADERS_DARK = {
    "fabric": ("rgba(219, 179, 115, 0.16)", "#ebd09e", "rgba(219, 179, 115, 0.30)"),
    "forge": ("rgba(116, 162, 209, 0.16)", "#9cc4eb", "rgba(116, 162, 209, 0.30)"),
    "neoforge": ("rgba(232, 126, 74, 0.18)", "#f5a67d", "rgba(232, 126, 74, 0.32)"),
    "quilt": ("rgba(167, 139, 250, 0.16)", "#c7b3ff", "rgba(167, 139, 250, 0.30)"),
    "liteloader": ("rgba(140, 176, 210, 0.16)", "#accbe6", "rgba(140, 176, 210, 0.28)"),
    "rift": ("rgba(180, 162, 220, 0.16)", "#cec0f0", "rgba(180, 162, 220, 0.28)"),
}

BIOME_PALETTES: dict[str, dict[str, Any]] = {
    "cherry_morning": {
        "image": "cherry_morning.jpg",
        "base": "#f6eeef",
        "light": True,
        "card_bg": "#fdf8f9",
        "card_border": "#e8d6dc",
        "divider": "#f0e2e6",
        "icon_bg": "#f2e4e8",
        "icon_border": "#dfc7cf",
        "title": "#2e1f25",
        "sub": "#7a5f69",
        "body": "#453038",
        "muted": "#8c747d",
        "accent": "#287a3d",
        "accent_bg": "#e4f4e8",
        "accent_border": "#bfe3c8",
        "cf_bg": "#fceae1",
        "cf_fg": "#b54816",
        "cf_border": "#f2cab6",
        "pill_bg": "#f3e7ea",
        "pill_fg": "#664e57",
        "pill_border": "#e6d2d8",
        "hero_badge_bg": "rgba(253, 248, 249, 0.90)",
        "hero_badge_fg": "#287a3d",
        "hero_badge_border": "rgba(40, 122, 61, 0.32)",
        "loaders": _LOADERS_LIGHT,
    },
    "plains_afternoon": {
        "image": "plains_golden.jpg",
        "base": "#f2ead7",
        "light": True,
        "card_bg": "#fbf6ea",
        "card_border": "#dfd1b4",
        "divider": "#ece1ca",
        "icon_bg": "#f2e7cf",
        "icon_border": "#d6c49f",
        "title": "#261b10",
        "sub": "#6e5a44",
        "body": "#3d2f20",
        "muted": "#826e57",
        "accent": "#2d6e24",
        "accent_bg": "#e2f0dc",
        "accent_border": "#bfdcb3",
        "cf_bg": "#fce8dd",
        "cf_fg": "#b04414",
        "cf_border": "#efc5ae",
        "pill_bg": "#efe4cb",
        "pill_fg": "#55432f",
        "pill_border": "#dcd0b6",
        "hero_badge_bg": "rgba(251, 246, 234, 0.90)",
        "hero_badge_fg": "#28631f",
        "hero_badge_border": "rgba(72, 153, 59, 0.35)",
        "loaders": _LOADERS_LIGHT,
    },
    "lush_dusk": {
        "image": "lush_night.jpg",
        "base": "#121b19",
        "light": False,
        "card_bg": "#192623",
        "card_border": "rgba(160, 224, 200, 0.14)",
        "divider": "rgba(160, 224, 200, 0.10)",
        "icon_bg": "#1e2e2a",
        "icon_border": "rgba(190, 238, 222, 0.18)",
        "title": "#f2faf7",
        "sub": "#9bb5ad",
        "body": "#dcece6",
        "muted": "#7d9990",
        "accent": "#6be892",
        "accent_bg": "rgba(107, 232, 146, 0.14)",
        "accent_border": "rgba(107, 232, 146, 0.30)",
        "cf_bg": "rgba(240, 128, 68, 0.16)",
        "cf_fg": "#f7a474",
        "cf_border": "rgba(240, 128, 68, 0.32)",
        "pill_bg": "rgba(210, 248, 235, 0.07)",
        "pill_fg": "#bed6ce",
        "pill_border": "rgba(160, 224, 200, 0.13)",
        "hero_badge_bg": "rgba(18, 27, 25, 0.80)",
        "hero_badge_fg": "#7af09e",
        "hero_badge_border": "rgba(107, 232, 146, 0.35)",
        "loaders": _LOADERS_DARK,
    },
    "aurora_night": {
        "image": "aurora_night.jpg",
        "base": "#111822",
        "light": False,
        "card_bg": "#182230",
        "card_border": "rgba(148, 210, 235, 0.14)",
        "divider": "rgba(148, 210, 235, 0.10)",
        "icon_bg": "#1e2a3b",
        "icon_border": "rgba(180, 225, 255, 0.20)",
        "title": "#f0f7ff",
        "sub": "#9bb3ca",
        "body": "#dbe8f5",
        "muted": "#7e97b0",
        "accent": "#64e8d8",
        "accent_bg": "rgba(100, 232, 216, 0.14)",
        "accent_border": "rgba(100, 232, 216, 0.30)",
        "cf_bg": "rgba(240, 128, 68, 0.16)",
        "cf_fg": "#f7a474",
        "cf_border": "rgba(240, 128, 68, 0.32)",
        "pill_bg": "rgba(205, 230, 255, 0.07)",
        "pill_fg": "#bdd2e6",
        "pill_border": "rgba(180, 215, 245, 0.14)",
        "hero_badge_bg": "rgba(17, 24, 34, 0.78)",
        "hero_badge_fg": "#7cf2e4",
        "hero_badge_border": "rgba(100, 232, 216, 0.35)",
        "loaders": _LOADERS_DARK,
    },
}


def select_biome(now: datetime.datetime | None = None) -> str:
    current = now if now is not None else datetime.datetime.now()
    hour = current.hour
    if 6 <= hour < 12:
        return "cherry_morning"
    if 12 <= hour < 17:
        return "plains_afternoon"
    if 17 <= hour < 21:
        return "lush_dusk"
    return "aurora_night" if hour % 2 == 0 else "lush_dusk"


@lru_cache(maxsize=1)
def _theme() -> BrandTheme:
    return BrandTheme.model_validate(
        {
            "version": 1,
            "id": "mcmod-biome",
            "tokens": {
                "colors": {
                    "background": "#f2ead7",
                    "surface": "#fbf6ea",
                    "surfaceMuted": "#efe4cb",
                    "text": "#261b10",
                    "textMuted": "#6e5a44",
                    "border": "#dfd1b4",
                    "primary": "#2d6e24",
                    "label": "#efe4cb",
                    "onLabel": "#261b10",
                    "info": "#2c4a66",
                    "success": "#2d6e24",
                    "warning": "#b5690e",
                    "danger": "#ba3840",
                },
                "spaces": {"none": 0, "xs": 4, "sm": 8, "md": 16, "lg": 24, "xl": 32},
                "radii": {"none": 0, "xs": 4, "sm": 8, "md": 12, "lg": 16, "xl": 20, "full": 999},
                "shadows": {"none": "none", "sm": "none", "md": "none", "lg": "none"},
                "fonts": {
                    "families": {
                        "body": "HarmonyOS Sans SC",
                        "heading": "HarmonyOS Sans SC",
                        "number": "HarmonyOS Sans SC",
                        "mono": "HarmonyOS Sans SC",
                        "code": "HarmonyOS Sans SC",
                    },
                    "sizes": {"xs": 12, "sm": 14, "md": 16, "lg": 20, "xl": 28},
                    "weights": {"normal": 400, "medium": 500, "bold": 700},
                    "lineHeights": {"tight": 1.15, "normal": 1.4, "loose": 1.6},
                },
            },
        }
    )


def _profile(width: int = CARD_WIDTH) -> dict[str, Any]:
    return {
        "id": "mcmod-biome",
        "logicalWidth": width,
        "maxWidth": width,
        "contentPadding": 0,
        "typographyScale": 1,
        "spacingScale": 1,
        "pixelRatio": PIXEL_RATIO,
    }


def fmt_downloads_short(n: int) -> str:
    if n <= 0:
        return "--"
    if n >= 100_000_000:
        return f"{n / 100_000_000:.2f} 亿"
    if n >= 10_000:
        return f"{round(n / 10_000):,} 万"
    return f"{n:,}"


def extract_release_versions(versions: tuple[str, ...] | list[str]) -> list[str]:
    """抽取正式游戏版本并按版本号从新到旧去重排序（无正式版时回退原列表）。"""
    releases = [v.strip() for v in versions if v and all(part.isdigit() for part in v.strip().split("."))]
    chosen = list(dict.fromkeys(releases)) if releases else list(dict.fromkeys(v.strip() for v in versions if v.strip()))

    def _ver_key(ver: str) -> tuple[int, ...]:
        nums = [int(p) for p in ver.split(".") if p.isdigit()]
        return tuple(nums) if nums else (0,)

    chosen.sort(key=_ver_key, reverse=True)
    return chosen


def fmt_versions_compact(versions: tuple[str, ...] | list[str], *, max_show: int = 5) -> list[str]:
    """列表卡/文字摘要用：绝不写跨版本区间，<=max_show 全列，超出列最新并标注总数。"""
    ordered = extract_release_versions(versions)
    if not ordered:
        return []
    if len(ordered) <= max_show:
        return ordered
    return [*ordered[: max_show - 1], f"等 {len(ordered)} 版"]


def fmt_license(lic_id: str) -> str:
    s = lic_id.strip()
    if not s:
        return ""
    if s.startswith("LicenseRef-"):
        return s[len("LicenseRef-") :].replace("-", " ")
    return s


@lru_cache(maxsize=8)
def _fallback_icon_uri(light: bool, size: int = 68) -> str:
    px = size * PIXEL_RATIO
    bg = (232, 221, 198, 255) if light else (32, 46, 62, 255)
    top = (104, 178, 76, 255)
    side = (138, 102, 70, 255)
    img = Image.new("RGBA", (px, px), bg)
    draw = ImageDraw.Draw(img)
    pad = px // 5
    mid = pad + (px - 2 * pad) // 3
    draw.rectangle([pad, pad, px - pad, mid], fill=top)
    draw.rectangle([pad, mid, px - pad, px - pad], fill=side)
    buf = io.BytesIO()
    img.save(buf, "PNG", optimize=True)
    return data_uri(buf.getvalue(), "image/png")


def _encode_icon(raw: bytes | None, *, size: int, light: bool) -> str:
    if raw:
        try:
            with Image.open(io.BytesIO(raw)) as src:
                img = src.convert("RGBA").resize((size * PIXEL_RATIO, size * PIXEL_RATIO), Image.Resampling.LANCZOS)
                buf = io.BytesIO()
                img.save(buf, "PNG", optimize=True)
                return data_uri(buf.getvalue(), "image/png")
        except (OSError, ValueError):
            pass
    return _fallback_icon_uri(light, size)


def _fade_backdrop(raw: bytes, base_hex: str, light: bool, *, width: int = CARD_WIDTH, height: int = 232) -> str:
    pw, ph = width * PIXEL_RATIO, height * PIXEL_RATIO
    with Image.open(io.BytesIO(raw)) as src_im:
        src = src_im.convert("RGB")
        src_ar, dst_ar = src.width / src.height, pw / ph
        if src_ar > dst_ar:
            crop_w = int(src.height * dst_ar)
            x0 = (src.width - crop_w) // 2
            cropped = src.crop((x0, 0, x0 + crop_w, src.height))
        else:
            crop_h = int(src.width / dst_ar)
            y0 = int((src.height - crop_h) * 0.35)
            cropped = src.crop((0, y0, src.width, y0 + crop_h))
        img = cropped.resize((pw, ph), Image.Resampling.LANCZOS).convert("RGBA")

    v = base_hex.lstrip("#")
    tr, tg, tb = int(v[0:2], 16), int(v[2:4], 16), int(v[4:6], 16)
    overlay = Image.new("RGBA", (pw, ph), (tr, tg, tb, 0))
    draw = ImageDraw.Draw(overlay)
    for y in range(ph):
        t = y / (ph - 1)
        if light:
            if t < 0.26:
                alpha = 0.05 + 0.08 * (t / 0.26)
            else:
                u = (t - 0.26) / 0.74
                alpha = 0.13 + 0.87 * min(1.0, u * 1.28)
        else:
            if t < 0.22:
                alpha = 0.08
            else:
                u = (t - 0.22) / 0.78
                alpha = 0.08 + 0.92 * min(1.0, (u * 1.18) ** 1.35)
        a = int(round(max(0.0, min(1.0, alpha)) * 255))
        draw.line([(0, y), (pw - 1, y)], fill=(tr, tg, tb, a))
    out = Image.alpha_composite(img, overlay).convert("RGB")
    buf = io.BytesIO()
    out.save(buf, "JPEG", quality=92, optimize=True)
    return data_uri(buf.getvalue(), "image/jpeg")


@lru_cache(maxsize=8)
def _biome_backdrop_uri(biome_key: str, height: int) -> str:
    pal = BIOME_PALETTES[biome_key]
    path = BIOME_ASSETS / pal["image"]
    if path.is_file():
        return _fade_backdrop(path.read_bytes(), pal["base"], pal["light"], width=CARD_WIDTH, height=height)
    # 极端兜底：纯色底
    img = Image.new("RGB", (CARD_WIDTH, height), pal["base"])
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=85)
    return data_uri(buf.getvalue(), "image/jpeg")


def _encode_thumb(raw: bytes, w: int, h: int) -> str | None:
    try:
        pw, ph = w * PIXEL_RATIO, h * PIXEL_RATIO
        with Image.open(io.BytesIO(raw)) as src_im:
            src = src_im.convert("RGB")
            src_ar, dst_ar = src.width / src.height, pw / ph
            if src_ar > dst_ar:
                crop_w = int(src.height * dst_ar)
                x0 = (src.width - crop_w) // 2
                cropped = src.crop((x0, 0, x0 + crop_w, src.height))
            else:
                crop_h = int(src.width / dst_ar)
                y0 = (src.height - crop_h) // 2
                cropped = src.crop((0, y0, src.width, y0 + crop_h))
            out = cropped.resize((pw, ph), Image.Resampling.LANCZOS)
        buf = io.BytesIO()
        out.save(buf, "JPEG", quality=90, optimize=True)
        return data_uri(buf.getvalue(), "image/jpeg")
    except (OSError, ValueError):
        return None


def _row(*children: Any, gap: float = 0, align: str = "center", **style: Any):
    return b.stack(*children, direction="row", style={"gap": gap, "align": align, **style})


def _col(*children: Any, gap: float = 0, **style: Any):
    return b.stack(*children, style={"gap": gap, **style})


def _spacer():
    return b.stack(style={"grow": 1, "gap": 0})


def _pill(
    text: str,
    *,
    bg: str,
    fg: str,
    border: str | None = None,
    font_size: int = 12,
    weight: int = 500,
    px: int = 9,
    py: int = 3,
):
    st: dict[str, Any] = {"background": bg, "radius": 6, "padding": [py, px], "shrink": 0}
    if border:
        st["border"] = {"width": 1, "color": border}
    return b.stack(
        b.text(text, style={"font_size": font_size, "font_weight": weight, "color": fg, "line_height": 1.1, "wrap": False}),
        style=st,
    )


def _source_pill(source: str, pal: dict[str, Any], *, hero: bool = False):
    if source == "CurseForge":
        return _pill(
            "CurseForge",
            bg=pal["hero_badge_bg"] if hero else pal["cf_bg"],
            fg=pal["cf_fg"],
            border=pal["cf_border"],
            font_size=12 if hero else 11,
            weight=700,
            px=10 if hero else 8,
            py=3,
        )
    return _pill(
        "Modrinth",
        bg=pal["hero_badge_bg"] if hero else pal["accent_bg"],
        fg=pal["hero_badge_fg"] if hero else pal["accent"],
        border=pal["hero_badge_border"] if hero else None,
        font_size=12 if hero else 11,
        weight=700,
        px=10 if hero else 8,
        py=3,
    )


def build_list_document(
    result: ModQueryResult,
    *,
    icons: dict[str, str],
    biome_key: str,
) -> PortableDocument:
    pal = BIOME_PALETTES[biome_key]
    hero_bg = _biome_backdrop_uri(biome_key, 184)

    title_nodes: list[Any] = [
        b.text(result.query, style={"font_size": 28, "font_weight": 700, "color": pal["title"], "line_height": 1.1})
    ]
    if result.resolved_query and result.resolved_query.lower() != result.query.lower():
        title_nodes.append(
            _pill(
                result.resolved_query,
                bg=pal["hero_badge_bg"],
                fg=pal["hero_badge_fg"],
                border=pal["hero_badge_border"],
                font_size=13,
                weight=700,
                px=10,
                py=3,
            )
        )

    hero = b.stack(
        b.stack(style={"height": 64}),
        _row(
            _col(
                _row(*title_nodes, gap=10, align="center"),
                b.text("Minecraft 模组搜索", style={"font_size": 13, "font_weight": 500, "color": pal["sub"], "line_height": 1.2}),
                gap=6,
            ),
            _spacer(),
            _col(
                b.text(str(len(result.items)), style={"font_size": 26, "font_weight": 700, "color": pal["accent"], "line_height": 1.0, "tabular_numbers": True}),
                b.text("条结果", style={"font_size": 12, "font_weight": 500, "color": pal["sub"], "line_height": 1.1}),
                gap=3,
                align="end",
                shrink=0,
            ),
            align="end",
        ),
        style={"gap": 8, "padding": [18, 24, 16, 24]},
        background=[b.image_layer(hero_bg, fit="cover", focus={"x": 0.5, "y": 0.5})],
    )

    cards = []
    for mod in result.items:
        icon_src = icons.get(mod.icon_url) or _fallback_icon_uri(pal["light"], 68)
        icon_node = b.stack(
            b.image(icon_src, alt=mod.title, fit="cover", style={"width": 68, "height": 68, "radius": 10}),
            style={
                "padding": 2,
                "background": pal["icon_bg"],
                "border": {"width": 1, "color": pal["icon_border"]},
                "radius": 12,
                "shrink": 0,
            },
        )

        name_nodes = []
        if mod.zh_name and mod.zh_name.lower() != mod.title.lower():
            name_nodes.append(
                b.text(mod.zh_name, style={"font_size": 19, "font_weight": 700, "color": pal["title"], "line_height": 1.2, "wrap": False})
            )
            name_nodes.append(
                b.text(mod.title, style={"font_size": 13, "font_weight": 500, "color": pal["sub"], "line_height": 1.2, "wrap": False})
            )
        else:
            name_nodes.append(
                b.text(mod.title, style={"font_size": 19, "font_weight": 700, "color": pal["title"], "line_height": 1.2, "wrap": False})
            )

        dl_node = _row(
            b.text("↓", style={"font_size": 13, "font_weight": 700, "color": pal["accent"], "line_height": 1.1}),
            b.text(
                fmt_downloads_short(mod.downloads),
                style={"font_size": 13, "font_weight": 700, "color": pal["title"], "line_height": 1.1, "tabular_numbers": True, "wrap": False},
            ),
            gap=4,
            align="center",
            shrink=0,
        )

        top_line = _row(_row(*name_nodes, gap=8, align="baseline", grow=1), dl_node, gap=12, align="center")
        summary_text = mod.zh_description or mod.description

        tag_nodes = []
        for ld in mod.loaders[:4]:
            if ld in LOADER_LABELS:
                bg, fg, bd = pal["loaders"].get(ld, (pal["pill_bg"], pal["pill_fg"], pal["pill_border"]))
                tag_nodes.append(_pill(LOADER_LABELS[ld], bg=bg, fg=fg, border=bd))
        ver_tags = fmt_versions_compact(mod.game_versions, max_show=4)
        for v_idx, v_text in enumerate(ver_tags):
            is_more = v_text.startswith("等 ")
            tag_nodes.append(
                _pill(
                    v_text,
                    bg=pal["pill_bg"],
                    fg=pal["muted"] if is_more else pal["pill_fg"],
                    border=pal["pill_border"],
                    weight=500 if v_idx == 0 and not is_more else 400,
                )
            )

        bottom_line = _row(
            b.stack(*tag_nodes, direction="row", wrap=True, style={"gap": 6, "align": "center", "grow": 1}),
            _source_pill(mod.source, pal),
            gap=8,
            align="center",
        )

        body_children: list[Any] = [top_line]
        if summary_text:
            body_children.append(
                b.text(summary_text, max_lines=2, style={"font_size": 14, "font_weight": 400, "color": pal["body"], "line_height": 1.45})
            )
        body_children.append(bottom_line)

        cards.append(
            b.stack(
                icon_node,
                _col(*body_children, gap=9, grow=1),
                direction="row",
                style={
                    "gap": 14,
                    "align": "center",
                    "background": pal["card_bg"],
                    "border": {"width": 1, "color": pal["card_border"]},
                    "radius": 14,
                    "padding": [16, 18],
                },
            )
        )

    sources = sorted({m.source for m in result.items})
    footer_left = "数据来源：" + " / ".join(sources)
    if result.used_mcim_translation:
        footer_left += " · 中文摘要：MCIM"
    footer = _row(
        b.text(footer_left, style={"font_size": 12, "color": pal["muted"]}),
        _spacer(),
        b.text("用法：/mod <模组名> [数量]", style={"font_size": 12, "color": pal["muted"]}),
        padding=[4, 24, 18, 24],
    )

    root = _col(hero, _col(*cards, gap=12, padding=[4, 24, 10, 24]), footer, gap=0, background=pal["base"])
    return b.document(root, title=f"模组搜索：{result.query}")


def build_detail_document(
    detail: ModDetail,
    *,
    icon_uri_str: str,
    backdrop_uri: str,
    gallery_thumb_uris: list[str],
    biome_key: str,
) -> PortableDocument:
    pal = BIOME_PALETTES[biome_key]

    hero_top = _row(_spacer(), _source_pill(detail.source, pal, hero=True), align="center")
    icon_node = b.stack(
        b.image(icon_uri_str, alt=detail.title, fit="cover", style={"width": 78, "height": 78, "radius": 13}),
        style={
            "padding": 3,
            "background": pal["icon_bg"],
            "border": {"width": 1, "color": pal["icon_border"]},
            "radius": 15,
            "shrink": 0,
        },
    )

    show_sub_en = bool(detail.zh_name and detail.zh_name.lower() != detail.title.lower())
    title_block = _col(
        b.text(detail.zh_name if show_sub_en else detail.title, style={"font_size": 26, "font_weight": 700, "color": pal["title"], "line_height": 1.2}),
        b.text(detail.title, style={"font_size": 14, "font_weight": 500, "color": pal["sub"], "line_height": 1.2}) if show_sub_en else None,
        gap=4,
        grow=1,
    )

    hero = b.stack(
        hero_top,
        b.stack(style={"height": 76}),
        _row(icon_node, title_block, gap=16, align="end"),
        style={"gap": 10, "padding": [18, 24, 14, 24]},
        background=[b.image_layer(backdrop_uri, fit="cover", focus={"x": 0.5, "y": 0.5})],
    )

    sections: list[Any] = []

    # 1. 中英双语一句话摘要
    tag_children: list[Any] = []
    if detail.zh_description:
        tag_children.append(b.text(detail.zh_description, style={"font_size": 16, "font_weight": 700, "color": pal["title"], "line_height": 1.45}))
        if detail.description:
            tag_children.append(b.text(detail.description, style={"font_size": 13, "font_weight": 400, "color": pal["sub"], "line_height": 1.4}))
    elif detail.description:
        tag_children.append(b.text(detail.description, style={"font_size": 15, "font_weight": 500, "color": pal["title"], "line_height": 1.45}))
    if tag_children:
        sections.append(
            _col(
                *tag_children,
                gap=5,
                background=pal["card_bg"],
                border={"width": 1, "color": pal["card_border"]},
                radius=14,
                padding=[14, 18],
            )
        )

    # 2. 核心数据栏
    def stat_box(label: str, value: str, color: str):
        return _col(
            b.text(label, style={"font_size": 12, "font_weight": 500, "color": pal["sub"], "line_height": 1.2}),
            b.text(value, style={"font_size": 20, "font_weight": 700, "color": color, "line_height": 1.2, "tabular_numbers": True}),
            gap=5,
            grow=1,
            background=pal["card_bg"],
            border={"width": 1, "color": pal["card_border"]},
            radius=12,
            padding=[13, 16],
        )

    stat_nodes = [stat_box("累计下载", f"{detail.downloads:,}" if detail.downloads > 0 else "--", pal["accent"])]
    if detail.followers is not None:
        stat_nodes.append(stat_box("关注人数", f"{detail.followers:,}", pal["title"]))
    stat_nodes.append(stat_box("最近更新", detail.updated_date or "--", pal["title"]))
    sections.append(_row(*stat_nodes, gap=12))

    # 3. 模组介绍区块
    if detail.intro.lead or detail.intro.bullets:
        intro_children: list[Any] = [
            _row(
                b.text("模组介绍", style={"font_size": 14, "font_weight": 700, "color": pal["title"]}),
                _spacer(),
                b.text(detail.intro.source_label, style={"font_size": 11, "color": pal["muted"]}) if detail.intro.source_label else None,
                align="center",
            ),
            b.stack(style={"height": 1, "background": pal["divider"]}),
        ]
        if detail.intro.lead:
            intro_children.append(
                b.text(detail.intro.lead, style={"font_size": 14, "font_weight": 400, "color": pal["body"], "line_height": 1.55})
            )
        if detail.intro.bullets:
            bullet_nodes = []
            for label, text in detail.intro.bullets:
                line = f"{label}：{text}" if label else text
                bullet_nodes.append(
                    _row(
                        b.stack(style={"width": 5, "height": 5, "radius": 999, "background": pal["accent"], "margin": [7, 0, 0, 0], "shrink": 0}),
                        b.text(line, style={"font_size": 13, "font_weight": 400, "color": pal["body"], "line_height": 1.5, "grow": 1}),
                        gap=9,
                        align="start",
                    )
                )
            intro_children.append(_col(*bullet_nodes, gap=6))
        sections.append(
            _col(
                *intro_children,
                gap=10,
                background=pal["card_bg"],
                border={"width": 1, "color": pal["card_border"]},
                radius=14,
                padding=[15, 18],
            )
        )

    # 4. 兼容与环境矩阵
    def info_row(label: str, *nodes: Any, wrap_nodes: bool = False):
        content = (
            b.stack(*nodes, direction="row", wrap=True, style={"gap": 6, "align": "center", "grow": 1})
            if wrap_nodes
            else _row(*nodes, gap=6, align="center", grow=1)
        )
        return _row(
            b.text(
                label,
                style={
                    "width": 78,
                    "font_size": 13,
                    "font_weight": 700,
                    "color": pal["sub"],
                    "shrink": 0,
                    "padding": [4, 0, 0, 0] if wrap_nodes else 0,
                },
            ),
            content,
            gap=10,
            align="start" if wrap_nodes else "center",
        )

    meta_rows: list[Any] = []
    loader_pills = [
        _pill(
            LOADER_LABELS[ld],
            bg=pal["loaders"].get(ld, (pal["pill_bg"], pal["pill_fg"], pal["pill_border"]))[0],
            fg=pal["loaders"].get(ld, (pal["pill_bg"], pal["pill_fg"], pal["pill_border"]))[1],
            border=pal["loaders"].get(ld, (pal["pill_bg"], pal["pill_fg"], pal["pill_border"]))[2],
            font_size=13,
            px=10,
            py=4,
        )
        for ld in detail.loaders
        if ld in LOADER_LABELS
    ]
    if loader_pills:
        meta_rows.append(info_row("加载器", *loader_pills, wrap_nodes=True))

    all_versions = extract_release_versions(detail.game_versions)
    if all_versions:
        ver_pills = [
            _pill(
                v,
                bg=pal["accent_bg"] if idx == 0 else pal["pill_bg"],
                fg=pal["accent"] if idx == 0 else pal["pill_fg"],
                border=pal["accent_border"] if idx == 0 else pal["pill_border"],
                font_size=12,
                weight=700 if idx == 0 else 500,
                px=9,
                py=3,
            )
            for idx, v in enumerate(all_versions)
        ]
        meta_rows.append(info_row("游戏版本", *ver_pills, wrap_nodes=True))

    env_pills: list[Any] = []
    if detail.client_side != "unknown":
        env_pills.append(_pill(f"客户端：{SIDE_ZH.get(detail.client_side, '--')}", bg=pal["pill_bg"], fg=pal["pill_fg"], border=pal["pill_border"], font_size=12, px=10, py=3))
    if detail.server_side != "unknown":
        env_pills.append(_pill(f"服务端：{SIDE_ZH.get(detail.server_side, '--')}", bg=pal["pill_bg"], fg=pal["pill_fg"], border=pal["pill_border"], font_size=12, px=10, py=3))
    lic_text = fmt_license(detail.license_id)
    if lic_text:
        env_pills.append(_pill(f"许可：{lic_text}", bg=pal["pill_bg"], fg=pal["pill_fg"], border=pal["pill_border"], font_size=12, px=10, py=3))
    if env_pills:
        meta_rows.append(info_row("运行环境", *env_pills))

    slug_low = detail.slug.lower()
    cats_zh = [
        CATEGORY_ZH.get(c.lower(), c)
        for c in detail.categories[:6]
        if c.lower() not in LOADER_LABELS and c.lower() not in slug_low
    ]
    cats_zh = list(dict.fromkeys(cats_zh))[:4]
    if cats_zh:
        cat_pills = [_pill(c, bg=pal["pill_bg"], fg=pal["pill_fg"], border=pal["pill_border"], font_size=12, px=10, py=3) for c in cats_zh]
        meta_rows.append(info_row("模组分类", *cat_pills))

    if meta_rows:
        spaced_rows: list[Any] = []
        for idx, r_node in enumerate(meta_rows):
            if idx > 0:
                spaced_rows.append(b.stack(style={"height": 1, "background": pal["divider"]}))
            spaced_rows.append(r_node)
        sections.append(
            _col(
                *spaced_rows,
                gap=11,
                background=pal["card_bg"],
                border={"width": 1, "color": pal["card_border"]},
                radius=14,
                padding=[15, 18],
            )
        )

    # 5. 模组截图预览（有额外截图时展示）
    if gallery_thumb_uris:
        thumb_w = 322 if len(gallery_thumb_uris) >= 2 else 656
        thumb_h = 176 if len(gallery_thumb_uris) >= 2 else 260
        thumbs = [
            b.stack(
                b.image(uri, alt="", fit="cover", style={"width": thumb_w, "height": thumb_h, "radius": 10}),
                style={"border": {"width": 1, "color": pal["card_border"]}, "radius": 10, "shrink": 0},
            )
            for uri in gallery_thumb_uris[:2]
        ]
        count_label = f"共 {detail.gallery_total} 张" if detail.gallery_total > len(thumbs) else ""
        sections.append(
            _col(
                _row(
                    b.text("模组截图", style={"font_size": 13, "font_weight": 700, "color": pal["sub"]}),
                    _spacer(),
                    b.text(count_label, style={"font_size": 12, "color": pal["muted"]}) if count_label else None,
                ),
                _row(*thumbs, gap=12, align="center"),
                gap=10,
                background=pal["card_bg"],
                border={"width": 1, "color": pal["card_border"]},
                radius=14,
                padding=[14, 18],
            )
        )

    # 6. 项目地址条
    src_note = f"{detail.source} · MCIM" if detail.zh_description else detail.source
    sections.append(
        _row(
            b.text("项目地址", style={"font_size": 12, "font_weight": 700, "color": pal["sub"], "shrink": 0}),
            b.text(detail.project_url or "--", style={"font_size": 13, "font_weight": 500, "color": pal["accent"], "grow": 1}),
            b.text(src_note, style={"font_size": 11, "color": pal["muted"], "shrink": 0}),
            gap=10,
            align="center",
            background=pal["card_bg"],
            border={"width": 1, "color": pal["card_border"]},
            radius=12,
            padding=[12, 16],
        )
    )

    root = _col(hero, _col(*sections, gap=12, padding=[4, 24, 20, 24]), gap=0, background=pal["base"])
    return b.document(root, title=f"模组详情：{detail.title}")


async def _fetch_remote_images(urls: list[str]) -> dict[str, bytes]:
    clean_urls = [u for u in dict.fromkeys(urls) if u.startswith(("https://", "http://"))]
    if not clean_urls:
        return {}
    resources, _errors = await fetch_many_resilient(
        clean_urls,
        namespace="mcmod-assets",
        timeout_seconds=4.0,
        ttl_seconds=3600.0,
        budget_seconds=5.0,
        log_prefix="[mcmod-assets]",
    )
    out: dict[str, bytes] = {}
    for url, res in resources.items():
        if res is not None and res.content:
            out[url] = res.content
    return out


async def render_mod_query_card(
    result: ModQueryResult,
    *,
    biome: str | None = None,
    now: datetime.datetime | None = None,
) -> bytes:
    """拉取所需图标/画廊图并经 Afterglow render-server 输出 2x PNG 字节。"""
    biome_key = biome if biome in BIOME_PALETTES else select_biome(now)
    pal = BIOME_PALETTES[biome_key]

    if result.detail is not None:
        detail = result.detail
        urls = [u for u in (detail.icon_url, detail.featured_image_url, *detail.gallery_urls[:2]) if u]
        fetched = await _fetch_remote_images(urls)

        def _prepare_detail_assets() -> tuple[str, str, list[str]]:
            icon_u = _encode_icon(fetched.get(detail.icon_url), size=78, light=pal["light"])
            feat_raw = fetched.get(detail.featured_image_url)
            if feat_raw:
                try:
                    bg_u = _fade_backdrop(feat_raw, pal["base"], pal["light"], width=CARD_WIDTH, height=238)
                except (OSError, ValueError):
                    bg_u = _biome_backdrop_uri(biome_key, 238)
            else:
                bg_u = _biome_backdrop_uri(biome_key, 238)

            thumb_uris: list[str] = []
            raw_thumbs = [fetched[u] for u in detail.gallery_urls[:2] if u in fetched]
            tw = 322 if len(raw_thumbs) >= 2 else 656
            th = 176 if len(raw_thumbs) >= 2 else 260
            for raw in raw_thumbs:
                enc = _encode_thumb(raw, tw, th)
                if enc:
                    thumb_uris.append(enc)
            return icon_u, bg_u, thumb_uris

        icon_u, bg_u, thumb_uris = await asyncio.to_thread(_prepare_detail_assets)
        doc = build_detail_document(
            detail,
            icon_uri_str=icon_u,
            backdrop_uri=bg_u,
            gallery_thumb_uris=thumb_uris,
            biome_key=biome_key,
        )
        return await render_png(doc, theme=_theme(), profile=_profile(), label=f"mcmod-detail {detail.slug}")

    urls = [m.icon_url for m in result.items if m.icon_url]
    fetched = await _fetch_remote_images(urls)

    def _prepare_list_icons() -> dict[str, str]:
        return {u: _encode_icon(raw, size=68, light=pal["light"]) for u, raw in fetched.items()}

    icons = await asyncio.to_thread(_prepare_list_icons)
    doc = build_list_document(result, icons=icons, biome_key=biome_key)
    return await render_png(doc, theme=_theme(), profile=_profile(), label=f"mcmod-list {result.query}")


def format_result_text(result: ModQueryResult) -> str:
    """出图服务不可用时的简洁纯文本降级回复。"""
    if result.detail is not None:
        d = result.detail
        title = f"{d.zh_name}（{d.title}）" if d.zh_name and d.zh_name.lower() != d.title.lower() else d.title
        lines = [f"{title} [{d.source}]"]
        if d.zh_description:
            lines.append(d.zh_description)
        elif d.description:
            lines.append(d.description)
        loaders = " / ".join(LOADER_LABELS[x] for x in d.loaders if x in LOADER_LABELS)
        ver = " / ".join(extract_release_versions(d.game_versions))
        meta_parts = [p for p in (loaders, ver, f"下载 {fmt_downloads_short(d.downloads)}" if d.downloads else "") if p]
        if meta_parts:
            lines.append(" · ".join(meta_parts))
        if d.intro.lead:
            lines.append(d.intro.lead)
        if d.project_url:
            lines.append(d.project_url)
        return "\n".join(lines)

    if not result.items:
        return "未找到相关模组，建议换用英文原名或常见简称重试。"

    lines = [f"「{result.query}」相关模组（共 {len(result.items)} 项）："]
    for idx, m in enumerate(result.items, 1):
        name = f"{m.zh_name}（{m.title}）" if m.zh_name and m.zh_name.lower() != m.title.lower() else m.title
        summary = m.zh_description or m.description
        ver = " / ".join(fmt_versions_compact(m.game_versions, max_show=4))
        loaders = "/".join(LOADER_LABELS[x] for x in m.loaders[:3] if x in LOADER_LABELS)
        tail = " · ".join(p for p in (loaders, ver, fmt_downloads_short(m.downloads)) if p)
        lines.append(f"{idx}. {name} [{m.source}]")
        if summary:
            lines.append(f"   {summary}")
        if tail:
            lines.append(f"   {tail}")
        if m.project_url:
            lines.append(f"   {m.project_url}")
    return "\n".join(lines)
