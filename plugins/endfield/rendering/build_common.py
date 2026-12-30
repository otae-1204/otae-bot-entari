"""练度卡共用的卡头、评级和图标。"""

from __future__ import annotations

from afterglow_frame import builders as b

from otae_bot.infrastructure.rendering.afterglow import local_src

from ..cold_start import REMOTE_ASSET_NAMESPACE, note_remote_assets
from ..paths import UI_DIR
from . import shell as ef
from .account_detail import RARITY_COLORS, contain_src, cover_src
from .cards import _prepare_assets
from .loadout import divider, pill, pill_label, pill_value

WIDTH = 1600
GOLD = "#b87900"


async def load_images(urls):
    unique = list(dict.fromkeys(u for u in urls if u))
    await note_remote_assets(unique, namespace=REMOTE_ASSET_NAMESPACE)
    return (await _prepare_assets(unique, inline=True)).contents


def picture(art, url, size, *, cover=True):
    if data := art.get(url):
        try:
            return (cover_src if cover else contain_src)(data, size, ef.PIXEL_RATIO)
        except (OSError, ValueError):
            pass
    return None


def avatar(art, url, name, size=46, *, cover=True, color="fill", background="panel", rarity=0):
    inner = size - 4 if rarity else size
    src = picture(art, url, inner, cover=cover)
    line = {"bottom": {"width": 4, "color": RARITY_COLORS.get(rarity, "neutral")}} if rarity else None
    return b.card(
        b.image(src, alt="", style={"width": inner, "height": inner}) if src else
        ef.text(name[:1], size * .48, color="headText", weight=700),
        style={"width": size, "height": size, "gap": 0, "padding": 0, "radius": min(size / 4, 12),
               "shrink": 0, "align": "center", "justify": "center", "background": background if src else color,
               "shadow": "sm", **({"border": line} if line else {})},
    )


def badge(stage: int, height: int, *, muted=False):
    if not stage:
        return ef.text("—", min(22, height), color="text3")
    return b.image(local_src(UI_DIR / f"icon_growth_target_{stage}.png"), alt=("", "60", "80", "90", "90+")[stage],
                   style={"height": height, "width": round(height * 96 / 52), "opacity": .35 if muted else 1})


def kpi(value, label, *, highlight=False, size=54):
    if isinstance(value, str):
        value = ef.text(value, size, color="accent" if highlight else "headText", line=1.05, weight=700, wrap=False)
    return ef.column(
        ef.row(value, height=max(size, 54) * 1.05, justify="center"),
        ef.text(label, 16, color="headText2", wrap=False), align="center", gap=6, padding=[0, 26],
    )


def stage_counts(stages):
    top = next((stage for stage, count in zip((4, 3, 2), stages) if count), None)
    return [ef.column(
        ef.text(str(count), 50, weight=700, line=1.04,
                color=("accent" if stage == top else "headText") if count else "headText3"),
        badge(stage, 42, muted=not count), gap=4, align="center", padding=[0, 30],
    ) for stage, count in zip((4, 3, 2), stages)]


def chip(label, value, highlight=False):
    return pill(pill_label(label) if label else None, pill_value(value, "accent" if highlight else "#ffffff"))


def header(title, subtitle, meta, chips, right, watermark, *, source, portrait=None):
    info = ef.column(
        ef.text(f"ENDFIELD / {source}", 15, weight=500, color="headText3", letterSpacing=4.5, wrap=False),
        ef.row(ef.text(title, 46, line=1.04, weight=700, color="headText", max_lines=1, shrink=1, minWidth=0),
               ef.text(subtitle, 20, weight=500, color="headText3", wrap=False) if subtitle else None,
               gap=14, align="baseline"),
        ef.text(meta, 16, color="headText2", max_lines=1),
        ef.row(*chips, gap=9), gap=5, minWidth=0, grow=1,
    )
    return b.stack(
        ef.row(portrait, info, ef.row(right[0], divider(), right[1], divider(), right[2], shrink=0), gap=26),
        background=[ef.watermark_layer(watermark, 108, bottom=4, right=28)],
        style={"background": "head", "radius": 20, "padding": [26, 18, 30, 40], "shadow": "head", "gap": 0,
               "border": {"bottom": {"width": 8, "color": "accent"}}},
    )


def portrait(art, url, name):
    return ef.header_avatar(picture(art, url, 132), fallback=name[:1], scale=132/96)


def panel(*children, **style):
    return ef.column(*children, background="panel", shadow="panel", padding=[18, 22],
                     radius=18, gap=12, minWidth=0, **style)


def section(title, *tags, note=""):
    fade = b.stack(style={"grow": 1, "height": 1, "gap": 0},
                   background=[b.gradient_layer(["#e1e6ea", "rgba(225,230,234,0)"], angle=90)])
    right = ef.text(note, 15, color="text2") if isinstance(note, str) and note else (note or None)
    return ef.row(ef.text(title, 22, weight=700), *tags, fade, right, gap=12)


def source(report):
    return f"数据来源 {ef.community_source(report.server)} · AKEData " + report.version.split("@")[0]
