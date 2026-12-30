"""挑战卡（影拓丰碑、战争回响）共用的 Afterglow 部件：定稿 /home/otae/style_audit/out/restyle_C/monument/ 与 war/。

两套挑战卡的定稿共用一层外观：页面间距 20、表头（§5 外壳，强调色按玩法换）、24 / 23px 小节标题、
配队头像（圆角框 + 左下角潜能标）、单关详情的「档位记录卡」「关卡档案」「敌方情报」、页脚「数据来源 森空岛 ·
个人挑战档案 | 更新时间」。这里放这些部件和远程素材的取图、烘焙；影拓丰碑的版面在 ``monument.py``，
战争回响迁移时复用同一套（星标 ``star_marks`` 先放在这里，回响卡用）。

远程素材（头像、奖章、海报、敌人图）经素材通道取回字节，在 Pillow 里缩到显示尺寸、烘焙圆角 / 描边 /
投影 / 潜能标后以 data: URI 内联（渲染器不裁切图片、不画图片投影；省掉会裁切的 Card，出图更快）。
烘焙都是 CPU 活，整张卡的文档在线程里构建（``asyncio.to_thread``）。

注释里的 ``.xxx`` 是定稿的 CSS 类。
"""

from __future__ import annotations

import asyncio
import io
import math
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from functools import lru_cache
from time import perf_counter
from typing import Any

from afterglow_frame import PortableDocument
from afterglow_frame import builders as b
from loguru import logger

from otae_bot.infrastructure.rendering.afterglow import data_uri, sniff_image_type

from ..account.i18n import server_timezone
from ..paths import IMAGE_DIR, UI_DIR
from . import shell as ef

# --- colours (the designs' :root) ---------------------------------------------------------------------------------

#: Card accents (§3): 影拓丰碑 amber; 战争回响 blue, its header line the brighter #3d7fd1 (§5).
ACCENTS = {"monument": "#ffb300", "war": "#2c63a8"}
HEAD_LINES = {"monument": "#ffb300", "war": "#3d7fd1"}
#: ``--hard``: the hardest tier's identity colour (苦难 / 残酷), the theme's --bad.
HARD = "#d6453a"
#: ``.cur-pill`` / ``.cur-tag`` ink on the accent.
PILL_INK = "#1f2326"
#: ``.op-av{border:1px solid rgba(23,27,31,.14)}``.
AVATAR_LINE = (23, 27, 31, round(0.14 * 255))
BLOCK = (0xF4, 0xF6, 0xF8, 255)
#: ``.enemy-av{background:#23272c;border:1px solid rgba(23,27,31,.12)}``.
ENEMY_GROUND = (0x23, 0x27, 0x2C, 255)
ENEMY_LINE = (23, 27, 31, round(0.12 * 255))

#: The designs' page gap (``.x-page{gap:20px}``); the shell's page has 16.
PAGE_GAP = 20
FOOTER_LEFT = "数据来源 森空岛 · 个人挑战档案"

POTENTIAL_DIR = UI_DIR
WAR_STAR_DIR = IMAGE_DIR / "challenges" / "war_star"
WAR_STAR_FILES = {"empty": "empty.png", "lit": "lit.png", "lit_plus": "lit_plus.png"}

PIXEL_RATIO = ef.PIXEL_RATIO
FEATURE_GAP = 7.8


# --- text ---------------------------------------------------------------------------------------------------------


def raised(by: float, margin: Sequence[float] = (0, 0, 0, 0)) -> list[float]:
    """A margin that moves a box's glyphs up by ``by`` px (down when negative) and keeps the flow in place."""
    top, right, bottom, left = margin
    return [top - by, right, bottom + by, left]


def plain(content: str, size: float, *, weight: int = 400, color: str = "text", line: float | None = None,
          **style: Any):
    """A text run without the shell's glyph lift: for baseline rows, which are lifted as a whole."""
    values = {"fontSize": size, "fontWeight": weight, "color": color, "lineHeight": ef.lh(size, line), **style}
    return b.text(content, style={key: value for key, value in values.items()
                                  if value is not None and (value is not False or key == "wrap")})


def text(content: str, size: float, *, weight: int = 400, color: str = "text", line: float | None = None,
         lift: float = 0, **style: Any):
    """``ef.text`` (glyphs placed like the designs' Chromium) with a card-side extra ``lift`` (px, + raises)."""
    if lift:
        style["margin"] = raised(lift, ef._sides(style.get("margin")))
    return ef.text(content, size, weight=weight, color=color, line=line, **style)


def fade_line():
    """``.sec-line``: 1px, --line fading out to the right, filling the row."""
    return b.stack(style={"grow": 1, "height": 1, "background": "transparent", "gap": 0},
                   background=[b.gradient_layer(["#e1e6ea", "rgba(225,230,234,0)"], angle=90)])


@dataclass(frozen=True, slots=True)
class SectionStyle:
    """``.sec-head``: the title size (24 on the 1600 overview, 23 on the 1280 cards), the count's (16 / 15)
    and the card-side glyph lifts measured in context."""

    title: float = 23
    count: float = 15
    title_lift: float = 0
    count_lift: float = 0
    #: The count's weight: 600 (Bold) on 影拓丰碑, 500 (Regular) on 战争回响.
    count_weight: int = 700


def section_head(title: str, count: str | None = None, style: SectionStyle = SectionStyle(), **extra: Any):
    """``.sec-head``: the title (800, so Bold, line normal), 14, a fading hairline, 14, an optional count
    (600, so Bold, --text-3)."""
    return ef.row(
        text(title, style.title, weight=700, wrap=False, lift=style.title_lift),
        fade_line(),
        count and text(count, style.count, weight=style.count_weight, color="text3", wrap=False,
                       lift=style.count_lift),
        gap=14, **extra,
    )


def pill(content: str, *, background: str, color: str = PILL_INK, padding: Sequence[float] = (3, 9, 4, 9),
         lift: float = 0, weight: int = 700):
    """``.cur-pill`` / ``.cur-tag``: 14/800 at line height 1 (战争回响's 500, so Regular), radius 6, the
    accent's ground."""
    return b.stack(text(content, 14, weight=weight, color=color, line=1, wrap=False, lift=lift),
                   style={"padding": list(padding), "radius": 6, "background": background, "gap": 0, "shrink": 0})


def footer(right: str, *, left: str = FOOTER_LEFT, lift: float = 0):
    """``.x-foot``: 14/500 --text-3, 6 in from the page's sides; 20 under the content (the page gives 16)."""
    return ef.row(text(left, 14, color="text3", wrap=False, lift=lift), ef.spacer(),
                  text(right, 14, color="text3", wrap=False, lift=lift),
                  padding=[0, 6], margin=[PAGE_GAP - 16, 0, 0, 0])


# --- header -------------------------------------------------------------------------------------------------------


def header(title: str, subtitle: str, *, family: str, width: int, side: Any = None, watermark: str,
           align: str = "center", server: str = ""):
    """§5 header (``.x-head``: right side centred on the left block; ``align="start"`` for a right side laid out
    against the left block's rows)."""
    return ef.header(title, source=ef.community_tag(server), watermark=watermark, subtitle=subtitle or None, side=side,
                     accent=HEAD_LINES.get(family, HEAD_LINES["monument"]), width=width, align=align)


def record_side(label: str, figure: str, note: Any, *, note_color: str, lifts: Sequence[float] = (0, 0, 0)):
    """``.head-right``: 「最高通关记录」 14/600 white 56 % (letter-spacing .04em), the figure 48/800 at line
    height 1, the note 14/600 in the accent; 5 apart, right-aligned. ``note`` may be a node (stars + text)."""
    label_lift, figure_lift, note_lift = lifts
    if isinstance(note, str):
        note = text(note, 14, weight=700, color=note_color, wrap=False, lift=note_lift)
    return ef.column(
        text(label, 14, weight=700, color="rgba(255,255,255,0.56)", letterSpacing=0.56, wrap=False,
             lift=label_lift),
        text(figure, 48, weight=700, color="#ffffff", line=1, wrap=False, lift=figure_lift),
        note,
        gap=5, align="end",
    )


def identity_parts(identity) -> list[str]:
    """昵称 · 服务器 · UID: the handler passes the UID masked in groups and in full in private chats."""
    return [identity.nickname or "未命名账号", identity.server_name or "国服", f"UID {identity.uid or '--'}"]


def updated_text(identity) -> str:
    return f"更新时间 {identity.updated_at or datetime.now().strftime('%Y-%m-%d %H:%M')}"


def source_note(identity) -> str:
    return f"数据来源 {identity.source} · 个人挑战档案"

def day(stamp: int, server: str = "") -> str:
    """``2026-10-15`` in server time (the designs' dates); empty without a time."""
    try:
        value = int(stamp or 0)
    except (TypeError, ValueError):
        return ""
    if value <= 0:
        return ""
    if value > 10**11:          # milliseconds
        value //= 1000
    try:
        return datetime.fromtimestamp(value, server_timezone(server)).strftime("%Y-%m-%d")
    except (OverflowError, OSError, ValueError):
        return ""


def short_day(stamp: int, *, year: int | None = None, server: str = "") -> str:
    """``10-28``: §6 drops the year inside ``year`` (the current one by default); other years keep it."""
    full = day(stamp, server)
    if not full:
        return ""
    current = year if year is not None else datetime.now(server_timezone(server)).year
    return full[5:] if full[:4] == str(current) else full


def period_short(start: int, end: int, *, year: int | None = None, server: str = "") -> str:
    """``10-19 — 11-02`` (``short_day`` on both ends)."""
    first, last = short_day(start, year=year, server=server), short_day(end, year=year, server=server)
    if first and last:
        return f"{first} — {last}"
    if first:
        return f"{first} 起"
    if last:
        return f"截至 {last}"
    return "时间未公开"


def period_days(start: int, end: int, server: str = "") -> str:
    """``2026-10-15 — 2026-11-26`` (dates only, as the designs)."""
    first, last = day(start, server), day(end, server)
    if first and last:
        return f"{first} — {last}"
    if first:
        return f"{first} 起"
    if last:
        return f"截至 {last}"
    return "时间未公开"


def clock(seconds: int) -> str:
    """Pass time ``01:05``; empty when the API gave none."""
    value = int(seconds or 0)
    return f"{value // 60:02d}:{value % 60:02d}" if value > 0 else ""


# --- remote art ---------------------------------------------------------------------------------------------------


@dataclass(slots=True)
class ChallengeArt:
    """Remote image bytes by URL (the asset lane's), baked per use by the functions below."""

    contents: dict[str, bytes] = field(default_factory=dict)

    def get(self, url: str) -> bytes | None:
        content = self.contents.get(url) if url else None
        if not content or sniff_image_type(content) in (None, "image/svg+xml"):
            return None
        return content


async def load_art(urls: Iterable[str]) -> ChallengeArt:
    """Fetch ``urls`` through the asset lane (one budget per card, see the handler); misses are left out, the
    card draws its fallback and the render counts as incomplete (``rendering.health``)."""
    from ..cold_start import REMOTE_ASSET_NAMESPACE, note_remote_assets
    from .cards import _prepare_assets

    unique = list(dict.fromkeys(url for url in urls if url))
    if not unique:
        return ChallengeArt()
    await note_remote_assets(unique, namespace=REMOTE_ASSET_NAMESPACE)
    assets = await _prepare_assets(unique, inline=False)
    return ChallengeArt(dict(assets.contents))


def _art_errors() -> tuple[type[BaseException], ...]:
    from PIL import Image

    return OSError, ValueError, Image.DecompressionBombError


def _open(content: bytes):
    from PIL import Image

    with Image.open(io.BytesIO(content)) as source:
        source.load()
        return source.convert("RGBA")


def _encode(image) -> str:
    """Baked art as lossy WebP with its alpha (quality 90): a seventh of the PNG's bytes, so a history page of
    32 avatars stays well under the render request's 4 MiB warning."""
    buffer = io.BytesIO()
    image.save(buffer, "WEBP", quality=90, method=4)
    return data_uri(buffer.getvalue(), "image/webp")


@lru_cache(maxsize=64)
def _rounded_mask(size: tuple[int, int], radius: float, *, inset: float = 0, offset: tuple[float, float] = (0, 0),
                  box: tuple[int, int] | None = None):
    """An anti-aliased rounded-rectangle mask (4x supersampled): a ``box`` (default ``size``) rectangle at
    ``offset`` inside a ``size`` canvas, shrunk by ``inset``; device pixels."""
    from PIL import Image, ImageDraw

    scale = 4
    width, height = size
    box_w, box_h = box or size
    mask = Image.new("L", (width * scale, height * scale), 0)
    left, top = (offset[0] + inset) * scale, (offset[1] + inset) * scale
    right, bottom = (offset[0] + box_w - inset) * scale - 1, (offset[1] + box_h - inset) * scale - 1
    ImageDraw.Draw(mask).rounded_rectangle((left, top, right, bottom), max(0.0, radius - inset) * scale, fill=255)
    return mask.resize(size, Image.LANCZOS)


def _cover(image, width: int, height: int):
    from PIL import ImageOps

    return ImageOps.fit(image, (width, height), method=3)


def _contain(image, width: int, height: int):
    from PIL import Image

    scale = min(width / image.width, height / image.height)
    resized = image.resize((max(1, round(image.width * scale)), max(1, round(image.height * scale))), Image.LANCZOS)
    canvas = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    canvas.paste(resized, ((width - resized.width) // 2, (height - resized.height) // 2), resized)
    return canvas


@lru_cache(maxsize=8)
def _potential(level: int, pixels: int):
    path = POTENTIAL_DIR / f"potential_{level}.png"
    if not path.is_file():
        return None
    with open(path, "rb") as handle:
        return _contain(_open(handle.read()), pixels, pixels)


@lru_cache(maxsize=32)
def _pip(level: int, size: float):
    """``.pot-pip``: the potential icon contained in ``size``, ``drop-shadow(0 1px 2px rgba(0,0,0,.85))``; at
    5 a ``radial-gradient(circle, rgba(255,205,58,.55), rgba(255,200,40,0) 65%)`` glow behind it, 4 beyond the
    box (``inset:-4px``). Returned with 4 px of room on every side (device px at 2x)."""
    from PIL import Image, ImageFilter

    k = PIXEL_RATIO
    pixels = round(size * k)
    icon = _potential(max(0, min(5, level)), pixels)
    room = 4 * k
    full = pixels + 2 * room
    canvas = Image.new("RGBA", (full, full), (0, 0, 0, 0))
    if level >= 5:
        import numpy as np

        # ``circle`` without a size is farthest-corner: the radius to the corner of the 8px-larger box.
        side = pixels + 2 * room
        radius = side / 2 * math.sqrt(2)
        grid = (np.arange(side, dtype=np.float32) + 0.5) - side / 2
        distance = np.sqrt(grid[None, :] ** 2 + grid[:, None] ** 2) / radius
        stops = (0.0, 0.65)
        alpha = np.interp(distance, stops, (0.55, 0.0))
        red = np.interp(distance, stops, (255, 255))
        green = np.interp(distance, stops, (205, 200))
        blue = np.interp(distance, stops, (58, 40))
        glow = np.stack([red, green, blue, alpha * 255], axis=-1).round().clip(0, 255).astype(np.uint8)
        canvas.alpha_composite(Image.fromarray(glow))
    if icon is None:
        return canvas
    shadow = Image.new("L", (full, full), 0)
    shadow.paste(icon.getchannel("A"), (room, room + 1 * k))
    shadow = shadow.filter(ImageFilter.GaussianBlur(1 * k)).point(lambda value: round(value * 0.85))
    dark = Image.new("RGBA", (full, full), (0, 0, 0, 0))
    dark.putalpha(shadow)
    canvas.alpha_composite(dark)
    canvas.alpha_composite(icon, (room, room))
    return canvas


@lru_cache(maxsize=256)
def _avatar(content: bytes | None, size: float, radius: float, pip: float, potential: int | None,
            ground: tuple[int, ...] = BLOCK, line: tuple[int, ...] = AVATAR_LINE) -> str:
    """``.op-av``: ``size`` square (border-box), radius ``radius``, ``ground`` (--block; under the border too),
    the avatar covering the inside, clipped with the pip to the inner radius (``overflow:hidden``), then the 1px
    ``line`` border (rgba(23,27,31,.14)); the potential pip ``pip`` px square, 3 from the inner bottom-left
    corner."""
    k = PIXEL_RATIO
    side = round(size * k)
    return _encode(_framed(content, side, radius * k, ground, line,
                        None if potential is None else (potential, pip)))


def _framed(content: bytes | None, side: int, radius: float, ground: tuple[int, ...], line: tuple[int, ...],
            pip: tuple[int, float] | None = None):
    """A ``side`` device-px square: ``ground`` inside the rounded box, the image covering its padding box
    (clipped to the inner radius), an optional potential pip, then a 1px (2 device px) ``line`` border."""
    from PIL import Image, ImageChops

    k = PIXEL_RATIO
    outer = _rounded_mask((side, side), radius)
    inner_mask = _rounded_mask((side, side), radius, inset=k)
    result = Image.new("RGBA", (side, side), ground)
    result.putalpha(outer)
    if content is not None:
        inside = Image.new("RGBA", (side, side), (0, 0, 0, 0))
        inside.alpha_composite(_cover(_open(content), side - 2 * k, side - 2 * k), (k, k))
        if pip is not None:
            level, size = pip
            glyph = _pip(level, size)
            room = 4 * k
            inside.alpha_composite(glyph, (k + 3 * k - room, side - k - 3 * k - round(size * k) - room))
        inside.putalpha(ImageChops.multiply(inside.getchannel("A"), inner_mask))
        result.alpha_composite(inside)
    ring = Image.new("RGBA", (side, side), line[:3] + (0,))
    ring.putalpha(ImageChops.subtract(outer, inner_mask).point(lambda value: round(value * line[3] / 255)))
    result.alpha_composite(ring)
    return result


def avatar_src(art: ChallengeArt, url: str, *, size: float, radius: float, pip: float,
               potential: int | None, ground: tuple[int, ...] = BLOCK, line: tuple[int, ...] = AVATAR_LINE) -> str:
    """A baked team avatar; without an image the empty frame (no pip: a pip on nothing reads as a broken card)."""
    content = art.get(url)
    try:
        return _avatar(content, size, radius, pip, potential if content is not None else None, ground, line)
    except _art_errors():
        logger.debug("[endfield-challenge] avatar skipped: {}", url, exc_info=True)
        return _avatar(None, size, radius, pip, None, ground, line)


def avatar(src: str, size: float):
    return b.image(src, alt="", fit="fill", style={"width": size, "height": size, "shrink": 0})


def team_row(art: ChallengeArt, members: Sequence[Any], *, size: float, radius: float, pip: float, gap: float,
             ground: tuple[int, ...] = BLOCK, line: tuple[int, ...] = AVATAR_LINE):
    """``.team-row``: up to four members, ``gap`` apart."""
    return ef.row(*(avatar(avatar_src(art, member.avatar_url, size=size, radius=radius, pip=pip,
                                      potential=member.potential, ground=ground, line=line), size)
                    for member in members[:4]), gap=gap, shrink=0)


@lru_cache(maxsize=32)
def _shadowed(content: bytes, size: float, dy: float, blur: float, alpha: float, color: tuple[int, int, int],
              pad: int, pixel_ratio: float = PIXEL_RATIO) -> str:
    """``object-fit: contain`` in ``size`` with ``filter: drop-shadow(0 dy blur rgba(color, alpha))``, with
    ``pad`` px of room on every side for the shadow; drawn at 2x, then resampled to ``pixel_ratio``."""
    from PIL import Image, ImageFilter

    k = PIXEL_RATIO
    pixels = round(size * k)
    image = _contain(_open(content), pixels, pixels)
    full = pixels + 2 * pad * k
    mask = Image.new("L", (full, full), 0)
    mask.paste(image.getchannel("A"), (pad * k, round((pad + dy) * k)))
    mask = mask.filter(ImageFilter.GaussianBlur(blur / 2 * k)).point(lambda value: round(value * alpha))
    result = Image.new("RGBA", (full, full), (*color, 0))
    result.putalpha(mask)
    result.alpha_composite(image, (pad * k, pad * k))
    return _encode(ef.rescaled(result, pixel_ratio))


def shadowed_image(art: ChallengeArt, url: str, *, size: float, dy: float, blur: float, alpha: float,
                   color: tuple[int, int, int] = (0, 0, 0)):
    """A ``size`` box holding the image and its baked drop shadow, which spills out of the box like the CSS
    filter; ``None`` without an image."""
    content = art.get(url)
    if content is None:
        return None
    pad = math.ceil(abs(dy) + 1.5 * blur)
    try:
        src = _shadowed(content, size, dy, blur, alpha, color, pad)
    except _art_errors():
        logger.debug("[endfield-challenge] image skipped: {}", url, exc_info=True)
        return None
    full = size + 2 * pad
    # A negative margin on an image shrinks it: the room round it is taken by a wrapper.
    inner = b.stack(b.image(src, alt="", fit="fill", style={"width": full, "height": full, "shrink": 0}),
                    style={"margin": [-pad] * 4, "gap": 0, "shrink": 0})
    return b.stack(inner, style={"width": size, "height": size, "gap": 0, "shrink": 0})


@lru_cache(maxsize=32)
def _enemy(content: bytes | None, size: float, radius: float) -> str:
    k = PIXEL_RATIO
    return _encode(_framed(content, round(size * k), radius * k, ENEMY_GROUND, ENEMY_LINE))


def enemy_src(art: ChallengeArt, url: str, *, size: float = 78, radius: float = 12) -> str:
    """``.enemy-av``: #23272c ground, radius 12, 1px rgba(23,27,31,.12) border, the image covering it."""
    content = art.get(url)
    try:
        return _enemy(content, size, radius)
    except _art_errors():
        logger.debug("[endfield-challenge] enemy image skipped: {}", url, exc_info=True)
        return _enemy(None, size, radius)


# --- detail pieces (shared by both challenge detail cards) ----------------------------------------------------


@dataclass(frozen=True, slots=True)
class TierRecord:
    """One tier of a stage on the detail card (``.duo-card``)."""

    label: str
    color: str                       # the label's colour
    bar: str                         # the left bar's
    recommend: str                   # 「推荐 Lv.85」 or ""
    duration: str                    # 「01:42」, or a word when there is no time
    missing: bool                    # draw the duration as ``.is-miss`` (19px --text-3)
    when: str
    members: tuple[Any, ...]
    empty_note: str                  # shown instead of the team
    current: bool
    current_tag: str = "当前查看"
    tag_color: str = ACCENTS["monument"]
    tag_ink: str = PILL_INK


@dataclass(frozen=True, slots=True)
class DetailLifts:
    """Card-side glyph lifts of the detail pieces (px, + raises), measured in context."""

    tier: float = 0
    reco: float = 0
    tag: float = 0
    duration: float = 0
    miss: float = 0
    when: float = 0
    h3: float = 0
    legend: float = 0
    desc: float = 0
    feature: float = 0
    note: float = 0
    enemy_name: float = 0
    enemy_level: float = 0
    enemy_note: float = 0
    foot: float = 0


def tier_card(record: TierRecord, art: ChallengeArt, lifts: DetailLifts = DetailLifts(), *, avatar_size: float = 88,
              avatar_gap: float = 9):
    """``.duo-card``: --block, radius 14, padded 16 / 18, a 6px left bar in the tier's colour, 13 between the
    top row and the team. The top row: the tier 21/800, 9, 「推荐 Lv.」 14/600 --text-3, 9, the 「当前查看」 tag;
    on the right the duration 26/800 (line 1.05; a word 19px --text-3) over the date 14/500 --text-3, 2 apart.
    The viewed tier gets ``inset 0 0 0 1px rgba(23,27,31,.08)``."""
    title = ef.row(
        text(record.label, 21, weight=700, color=record.color, wrap=False, lift=lifts.tier),
        record.recommend and text(record.recommend, 14, weight=700, color="text3", wrap=False, lift=lifts.reco),
        record.current and pill(record.current_tag, background=record.tag_color, color=record.tag_ink,
                                padding=(3, 8, 4, 8), lift=lifts.tag),
        gap=9,
    )
    if record.missing:
        figure = text(record.duration, 19, weight=700, color="text3", line=1.05, wrap=False, lift=lifts.miss)
    else:
        figure = text(record.duration, 26, weight=700, line=1.05, wrap=False, lift=lifts.duration)
    stat = ef.column(figure, text(record.when, 14, color="text3", wrap=False, lift=lifts.when), gap=2, align="end")
    if record.members:
        team = team_row(art, record.members, size=avatar_size, radius=11, pip=26, gap=avatar_gap)
    else:
        team = ef.row(text(record.empty_note, 15, weight=700, color="text3", wrap=False),
                      justify="center", padding=[16, 16], radius=10, background="block2")
    return b.stack(
        ef.row(title, ef.spacer(), stat, gap=10),
        team,
        style={"padding": [16, 18], "radius": 14, "background": "block", "gap": 13,
               "border": {"left": {"width": 6, "color": record.bar}},
               **({"shadow": "inset 0 0 0 1px rgba(23,27,31,0.08)"} if record.current else {})},
    )


@dataclass(frozen=True, slots=True)
class DiffMarks:
    """How the rules only the viewed tier has are marked (``.is-diff`` and ``.diff-legend``): the bar / legend
    colour, the item's ground and ink, a grey note's ground, ink and weight, the legend's weight. The defaults
    are 影拓丰碑's (苦难 red, 600 legend and note); 战争回响 passes the viewed tier's identity colour."""

    color: str = HARD
    ground: str = "rgba(214,69,58,0.06)"
    ink: str = "#3a1a18"
    note_ground: str = "rgba(214,69,58,0.05)"
    note_ink: str = HARD
    note_weight: int = 700
    legend_weight: int = 700


#: 影拓丰碑's marks.
HARD_MARKS = DiffMarks()


def feature_item(content: str, *, diff: bool, note: bool, lifts: DetailLifts, marks: DiffMarks = HARD_MARKS):
    """``.feat-list li``: --block, radius 10, padded 10 / 15 / 10 / 18, a 5px #c5cdd4 left bar, 15/500 at
    1.56 --text. ``.is-diff``: the bar --hard, ground rgba(214,69,58,.06), ink #3a1a18. ``.is-note`` (the
    official grey notes): padded 8 / 15 / 8 / 18, no ground, a 4px #dce2e7 bar, 14px --text-3; a note only this
    tier has: the bar --hard, ground rgba(214,69,58,.05), ink --hard at 600 (``marks``)."""
    if note:
        color = marks.note_ink if diff else "text3"
        style = {"padding": [8, 15, 8, 18], "radius": 10, "gap": 0,
                 "background": marks.note_ground if diff else "transparent",
                 "border": {"left": {"width": 4, "color": marks.color if diff else "#dce2e7"}}}
        body = text(content, 14, weight=marks.note_weight if diff else 400, color=color, line=1.56,
                    lift=lifts.note)
    else:
        style = {"padding": [10, 15, 10, 18], "radius": 10, "gap": 0,
                 "background": marks.ground if diff else "block",
                 "border": {"left": {"width": 5, "color": marks.color if diff else "#c5cdd4"}}}
        body = text(content, 15, color=marks.ink if diff else "text", line=1.56, lift=lifts.feature)
    return b.stack(body, style=style)


def intel_panel(*, count: str, description: str, entries: Sequence[tuple[str, bool]], diff: Iterable[str],
                diff_label: str, section: SectionStyle, lifts: DetailLifts, marks: DiffMarks = HARD_MARKS,
                legend: str | None = None, hide_empty_description: bool = False, **extra: Any):
    """``.intel-panel``: 「关卡档案」 with the mode on the right; 「关卡描述」 over the description box (--block,
    radius 12, padded 13 / 16, 15/500 at 1.6 --text-2); 「机制特性」 (with 「● x独有」 in --hard on the right
    when this tier has its own rules) over the feature list, 8 apart. Each block 9 between its title and body,
    the blocks 14 apart. ``legend`` replaces 「{diff_label}独有」 (影拓丰碑's ladder tiers: 「本档新增」);
    ``hide_empty_description`` leaves the description block out when there is none."""
    marked = set(diff)
    legend_text = legend if legend is not None else f"{diff_label}独有"
    legend = marked and ef.row(
        b.stack(style={"width": 9, "height": 9, "radius": 3, "background": marks.color, "gap": 0, "shrink": 0}),
        text(legend_text, 14, weight=marks.legend_weight, color=marks.color, wrap=False, lift=lifts.legend),
        gap=7,
    )
    show_description = bool(description.strip()) or not hide_empty_description
    lines = [line.strip() for line in description.splitlines() if line.strip()] or ["暂无公开描述"]
    desc = b.stack(*(text(line, 15, color="text2", line=1.6, lift=lifts.desc) for line in lines),
                   style={"padding": [13, 16], "radius": 12, "background": "block", "gap": 0})
    items = [feature_item(content, diff=content in marked, note=is_note, lifts=lifts, marks=marks)
             for content, is_note in entries]
    if not items:
        items = [feature_item("暂无公开机制说明", diff=False, note=True, lifts=lifts)]
    return b.stack(
        section_head("关卡档案", count, section),
        ef.column(ef.row(text("关卡描述", 17, weight=700, wrap=False, lift=lifts.h3)), desc, gap=9)
        if show_description else None,
        ef.column(ef.row(text("机制特性", 17, weight=700, wrap=False, lift=lifts.h3), ef.spacer(), legend or None),
                  # 8 in the design; its 15px lines are 23.4 high, takumi's round up to 23.5: 0.2 less per
                  # gap keeps a list of mostly two-line items as tall as the design's.
                  ef.column(*items, gap=FEATURE_GAP), gap=9),
        style={"background": "panel", "radius": 18, "shadow": "panel", "padding": [22, 24], "gap": 14, **extra},
    )


def enemy_columns(count: int) -> int:
    """``.enemy-grid``: one enemy one column, two or four two, three, five or six three."""
    if count <= 1:
        return 1
    return 3 if count in (3, 5, 6) else 2


def _level_pill(level: Any, lift: float):
    """战争回响's ``.enemy-lv``: padded 2 / 7 / 3, radius 6, --block-2, 14/500 (Regular) --text-2."""
    return b.stack(text(f"Lv.{level or '--'}", 14, color="text2", wrap=False, lift=lift),
                   style={"padding": [2, 7, 3, 7], "radius": 6, "background": "block2", "gap": 0, "shrink": 0})


def enemy_panel(enemies: Sequence[Any], art: ChallengeArt, *, note, section: SectionStyle, lifts: DetailLifts,
                width: float, gap: float = 14, level_pill: bool = False):
    """``.enemy-panel``: full width, 「敌方情报」 with 「N 个单位」; a grid of enemy cards 14 apart: --block,
    radius 14, padded 14 / 16, the 78px portrait, 14, the name 18/800 and 「Lv.90」 14/700 --text-3 on one
    baseline 9 apart, 5 above the ability's first sentence 14/500 at 1.5 --text-2. ``width`` is the panel's.
    战争回响 (``level_pill``): the level a pill 8 after the name, centred on it; the panel's parts ``gap``
    (16) apart."""
    shown = list(enemies[:6])
    if not shown:
        body: Any = ef.row(text("暂无敌方情报", 15, color="text3", wrap=False), justify="center", padding=[28, 24],
                           radius=14, background="block")
    else:
        columns = enemy_columns(len(shown))
        inner = width - 2 * 24
        cell = (inner - 14 * (columns - 1)) / columns
        cards = []
        for enemy in shown:
            if level_pill:
                name = ef.row(text(enemy.name or "未命名敌人", 18, weight=700, max_lines=1, shrink=1, minWidth=0,
                                   lift=lifts.enemy_name),
                              _level_pill(enemy.level, lifts.enemy_level), gap=8)
            else:
                name = ef.row(b.text(enemy.name or "未命名敌人", max_lines=1, style={
                                  "fontSize": 18, "fontWeight": 700, "color": "text", "lineHeight": ef.lh(18),
                                  "shrink": 1, "minWidth": 0}),
                              plain(f"Lv.{enemy.level or '--'}", 14, weight=700, color="text3", wrap=False,
                                    shrink=0),
                              gap=9, align="baseline",
                              margin=raised(lifts.enemy_name + ef.GLYPH_DROP.get((18, None), 0)))
            cards.append(ef.row(
                b.image(enemy_src(art, enemy.image_url), alt="", fit="fill",
                        style={"width": 78, "height": 78, "shrink": 0}),
                ef.column(name, text(note(enemy), 14, color="text2", line=1.5, lift=lifts.enemy_note),
                          gap=5, grow=1, minWidth=0),
                gap=14, padding=[14, 16], radius=14, background="block", width=cell, shrink=0, minWidth=0,
            ))
        rows = [ef.row(*cards[index:index + columns], gap=14, align="stretch")
                for index in range(0, len(cards), columns)]
        body = ef.column(*rows, gap=14)
    return ef.panel(section_head("敌方情报", f"{len(enemies)} 个单位", section), body, padding=(22, 24), gap=gap)


# --- war echoes: official star marks --------------------------------------------------------------------------


def _deframe(image, *, empty: bool):
    """The official star art is drawn on a black plate: inverse compositing over black recovers the mark alone
    (``deshadow_official_for_dark`` of the designs): per pixel the premultiplied colour's largest channel is the
    new alpha, the colour divided by it; the unlit star's alpha ×1.15."""
    import numpy as np
    from PIL import Image

    pixels = np.asarray(image, dtype=np.float64)
    alpha = pixels[..., 3] / 255.0
    premultiplied = pixels[..., :3] * alpha[..., None]
    peak = premultiplied.max(axis=2)
    keep = (pixels[..., 3] > 0) & (peak >= 1.0)
    new_alpha = np.minimum(1.0, peak / 255.0)
    safe = np.where(keep, new_alpha, 1.0)
    colour = np.minimum(255.0, premultiplied / safe[..., None])
    if empty:
        new_alpha = np.minimum(1.0, new_alpha * 1.15)
    out = np.zeros_like(pixels)
    out[..., :3] = np.round(colour)
    out[..., 3] = np.round(new_alpha * 255)
    out[~keep] = 0
    return Image.fromarray(out.astype(np.uint8))


@lru_cache(maxsize=4)
def _star_art(kind: str):
    path = WAR_STAR_DIR / WAR_STAR_FILES.get(kind, "")
    if not path.is_file():
        return None
    with open(path, "rb") as handle:
        return _deframe(_open(handle.read()), empty=kind == "empty")


def _point_sampled(image, side: int):
    """``object-fit: contain`` in a ``side`` square the way Chromium draws a small image near its own size:
    bilinear point sampling, no area filter. Pillow's resize averages the star's thin outline away (the unlit
    star's ink peaks at 100 instead of the design's 164 on the dark ground)."""
    from PIL import Image

    scale = min(side / image.width, side / image.height)
    left = (side - image.width * scale) / 2
    top = (side - image.height * scale) / 2
    step = 1 / scale
    return image.transform((side, side), Image.AFFINE, (step, 0, -left * step, 0, step, -top * step),
                           resample=Image.BILINEAR)


#: A star's box: (size, horizontal margin), the designs' ``.os`` classes (``width``, ``margin: 0 m``).
StarBox = tuple[float, float]


@lru_cache(maxsize=32)
def _star_row(kinds: tuple[str, ...], boxes: tuple[StarBox, ...]) -> tuple[str, float, float, float, float] | None:
    """The stars side by side as the browser lays them out (negative margins overlap them), centred on the row's
    height; one baked image. Returns (src, row width, row height, left overhang, right overhang)."""
    from PIL import Image

    k = PIXEL_RATIO
    arts = [_star_art(kind) for kind in kinds]
    if any(art is None for art in arts):
        return None
    height = max(size for size, _ in boxes)
    cursor, placed = 0.0, []
    for size, margin in boxes:
        cursor += margin
        placed.append((cursor, size))
        cursor += size + margin
    width = cursor
    low = min(0.0, min(x for x, _ in placed))
    high = max(width, max(x + size for x, size in placed))
    canvas = Image.new("RGBA", (round((high - low) * k), round(height * k)), (0, 0, 0, 0))
    for art, (x, size) in zip(arts, placed):
        pixels = round(size * k)
        canvas.alpha_composite(_point_sampled(art, pixels),
                               (round((x - low) * k), round((height - size) / 2 * k)))
    return _encode(canvas), width, height, -low, high - width


def star_marks(star: int, *, plus: bool = False, lit: StarBox, empty: StarBox, total: int = 3):
    """A rotation group's official stars (``.os-row``): ``star`` lit of ``total`` in the ``lit`` box (the gold
    variant when every extra target is done, the designs' ``.os.sun``), the rest in the ``empty`` box; the art
    de-framed (``_deframe``). ``None`` when the star art is missing."""
    value = max(0, min(total, int(star or 0)))
    kinds = tuple(("lit_plus" if plus else "lit") if index < value else "empty" for index in range(total))
    boxes = tuple(lit if index < value else empty for index in range(total))
    baked = _star_row(kinds, boxes)
    if baked is None:
        return None
    src, width, height, left, right = baked
    image = b.image(src, alt="", fit="fill", style={"width": width + left + right, "height": height, "shrink": 0})
    # A negative margin on an image shrinks it: the overhang is taken by a wrapper.
    inner = b.stack(image, style={"margin": [0, -right, 0, -left], "gap": 0, "shrink": 0})
    return b.stack(inner, style={"width": width, "height": height, "gap": 0, "shrink": 0})


# --- baked badges ---------------------------------------------------------------------------------------------


@lru_cache(maxsize=16)
def _shadowed_box(content: bytes, width: float, height: float, dy: float, blur: float, alpha: float,
                  pad: int) -> str:
    """``object-fit: contain`` in ``width`` × ``height`` with ``filter: drop-shadow(0 dy blur rgba(0,0,0,alpha))``,
    ``pad`` px of room on every side."""
    from PIL import Image, ImageFilter

    k = PIXEL_RATIO
    w, h = round(width * k), round(height * k)
    image = _contain(_open(content), w, h)
    mask = Image.new("L", (w + 2 * pad * k, h + 2 * pad * k), 0)
    mask.paste(image.getchannel("A"), (pad * k, round((pad + dy) * k)))
    mask = mask.filter(ImageFilter.GaussianBlur(blur / 2 * k)).point(lambda value: round(value * alpha))
    result = Image.new("RGBA", mask.size, (0, 0, 0, 0))
    result.putalpha(mask)
    result.alpha_composite(image, (pad * k, pad * k))
    return _encode(result)


def shadowed_box(content: bytes | None, *, width: float, height: float, dy: float, blur: float, alpha: float):
    """A ``width`` × ``height`` box holding a local image with its baked drop shadow spilling out of the box;
    ``None`` without the image."""
    if content is None:
        return None
    pad = math.ceil(abs(dy) + 1.5 * blur)
    try:
        src = _shadowed_box(content, width, height, dy, blur, alpha, pad)
    except _art_errors():
        logger.debug("[endfield-challenge] badge skipped", exc_info=True)
        return None
    inner = b.stack(b.image(src, alt="", fit="fill", style={"width": width + 2 * pad, "height": height + 2 * pad,
                                                             "shrink": 0}),
                    style={"margin": [-pad] * 4, "gap": 0, "shrink": 0})
    return b.stack(inner, style={"width": width, "height": height, "gap": 0, "shrink": 0})


# --- empty-state receipt (both modes; no dedicated design) ------------------------------------------------------

#: With code 0 and the account located, what is missing is the clear records or the display switch, either may be
#: (docs/reference/skland_endfield_public_query.md).
EMPTY_LEAD = "接口返回成功（code 0），账号定位正常，只是这个玩法没有返回可见数据。"
EMPTY_REASONS = ("这个账号还没有该玩法的通关记录", "{source} 未开启终末地个人数据的展示开关")
NEXT_STEP_HINT = "如果你确实打过，请在 {source} 开启个人数据展示后重新查询。"
WATERMARKS = {"monument": "MONUMENT", "war": "ECHOES"}
#: The next step's ground (the accent at 12–13 %, like the usage cards' lead cell) and its label's ink (the
#: accent dark enough for text on a light ground: 影拓丰碑's percent amber, 回响 blue itself).
NEXT_GROUND = {"monument": "rgba(255,179,0,0.13)", "war": "rgba(44,99,168,0.12)"}
NEXT_INK = {"monument": "#c88900", "war": ACCENTS["war"]}
EMPTY_SECTION = SectionStyle(title=24, count=15, count_weight=400)


def family_of(kind: str) -> str:
    return "monument" if "影拓" in kind else "war"


def _receipt_row(mark: str, content: str, *, bar: str = "#c5cdd4", ground: str = "block", ink: str = "text3"):
    """One reason: the mark centred in a 64px column, the text 16/400 at 1.5; --block, radius 10, a 5px left bar
    (the feature list's)."""
    return ef.row(
        ef.row(text(mark, 14, weight=700, color=ink, wrap=False), width=64, shrink=0, justify="center"),
        text(content, 16, line=1.5, grow=1, minWidth=0),
        padding=[11, 16, 11, 8], radius=10, background=ground, border={"left": {"width": 5, "color": bar}},
    )


def empty_document(identity, kind: str, *, query: str = "") -> PortableDocument:
    """「没有记录」的查询回执, 影拓丰碑 / 战争回响 alike in that mode's header: the shell's empty block with the
    query's result, the two possible reasons and the next step (in the mode's accent)."""
    family = family_of(kind)
    body = ef.panel(
        section_head("没有可展示的记录", query or None, EMPTY_SECTION),
        ef.empty_block(EMPTY_LEAD),
        ef.column(
            *(_receipt_row(f"{index:02d}", reason.format(source=identity.source)) for index, reason in enumerate(EMPTY_REASONS, 1)),
            _receipt_row("下一步", NEXT_STEP_HINT.format(source=identity.source), bar=ACCENTS[family], ground=NEXT_GROUND[family],
                         ink=NEXT_INK[family]),
            gap=10,
        ),
        padding=(22, 24), gap=16,
    )
    return ef.page(
        b.stack(body, style={"margin": [PAGE_GAP - 16, 0, 0, 0], "gap": 0}),
        footer(updated_text(identity), left=source_note(identity)),
        header=header(f"{kind} · 查询回执", " · ".join(identity_parts(identity)), server=identity.server_name, family=family, width=ef.WIDTH,
                      side=ef.head_tag("无记录"), watermark=WATERMARKS[family]),
        title=f"{kind}查询回执",
    )


async def draw_challenge_empty(identity, kind: str, *, query: str = "") -> bytes:
    """The receipt of a query that came back without any visible record."""
    started = perf_counter()
    document = await asyncio.to_thread(empty_document, identity, kind, query=query)
    png = await ef.render(document, width=ef.WIDTH, padding=30, label="challenge-empty")
    logger.debug(f"[endfield-challenge] empty receipt rendered in {perf_counter() - started:.2f}s")
    return png


__all__ = [
    "ACCENTS",
    "FOOTER_LEFT",
    "HARD",
    "HEAD_LINES",
    "PAGE_GAP",
    "ChallengeArt",
    "DetailLifts",
    "DiffMarks",
    "SectionStyle",
    "TierRecord",
    "avatar",
    "avatar_src",
    "clock",
    "day",
    "draw_challenge_empty",
    "empty_document",
    "enemy_columns",
    "enemy_panel",
    "enemy_src",
    "fade_line",
    "feature_item",
    "footer",
    "header",
    "identity_parts",
    "intel_panel",
    "load_art",
    "period_days",
    "period_short",
    "pill",
    "plain",
    "raised",
    "record_side",
    "section_head",
    "shadowed_box",
    "shadowed_image",
    "short_day",
    "star_marks",
    "team_row",
    "text",
    "tier_card",
    "updated_text",
]
