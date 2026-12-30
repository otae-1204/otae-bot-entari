"""The card shell for Afterglow of the Hypergryph games: made for Endfield (docs/features/endfield_card_design.md,
v0.4) and shared with Arknights — both are Hypergryph games and share the header and the shell. Other plugins
have designs of their own and do not use it.

The page, header, panels and components the cards share, as ``afterglow_frame`` builders. Colours, radii and
shadows are tokens of a ``BrandTheme``: ``card_theme.json`` (Endfield's palette, §3), a plugin overriding the colours
it needs (:func:`load_card_theme`), passed to :func:`render`; a card only picks its accent, what sits on the header's
right, its watermark word, its kicker and its content layout (§1).

Pixel work the renderer cannot do (filters, blend modes, rotation, watermark lettering) is baked in
Pillow once and cached: :func:`watermark_src`, :func:`baked_icon_src`.
"""

from __future__ import annotations

import io
from collections.abc import Iterable
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

from afterglow_frame import BrandTheme, PortableDocument
from afterglow_frame import builders as b

from otae_bot.infrastructure.rendering.afterglow import data_uri, render_png, svg_uri
from otae_bot.infrastructure.rendering.art_panel import line_height

PROJECT_ROOT = Path(__file__).resolve().parents[2]
#: The base theme: Endfield's palette, radii, shadows and fonts.
CARD_THEME_PATH = Path(__file__).with_name("card_theme.json")
#: The cards' font (the render-server has the same files); the watermark lettering is baked with it.
BOLD_FONT = PROJECT_ROOT / "plugins/endfield/assets/fonts/HarmonyOS_Sans_SC_Bold.ttf"
WIDTH = 1280
#: Device pixels per logical pixel: small cards render at 2x.
PIXEL_RATIO = 2
#: Large cards (tall pages, dozens of embedded images) render at 1.5x: about 56 % of the 2x device pixels, so
#: the render, the request (images baked at this ratio too) and the PNG all shrink (#1144).
LARGE_PIXEL_RATIO = 1.5
#: CSS ``line-height: normal`` of HarmonyOS Sans SC (the design HTML leaves most text at normal).
NORMAL = 1.17

#: The designs' ``linear-gradient(90deg, line 1px, transparent 1px)`` draws at a tile's left edge, the ``0deg``
#: one at its bottom edge: horizontal lines at y = 39, 79, ...
GRID_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" width="40" height="40">'
    '<path d="M0.5 0V40M0 39.5H40" stroke="rgb(29,34,39)" stroke-opacity="0.045" stroke-width="1"/></svg>'
)
CHECK_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" width="12" height="12" viewBox="0 0 12 12">'
    '<path d="M2 6.2l2.6 2.6L10 3.4" fill="none" stroke="#9aa1a7" stroke-width="1.5" '
    'stroke-linecap="round" stroke-linejoin="round"/></svg>'
)

def load_card_theme(colors: dict[str, str] | None = None) -> BrandTheme:
    """``card_theme.json`` with ``colors`` replacing its colour tokens (a plugin's palette); load once per plugin."""
    import json

    data = json.loads(CARD_THEME_PATH.read_text(encoding="utf-8"))
    if colors:
        unknown = set(colors) - set(data["tokens"]["colors"])
        if unknown:
            raise ValueError(f"unknown colour tokens: {sorted(unknown)}")
        data["tokens"]["colors"].update(colors)
    return BrandTheme.model_validate(data)


def profile(width: int = WIDTH, padding: int = 30, pixel_ratio: float = PIXEL_RATIO) -> dict[str, Any]:
    """§2 canvas; ``padding`` round the page (30; the operator detail card keeps its own 32); ``pixel_ratio``
    ``PIXEL_RATIO``, or ``LARGE_PIXEL_RATIO`` for a large card."""
    return {
        "id": "endfield",
        "logicalWidth": width,
        "maxWidth": width,
        "contentPadding": padding,
        "typographyScale": 1,
        "spacingScale": 1,
        "pixelRatio": pixel_ratio,
    }


async def render(document: PortableDocument, *, theme: Any, width: int = WIDTH, padding: int = 30,
                 pixel_ratio: float = PIXEL_RATIO, label: str) -> bytes:
    """Render with the plugin's ``BrandTheme``; ``label`` names the card in the logs (「endfield loadout」).
    A large card passes ``LARGE_PIXEL_RATIO`` and bakes its embedded images at it (:func:`device_px`)."""
    return await render_png(document, theme=theme, profile=profile(width, padding, pixel_ratio), label=label)


def device_px(logical: float, pixel_ratio: float = PIXEL_RATIO) -> int:
    """``logical`` px in device pixels at ``pixel_ratio``: the size to bake an embedded image at."""
    return max(1, round(logical * pixel_ratio))


def rescaled(image: Any, pixel_ratio: float):
    """A Pillow image baked at ``PIXEL_RATIO`` (whole device pixels per logical one), resampled to
    ``pixel_ratio``: pixel work drawn on the 2x grid serves a large card unchanged."""
    if pixel_ratio == PIXEL_RATIO:
        return image
    from PIL import Image

    scale = pixel_ratio / PIXEL_RATIO
    return image.resize((max(1, round(image.width * scale)), max(1, round(image.height * scale))), Image.LANCZOS)


# --- primitives ---------------------------------------------------------------------------------------------------


def _style(values: dict[str, Any]) -> dict[str, Any]:
    """Drop unset values: ``None``, and ``False`` from ``cond and value`` expressions; ``wrap=False`` is a
    real value (keep the text on one line) and stays."""
    return {key: value for key, value in values.items()
            if value is not None and (value is not False or key == "wrap")}


def lh(size: float, line: float | None = None) -> float:
    """A line-height ratio the renderer draws exactly. ``None`` is CSS ``normal`` (Chrome rounds it to whole
    pixels); an explicit ratio lands on the nearest half pixel, one device pixel at 2x: takumi rounds each
    line box up to device pixels, so 23.4px lines would otherwise draw at 24."""
    pixels = normal_px(size) if line is None else round(size * line * 2) / 2
    return line_height(pixels, size)


def normal_px(size: float) -> int:
    """Chrome's ``line-height: normal`` box: hhea ascent and descent, each rounded to whole pixels."""
    return round(_HHEA[0] * size) + round(_HHEA[1] * size)


#: How much lower takumi sets the glyphs in a line box than Chrome did in the designs (px, measured per
#: font size, line height and optionally weight in context: the approved design HTML in Chromium against the
#: card rendered with the same data, per text element; ``None`` is ``normal``).
#: Measured pairs win; any other pair falls back to ``model_drop`` (the font metrics), measure it when it matters. takumi places the baseline with the font's OS/2 metrics (1.056 / 0.271 em),
#: Chrome with hhea (0.928 / 0.244 em) rounded to pixels. Texts are lifted by it, their box kept in place,
#: so baseline-aligned rows of different sizes line up as in the design and stay as tall.
#: A (size, line, weight) key overrides its pair for that weight: Chrome sets Regular ink up to half a pixel
#: lower than Bold at some sizes, takumi does not.
GLYPH_DROP = {
    (14, None): 0, (14, 1.0): 0, (14, 1.15): 0, (14, 1.2): 0.5, (14, 1.35): 0.5, (14, 1.5): 1,
    (15, None): 1, (15, 1.1): 1, (15, 1.56): 1.5, (15, 1.58): 1.5,
    (16, None): 0.5, (16, 1.0): 0, (17, None): 0, (17, 1.4): 1.5, (20, None): 0, (20, 1.15): 1, (62, 1.04): 3,
    (21, 1.5): 2,  # sign-in card status line, measured in context against A_attendance_r4
    # gacha history rows, measured in context against A_gacha_history_r3 (20 rows each)
    (17, None, 400): 1, (18, None, 700): 0, (19, None, 700): 0.5,
    # medal statistics card, measured in context against A_medal_stats_real_r3 (20 medal tiles)
    (28, None): 0.5, (20, 1.4): 0.5, (17, 1.55): 1, (15, 1.55): 1.5,
    # missing-medal card stage labels (当前档位 / 升级后), measured in context against A_medal_missing_real_r5
    (14, 1.4): 1,
    # account detail card weapon names, measured in context against B_account_detail_final (12 rows)
    (18, 1.15): 1,
}


#: HarmonyOS Sans SC vertical metrics (em): Chrome lays lines out with hhea, takumi with OS/2 (win = typo).
_HHEA = (0.928, 0.244)
_OS2 = (1.056, 0.271)


def model_drop(size: float, line: float | None) -> float:
    """``GLYPH_DROP`` for a pair nobody measured yet, from the font metrics: Chrome puts the baseline at
    half-leading + rounded hhea ascent, takumi at half-leading + OS/2 ascent; rounded to half pixels (2x)."""
    pixels = lh(size, line) * size
    ascent, descent = round(_HHEA[0] * size), round(_HHEA[1] * size)
    chrome = (pixels - ascent - descent) / 2 + ascent
    takumi = (pixels - (_OS2[0] + _OS2[1]) * size) / 2 + _OS2[0] * size
    return round((takumi - chrome) * 2) / 2


def lifted(size: float, line: float | None, style: dict[str, Any]) -> dict[str, Any]:
    drop = GLYPH_DROP.get((size, line, style.get("fontWeight")))
    if drop is None:
        drop = GLYPH_DROP.get((size, line))
    if drop is None:
        drop = model_drop(size, line)
    if not drop:
        return style
    top, right, bottom, left = _sides(style.get("margin"))
    return {**style, "margin": [top - drop, right, bottom + drop, left]}


def _sides(value: Any) -> list[float]:
    if value is None:
        return [0, 0, 0, 0]
    if isinstance(value, (int, float)):
        return [value] * 4
    values = list(value)
    if len(values) == 2:
        return [values[0], values[1], values[0], values[1]]
    if len(values) == 3:
        return [values[0], values[1], values[2], values[1]]
    return values


def text(content: str, size: float, *, weight: int = 400, color: str = "text", line: float | None = None,
         max_lines: int | None = None, **style: Any):
    """A text run; ``line`` is the unitless CSS line height, ``None`` for ``normal`` (see ``lh``). Glyphs are
    lifted by ``GLYPH_DROP`` so they sit where the browser-rendered designs put them."""
    return b.text(content, max_lines=max_lines, style=lifted(size, line, _style(
        {"fontSize": size, "fontWeight": weight, "color": color, "lineHeight": lh(size, line), **style})))


def row(*children: Any, gap: float = 0, align: str = "center", **style: Any):
    return b.stack(*children, direction="row", style=_style({"gap": gap, "align": align, **style}))


def column(*children: Any, gap: float = 0, **style: Any):
    return b.stack(*children, style=_style({"gap": gap, **style}))


def spacer():
    return b.stack(style={"grow": 1, "gap": 0})


def hline(color: str = "lineSoft"):
    return b.divider(line={"color": color})


def vline(color: str = "line"):
    return b.divider(orientation="vertical", line={"color": color})


# --- page ---------------------------------------------------------------------------------------------------------


def page(*children: Any, header: Any, footer_left: str = "", footer_right: str = "", title: str = "",
         min_height: float | None = None, grid_src: str | None = None) -> PortableDocument:
    """§2: gradient page with a 40px faint grid, 30 around (the profile's contentPadding).
    ``min_height`` is the content's (page padding excluded), for cards that must not get too flat."""
    footer = row(
        text(footer_left, 14, color="text3"), spacer(), text(footer_right, 14, color="text3"),
        padding=[0, 6], margin=[-4, 0, 0, 0],
    ) if footer_left or footer_right else None
    return b.document(
        column(header, *children, footer, gap=16, minHeight=min_height),
        title=title,
        locale="zh-CN",
        background=[
            b.gradient_layer(["#f8f9f6", "#e6eaeb"], angle=135),
            b.image_layer(grid_src or svg_uri(GRID_SVG), repeat=True, size=40),
        ],
    )


# --- header -------------------------------------------------------------------------------------------------------


def head_tag(content: str, *, scale: float = 1):
    """Outlined header tag (counts, states): white 82 %, never yellow; bold like the designs' ``.head``.
    ``scale`` is the header's (wide cards, §5)."""
    return b.stack(
        text(content, 16 * scale, weight=700, color="headTag", line=1.3, letterSpacing=1.9 * scale),
        style={"padding": [5 * scale, 12 * scale], "radius": 6 * scale, "border": {"color": "headLine", "width": 1},
               "gap": 0},
    )


def header_scale(width: int) -> float:
    """§5 宽卡等比放大: a 1600 or 1920 card draws its whole header at width / 1280. Narrower cards (the
    1080-wide usage cards) keep the 1280 header: the rule only grows headers."""
    return max(1.0, width / WIDTH)


#: §5 watermark letter-spacing: -4px at 96px, -3px at 72px (the slim header), i.e. -1/24 em.
WATERMARK_TRACKING = -1 / 24
#: The designs place the watermark's box 24px from the right; its last letter's negative letter-spacing still
#: counts in the box, so the ink overhangs it: measured 3.5px at 96px (HEADHUNT, DAILY) and 2.5 at 72 (SIGN-IN).
WATERMARK_OVERHANG = 3.5 / 96


@lru_cache(maxsize=16)
def _bold_font(size: int):
    from PIL import ImageFont

    return ImageFont.truetype(str(BOLD_FONT), size)


@lru_cache(maxsize=32)
def _watermark_png(word: str, tracking: float = WATERMARK_TRACKING) -> tuple[bytes, int]:
    """The word in HarmonyOS Sans Bold, white, 192px (96 logical at 2x), letter-spaced by ``tracking`` em,
    cropped to its ink."""
    from PIL import Image, ImageDraw

    size = 192
    font = _bold_font(size)
    # Each letter where the kerned run puts it, moved by the letter-spacing of the letters before it.
    starts = [font.getlength(word[:index + 1]) - font.getlength(char) + index * tracking * size
              for index, char in enumerate(word)]
    boxes = [font.getbbox(char) for char in word]
    left = min(start + box[0] for start, box in zip(starts, boxes))
    right = max(start + box[2] for start, box in zip(starts, boxes))
    top, bottom = min(box[1] for box in boxes), max(box[3] for box in boxes)
    image = Image.new("RGBA", (round(right - left), bottom - top), (255, 255, 255, 0))
    draw = ImageDraw.Draw(image)
    for start, char in zip(starts, word):
        draw.text((start - left, -top), char, font=font, fill=(255, 255, 255, 255))
    buffer = io.BytesIO()
    image.save(buffer, format="PNG", compress_level=1)
    return buffer.getvalue(), image.width


def watermark_layer(word: str, size: float = 96, *, bottom: float = 4, right: float = 24,
                    tracking: float = WATERMARK_TRACKING):
    """§5 watermark, a background layer of the header: bottom-right, letters ~4px above the accent line.
    ``right`` is the design's box offset; the ink overhangs it by ``WATERMARK_OVERHANG`` at the usual
    ``tracking`` — the last letter's spacing counts in the box, so another tracking moves the ink by the
    difference."""
    png, pixel_width = _watermark_png(word, tracking)
    width = pixel_width / 2 * size / 96
    overhang = WATERMARK_OVERHANG + (WATERMARK_TRACKING - tracking)
    offset = round((right - overhang * size) * 2) / 2
    return b.image_layer(data_uri(png, "image/png"), size=round(width, 1), opacity=0.048,
                         position={"x": "end", "y": "end", "offsetX": offset, "offsetY": bottom})


def _half(value: float) -> float:
    """Half pixels: one device pixel at 2x."""
    return round(value * 2) / 2


def header_avatar(src: str | None, *, fallback: str = "", scale: float = 1):
    """§5 header avatar: 96px, radius 16, --avatar-bg, a 2px ring of white 14 % outside the box (``.x-avatar``);
    the image covers it. Without an image, ``fallback`` in 18px --head-text-2. ``scale`` is the header's."""
    size = 96 * scale
    content = (b.image(src, alt="", fit="cover", style={"width": size, "height": size}) if src
               else fallback and text(fallback, 18 * scale, weight=700, color="headText2", line=1))
    # A plain Card clips the image to the radius; its ring is a spread shadow, so it takes no room.
    return b.card(content or None, style={
        "width": size, "height": size, "radius": 16 * scale, "background": "avatarBg", "padding": 0, "gap": 0,
        "shrink": 0, "align": "center", "justify": "center",
        "shadow": f"0 0 0 {_half(2 * scale)}px rgba(255,255,255,0.14)",
    })


def header(title: str, *, kicker: str, watermark: str, subtitle: str | None = None, side: Any = None,
           slim: bool = False, accent: str = "accent", bottom_padding: int | None = None, width: int = WIDTH,
           align: str = "start", below: Any = None, avatar: Any = None):
    """§5 header: dark rounded block, kicker / title / subtitle on the left, one thing on the right,
    a 7px accent line along the bottom (a real ``border-bottom``, so it bends up the rounded corners),
    the watermark in the bottom-right corner under the right-side content.

    ``width`` is the card's: on 1600 / 1920 cards the whole header grows by width / 1280 (§5 宽卡等比放大):
    paddings, accent line, kicker, title, subtitle, watermark. A ``head_tag`` on the right takes the same
    ``scale=header_scale(width)``.

    ``align`` is the cross-axis alignment of the left block and the right-side content (``center`` for tall art
    on the right, ``.x-head.has-art``); ``below`` goes under the subtitle in the left block (counts, chips).
    ``avatar`` (a ``header_avatar``) sits left of the text, 24px apart, centred on it.
    """
    s = header_scale(width)
    pad = [24, 32, 22, 32] if slim else [30, 36, 28, 36]
    if bottom_padding is not None:
        pad[2] = bottom_padding
    pad = [_half(value * s) for value in pad]
    kicker_size = (14 if slim else 15) * s
    left = column(
        # The designs' @font-face maps 400–500 to Regular and 600–900 to Bold: their 600 kicker is Bold,
        # their 500 subtitle Regular.
        text(kicker, kicker_size, weight=700, color="headText3", letterSpacing=kicker_size * 0.24),
        text(title, (36 if slim else 44) * s, weight=700, color="headText", line=1.1,
             margin=[_half((6 if slim else 8) * s), 0, 0, 0]),
        subtitle and text(subtitle, 19 * s, weight=400, color="headText2", margin=[_half(8 * s), 0, 0, 0]),
        below,
        grow=1, minWidth=0,
    )
    if avatar is not None:
        left = row(avatar, left, gap=_half(24 * s), align="center", grow=1, minWidth=0)
    right = side is not None and column(side, align="end", shrink=0)
    return b.stack(
        row(left, right, gap=_half(24 * s), align=align),
        background=[watermark_layer(watermark, (72 if slim else 96) * s, bottom=_half((2 if slim else 4) * s),
                                    right=_half(24 * s))],
        style={
            "background": "head", "radius": 18, "padding": pad, "shadow": "head", "gap": 0,
            "border": {"bottom": {"width": _half(7 * s), "color": accent}},
        },
    )


# --- panels -------------------------------------------------------------------------------------------------------


def panel(*children: Any, padding=(26, 28), gap: float = 16):
    """§6 panel: white, radius 18, panel shadow."""
    return b.stack(*children, style={"background": "panel", "radius": 18, "shadow": "panel",
                                     "padding": list(padding), "gap": gap})


def list_panel(*children: Any, highlight: bool = False):
    """§6 list panel: one account / entry per panel, 8px left bar bending along the rounded corners;
    --fill for every panel, --accent only for a state the user should act on."""
    return b.stack(*children, style={
        "background": "panel", "radius": 18, "shadow": "panel", "gap": 0,
        "border": {"left": {"width": 8, "color": "accent" if highlight else "fill"}},
    })


def section_title(title: str, count: str | None = None):
    """§6 section title: 28/800, a hairline fading out after it, optional count on the right."""
    fade = b.stack(style={"grow": 1, "height": 1, "background": "transparent", "gap": 0},
                   background=[b.gradient_layer(["#e1e6ea", "rgba(225,230,234,0)"], angle=90)])
    # ``.x-sect`` leaves the line height at normal: a 33px line, not 1.2.
    return row(text(title, 28, weight=700), fade, count and text(count, 17, color="text3"), gap=16)


def stat_block(items: Iterable[tuple[str, str, str | None]], *, label: float = 16, value: float = 42,
               padding=(18, 22)):
    """§6 stat block (``.x-stats``): cells of equal width on --block, 1px --line between; label 16 (600, so
    Bold), value 42 at line height 1.05, note 14, each 6px under the one above. A card may set smaller
    ``label`` / ``value`` sizes and ``padding`` (the account detail card: 15 / 30, 14 / 18)."""
    cells: list[Any] = []
    for index, (caption, number, note) in enumerate(items):
        if index:
            cells.append(vline())
        cells.append(column(
            text(caption, label, weight=700, color="text2"),
            text(number, value, weight=700, line=1.05, margin=[6, 0, 0, 0]),
            note and text(note, 14, color="text3", margin=[6, 0, 0, 0]),
            # ``flex: 1``: every cell the same width, whatever its text.
            width=0, grow=1, minWidth=0, padding=list(padding),
        ))
    return row(*cells, align="stretch", background="block", radius=14)


def bar(fraction: float | None, *, height: int = 10, highlight: bool = False, track: str = "track"):
    """§6 progress bar: track + fill (--fill; --accent only for the current / key item)."""
    share = 0.0 if fraction is None else max(0.0, min(1.0, fraction))
    fill = share > 0 and b.stack(style={
        "width": f"{share * 100:.2f}%", "height": height, "radius": height / 2,
        "background": "accent" if highlight else "fill", "gap": 0,
    })
    return b.stack(fill, style={"height": height, "radius": height / 2, "background": track, "gap": 0})


TagKind = Literal["solid", "soft", "line", "bad", "dark"]


def tag(content: str, kind: TagKind = "soft", size: int = 15):
    """§6 tags, radius 6: solid yellow (CURRENT-like only), soft, line, bad, dark (--fill, e.g. Lv)."""
    looks: dict[str, Any] = {
        "solid": {"background": "accent", "color": "accentInk"},
        "soft": {"background": "block2", "color": "text2"},
        "line": {"background": "panel", "color": "text2", "border": {"color": "line", "width": 1}},
        "bad": {"background": "rgba(214,69,58,0.1)", "color": "bad"},
        "dark": {"background": "fill", "color": "#ffffff"},
    }[kind]
    color = looks.pop("color")
    return b.stack(text(content, size, weight=700, color=color, line=1.4),
                   style={"padding": [4, 14 if kind == "solid" else 12], "radius": 6, "gap": 0, **looks})


def error_block(message: str):
    """§6 error: --bad-soft, radius 14, red text after a circled exclamation mark."""
    mark = b.stack(text("!", 16, weight=700, color="bad", line=1),
                   style={"width": 28, "height": 28, "radius": 14, "border": {"color": "bad", "width": 1.5},
                          "align": "center", "justify": "center", "gap": 0, "shrink": 0})
    return row(mark, text(message, 17, color="bad", line=1.5, shrink=1, minWidth=0),
               gap=14, background="badSoft", radius=14, padding=[18, 22])


def empty_block(message: str):
    return row(text(message, 17, color="text3"), justify="center", background="block", radius=14, padding=[44, 24])


def frame(content: Any, size: int = 56, *, outline: bool = True):
    """§6 avatar / icon frame: 72 / 56 / 40 (48 for list identities), --block ground, 1px frame line."""
    radius = {72: 14, 56: 12, 48: 10, 40: 10}.get(size, 10)
    return b.stack(content, style=_style({"width": size, "height": size, "radius": radius, "background": "block2",
                                          "border": outline and {"width": 1, "color": "frameLine"},
                                          "align": "center", "justify": "center", "gap": 0, "shrink": 0}))


def check_icon(size: int = 12):
    """HarmonyOS Sans has no ✓."""
    return b.image(svg_uri(CHECK_SVG), alt="", style={"width": size, "height": size, "shrink": 0})


# --- baked pixel effects ------------------------------------------------------------------------------------------


@lru_cache(maxsize=64)
def baked_icon_src(path: str, effect: Literal["gray-multiply", "silhouette"], rotate: float = 0) -> str:
    """A local icon with a CSS-only effect baked in, as a data URI.

    ``gray-multiply``: ``filter: grayscale(1) contrast(1.1); mix-blend-mode: multiply`` on a light
    ground: grey levels become black ink with alpha, so the near-white screenshot ground disappears.
    ``silhouette``: ``filter: brightness(0)``, black keeping the alpha. ``rotate`` in degrees (CSS sense).
    """
    from PIL import Image, ImageEnhance, ImageOps

    with Image.open(path) as source:
        image = source.convert("RGBA")
    if effect == "gray-multiply":
        gray = ImageEnhance.Contrast(ImageOps.grayscale(image.convert("RGB"))).enhance(1.1)
        alpha = ImageOps.invert(gray)
        ink = Image.new("RGBA", image.size, (0, 0, 0, 0))
        ink.putalpha(Image.composite(alpha, Image.new("L", image.size, 0), image.getchannel("A")))
        image = ink
    else:
        black = Image.new("RGBA", image.size, (0, 0, 0, 255))
        black.putalpha(image.getchannel("A"))
        image = black
    if rotate:
        image = image.rotate(-rotate, resample=Image.BICUBIC, expand=True)
    buffer = io.BytesIO()
    image.save(buffer, format="PNG", compress_level=1)
    return data_uri(buffer.getvalue(), "image/png")


__all__ = [
    "CARD_THEME_PATH",
    "GLYPH_DROP",
    "LARGE_PIXEL_RATIO",
    "PIXEL_RATIO",
    "WIDTH",
    "baked_icon_src",
    "bar",
    "check_icon",
    "column",
    "device_px",
    "empty_block",
    "error_block",
    "frame",
    "head_tag",
    "header",
    "header_avatar",
    "header_scale",
    "hline",
    "lh",
    "lifted",
    "line_height",
    "list_panel",
    "load_card_theme",
    "page",
    "panel",
    "profile",
    "render",
    "rescaled",
    "row",
    "section_title",
    "spacer",
    "stat_block",
    "tag",
    "text",
    "vline",
    "watermark_layer",
]
