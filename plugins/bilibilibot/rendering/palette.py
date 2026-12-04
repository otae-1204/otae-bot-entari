"""B 站卡片的配色与矢量图标。

状态由 ``card_type`` 决定（不看旧的 ``badge``）：视频与动态 #FB7299，开播 #FF4778，
下播与未开播 #8993A4。五种状态图标形状各不相同，灰度下也能区分。
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache

from otae_bot.infrastructure.rendering.afterglow import svg_uri

INK_PRIMARY = "#1E1822"
INK_BODY = "#2D2631"
INK_SECONDARY = "#5E5361"
INK_MUTED = "#8B7E8C"
BILI_SKY = "#0095C8"
CARD_BG = "#FFFFFF"


@dataclass(frozen=True, slots=True)
class Palette:
    label: str
    outer_top: str
    outer_bot: str
    card_border: str
    header_top: str
    header_bot: str
    header_border: str
    rail: str
    accent_badge: str
    accent_text: str
    pill_bg: str
    pill_text: str
    mat_bg: str
    mat_border: str
    avatar_bg: str
    avatar_ring: str
    link_color: str
    divider: str


_SAKURA = dict(
    outer_top="#FAF2F6",
    outer_bot="#F3E8EE",
    card_border="#EEDBE4",
    header_top="#FFF2F7",
    header_bot="#FFF9FB",
    header_border="#F4E3EB",
    rail="#FB7299",
    accent_badge="#FB7299",
    accent_text="#D44877",
    pill_bg="#FFEAF1",
    pill_text="#C83E6D",
    mat_bg="#FBF4F7",
    mat_border="#EFE0E7",
    avatar_bg="#FCE8F0",
    avatar_ring="#F5C2D4",
    link_color="#D44877",
    divider="#F1E5EB",
)
_LIVE = dict(
    outer_top="#FDF0F4",
    outer_bot="#F6E5EC",
    card_border="#F2D4DF",
    header_top="#FFEAF1",
    header_bot="#FFF7FA",
    header_border="#F6DCE5",
    rail="#FF4778",
    accent_badge="#FF4778",
    accent_text="#D63262",
    pill_bg="#FFE2EC",
    pill_text="#C82857",
    mat_bg="#FBF3F6",
    mat_border="#F0DCE4",
    avatar_bg="#FCE4EC",
    avatar_ring="#F7A8C1",
    link_color="#D63262",
    divider="#F2E2E8",
)
_COOL_GREY = dict(
    outer_top="#F3F5F8",
    outer_bot="#EAEEF3",
    card_border="#DFE4EC",
    header_top="#F4F6FA",
    header_bot="#FAFBFD",
    header_border="#E5E9F0",
    rail="#8993A4",
    accent_badge="#8993A4",
    accent_text="#5E687A",
    pill_bg="#EAEEF4",
    pill_text="#566073",
    mat_bg="#F3F5F8",
    mat_border="#E3E7EE",
    avatar_bg="#EAEFF5",
    avatar_ring="#CFD6E1",
    link_color="#657084",
    divider="#E6EAF0",
)

PALETTES: dict[str, Palette] = {
    "video": Palette(label="视频", **_SAKURA),
    "live_on": Palette(label="已开播", **_LIVE),
    "live_off": Palette(label="已下播", **_COOL_GREY),
    "live_idle": Palette(label="未开播", **_COOL_GREY),
    "dynamic": Palette(label="动态", **_SAKURA),
}
DEFAULT_PALETTE = PALETTES["dynamic"]


def palette_for(card_type: str) -> Palette:
    return PALETTES.get(card_type, DEFAULT_PALETTE)


# --- 纯文字动态的信纸、引用卡与附加条目 -------------------------------------------------

PAPER_BG = "#FDF8FA"
PAPER_BORDER = "#F3E5EC"
QUOTE_BG = "#F9F4F7"
QUOTE_BORDER = "#EFE1E8"
QUOTE_RAIL = "#E69AB6"
QUOTE_COVER_BORDER = "#ECE0E6"
DELETED_BG = "#F6F3F5"
DELETED_BORDER = "#EAE3E8"
DELETED_RAIL = "#C9BFC6"
TILE_BORDER = "#EFE0E7"


@dataclass(frozen=True, slots=True)
class StripStyle:
    accent: str
    accent_text: str
    background: str
    border: str
    pill_bg: str
    icon: str  # "bell" | "poll" | ""


STRIP_STYLES: dict[str, StripStyle] = {
    "reserve": StripStyle("#FB7299", "#C83E6D", "#FFF5F8", "#F5DDE7", "#FFE6EF", "bell"),
    "vote": StripStyle(BILI_SKY, "#007BA6", "#F3FAFD", "#D6ECF5", "#E1F4FC", "poll"),
}
# 通用卡片、商品、附带视频：浅色条，不加图标。
LIGHT_STRIP = StripStyle("#DCCBD4", "#6E6170", "#FAF7F9", "#EEE5EA", "#F1EAEE", "")


def strip_style(kind: str) -> StripStyle:
    return STRIP_STYLES.get(kind, LIGHT_STRIP)


# --- 图标（自包含 SVG，不含 <text>） ------------------------------------------------------

_STATUS_GLYPHS = {
    "video": '<polygon points="19,14 19,34 35,24" fill="#FFFFFF"/>',
    "live_on": (
        '<rect x="11" y="19" width="4" height="10" rx="2" fill="#FFFFFF"/>'
        '<rect x="18" y="13" width="4" height="22" rx="2" fill="#FFFFFF"/>'
        '<rect x="25" y="10" width="4" height="28" rx="2" fill="#FFFFFF"/>'
        '<rect x="32" y="16" width="4" height="16" rx="2" fill="#FFFFFF"/>'
    ),
    "live_off": '<rect x="16" y="16" width="16" height="16" rx="3.5" fill="#FFFFFF"/>',
    "live_idle": (
        '<rect x="15" y="14" width="6" height="20" rx="2.5" fill="#FFFFFF"/>'
        '<rect x="27" y="14" width="6" height="20" rx="2.5" fill="#FFFFFF"/>'
    ),
    "dynamic": (
        '<rect x="12" y="13" width="24" height="18" rx="4.5" fill="none" stroke="#FFFFFF" stroke-width="2.8"/>'
        '<path d="M18 31 L18 36 L24 31" fill="none" stroke="#FFFFFF" stroke-width="2.8" '
        'stroke-linecap="round" stroke-linejoin="round"/>'
        '<line x1="17" y1="20" x2="31" y2="20" stroke="#FFFFFF" stroke-width="2.6" stroke-linecap="round"/>'
        '<line x1="17" y1="25.5" x2="26" y2="25.5" stroke="#FFFFFF" stroke-width="2.6" stroke-linecap="round"/>'
    ),
}


@lru_cache(maxsize=16)
def status_icon(card_type: str, background: str) -> str:
    glyph = _STATUS_GLYPHS.get(card_type, _STATUS_GLYPHS["dynamic"])
    return svg_uri(
        '<svg xmlns="http://www.w3.org/2000/svg" width="48" height="48" viewBox="0 0 48 48">'
        f'<rect width="48" height="48" rx="13" fill="{background}"/>{glyph}</svg>'
    )


@lru_cache(maxsize=8)
def tv_icon(color: str) -> str:
    return svg_uri(
        '<svg xmlns="http://www.w3.org/2000/svg" width="24" height="22" viewBox="0 0 24 22">'
        f'<path d="M7.2 2.2 L10.2 5.4 M16.8 2.2 L13.8 5.4" stroke="{color}" stroke-width="1.9" stroke-linecap="round"/>'
        f'<rect x="2.2" y="5.4" width="19.6" height="14.2" rx="4" fill="none" stroke="{color}" stroke-width="1.9"/>'
        f'<line x1="8" y1="11" x2="8" y2="14" stroke="{color}" stroke-width="2.1" stroke-linecap="round"/>'
        f'<line x1="16" y1="11" x2="16" y2="14" stroke="{color}" stroke-width="2.1" stroke-linecap="round"/>'
        "</svg>"
    )


@lru_cache(maxsize=8)
def missing_image_icon(color: str) -> str:
    return svg_uri(
        '<svg xmlns="http://www.w3.org/2000/svg" width="36" height="36" viewBox="0 0 36 36">'
        f'<rect x="4" y="6" width="28" height="24" rx="4" fill="none" stroke="{color}" stroke-width="2"/>'
        f'<circle cx="12.5" cy="13.5" r="2.2" fill="{color}"/>'
        f'<path d="M7 26 L14 19 L19 24 L24 18 L29 25" fill="none" stroke="{color}" stroke-width="2" '
        'stroke-linecap="round" stroke-linejoin="round"/>'
        "</svg>"
    )


@lru_cache(maxsize=8)
def quote_icon(color: str) -> str:
    return svg_uri(
        '<svg xmlns="http://www.w3.org/2000/svg" width="16" height="16" viewBox="0 0 16 16">'
        '<path d="M3 5 H10.5 M8 2.5 L10.5 5 L8 7.5 M13 11 H5.5 M8 8.5 L5.5 11 L8 13.5" '
        f'fill="none" stroke="{color}" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"/>'
        "</svg>"
    )


@lru_cache(maxsize=8)
def bell_icon(color: str) -> str:
    return svg_uri(
        '<svg xmlns="http://www.w3.org/2000/svg" width="28" height="28" viewBox="0 0 28 28">'
        f'<rect width="28" height="28" rx="8" fill="{color}"/>'
        '<path d="M14 6.5 C10.8 6.5 9 8.7 9 11.8 V15.2 L7.5 17.5 H20.5 L19 15.2 V11.8 C19 8.7 17.2 6.5 14 6.5 Z" '
        'fill="none" stroke="#FFFFFF" stroke-width="1.9" stroke-linejoin="round"/>'
        '<path d="M12 19.6 C12.4 20.8 13.1 21.4 14 21.4 C14.9 21.4 15.6 20.8 16 19.6" '
        'fill="none" stroke="#FFFFFF" stroke-width="1.9" stroke-linecap="round"/>'
        "</svg>"
    )


@lru_cache(maxsize=8)
def poll_icon(color: str) -> str:
    return svg_uri(
        '<svg xmlns="http://www.w3.org/2000/svg" width="28" height="28" viewBox="0 0 28 28">'
        f'<rect width="28" height="28" rx="8" fill="{color}"/>'
        '<rect x="7" y="9" width="10" height="2.6" rx="1.3" fill="#FFFFFF"/>'
        '<rect x="7" y="13.2" width="14" height="2.6" rx="1.3" fill="#FFFFFF"/>'
        '<rect x="7" y="17.4" width="7" height="2.6" rx="1.3" fill="#FFFFFF"/>'
        "</svg>"
    )
