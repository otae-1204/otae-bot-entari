"""干员详情卡（/ef 干员 <名>）：Afterglow 版，定稿 r10
（/home/otae/style_audit/out/restyle_C/operator_detail/after_operator_{jue,minghe}_r10.png）。

1600 宽，独立版式（规范 §9）：396px 深炭表头（立绘向左淡出，不放水印）、技能卡两列网格（双形态技能
内容多时跨整行「左说明｜右固定值 + 一张统一数值表」）、底部左天赋右潜能。数据取
``OperatorView.detail``（AKEData，按形态整理，见 ``catalog/operator_detail.py``）；其他来源没有
detail 时由旧的 ``SkillView`` 拼出同样结构（单形态，无主副属性）。

渲染器做不到的像素效果都在 Pillow 里预先做好并缓存：表头底色（115° 渐变 + 椭圆黄光晕）连同
立绘（投影 + 左侧渐隐遮罩）烘成一张 JPEG；星标、潜能星的投影；职业图标的白色剪影；词条图标
按设计稿 1.25em 的比例重新留白（渲染器把行内图标画成 1em 高）。注释里的 ``.xxx`` 是设计稿的 CSS 类。
"""

from __future__ import annotations

import asyncio
import colorsys
import hashlib
import io
import math
import re
from collections import OrderedDict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Any

from afterglow_frame import PortableDocument
from afterglow_frame import builders as b
from loguru import logger

from otae_bot.infrastructure.rendering.afterglow import data_uri, sniff_image_type, svg_uri
from otae_bot.infrastructure.rendering.art_panel import line_height

from ..catalog.models import (
    OperatorDetailView,
    OperatorView,
    SkillDetailView,
    SkillFormView,
    SkillMetricRow,
    TermStyleView,
)
from ..catalog.operator_detail import best_value_index, skill_specs
from ..paths import IMAGE_DIR
from ..richtext import rich_tag_at, stray_rich_tag_len
from ..providers.assets import (
    element_icon_urls,
    operator_portrait_urls,
    profession_icon_urls,
    skill_icon_urls,
    term_icon_urls,
)
from . import shell as ef

WIDTH = 1600
PADDING = 32
GAP = 18
HERO_WIDTH = WIDTH - 2 * PADDING
HERO_HEIGHT = 396
HERO_LINE = 8

PANEL, BLOCK, LINE, LINE_SOFT = "#fefefe", "#f4f6f8", "#e2e6eb", "#eef1f4"
TEXT, TEXT2, TEXT3, ACCENT, BLUE, BODY = "#22262a", "#5a636b", "#8d969e", "#f8d52e", "#1b5fae", "#363e46"
SHADOW = "0 8px 24px rgba(23,27,31,0.065), 0 0 0 1px rgba(23,27,31,0.05)"
#: The page grid of the design: ``linear-gradient(90deg, line 1px, transparent 1px)`` draws at a tile's left
#: edge, the ``0deg`` one at its bottom edge (shell.GRID_SVG has it at the top).
GRID_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" width="40" height="40">'
    '<path d="M0.5 0V40M0 39.5H40" stroke="rgb(29,34,39)" stroke-opacity="0.045" stroke-width="1"/></svg>'
)
TERM_DEFAULT, TERM_FALLBACK, NOTE = "#7a5634", "#ffd000", "#677078"

ELEMENT_COLORS = {"物理": "#68717a", "灼热": "#d65836", "电磁": "#d49b1a", "寒冷": "#3a8ec4", "自然": "#4c9648"}
#: category → (top line, pill ground, pill text)
SKILL_ACCENT = {
    "普攻": ("#5c6670", "#eff2f5", "#4c5660"),
    "战技": ("#2b78b8", "#e8f3fa", "#1c5e94"),
    "连携技": ("#cf9612", "#fdf5d9", "#8c6200"),
    "终结技": ("#c44b45", "#fceceb", "#a6302a"),
}
#: form index → (accent, ground, border, text, pill ground): steel blue, then emerald.
FORM_THEMES = (
    ("#2a6db0", "#f2f7fd", "#d6e6f7", "#184e88", "#e5f0fc"),
    ("#2c8a6b", "#f1faf6", "#ceeadd", "#1b634a", "#e2f5ec"),
)

# --- rich text: the terms of highlight_terms (cards.py), as spans -------------------------------------------------

TEXT_ONLY_TERMS = {"消耗", "法术附着"}
PLAIN_TEXT_TERMS = {"法术脆弱"}
TERM_BOUNDARY_EXCEPTIONS = {"法术脆弱", "法术附着", "寒冷附着", "灼热附着", "电磁附着", "自然附着"}
_NUMBER = re.compile(r"[+-]?\d+(?:\.\d+)?%?|--")
_TAG = re.compile(r"<[^>]+>")


@dataclass(frozen=True, slots=True)
class Look:
    color: str | None = None
    weight: int | None = None
    icon: str | None = None
    term: bool = False


@dataclass(slots=True)
class RichContext:
    styles: dict[str, TermStyleView]
    icons: dict[str, str]
    terms: list[str] = field(default_factory=list)


def _normalize_color(color: object) -> str:
    text = str(color or "").strip()
    match = re.fullmatch(r"#?([0-9a-fA-F]{6})", text)
    return f"#{match.group(1).lower()}" if match else text


def _darken_for_light_ground(color: str) -> str:
    """Game colours are made for a dark ground; bright ones are pulled darker (yellows more)."""
    value = (color or "").strip().lstrip("#")
    if not re.fullmatch(r"[0-9a-fA-F]{6}", value):
        return color
    r, g, b_ = (int(value[i:i + 2], 16) / 255.0 for i in (0, 2, 4))
    if 0.2126 * r + 0.7152 * g + 0.0722 * b_ <= 0.36:
        return f"#{value.lower()}"
    hue, lightness, saturation = colorsys.rgb_to_hls(r, g, b_)
    yellow = 0.08 <= hue <= 0.20
    nr, ng, nb = colorsys.hls_to_rgb(hue, min(lightness, 0.34 if yellow else 0.39),
                                    min(0.86, max(saturation, 0.56 if yellow else 0.48)))
    return f"#{int(nr * 255):02x}{int(ng * 255):02x}{int(nb * 255):02x}"


def term_styles(view: OperatorView) -> dict[str, TermStyleView]:
    """The view's term styles (cards.merged_term_styles: fallbacks, damage types without icons), in calm colours."""
    from .cards import merged_term_styles

    calm: dict[str, TermStyleView] = {}
    for key, style in merged_term_styles(view).items():
        if key == "ba.vup":
            color = BLUE
        elif key == "ba.key":
            color = TEXT
        else:
            color = _darken_for_light_ground(style.color) if style.color else ""
        calm[key] = TermStyleView(style.term, color, style.icon_url)
    return calm


def keyword_terms(view: OperatorView, detail: OperatorDetailView) -> set[str]:
    titles = [skill.title for skill in detail.skills] + [effect.title for effect in view.talents]
    return {title for title in titles if title and len(title) >= 2}


def _boundary_ok(text: str, index: int, term: str) -> bool:
    if term in TERM_BOUNDARY_EXCEPTIONS:
        return True
    before = text[index - 1] if index > 0 else ""
    end = index + len(term)
    after = text[end] if end < len(text) else ""
    if before and re.match(r"[\w一-鿿]", before) and before == term[0]:
        return False
    return not (after and re.match(r"[\w一-鿿]", after) and after == term[-1])


def rich_runs(text: str, context: RichContext, *, plain_terms: bool = True,
              look: Look = Look()) -> list[tuple[str, Look]]:
    """``<@id>…</>`` / ``<#id>…</>`` (nested by depth), plain term names and numbers as runs of a look."""
    runs: list[tuple[str, Look]] = []
    terms = context.terms if plain_terms else []
    index = 0
    while index < len(text):
        tag = rich_tag_at(text, index)
        if tag:
            kind, tag_id, inner, index = tag
            style = context.styles.get(tag_id) or TermStyleView(tag_id, "", "")
            color = _normalize_color(style.color)
            if kind == "#":
                inner_look = Look(color or TERM_DEFAULT, 700, context.icons.get(tag_id) or None, term=True)
            elif tag_id == "ba.info":
                inner_look = Look(NOTE, 500)
            else:
                inner_look = Look(color or look.color, 700)
            runs += rich_runs(inner, context, plain_terms=False, look=inner_look)
            continue
        stray = stray_rich_tag_len(text, index)
        if stray:
            index += stray
            continue
        term = next((t for t in terms if text.startswith(t, index) and _boundary_ok(text, index, t)), "")
        if term:
            if term in PLAIN_TEXT_TERMS:
                runs.append((term, look))
            elif term in TEXT_ONLY_TERMS:
                runs.append((term, Look(TEXT, 700, term=True)))
            else:
                style = context.styles.get(term) or TermStyleView(term, TERM_FALLBACK, "")
                runs.append((term, Look(_normalize_color(style.color) or TERM_DEFAULT, 700,
                                        context.icons.get(term) or None, term=True)))
            index += len(term)
            continue
        number = _NUMBER.match(text, index)
        if number:
            runs.append((number.group(0), Look(BLUE, 700, look.icon, look.term)))
            index = number.end()
            continue
        runs.append((text[index], look))
        index += 1
    return runs


def rich_spans(text: str, context: RichContext, *, plain_terms: bool = True) -> list[Any]:
    """Runs of one look merged; a term keeps its icon on its first run and stays on one line."""
    merged: list[list[Any]] = []
    for value, look in rich_runs(text, context, plain_terms=plain_terms):
        if merged and merged[-1][1] == look:
            merged[-1][0] += value
        else:
            merged.append([value, look])
    spans: list[Any] = []
    previous: Look | None = None
    for value, look in merged:
        # A term's icon goes on its first run only (a number inside a term is a run of its own).
        icon = look.icon if look.icon and not (previous and previous.icon == look.icon and previous.term) else None
        previous = look
        if look == Look():
            spans.append(value)
        else:
            spans.append(b.span(value, icon=icon, color=look.color, font_weight=look.weight,
                                wrap=False if look.term else None))
    return spans


def plain(text: str) -> str:
    return _TAG.sub("", text).strip()


# --- primitives ---------------------------------------------------------------------------------------------------


def _style(**values: Any) -> dict[str, Any]:
    return {key: value for key, value in values.items() if value is not None}


def lh(size: float, line: float | None = None) -> float:
    """A line-height ratio the renderer draws exactly. ``None`` is CSS ``normal`` (Chrome rounds it to whole
    pixels); an explicit ratio lands on the nearest half pixel, one device pixel at 2x: takumi rounds each
    line box up to device pixels, so 23.4px lines would otherwise draw at 24."""
    pixels = round(size * ef.NORMAL) if line is None else round(size * line * 2) / 2
    return line_height(pixels, size)


#: How much lower takumi sets the glyphs in a line box than Chrome did in the design (px, measured per
#: font size and line height). takumi places the baseline with the font's OS/2 metrics (1.056 / 0.271 em),
#: Chrome with hhea (0.928 / 0.244 em) rounded to pixels. Texts are lifted by it, their box kept in place,
#: so baseline-aligned rows of different sizes line up as in the design and stay as tall.
GLYPH_DROP = {
    (14, None): 0, (14, 1.0): 0, (14, 1.15): 0, (14, 1.2): 0.5, (14, 1.35): 0.5, (14, 1.5): 1,
    (15, None): 1, (15, 1.1): 1, (15, 1.56): 1.5, (15, 1.58): 1.5,
    (16, None): 0.5, (16, 1.0): 0, (17, None): 0, (20, None): 0, (20, 1.15): 1, (62, 1.04): 3,
}


def _lifted(size: float, line: float | None, style: dict[str, Any]) -> dict[str, Any]:
    drop = GLYPH_DROP.get((size, line), 0)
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


def t(content: str, size: float, *, weight: int = 400, color: str = TEXT, line: float | None = None,
      max_lines: int | None = None, **style: Any):
    return b.text(content, max_lines=max_lines, style=_lifted(size, line, _style(
        fontSize=size, fontWeight=weight, color=color, lineHeight=lh(size, line), **style)))


def para(text: str, context: RichContext, *, size: float = 15, color: str = BODY, line: float = 1.58,
         plain_terms: bool = True, **style: Any):
    """A paragraph of rich text (``.rt-p``)."""
    return b.text(spans=rich_spans(text, context, plain_terms=plain_terms) or [""],
                  style=_lifted(size, line, _style(fontSize=size, color=color, lineHeight=lh(size, line), **style)))


def row(*children: Any, gap: float = 0, align: str = "center", **style: Any):
    return b.stack(*children, direction="row", style=_style(gap=gap, align=align, **style))


def column(*children: Any, gap: float = 0, **style: Any):
    return b.stack(*children, style=_style(gap=gap, **style))


def clip(*children: Any, layers: list[Any] | None = None, **style: Any):
    """A box that clips its children to its radius (a plain ``Card``), as ``overflow: hidden``."""
    return b.card(*children, background=layers, style={"padding": 0, "gap": 0, "shadow": "none", **_style(**style)})


def share(*items: Any, gap: float, weights: Sequence[float] | None = None, align: str = "stretch"):
    """Side by side as grid ``fr`` tracks: each item ``weights[i]`` of the row, regardless of content."""
    weights = weights or [1] * len(items)
    cells = [b.stack(item, style={"grow": weight, "shrink": 1, "width": 0, "minWidth": 0, "gap": 0})
             for item, weight in zip(items, weights)]
    return row(*cells, gap=gap, align=align)


def icon_box(src: str | None, size: int, radius: int, pad: int, ground: str = "#292929", fallback: str = ""):
    """``.sk-ico`` / ``.tl-ico`` / ``.fm-ico``: a glyph on a dark rounded square."""
    inner = size - 2 * pad
    content = (b.image(src, alt="", fit="contain", style={"width": inner, "height": inner}) if src
               else fallback and t(fallback, 16, weight=700, color="#ffffff", line=1))
    return b.stack(content or None, style={"width": size, "height": size, "radius": radius, "background": ground,
                                           "align": "center", "justify": "center", "gap": 0, "shrink": 0})


def pill(content: str, *, color: str = TEXT, ground: str = "#e9eef3", border: str = "transparent",
         size: int = 14, padding=(2, 8, 3, 8), radius: int = 6, line: float = 1.15, **style: Any):
    """``.rt-tag`` and its kin: a bold word on a tinted ground with a 1px border."""
    return b.stack(t(content, size, weight=700, color=color, line=line, wrap=False),
                   style={"padding": list(padding), "radius": radius, "background": ground, "gap": 0, "shrink": 0,
                          "border": {"width": 1, "color": border}, **_style(**style)})


def form_pill(label: str, forms: dict[str, int] | None):
    if forms and label in forms:
        _, _, border, fg, ground = FORM_THEMES[forms[label] % len(FORM_THEMES)]
        return pill(label, color=fg, ground=ground, border=border)
    return pill(label)


# --- rich text blocks (.rt-*) -------------------------------------------------------------------------------------

_BULLET = re.compile(r"^[-—–•]\s+")
_HEADING = re.compile(r".{2,24}[：:]")
_INFO = re.compile(r"<@ba\.info>(.+)</>")


def blocks(text: str, context: RichContext, *, form: int | None = None, strip_form: str = "",
           forms: dict[str, int] | None = None, plain_terms: bool = True, gap: int = 6):
    """``render_native_blocks``: paragraphs, ``- `` bullets, ``标签：`` clauses / pills / sub-heads, notes."""
    theme = FORM_THEMES[form % len(FORM_THEMES)] if form is not None else None
    lines = [line.strip() for line in (text or "").splitlines() if line.strip()]
    parts: list[Any] = []

    def p(value: str, **style: Any):
        return para(value, context, plain_terms=plain_terms, **style)

    def clause(label: str, body: str):
        return row(form_pill(label, forms), p(body, line=1.56, grow=1, shrink=1, minWidth=0), gap=9, align="baseline")

    index = 0
    while index < len(lines):
        line = lines[index]
        bare = plain(line)
        info = _INFO.fullmatch(line)
        if info:  # .rt-note
            parts.append(b.stack(p(info.group(1), size=14, color=TEXT3, line=1.5),
                                 style={"padding": [6, 10], "radius": 8, "background": "#f6f7f9", "gap": 0}))
        elif _BULLET.match(line):  # .rt-bullet
            dot = b.stack(style={"width": 6, "height": 6, "radius": 3, "background": theme[0] if theme else TEXT3,
                                 "margin": [9, 0, 0, 0], "gap": 0, "shrink": 0})
            parts.append(row(dot, p(_BULLET.sub("", line), line=1.56, grow=1, shrink=1, minWidth=0), gap=8, align="start"))
        elif _HEADING.fullmatch(bare):
            head = bare.rstrip("：:").strip()
            following = lines[index + 1] if index + 1 < len(lines) else ""
            if strip_form and head == strip_form:  # .rt-subdiv: ── 形态专属效果 ────
                if parts:
                    border, fg = (theme[2], theme[3]) if theme else (LINE, TEXT2)
                    parts.append(row(b.stack(style={"width": 10, "height": 1, "background": border, "gap": 0, "shrink": 0}),
                                     t("形态专属效果", 14, weight=700, color=fg, wrap=False),
                                     b.stack(style={"grow": 1, "height": 1, "background": border, "gap": 0}),
                                     gap=8, margin=[2, 0, 0, 0]))
            elif (len(head) <= 6 and following and not _BULLET.match(following) and not _INFO.fullmatch(following)
                  and not _HEADING.fullmatch(plain(following))):
                parts.append(clause(head, following))
                index += 1
            elif len(head) <= 6:  # .rt-subpill
                parts.append(row(form_pill(head, forms), margin=[3, 0, 0, 0]))
            else:  # .rt-subhead
                parts.append(p(line.rstrip("：:"), size=14, color=TEXT, line=1.35, fontWeight=700, margin=[2, 0, 0, 0]))
        else:
            colon = line.find("：")
            head = plain(line[:colon]) if colon > 0 else ""
            body = line[colon + 1:].strip() if colon > 0 else ""
            if 0 < colon < len(line) - 1 and re.fullmatch(r"[一-鿿·・]{2,7}", head) and body:
                parts.append(clause(head, body))
            else:  # .rt-p
                parts.append(p(line))
        index += 1
    return column(*parts, gap=gap) if parts else None


# --- pixel work (Pillow, cached) ----------------------------------------------------------------------------------


def _png(image) -> bytes:
    buffer = io.BytesIO()
    image.save(buffer, format="PNG", optimize=True)
    return buffer.getvalue()


def _open(content: bytes):
    from PIL import Image

    with Image.open(io.BytesIO(content)) as source:
        return source.convert("RGBA")


def _trimmed_square(image):
    from PIL import Image

    box = image.getbbox()
    if box:
        image = image.crop(box)
    side = max(image.size)
    square = Image.new("RGBA", (side, side), (0, 0, 0, 0))
    square.paste(image, ((side - image.width) // 2, (side - image.height) // 2))
    return square


@lru_cache(maxsize=64)
def element_icon_src(content: bytes) -> str:
    """``.spec-emblem img``: the element glyph, trimmed and centred on a square."""
    return data_uri(_png(_trimmed_square(_open(content))), "image/png")


@lru_cache(maxsize=16)
def profession_icon_src(content: bytes) -> str:
    """``.spec-emblem.is-prof img``: ``filter: brightness(0) invert(1) opacity(.92)``, trimmed and centred."""
    from PIL import Image

    image = _trimmed_square(_open(content))
    white = Image.new("RGBA", image.size, (255, 255, 255, 0))
    white.putalpha(image.getchannel("A").point(lambda value: round(value * 0.92)))
    return data_uri(_png(white), "image/png")


#: ``.term-icon``: 1.25em high, ``vertical-align: -.25em``, ``margin: 0 .04em``; the renderer draws a span
#: icon 1em high at -0.15em with 0.15em after it. Term sprites are 44×36 with the glyph in the middle.
_TERM_CSS_EM = 1.25
_TERM_CSS_DROP = 0.25
_TERM_CSS_MARGIN = 0.04
_SPAN_ICON_DROP = 0.15
_SPAN_ICON_AFTER = 0.15
_TERM_WINDOW = 30


@lru_cache(maxsize=128)
def term_icon_src(content: bytes) -> str:
    """A term sprite re-cut so that, drawn 1em high, its glyph has the size and place the design's
    1.25em ``.term-icon`` gives it: same glyph, same colours and proportions, less transparent margin."""
    from PIL import Image

    image = _open(content)
    box = image.getchannel("A").point(lambda value: 255 if value > 16 else 0).getbbox()
    if not box:
        return data_uri(_png(image), "image/png")
    unit = _TERM_CSS_EM / image.height  # em per source pixel in the design
    rows = max(_TERM_WINDOW, box[3] - box[1])  # source pixels the new 1em spans
    # Glyph centre above the baseline in the design, and where it must sit in the new box.
    centre = (box[1] + box[3]) / 2
    centre_em = (_TERM_CSS_EM - _TERM_CSS_DROP) - centre * unit
    top = centre - ((1 - _SPAN_ICON_DROP) - centre_em) * rows
    left = box[0] - (box[0] * unit + _TERM_CSS_MARGIN) * rows
    right = box[2] + ((image.width - box[2]) * unit + _TERM_CSS_MARGIN - _SPAN_ICON_AFTER) * rows
    scale = 4
    big = image.resize((image.width * scale, image.height * scale), Image.LANCZOS)
    canvas = Image.new("RGBA", (max(1, round((right - left) * scale)), rows * scale), (0, 0, 0, 0))
    canvas.paste(big, (round(-left * scale), round(-top * scale)), big)
    return data_uri(_png(canvas), "image/png")


def _shadowed(image, *, size: int, dy: float, blur: float, alpha: float, pad: int,
              color: tuple[int, int, int] = (0, 0, 0), scale: int = 2):
    """``filter: drop-shadow(0 dy blur rgba(color, alpha))`` on an image drawn ``size`` px wide, with ``pad`` px
    of room round it (logical px; the result is ``scale`` times larger)."""
    from PIL import Image, ImageFilter

    side = size * scale
    image = image.resize((side, side), Image.LANCZOS)
    full = (size + 2 * pad) * scale
    mask = Image.new("L", (full, full), 0)
    mask.paste(image.getchannel("A"), (pad * scale, round((pad + dy) * scale)))
    # CSS blur radius = 2 sigma.
    mask = mask.filter(ImageFilter.GaussianBlur(blur / 2 * scale)).point(lambda value: round(value * alpha))
    result = Image.new("RGBA", (full, full), (*color, 0))
    result.putalpha(mask)
    result.alpha_composite(image, (pad * scale, pad * scale))
    return result


STAR_SIZE, STAR_PAD = 34, 6
POTENTIAL_SIZE, POTENTIAL_PAD = 36, 3


@lru_cache(maxsize=1)
def star_src() -> str:
    """``.star-ico``: 34px, ``drop-shadow(0 2px 4px rgba(0,0,0,.45))``."""
    image = _open((IMAGE_DIR / "rarity-star.png").read_bytes())
    return data_uri(_png(_shadowed(image, size=STAR_SIZE, dy=2, blur=4, alpha=0.45, pad=STAR_PAD)), "image/png")


@lru_cache(maxsize=6)
def potential_star_src(level: int) -> str:
    """``.potential-star-img``: 36px, ``drop-shadow(0 1px 2px rgba(23,27,31,.16))``."""
    path = IMAGE_DIR / "potential" / f"wpn_potential_{max(0, min(5, level)):02d}.png"
    if not path.exists():
        return ""
    image = _shadowed(_open(path.read_bytes()), size=POTENTIAL_SIZE, dy=1, blur=2, alpha=0.16,
                      pad=POTENTIAL_PAD, color=(23, 27, 31))
    return data_uri(_png(image), "image/png")


_HERO_CACHE: OrderedDict[str, str] = OrderedDict()


def _bake_hero(portrait: bytes | None) -> bytes:
    """``.op-hero`` ground under its text, at 2x: ``linear-gradient(115deg, #21252a, #2a3037 56%, #1c2025)``,
    ``radial-gradient(ellipse 52% 85% at 72% 48%, rgba(248,213,46,.12), transparent 72%)``, and the portrait
    (``.hero-art-stage``: 920 wide at the right, the 880px image 24px past the right edge and 72px above the
    top, ``drop-shadow(0 18px 28px rgba(0,0,0,.38))``, masked ``transparent → .85 at 20% → opaque at 38%``)."""
    import numpy as np
    from PIL import Image, ImageFilter

    scale = 2
    width, height = HERO_WIDTH * scale, (HERO_HEIGHT - HERO_LINE) * scale
    ys, xs = np.mgrid[0:height, 0:width].astype(np.float32) + 0.5
    angle = math.radians(115)
    dx, dy = math.sin(angle), -math.cos(angle)
    span = abs(width * dx) + abs(height * dy)
    position = ((xs - width / 2) * dx + (ys - height / 2) * dy) / span + 0.5
    stops = (0.0, 0.56, 1.0)
    colours = ((0x21, 0x25, 0x2A), (0x2A, 0x30, 0x37), (0x1C, 0x20, 0x25))
    ground = np.stack([np.interp(position, stops, [c[i] for c in colours]) for i in range(3)], axis=-1)
    radius = np.sqrt(((xs - 0.72 * width) / (0.52 * width)) ** 2 + ((ys - 0.48 * height) / (0.85 * height)) ** 2)
    glow = (0.12 * np.clip(1 - radius / 0.72, 0, 1))[..., None]
    ground = ground * (1 - glow) + np.array([248, 213, 46], dtype=np.float32) * glow
    base = Image.fromarray(np.clip(ground + 0.5, 0, 255).astype(np.uint8), "RGB").convert("RGBA")

    if portrait:
        stage_left = (HERO_WIDTH - 920) * scale
        size = 880 * scale
        art = _open(portrait).resize((size, size), Image.LANCZOS)
        x, y = (HERO_WIDTH + 24 - 880) * scale, -72 * scale
        layer = Image.new("RGBA", (width, height), (0, 0, 0, 0))
        shadow_alpha = Image.new("L", (width, height), 0)
        shadow_alpha.paste(art.getchannel("A"), (x, y + 18 * scale))
        shadow_alpha = shadow_alpha.filter(ImageFilter.GaussianBlur(14 * scale)).point(lambda v: round(v * 0.38))
        layer.putalpha(shadow_alpha)
        visible = art.crop((0, -y, min(size, width - x), min(size, height - y)))
        layer.alpha_composite(visible, (x, 0))
        stage = (np.arange(width, dtype=np.float32) + 0.5 - stage_left) / (920 * scale)
        fade = np.interp(stage, (0.0, 0.2, 0.38, 1.0), (0.0, 0.85, 1.0, 1.0))
        fade[stage < 0] = 0
        alpha = np.asarray(layer.getchannel("A"), dtype=np.float32) * fade[None, :]
        layer.putalpha(Image.fromarray(np.clip(alpha + 0.5, 0, 255).astype(np.uint8), "L"))
        base.alpha_composite(layer)
    buffer = io.BytesIO()
    base.convert("RGB").save(buffer, format="JPEG", quality=90, optimize=True)
    return buffer.getvalue()


def clear_hero_cache() -> int:
    removed = len(_HERO_CACHE)
    _HERO_CACHE.clear()
    return removed


def hero_ground_src(portrait: bytes | None) -> str:
    key = hashlib.sha1(portrait).hexdigest() if portrait else ""
    cached = _HERO_CACHE.get(key)
    if cached is None:
        try:
            baked = _bake_hero(portrait)
        except (OSError, ValueError) as error:  # not a readable image: the ground alone
            logger.warning(f"[endfield] operator portrait unreadable, drawn without it: {error}")
            baked = _bake_hero(None)
        cached = data_uri(baked, "image/jpeg")
        _HERO_CACHE[key] = cached
        while len(_HERO_CACHE) > 8:
            _HERO_CACHE.popitem(last=False)
    else:
        _HERO_CACHE.move_to_end(key)
    return cached


# --- hero (.op-hero) ----------------------------------------------------------------------------------------------

WHITE52 = "rgba(255,255,255,0.52)"


def _spec_pill(label: str, value: str, emblem: Any = None):
    """``.spec-pill``: optional 28px emblem, a small label, a bold value."""
    return row(emblem, t(label, 14, weight=500, color=WHITE52), t(value, 17, weight=700, color="#ffffff"),
               gap=9, padding=[8, 15, 8, 10 if emblem else 15], radius=12, background="rgba(255,255,255,0.08)",
               border={"width": 1, "color": "rgba(255,255,255,0.12)"})


def _emblem(src: str | None, ground: str):
    return b.stack(src and b.image(src, alt="", fit="contain", style={"width": 17, "height": 17}),
                   style={"width": 28, "height": 28, "radius": 8, "background": ground, "align": "center",
                          "justify": "center", "gap": 0, "shrink": 0})


def hero(view: OperatorView, detail: OperatorDetailView, art: "OperatorArt"):
    stars = row(*[b.image(star_src(), alt="", style={"width": STAR_SIZE + 2 * STAR_PAD, "height": STAR_SIZE + 2 * STAR_PAD,
                                                     "margin": [-STAR_PAD] * 4, "shrink": 0})
                  for _ in range(max(1, min(6, view.rarity or 0)))],
                gap=3, margin=[10, 0, 0, 0])
    name = row(t(view.name, 62, weight=700, color="#ffffff", line=1.04, wrap=False),
               t(view.english_name or view.slug, 20, weight=500, color=WHITE52, letterSpacing=0.8, wrap=False),
               gap=18, align="baseline")
    top = column(
        t("ENDFIELD / AKEDATA" if view.source_name == "AKEData" else "ENDFIELD", 16, weight=500,
          color="rgba(255,255,255,0.46)", letterSpacing=4.8),
        column(name, stars, margin=[8, 0, 0, 0]),
    )
    specs = b.stack(
        _spec_pill("元素", view.damage_type, _emblem(art.element, ELEMENT_COLORS.get(view.damage_type, "#68717a"))),
        _spec_pill("职业", view.profession, _emblem(art.profession, "#3a4149")),
        _spec_pill("武器", view.weapon_type),
        _spec_pill(view.species_label or "种族", view.species or "未知"),
        direction="row", wrap=True, style={"gap": 10, "align": "center", "margin": [18, 0, 0, 0]},
    )
    attributes = (detail.main_attribute or detail.sub_attribute) and row(
        row(t("主属性", 14, weight=500, color=WHITE52), t(detail.main_attribute or "--", 16, weight=700, color=ACCENT),
            gap=6, align="baseline"),
        b.stack(style={"width": 1, "height": 14, "background": "rgba(255,255,255,0.18)", "gap": 0, "shrink": 0}),
        row(t("副属性", 14, weight=500, color=WHITE52), t(detail.sub_attribute or "--", 16, weight=700, color="#ffffff"),
            gap=6, align="baseline"),
        gap=10, padding=[6, 14], radius=10, background="rgba(255,255,255,0.07)",
        border={"width": 1, "color": "rgba(255,255,255,0.12)"},
    )
    tags = view.tags and row(*[
        pill(tag, color=ACCENT, ground="rgba(248,213,46,0.16)", border="rgba(248,213,46,0.32)",
             padding=(5, 12, 6, 12), radius=7, line=1) for tag in view.tags], gap=8)
    sub = b.stack(attributes or None, tags or None, direction="row", wrap=True,
                  style={"gap": 10, "align": "center", "margin": [10, 0, 0, 0]})
    info = column(top, ef.spacer(), column(specs, sub), width=720, padding=[34, 44, 32, 44])
    return clip(
        row(info, align="stretch", grow=1),
        layers=[b.image_layer(hero_ground_src(art.portrait), fit="fill")],
        height=HERO_HEIGHT, radius=22, background="#21252a",
        border={"bottom": {"width": HERO_LINE, "color": ACCENT}},
        shadow="0 16px 38px rgba(23,27,31,0.15)",
    )


# --- skills (.sk-card) --------------------------------------------------------------------------------------------


def _head_spec(label: str, value: str):
    """``.hd-spec``: white chip with a 1px line."""
    return row(t(label, 14, weight=500, color=TEXT3, wrap=False), t(value, 14, weight=700, wrap=False, tabularNumbers=True),
               gap=5, padding=[4, 10, 5, 10], radius=7, background="#ffffff", border={"width": 1, "color": LINE},
               shrink=0)


def _body_specs(specs: list[tuple[str, str, int]], forms: list[SkillFormView]):
    """``.sk-body-specs`` (flat chips) or, when a form has its own constants, ``.spec-groups`` rows."""
    if not specs:
        return None
    if len(forms) < 2 or all(form < 0 for _, _, form in specs):
        chips = [row(t(label, 14, weight=500, color=TEXT2, wrap=False), t(value, 14, weight=700, wrap=False, tabularNumbers=True),
                     gap=5, padding=[4, 10, 5, 10], radius=7, background=BLOCK, shrink=0)
                 for label, value, _ in specs]
        return b.stack(*chips, direction="row", wrap=True, style={"gap": 6, "align": "center"})
    groups = [(-1, "通用")] + [(index, form.name) for index, form in enumerate(forms)]
    parts: list[tuple[Any, Any]] = []
    for index, name in groups:
        own = [(label, value) for label, value, form in specs if form == index]
        if not own:
            continue
        if index < 0:
            label_pill = pill(name, color=TEXT2, ground="#e9edf2", padding=(2, 0, 3, 0), align="center")
        else:
            _, _, border, fg, ground = FORM_THEMES[index % len(FORM_THEMES)]
            label_pill = pill(name, color=fg, ground=ground, border=border, padding=(2, 0, 3, 0), align="center")
        items = b.stack(*[row(t(label, 14, weight=500, color=TEXT2, wrap=False),
                              t(value, 14, weight=700, wrap=False, tabularNumbers=True), gap=5, align="baseline")
                          for label, value in own],
                        direction="row", wrap=True, style={"gap": 14, "align": "center", "grow": 1, "shrink": 1, "minWidth": 0})
        parts.append((b.stack(label_pill, style={"width": 68, "shrink": 0, "gap": 0}), items))
    rows = [row(label, items, gap=10, padding=[7, 11],
                border=None if index == len(parts) - 1 else {"bottom": {"width": 1, "color": LINE_SOFT}})
            for index, (label, items) in enumerate(parts)]
    return clip(*rows, radius=10, background="#fafbfc", border={"width": 1, "color": LINE})


KEY_WEIGHT = 1.85  # grid-template-columns: minmax(175px, 1.85fr) repeat(4, minmax(60px, 1fr))


def _cell(content: Any, *, grow: float, best: bool = False, header: bool = False, key: bool = False,
          last: bool = False):
    padding = [7, 8, 7, 12] if key else ([7, 8] if header else [7, 6])
    ground = None
    if best:
        ground = "#e6effa" if header else "#f2f7fd"
    elif header:
        ground = "#f3f5f8"
    return b.stack(content, style=_style(grow=grow, shrink=1, width=0, minWidth=0, padding=padding, background=ground,
                                         justify="center", align="start" if key else "center", gap=0))


def metric_table(rows: list[SkillMetricRow], forms: list[SkillFormView], title: str, labels: list[str]):
    """``.mt-tbl``: one table per skill; with forms, grouped 通用 → 形态 by full-width rows; best value in blue."""
    if not rows:
        return None
    last_column = len(labels) - 1
    entries: list[tuple[str, Any, int]] = []  # ("value", metric, -) / ("group", name, form)
    if len(forms) >= 2 and any(metric.form >= 0 for metric in rows):
        shared = [metric for metric in rows if metric.form < 0]
        if shared:
            entries += [("group", "通用", -1)] + [("value", metric, -1) for metric in shared]
        for index, form in enumerate(forms):
            own = [metric for metric in rows if metric.form == index]
            if own:
                entries += [("group", form.name, index)] + [("value", metric, index) for metric in own]
    else:
        entries = [("value", metric, -1) for metric in rows]

    lines: list[Any] = [row(
        _cell(t(title, 14, weight=700, color=TEXT3, wrap=False), grow=KEY_WEIGHT, header=True, key=True),
        *[_cell(t(label, 14, weight=700, color=BLUE if index == last_column else TEXT3, wrap=False),
                grow=1, header=True, best=index == last_column)
          for index, label in enumerate(labels)],
        align="stretch", border={"bottom": {"width": 1, "color": LINE}},
    )]
    for position, (kind, item, form) in enumerate(entries):
        line = None if position == len(entries) - 1 else {"bottom": {"width": 1, "color": LINE_SOFT}}
        if kind == "group":  # .mt-grp
            ground, fg = ("#f5f7f9", TEXT2) if form < 0 else FORM_THEMES[form % len(FORM_THEMES)][1:4:2]
            lines.append(row(t(item, 14, weight=700, color=fg, line=1.2), padding=[5, 12], background=ground, border=line))
            continue
        best = best_value_index(item)
        lines.append(row(
            _cell(t(item.name, 14, weight=500, color=TEXT2), grow=KEY_WEIGHT, key=True),
            *[_cell(t(value, 14, weight=700 if index == best else 500, color=BLUE if index == best else TEXT,
                      wrap=False, tabularNumbers=True), grow=1, best=index == best)
              for index, value in enumerate(item.values)],
            align="stretch", border=line,
        ))
    return clip(*lines, radius=10, background="#ffffff", border={"width": 1, "color": LINE})


def _form_box(form: SkillFormView, index: int, context: RichContext, icons: dict[str, str], compact: bool):
    """``.fm-box``: a tinted box per form with its icon and name on a white head."""
    accent, ground, border, fg, _ = FORM_THEMES[index % len(FORM_THEMES)]
    head = row(icon_box(icons.get(form.icon_id), 24, 6, 3, "#262b31") if icons.get(form.icon_id) else None,
               t(form.name, 15, weight=700, color=fg, line=1.1),
               gap=8, padding=[8, 12], background="rgba(255,255,255,0.82)",
               border={"bottom": {"width": 1, "color": border}})
    body = blocks(form.description, context, form=index, strip_form=form.name)
    return clip(head, body and b.stack(body, style={"padding": [9, 12, 10, 12] if compact else [10, 13, 11, 13], "gap": 0}),
                radius=12, background=ground, border={"width": 1.5, "color": border}, grow=1)


def is_wide(skill: SkillDetailView) -> bool:
    """A two-form skill with much text or many values takes the whole row (mechanics | values)."""
    if len(skill.forms) < 2:
        return False
    return sum(len(plain(form.description)) for form in skill.forms) >= 160 or len(skill.metrics) >= 6


def skill_card(skill: SkillDetailView, icons: dict[str, str], context: RichContext, labels: list[str], *, full: bool):
    bar, pill_ground, pill_fg = SKILL_ACCENT.get(skill.category, ("#5c6670", "#eff2f5", "#4c5660"))
    head_specs, body_specs, scaling = skill_specs(skill)
    head = row(
        row(icon_box(icons.get(skill.skill_id), 42, 11, 6, fallback=skill.category[:1]),
            t(skill.title, 20, weight=700, line=1.15, wrap=False),
            pill(skill.category, color=pill_fg, ground=pill_ground, padding=(3, 9, 4, 9), line=1),
            gap=11, shrink=0),
        ef.spacer(),
        head_specs and row(*[_head_spec(label, value) for label, value in head_specs], gap=6, shrink=0),
        gap=12, padding=[15, 22, 14, 22], background="#f8f9fb", border={"bottom": {"width": 1, "color": LINE_SOFT}},
    )
    description = blocks(skill.description, context)
    title = "技能倍率" if scaling and all("倍率" in metric.name for metric in scaling) else "技能数值"
    table = metric_table(scaling, skill.forms, title, labels)
    specs = _body_specs(body_specs, skill.forms)
    if full and len(skill.forms) >= 2:  # .sk-wide-split: mechanics | values
        short = all(len(plain(form.description)) <= 70 for form in skill.forms)
        boxes = [_form_box(form, index, context, icons, len(skill.description) > 40) for index, form in enumerate(skill.forms)]
        left = column(description, share(*boxes, gap=10) if short else column(*boxes, gap=10), gap=10)
        right = column(specs, table, gap=10, padding=[0, 0, 0, 20], border={"left": {"width": 1, "color": LINE_SOFT}})
        body = share(left, right, gap=20, weights=(1.06, 0.94), align="start")
    elif len(skill.forms) >= 2:
        boxes = [_form_box(form, index, context, icons, True) for index, form in enumerate(skill.forms)]
        body = column(description, share(*boxes, gap=10), specs, table, gap=12)
    else:
        body = column(description, specs, table, gap=12)
    return clip(head, b.stack(body, style={"padding": [16, 22, 18, 22], "gap": 0, "grow": 1}),
                radius=18, background=PANEL, border={"top": {"width": 4, "color": bar}}, shadow=SHADOW, grow=1)


def skill_grid(skills: list[SkillDetailView], icons: dict[str, str], context: RichContext, labels: list[str]):
    """``.sk-grid``: two columns of equal-height cards; a wide card, or the odd one out before it, spans the row."""
    wide = [is_wide(skill) for skill in skills]
    full = list(wide)
    start = None
    for index, flag in enumerate([*wide, True]):
        if not flag:
            start = index if start is None else start
        elif start is not None:
            if (index - start) % 2 == 1:
                full[index - 1] = True
            start = None
    rows: list[Any] = []
    waiting: list[Any] = []
    for skill, spans_row in zip(skills, full):
        card = skill_card(skill, icons, context, labels, full=spans_row)
        if spans_row:
            rows.append(card)
            continue
        waiting.append(card)
        if len(waiting) == 2:
            rows.append(share(*waiting, gap=16))
            waiting = []
    if waiting:
        rows.append(share(*waiting, gap=16))
    return column(*rows, gap=16)


# --- talents | potentials (.bot-row) ------------------------------------------------------------------------------


def _list_items(items: list[Any], *, pad: int):
    """Items with a hairline between them: the first 2 from the top, the last flush with the bottom."""
    out = []
    for index, item in enumerate(items):
        last = index == len(items) - 1
        out.append(b.stack(item, style=_style(padding=[2 if index == 0 else pad, 0, 0 if last else pad, 0], gap=0,
                                              border=None if last else {"bottom": {"width": 1, "color": LINE_SOFT}})))
    return column(*out)


def _panel(title: str, note: str, body: Any):
    """``.x-panel`` with its ``.panel-head``."""
    head = row(t(title, 20, weight=700), ef.spacer(), t(note, 14, weight=500, color=TEXT3), gap=10, padding=[0, 0, 10, 0],
               border={"bottom": {"width": 1, "color": LINE_SOFT}})
    return column(head, body, gap=12, background=PANEL, radius=18, shadow=SHADOW, padding=[20, 24, 20, 24], grow=1)


def talents(view: OperatorView, detail: OperatorDetailView, icons: dict[str, str], context: RichContext,
            forms: dict[str, int]):
    items = []
    for effect in view.talents:
        text = detail.talent_texts.get(effect.effect_id) or effect.description
        items.append(column(
            row(icon_box(icons.get(f"talent:{effect.effect_id}"), 36, 9, 5, fallback="T"), t(effect.title, 17, weight=700), gap=11),
            blocks(text, context, forms=forms),
            gap=8,
        ))
    return _panel("天赋效果", f"{len(view.talents)} 项", _list_items(items, pad=12))


def potentials(view: OperatorView, detail: OperatorDetailView, context: RichContext, forms: dict[str, int]):
    items = []
    for level, effect in enumerate(view.potentials, 1):
        match = re.match(r"^(P\d+)\s*(.*)$", effect.title.strip())
        code, name = (match.group(1), match.group(2)) if match else (f"P{level}", effect.title)
        star = potential_star_src(level)
        items.append(row(
            star and b.image(star, alt="", style={"width": POTENTIAL_SIZE + 2 * POTENTIAL_PAD,
                                                  "height": POTENTIAL_SIZE + 2 * POTENTIAL_PAD, "shrink": 0,
                                                  "margin": [1 - POTENTIAL_PAD, -POTENTIAL_PAD, -POTENTIAL_PAD, -POTENTIAL_PAD]}),
            column(row(t(code, 14, weight=700, color="#b07d00", tabularNumbers=True), t(name, 16, weight=700), gap=8,
                       align="baseline"),
                   blocks(detail.potential_texts.get(level) or effect.description, context, forms=forms, gap=5),
                   gap=4, grow=1, shrink=1, minWidth=0),
            gap=12, align="start",
        ))
    return _panel("潜能效果", f"P1 — P{len(view.potentials)}", _list_items(items, pad=10))


# --- data from other sources --------------------------------------------------------------------------------------


def detail_from_view(view: OperatorView) -> OperatorDetailView:
    """FZ / Warfarin views carry no per-form data: the metric rows the old card showed (``skill_metric_rows``);
    a row named after a form (``阵诀·智伤害倍率``) goes to that form, the form texts become form boxes."""
    from .cards import skill_metric_rows

    skills = []
    labels: list[str] = []
    for skill in view.skills:
        labels = labels or [level.label for level in skill.levels[:4]]
        forms = [SkillFormView(name, name, "", text) for name, text in skill.form_descriptions] \
            if len(skill.form_descriptions) >= 2 else []
        rows = []
        for name, values in skill_metric_rows(skill):
            form = next((index for index, item in enumerate(forms) if name.startswith(item.name)), -1)
            label = (name[len(forms[form].name):].strip(" ·：:") or name) if form >= 0 else name
            rows.append(SkillMetricRow(label, ["" if value == "--" else value for value in values], form=form,
                                       cooldown=label.startswith("冷却")))
        header: list[tuple[str, str]] = []
        if skill.category == "终结技" and skill.levels:
            last = skill.levels[-1]
            cost = last.cost if last.cost not in ("", "--") else last.values.get("所需能量", "")
            if cost and cost != "--":
                header.append(("所需能量", cost))
            cooldowns = {level.cooldown for level in skill.levels if level.cooldown not in ("", "--")}
            if len(cooldowns) == 1:
                header.append(("冷却", cooldowns.pop()))
        description = skill.description
        if skill.form_descriptions and not forms:
            description = "\n".join([description, *(f"{name}：{text}" for name, text in skill.form_descriptions)])
        skills.append(SkillDetailView(skill.skill_id, skill.title, skill.category, skill.icon_id, description.strip(),
                                      header, rows, forms, skill.icon_fallbacks))
    detail = OperatorDetailView(skills=skills)
    if labels:
        detail.level_labels = labels
    return detail


# --- images -------------------------------------------------------------------------------------------------------


@dataclass(slots=True)
class OperatorArt:
    """Images of one card, ready for the document (data URIs), and the portrait bytes."""

    icons: dict[str, str] = field(default_factory=dict)
    terms: dict[str, str] = field(default_factory=dict)
    element: str | None = None
    profession: str | None = None
    portrait: bytes | None = None


def image_groups(view: OperatorView, detail: OperatorDetailView, styles: dict[str, TermStyleView],
                 used_terms: Iterable[str]) -> dict[str, tuple[str, ...]]:
    """Candidate URLs per image of the card, first one preferred (the asset lane takes them in order)."""
    groups: dict[str, tuple[str, ...]] = {}
    for skill in detail.skills:
        groups[skill.skill_id] = skill_icon_urls(skill.icon_id, *skill.icon_fallbacks)
        for form in skill.forms:
            if form.icon_id:
                groups[form.icon_id] = skill_icon_urls(form.icon_id)
    for effect in view.talents:
        groups[f"talent:{effect.effect_id}"] = skill_icon_urls(effect.icon_url, *effect.icon_fallbacks)
    for term in used_terms:
        style = styles.get(term)
        if style and style.icon_url:
            urls = term_icon_urls(style.icon_url)
            if urls:
                groups[f"term:{term}"] = urls
    groups["element"] = element_icon_urls(view.damage_type)
    groups["profession"] = profession_icon_urls(view.profession)
    return {key: urls for key, urls in groups.items() if urls}


def portrait_urls(view: OperatorView) -> tuple[str, ...]:
    return operator_portrait_urls(view.operator_id, view.portrait_url)


def used_terms(texts: Iterable[str], styles: dict[str, TermStyleView]) -> set[str]:
    joined = "\n".join(texts)
    used = {term for term in styles if term and term in joined}
    used.update(re.findall(r"<[@#]([A-Za-z0-9_.-]+)>", joined))
    return used


def card_texts(view: OperatorView, detail: OperatorDetailView) -> list[str]:
    texts = [skill.description for skill in detail.skills]
    texts += [form.description for skill in detail.skills for form in skill.forms]
    texts += [detail.talent_texts.get(effect.effect_id) or effect.description for effect in view.talents]
    texts += [detail.potential_texts.get(level) or effect.description for level, effect in enumerate(view.potentials, 1)]
    return texts


def prepare_art(contents: dict[str, bytes], portrait: bytes | None) -> OperatorArt:
    """Image bytes by group key → the card's sources (Pillow work: run it off the event loop).
    Bytes that are no image leave their slot empty."""
    art = OperatorArt(portrait=portrait)
    for key, content in contents.items():
        if not content or sniff_image_type(content) is None:
            continue
        try:
            if key.startswith("term:"):
                art.terms[key[5:]] = term_icon_src(content)
            elif key == "element":
                art.element = element_icon_src(content)
            elif key == "profession":
                art.profession = profession_icon_src(content)
            else:
                art.icons[key] = data_uri(content)
        except (OSError, ValueError) as error:  # Pillow: truncated or unreadable image
            logger.debug(f"[endfield] operator card image {key} skipped: {error}")
    return art


# --- document -----------------------------------------------------------------------------------------------------


def operator_document(view: OperatorView, art: OperatorArt) -> PortableDocument:
    detail = view.detail or detail_from_view(view)
    styles = term_styles(view)
    keywords = keyword_terms(view, detail)
    effect_context = RichContext(styles, art.terms, sorted({term for term in (set(styles) | keywords) if term}, key=len, reverse=True))
    skill_context = RichContext(styles, art.terms, sorted({term for term in styles if term}, key=len, reverse=True))
    forms: dict[str, int] = {}
    for skill in detail.skills:
        for index, form in enumerate(skill.forms):
            forms.setdefault(form.name, index)
    footer = row(t("数据来源 AKEData" if view.source_name == "AKEData" else f"数据来源 {view.source_name or 'AKEData'}",
                   15, weight=500, color=TEXT3),
                 ef.spacer(), t(str(view.source_version or "").split("|", 1)[0], 15, weight=500, color=TEXT3),
                 padding=[0, 6])
    bottom = share(talents(view, detail, art.icons, effect_context, forms),
                   potentials(view, detail, effect_context, forms), gap=16, weights=(0.86, 1.14))
    return b.document(
        column(hero(view, detail, art), skill_grid(detail.skills, art.icons, skill_context, detail.level_labels), bottom, footer, gap=GAP),
        title=view.name,
        locale="zh-CN",
        background=[
            b.gradient_layer(["#f8f9f6", "#e6eaeb"], angle=135),
            b.image_layer(svg_uri(GRID_SVG), repeat=True, size=40),
        ],
    )


async def render_operator(view: OperatorView, art: OperatorArt) -> bytes:
    document = await asyncio.to_thread(operator_document, view, art)
    return await ef.render(document, width=WIDTH, padding=PADDING, label="operator")


async def load_art(view: OperatorView) -> OperatorArt:
    """The card's images through the asset lane (the portrait on its own, longer budget), processed off the loop.
    A miss leaves its slot empty and marks the render incomplete (``rendering.health``), so it is not cached."""
    from .cards import _portrait_render_budget, _resolve_asset_groups

    if view.detail is None:
        view.detail = detail_from_view(view)
    detail = view.detail
    styles = term_styles(view)
    groups = image_groups(view, detail, styles, used_terms(card_texts(view, detail), styles))
    (assets, _mapped, sources), (portrait_assets, _portrait_mapped, portrait_sources) = await asyncio.gather(
        _resolve_asset_groups(groups, inline=True),
        _resolve_asset_groups({"portrait": portrait_urls(view)}, inline=True, budget_seconds=_portrait_render_budget()),
    )
    contents = {key: assets.contents.get(url, b"") for key, url in sources.items() if url}
    portrait = portrait_assets.contents.get(portrait_sources.get("portrait", ""), b"") or None
    return await asyncio.to_thread(prepare_art, contents, portrait)


async def draw_operator_card(view: OperatorView) -> bytes:
    """出图：图标与立绘经素材通道取回并内联，Pillow 处理与建文档都在线程里做。"""
    return await render_operator(view, await load_art(view))


__all__ = [
    "OperatorArt",
    "clear_hero_cache",
    "load_art",
    "detail_from_view",
    "draw_operator_card",
    "image_groups",
    "operator_document",
    "portrait_urls",
    "prepare_art",
    "render_operator",
]
