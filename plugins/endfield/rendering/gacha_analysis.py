"""抽卡分析卡 v3（/ef 抽卡）：Afterglow 版，定稿 /home/otae/style_audit/out/restyle_C/gacha_v3/after_r12.png。

1920 宽（定稿宽度；规范 §2 只把 1920 列给丰碑 / 回响，抽卡分析按定稿走），表头按 1920 / 1280 = 1.5 等比放大（§5）。
小标 OFFICIAL、水印 HEADHUNT，右上「同步正常」描边标签与同步时间。

- 总览四格（总数 | 各栏一格，顺序同下方栏）：标题行右侧大数字，一行付费 / 免费，两块分项（期望或角色 / 武器拆分）。
- 栏：特许寻访 | 武器申领 | 重构寻访 + 其他寻访（重构侧栏 0.86 宽；无重构时两栏），版面模型在 gacha/draw.py。
  栏标题下 2px 深线，没有栏底板；每个池一张白卡（12 圆角、1px 浅边）。
- 池头：角色池左半幅立绘向右淡出（Pillow 裁切、淡出后内联），武器池左侧 88px 小图标；名称上方「● CURRENT」，
  右侧总数 / 付费 · 免费 / 垫抽。当期卡下面是保底格。
- 记录行一律 54 高：44px 图标、名字（歪了的后面接实心红「歪」）与「第 n 抽 · 日期」、深灰出货条（5px 圆角、
  最小宽度包住文字，当前累计黄色，赠礼行浅黄底不画条）；免费十连（含加急招募）单独一行，上面一条虚线。
- 分页沿用线上的按栏装箱（draw.paginate_gacha），每块高度直接由本模块的版面常量算出，不再开浏览器测量；
  页脚右侧写页码「2 / 3」。

注释里的 ``.xxx`` 是定稿的 CSS 类。
"""

from __future__ import annotations

import asyncio
import io
from collections.abc import Sequence
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from time import perf_counter
from typing import Any

from afterglow_frame import PortableDocument
from afterglow_frame import builders as b
from loguru import logger

from otae_bot.infrastructure.rendering.afterglow import data_uri
from otae_bot.infrastructure.rendering.pages import render_pages

from ..account.i18n import server_label
from ..gacha import draw as model
from ..gacha.draw import (
    GachaCard,
    GachaColumn,
    GachaRow,
    GachaUnit,
    PityCell,
    PoolHead,
    SummaryTile,
)
from ..gacha.assets import BANNER_FACE_POSITION
from ..gacha.models import GachaAnalysis
from ..gacha.service import format_timestamp
from ..paths import PLUGIN_ROOT
from . import shell as ef

WIDTH = 1920
PADDING = 30
#: A large card (1920 wide, pages up to ~3700 tall, an icon per pull): rendered and its art baked at 1.5x.
PIXEL_RATIO = ef.LARGE_PIXEL_RATIO
CONTENT = WIDTH - 2 * PADDING
SCALE = ef.header_scale(WIDTH)
#: ``main`` children (summary, columns, footer) and the columns themselves: ``var(--s4)``.
GAP = 16

# --- colours ------------------------------------------------------------------------------------------------------

PANEL = "#fefefe"
TRACK = "#e3e8eb"
FILL = "#3f454b"
#: ``.pool-card{box-shadow:0 0 0 1px var(--line),0 4px 14px rgba(23,27,31,.05)}``.
CARD_SHADOW = "0 0 0 1px #e1e6ea, 0 4px 14px rgba(23,27,31,0.05)"
#: ``box-shadow: inset 0 0 0 1px var(--frame-line)`` on the 44px frames.
FRAME_LINE = "inset 0 0 0 1px rgba(23,27,31,0.08)"

# --- geometry (logical px, the design's) --------------------------------------------------------------------------

#: ``.pool-head``: min-height 96, padding 10 / 14; left padding max(34%, 236px) beside a portrait,
#: 104 beside a weapon icon (88px box 10 from the edge).
HEAD_MIN = 96
HEAD_PAD = 10
HEAD_SIDE = 14
PORTRAIT_SHARE, PORTRAIT_MIN = 0.40, 250          # .pool-banner width max(40%, 250px)
FACE_IN_BOX = 0.55                                  # the face centre, as a share of the head box height
PORTRAIT_TEXT_SHARE, PORTRAIT_TEXT_MIN = 0.34, 236
WEAPON_BOX, WEAPON_INSET, WEAPON_PAD = 88, 10, 6
FRAME_RADIUS = 10
#: ``.pull-bars{gap:8px;padding:10px}``; every pull row 54 high.
BARS_PAD = 10
ROW_GAP = 8
ROW = 54
THUMB = 44
NAME_SHARE, NAME_MIN, NAME_MAX = 0.38, 140, 260   # clamp(140px, 38%, 260px)
BAR = 34
BAR_MIN = 76                                       # .bar-fill{min-width:76px}
BAR_TEXT_LEFT = 19                                 # .bar-value left 10 + padding 9
#: ``.free-row``: margin 0 10 10, padding 10 12 10 0, 1px dashed top line, 14 between its three parts.
FREE_MARGIN = 10
FREE_GAP = 14
FREE_PAD = [10, 12, 10, 0]
#: ``.pity-grid{margin:0 10px}``; ``.pity-item{padding:10px 12px}``.
PITY_MARGIN = 10
PITY_PAD = [10, 12]
#: ``.pool-stack{gap:14px}``; ``.column-head{padding:0 4px 10px;margin-bottom:4px;border-bottom:2px}``.
STACK_GAP = 14
COLUMN_HEAD_PAD = [0, 4, 10, 4]
COLUMN_HEAD_MARGIN = 4
COLUMN_RULE = 2
#: ``.stack-divider{margin-top:8px;padding:12px 8px 2px}``.
DIVIDER_MARGIN = 8
DIVIDER_PAD = [12, 8, 2, 8]
#: Summary tiles: ``padding:20px 22px``, radius 18; expectation rows ``padding:10px 14px``.
TILE_PAD = [20, 22]
EXP_PAD = [10, 14]
EXP_LINE = 22                                      # a values line: 14px text around a 17px number

# --- text line boxes (lh() lands each on half pixels; the heights below follow) -------------------------------------


def _px(size: float, line: float | None = None) -> float:
    """The line box shell.text draws for ``size`` / ``line``, in logical px (half pixels at 2x)."""
    return round(ef.lh(size, line) * size * 2) / 2


LINE = {
    "kicker": _px(14, 1.3),                 # .metric-title small 14/600 1.3
    "tile_title": _px(22, 1.15),            # .metric-title span 22/800 1.15
    "caption": _px(14, 1.5),                # .metric>small 14 1.5
    "exp_label": _px(16, 1.3),
    "exp_scope": _px(14, 1.35),
    "col_kicker": _px(14),                  # .column-kicker 14 normal
    "col_title": _px(28, 1.2),              # h2 28/800 1.2
    "col_lines": _px(14, 1.5),
    "current": _px(14, 1.4),                # .current-tag 14/800 1.4
    "pool_name": _px(19, 1.3),              # .pool-title strong 19/800 1.3
    "pool_meta": _px(14, 1.35),
    "total": _px(28, 1.1),                  # .pool-total b 28/700 1.1
    "total_line": _px(14, 1.4),
    "pity_label": _px(14),                  # .pity-item span 14/700 normal
    "pity_value": _px(18),                  # .pity-item b 18/700 normal
    "pity_note": _px(14, 1.4),
    "row_name": _px(18, 1.35),              # .pull-copy strong 18/700 1.35
    "row_detail": _px(15, 1.35),            # .pull-copy time 15 1.35
    "note": _px(14, 1.45),                  # .empty.slim.note 14 1.45
    "small": _px(14),
}
#: ``.pity-item``: label, 2 + value, 1 + note.
PITY_CELL = PITY_PAD[0] * 2 + LINE["pity_label"] + 2 + LINE["pity_value"] + 1 + LINE["pity_note"]
#: ``.pull-copy``: name, 3 + detail.
COPY = LINE["row_name"] + 3 + LINE["row_detail"]
FREE_ROW = 1 + FREE_PAD[0] + COPY + FREE_PAD[2]
EMPTY_ROW = 4 + LINE["small"] + 4
COLUMN_HEAD = LINE["col_kicker"] + 4 + LINE["col_title"] + COLUMN_HEAD_PAD[2] + COLUMN_RULE
DIVIDER = DIVIDER_MARGIN + DIVIDER_PAD[0] + LINE["col_kicker"] + 4 + LINE["col_title"] + DIVIDER_PAD[2]
NOTE_PAD = [10, 12]
EMPTY_PAD = [16, 12]
HINT_PAD = [7, 10]
EXP_ROW = EXP_PAD[0] * 2 + 2 * EXP_LINE + 4
TILE = (TILE_PAD[0] * 2 + LINE["kicker"] + 3 + LINE["tile_title"] + 12 + 1 + 10 + LINE["caption"] + 14
        + 2 * EXP_ROW + 8)
FOOTER = _px(14)

# --- text measurement (Pillow, for line breaks the layout must know about) --------------------------------------

FONT_DIR = PLUGIN_ROOT / "assets" / "fonts"
#: takumi's advances run ~0.2 % wider than the font's own; a little more keeps the estimate on the safe side.
ADVANCE = 1.004


@lru_cache(maxsize=64)
@lru_cache(maxsize=32)
def _font(size: float, bold: bool):
    from PIL import ImageFont

    name = "HarmonyOS_Sans_SC_Bold.ttf" if bold else "HarmonyOS_Sans_SC_Regular.ttf"
    return ImageFont.truetype(str(FONT_DIR / name), round(size * 8))


def text_width(content: str, size: float, *, bold: bool = False, spacing: float = 0) -> float:
    """Advance width of a one-line text in logical px (measured at 8x for sub-pixel precision)."""
    if not content:
        return 0.0
    return _font(size, bold).getlength(content) / 8 * ADVANCE + spacing * len(content)


def line_count(content: str, size: float, width: float, *, bold: bool = False) -> int:
    """Lines the text takes in ``width``: CJK breaks anywhere, Latin runs at spaces (``overflow-wrap:anywhere``)."""
    if not content:
        return 1
    if width <= 0:
        return max(1, len(content))
    lines, used = 1, 0.0
    for token in _tokens(content):
        advance = text_width(token, size, bold=bold)
        if used and used + advance > width:
            lines += 1
            used = 0.0
            token = token.lstrip()
            advance = text_width(token, size, bold=bold)
        while advance > width:          # a token wider than the line breaks anywhere
            lines += 1
            advance -= width
        used += advance
    return lines


def _tokens(content: str) -> list[str]:
    tokens: list[str] = []
    word = ""
    for char in content:
        if char.isascii() and not char.isspace():
            word += char
            continue
        if word:
            tokens.append(word)
            word = ""
        if char.isspace() and tokens:
            tokens[-1] += char
        else:
            tokens.append(char)
    if word:
        tokens.append(word)
    return tokens


# --- art ------------------------------------------------------------------------------------------------------------


@lru_cache(maxsize=512)
def _contained(path: str, mtime_ns: int, size: int, width: int, height: int, radius: float = 0) -> str:
    """An icon contained in a ``width`` × ``height`` device-pixel box, centred, its corners rounded by
    ``radius`` (the frame's ``img{border-radius:inherit}``: baked, so the renderer needs no clipping box), as a
    PNG data URI."""
    from PIL import Image, ImageChops, ImageDraw

    with Image.open(path) as source:
        image = source.convert("RGBA")
    image.thumbnail((width, height), Image.LANCZOS)
    canvas = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    canvas.paste(image, ((width - image.width) // 2, (height - image.height) // 2), image)
    if radius:
        scale = 4
        mask = Image.new("L", (width * scale, height * scale), 0)
        ImageDraw.Draw(mask).rounded_rectangle((0, 0, width * scale - 1, height * scale - 1), radius * scale, 255)
        mask = mask.resize((width, height), Image.LANCZOS)
        canvas.putalpha(ImageChops.multiply(canvas.getchannel("A"), mask))
    buffer = io.BytesIO()
    canvas.save(buffer, "PNG", compress_level=1)
    return data_uri(buffer.getvalue(), "image/png")


@lru_cache(maxsize=64)
def _portrait(path: str, mtime_ns: int, size: int, width: int, height: int) -> str:
    """``.pool-banner img``: the bust covering a ``width`` × ``height`` box (device px) with the face (gacha.assets) a little above its middle, faded
    out to the right (mask: opaque to 45 %, half at 70 %, clear at 100 %), flattened on the card's white."""
    import numpy as np
    from PIL import Image

    with Image.open(path) as source:
        image = source.convert("RGBA")
    scale = max(width / image.width, height / image.height)
    scaled = image.resize((max(width, round(image.width * scale)), max(height, round(image.height * scale))),
                          Image.LANCZOS)
    left = round((scaled.width - width) * 0.5)
    # The bust (gacha.assets) puts the face at BANNER_FACE_POSITION; keep it a little above the box's middle.
    # The design's fixed ``center 12%`` only works for its ~2.6:1 box: a wider pool head (fewer columns) zooms
    # the bust in and pushes the face to the bottom edge.
    face = scaled.height * BANNER_FACE_POSITION[1]
    top = round(min(max(face - height * FACE_IN_BOX, 0), scaled.height - height))
    layer = scaled.crop((left, top, left + width, top + height))
    stage = (np.arange(width, dtype=np.float32) + 0.5) / width
    fade = np.interp(stage, (0.0, 0.45, 0.70, 1.0), (1.0, 1.0, 0.5, 0.0))
    alpha = np.asarray(layer.getchannel("A"), dtype=np.float32) * fade[None, :]
    layer.putalpha(Image.fromarray(alpha.round().clip(0, 255).astype(np.uint8)))
    ground = Image.new("RGBA", (width, height), (254, 254, 254, 255))
    ground.alpha_composite(layer)
    buffer = io.BytesIO()
    ground.convert("RGB").save(buffer, "JPEG", quality=88)
    return data_uri(buffer.getvalue(), "image/jpeg")


def _art_errors() -> tuple[type[BaseException], ...]:
    """What reading a cached image can raise: missing / unreadable files, bad data, decompression bombs."""
    from PIL import Image

    return OSError, ValueError, Image.DecompressionBombError


def _stat(path: str) -> tuple[int, int] | None:
    if not path:
        return None
    try:
        stat = Path(path).stat()
    except OSError:
        return None
    return stat.st_mtime_ns, stat.st_size


def icon_src(path: str, size: float = THUMB) -> str | None:
    """The cached AKEData icon contained in a ``size`` square (at ``PIXEL_RATIO``); ``None`` when it cannot be
    read."""
    stat = _stat(path)
    if stat is None:
        return None
    pixels = ef.device_px(size, PIXEL_RATIO)
    try:
        return _contained(path, *stat, pixels, pixels, FRAME_RADIUS * PIXEL_RATIO)
    except _art_errors():         # a broken file falls back to the frame's text
        logger.debug("[endfield-gacha] icon skipped: {}", path, exc_info=True)
        return None


def _box_src(path: str, width: float, height: float) -> str | None:
    stat = _stat(path)
    if stat is None:
        return None
    try:
        return _contained(path, *stat, ef.device_px(width, PIXEL_RATIO), ef.device_px(height, PIXEL_RATIO))
    except _art_errors():
        logger.debug("[endfield-gacha] banner skipped: {}", path, exc_info=True)
        return None


def portrait_src(path: str, width: float, height: float) -> str | None:
    stat = _stat(path)
    if stat is None:
        return None
    try:
        return _portrait(path, *stat, ef.device_px(width, PIXEL_RATIO), ef.device_px(height, PIXEL_RATIO))
    except _art_errors():
        logger.debug("[endfield-gacha] portrait skipped: {}", path, exc_info=True)
        return None


# --- layout geometry ------------------------------------------------------------------------------------------------


def column_widths(columns: Sequence[GachaColumn]) -> list[float]:
    """``grid-template-columns: minmax(0, share fr) …`` across the content width, 16 apart."""
    shares = [column.spec.share for column in columns]
    free = CONTENT - GAP * (len(columns) - 1)
    return [free * share / sum(shares) for share in shares]


def _name_width(row_width: float) -> float:
    return min(NAME_MAX, max(NAME_MIN, row_width * NAME_SHARE))


@dataclass(frozen=True)
class HeadLayout:
    """A pool head's geometry: ``kind`` portrait | weapon | plain; ``left`` its left padding; ``height`` its box."""

    kind: str
    left: float
    height: float
    name_lines: int
    meta_lines: int
    portrait: float = 0          # the portrait's width


def _banner_kind(card: GachaCard) -> str:
    banners = [item for item in card.pool.banners if item.image_path]
    if not banners:
        return "plain"
    return "portrait" if any(item.item_type == "角色" for item in banners) else "weapon"


def head_layout(head: PoolHead, card: GachaCard | None, width: float) -> HeadLayout:
    kind = "plain" if head.cont or card is None else _banner_kind(card)
    if kind == "portrait":
        left = max(width * PORTRAIT_TEXT_SHARE, PORTRAIT_TEXT_MIN)
    elif kind == "weapon":
        left = WEAPON_INSET + WEAPON_BOX + WEAPON_PAD
    else:
        left = HEAD_SIDE
    total_width = max([text_width(head.total, 28, bold=True)] + [text_width(line, 14) for line in head.lines])
    title_width = width - left - HEAD_SIDE - 10 - total_width
    name = head.title + ("（续）" if head.cont else "")
    name_lines = line_count(name, 19, title_width, bold=True)
    meta_lines = line_count(head.meta, 14, title_width) if head.meta else 0
    title = ((LINE["current"] + 4) if head.current else 0) + name_lines * LINE["pool_name"] + (
        3 + meta_lines * LINE["pool_meta"] if head.meta else 0)
    if head.current:
        title += CURRENT_LIFT * 2
    totals = LINE["total"] + len(head.lines) * LINE["total_line"]
    height = max(HEAD_MIN, HEAD_PAD * 2 + max(title, totals))
    portrait = max(width * PORTRAIT_SHARE, PORTRAIT_MIN) if kind == "portrait" else 0
    return HeadLayout(kind, left, height, name_lines, meta_lines, portrait)


#: ``.current-tag`` sits in a line box 1.2px taller than itself (the title block's strut), so the block centres
#: 0.6px lower than its parts add up to; measured in context against the design.
CURRENT_LIFT = 0.6


def pity_rows(cells: Sequence[PityCell]) -> list[list[PityCell]]:
    if len(cells) == 4:
        return [list(cells[:2]), list(cells[2:])]
    return [list(cells)] if cells else []


def pity_height(cells: Sequence[PityCell], width: float) -> float:
    rows = pity_rows(cells)
    if not rows:
        return 0.0
    grid = width - 2 * PITY_MARGIN
    total = 0.0
    for index, cells_in_row in enumerate(rows):
        inner = grid / len(cells_in_row) - 2 * PITY_PAD[1] - 1
        lines = max(line_count(cell.note, 14, inner) if cell.note else 1 for cell in cells_in_row)
        total += PITY_CELL + (lines - 1) * LINE["pity_note"] + (1 if index < len(rows) - 1 else 0)
    return total


def _free_title_width(width: float, row: GachaRow) -> float:
    count = text_width(row.value, 14, bold=True) + 16
    return width - 2 * BARS_PAD - 2 * FREE_MARGIN - FREE_PAD[1] - THUMB - 2 * FREE_GAP - count


def row_height(row: GachaRow, width: float) -> float:
    """A record row's height in the pull list, the free row's bottom margin included."""
    if row.kind == "free":
        lines = min(2, line_count(row.title, 18, _free_title_width(width, row), bold=True))
        return FREE_ROW + (lines - 1) * LINE["row_name"] + FREE_MARGIN
    if row.kind == "empty":
        return EMPTY_ROW
    return ROW


# --- nodes ----------------------------------------------------------------------------------------------------------


#: Card-side glyph lifts on top of shell.GLYPH_DROP / model_drop (px, + raises), measured in context against
#: after_r12.html in Chromium (ink relative to its block, same data). Other cards measure some of these pairs
#: differently (``(14, None)`` is 0 there), so they stay local.
LIFT = {
    "tile_total": 1.0,       # .metric-head strong 42/700, line 1
    "caption": 0.5,          # .metric>small 14, line 1.5
    "exp_label": 0.5,        # .expectation-label strong 16/700, 1.3
    "exp_values": 0.5,       # .expectation-values span: 14px around a 17/700 number
    "col_kicker": 0.5,       # .column-kicker 14, normal
    "col_title": 0.5,        # .column-head h2 28/800, 1.2
    "current": 0.5,          # .current-tag 14/800, 1.4
    "pool_name": 0.5,        # .pool-title strong 19/800, 1.3
    "pool_meta": 0.5,        # .pool-meta 14, 1.35
    "pool_total": 0.5,       # .pool-total b 28/700, 1.1
    "pool_lines": 0.5,       # .pool-total span 14, 1.4
    "row_name": 1.0,         # .pull-copy strong 18/700, 1.35
    "free_count": 0.5,       # .free-count 14/700, normal
}


def _text(content: str, size: float, *, lift: float = 0, **style: Any):
    """``shell.text``, its glyphs raised ``lift`` more (its box stays where it was)."""
    if lift:
        top, right, bottom, left = ef._sides(style.pop("margin", None))
        style["margin"] = [top - lift, right, bottom + lift, left]
    return ef.text(content, size, **style)


def _fade_line():
    """The hairline after a section title (``h3::after``), fading out to the right."""
    return b.stack(style={"grow": 1, "minWidth": 24, "height": 1, "gap": 0},
                   background=[b.gradient_layer(["#e1e6ea", "rgba(225,230,234,0)"], angle=90)])


def _right_lines(lines: Sequence[str]):
    return ef.column(*[_text(line or " ", 14, color="text3", line=1.5, wrap=False) for line in lines],
                     align="end", shrink=0)


def column_head(column: GachaColumn, lines: Sequence[str], *, cont: bool):
    title = ef.row(_text(column.spec.title, 28, weight=700, line=1.2, wrap=False, lift=LIFT["col_title"]),
                   cont and _text("（续）", 15, color="text3", wrap=False), gap=2, align="baseline",
                   margin=[4, 0, 0, 0])
    return ef.row(
        ef.column(_text(column.spec.kicker, 14, color="text3", lift=LIFT["col_kicker"]), title, grow=1, minWidth=0),
        _right_lines(lines),
        align="end", gap=16, padding=COLUMN_HEAD_PAD, margin=[0, 0, COLUMN_HEAD_MARGIN, 0],
        border={"bottom": {"width": COLUMN_RULE, "color": "fill"}},
    )


def divider(unit: GachaUnit, lines: Sequence[str]):
    spec = unit.section.spec
    title = ef.row(_text(spec.divider, 28, weight=700, line=1.2, wrap=False, lift=LIFT["col_title"]),
                   unit.cont and _text("（续）", 15, color="text3", wrap=False),
                   _fade_line(), gap=16, align="center", margin=[4, 0, 0, 0])
    return ef.row(
        ef.column(_text(spec.divider_kicker, 14, color="text3", lift=LIFT["col_kicker"]), title, grow=1, minWidth=0),
        _right_lines(lines),
        align="end", gap=16, padding=DIVIDER_PAD, margin=[DIVIDER_MARGIN, 0, 0, 0],
    )


def _frame(content: Any, *, ground: str = "panel"):
    """The 44px icon frame: radius 10, a 1px faint inner line; the image (corners baked round) covers it.
    Plain stacks, not clipping cards: a page has a few hundred of these, and clipping boxes are what makes
    takumi slow on tall pages."""
    return b.stack(content, style={"width": THUMB, "height": THUMB, "radius": FRAME_RADIUS, "background": ground,
                                   "gap": 0, "shrink": 0, "align": "center", "justify": "center",
                                   "shadow": FRAME_LINE})


def _thumb(row: GachaRow, src: str | None, *, ground: str = "panel"):
    if src:
        return _frame(b.image(src, alt=row.title, fit="contain", style={"width": THUMB, "height": THUMB}),
                      ground=ground)
    return _frame(_text(row.fallback, 14, weight=700, color="text2", line=1.0, wrap=False), ground="block2")


def _miss_tag():
    return b.stack(_text("歪", 14, weight=700, color="#ffffff", line=1.3),
                   style={"padding": [1, 7], "radius": 5, "background": "bad", "gap": 0, "shrink": 0})


def _copy(row: GachaRow, width: float | None):
    name = _text(row.title, 18, weight=700, line=1.35, max_lines=1, minWidth=0, shrink=1, lift=LIFT["row_name"])
    head = ef.row(name, _miss_tag(), gap=8, align="center") if row.miss else name
    style = {"width": width, "shrink": 0} if width else {"grow": 1, "minWidth": 0}
    return ef.column(head, _text(row.detail, 15, color="text3", line=1.35, max_lines=1, margin=[3, 0, 0, 0]),
                     **style)


def _track(row: GachaRow, track_width: float):
    """``.bar-track``: 34 high, radius 5, the fill from the left (at least 76px), the value 19px in, white on
    the dark fill, ink on the yellow current fill; a gift row is a pale-yellow track without fill."""
    if row.kind == "gift":
        ground, fill, color = "#fffbe6", None, "text"
    elif row.kind == "current":
        ground, fill, color = TRACK, "#f8d52e", "accentInk"
    else:
        ground, fill, color = TRACK, FILL, "#ffffff"
    layers = None
    if fill:
        share = min(1.0, max(BAR_MIN, row.fraction * track_width) / track_width)
        layers = [b.gradient_layer([{"color": fill, "at": 0}, {"color": fill, "at": round(share, 5)},
                                    {"color": ground, "at": round(share, 5)}, {"color": ground, "at": 1}], angle=90)]
    # The fill is a hard-stop gradient under the value: background layers are clipped to the radius, so the
    # fill's left end follows the track's rounded corners (``.bar-fill{border-radius:5px 0 0 5px}``).
    return b.stack(_text(row.value, 18, weight=700, color=color, wrap=False),
                   background=layers, direction="row",
                   style={"height": BAR, "radius": 5, "background": ground, "padding": [0, 8, 0, BAR_TEXT_LEFT],
                          "gap": 0, "grow": 1, "minWidth": 0, "align": "center"})


def pull_row(row: GachaRow, width: float, icons: dict[str, str]):
    """A pull row (current / six / gift) of a ``width`` card: 54 high, three columns 10 apart."""
    inner = width - 2 * BARS_PAD
    name_width = _name_width(inner)
    track_width = inner - THUMB - name_width - 20
    if row.kind == "current":
        marker = _frame(_text(row.fallback, 14, weight=700, color="text2", line=1.0, wrap=False), ground="block2")
    else:
        marker = _thumb(row, icons.get(row.icon_path))
    return ef.row(marker, _copy(row, name_width), _track(row, track_width), gap=10, align="center", height=ROW)


def free_row(row: GachaRow, width: float, icons: dict[str, str]):
    if row.icon_path:
        icon = _thumb(row, icons.get(row.icon_path), ground="block2")
    else:
        icon = b.stack(
            _text("FREE", 12, weight=700, color="text2", line=1.1, wrap=False),
            _text(row.fallback, 14, weight=700, line=1.1, wrap=False),
            style={"width": THUMB, "height": THUMB, "radius": 10, "background": "block2", "gap": 0, "shrink": 0,
                   "align": "center", "justify": "center"})
    title_width = _free_title_width(width, row)
    lines = min(2, line_count(row.title, 18, title_width, bold=True))
    copy = ef.column(
        _text(row.title, 18, weight=700, line=1.35, max_lines=lines, lift=LIFT["row_name"]),
        _text(row.detail, 15, color="text3", line=1.35, max_lines=1, margin=[3, 0, 0, 0]),
        grow=1, minWidth=0,
    )
    count = b.stack(_text(row.value, 14, weight=700, color="text2", wrap=False, lift=LIFT["free_count"]),
                    style={"padding": [3, 8], "radius": 6, "background": "block2", "gap": 0, "shrink": 0})
    return ef.row(icon, copy, count, gap=FREE_GAP, align="center", padding=FREE_PAD,
                  margin=[0, FREE_MARGIN, FREE_MARGIN, FREE_MARGIN],
                  border={"top": {"width": 1, "color": "line", "stroke": "dashed"}})


def record_row(row: GachaRow, width: float, icons: dict[str, str]):
    if row.kind == "free":
        return free_row(row, width, icons)
    if row.kind == "empty":
        return ef.row(_text(row.title, 14, color="text3"), padding=[4, 0])
    return pull_row(row, width, icons)


def _current_tag():
    dot = b.stack(style={"width": 8, "height": 8, "radius": 4, "background": "accent", "gap": 0, "shrink": 0})
    return ef.row(dot, _text("CURRENT", 14, weight=700, color="text2", line=1.4, letterSpacing=1.4, wrap=False,
                             lift=LIFT["current"]),
                  gap=6, margin=[CURRENT_LIFT * 2, 0, 4, 0])


def pool_head_node(head: PoolHead, layout: HeadLayout, card: GachaCard | None, width: float):
    name = head.title
    title = ef.column(
        head.current and _current_tag(),
        ef.row(_text(name, 19, weight=700, line=1.3, max_lines=layout.name_lines, shrink=1, minWidth=0,
                     lift=LIFT["pool_name"]),
               head.cont and _text("（续）", 14, color="text3", wrap=False), gap=2, align="baseline"),
        head.meta and _text(head.meta, 14, color="text3", line=1.35, max_lines=layout.meta_lines,
                            margin=[3, 0, 0, 0], lift=LIFT["pool_meta"]),
        grow=1, minWidth=0,
    )
    total = ef.column(
        _text(head.total, 28, weight=700, line=1.1, wrap=False, lift=LIFT["pool_total"]),
        *[_text(line, 14, color="text3", line=1.4, wrap=False, lift=LIFT["pool_lines"]) for line in head.lines],
        align="end", shrink=0,
    )
    children: list[Any] = [title, total]
    if layout.kind == "weapon" and card is not None:
        children.insert(0, _weapon_box(card, layout.height - 2 * WEAPON_INSET))
    padding = [HEAD_PAD, HEAD_SIDE, HEAD_PAD, layout.left]
    if layout.kind == "weapon":
        padding = [HEAD_PAD, HEAD_SIDE, HEAD_PAD, WEAPON_INSET]
    content = ef.row(*children, gap=10, align="center", grow=1)
    return b.stack(content, direction="row",
                   style={"minHeight": layout.height, "padding": padding, "gap": 0, "align": "center"})


def card_layers(layout: HeadLayout, card: GachaCard, *, cont: bool) -> list[Any] | None:
    """The pool card's background: the portrait in the head's left part (a layer of the card, so the card's
    radius rounds its corner)."""
    if cont or layout.kind != "portrait":
        return None
    banner = next(item for item in card.pool.banners if item.image_path and item.item_type == "角色")
    src = portrait_src(banner.image_path, layout.portrait, layout.height)
    if not src:
        return None
    return [b.image_layer(src, size=round(layout.portrait, 2), position={"x": "start", "y": "start"})]


def _weapon_box(card: GachaCard, height: float):
    """``.weapon-pool-banner``: 88 wide, 10 in from the head's edges, radius 10 on --block, the icon contained
    6px in (two icons side by side for a pool with two)."""
    items = [item for item in card.pool.banners if item.image_path][:2]
    inner_w = WEAPON_BOX - 2 * WEAPON_PAD
    inner_h = height - 2 * WEAPON_PAD
    each = inner_w / len(items)
    images = []
    for item in items:
        src = _box_src(item.image_path, each, inner_h)
        if src:
            images.append(b.image(src, alt=item.name, fit="contain", style={"width": each, "height": inner_h}))
    return b.stack(*images, direction="row", style={
        "width": WEAPON_BOX, "height": height, "radius": 10, "background": "block", "padding": WEAPON_PAD,
        "gap": 0, "shrink": 0, "margin": [0, WEAPON_PAD - 10, 0, 0]})


def pity_node(cells: Sequence[PityCell], width: float):
    rows = pity_rows(cells)
    if not rows:
        return None
    built = []
    for index, cells_in_row in enumerate(rows):
        last_row = index == len(rows) - 1
        items = []
        for position, cell in enumerate(cells_in_row):
            sides: dict[str, Any] = {}
            if position < len(cells_in_row) - 1:
                sides["right"] = {"width": 1, "color": "lineSoft"}
            if not last_row:
                sides["bottom"] = {"width": 1, "color": "lineSoft"}
            items.append(ef.column(
                _text(cell.label, 14, weight=700, color="text2", wrap=False),
                _text(cell.value, 18, weight=700, wrap=False, margin=[2, 0, 0, 0]),
                cell.note and _text(cell.note, 14, color="text3", line=1.4, margin=[1, 0, 0, 0]),
                width=0, grow=1, minWidth=0, padding=PITY_PAD, border=sides or None,
            ))
        built.append(ef.row(*items, align="stretch"))
    return b.stack(*built, style={"radius": 10, "background": "block", "gap": 0, "margin": [0, PITY_MARGIN]})


def pool_piece(unit: GachaUnit, rows: Sequence[GachaRow], width: float, icons: dict[str, str], page_no: int):
    """One pool card, or the part of it on this page."""
    card = unit.card
    show_kind = unit.section.spec.show_kind if unit.section else True
    head = model.pool_head(card, show_kind=show_kind, rows=len(rows), start=unit.start, end=unit.end,
                           cont=unit.cont, prev_page=page_no - 1)
    layout = head_layout(head, card, width)
    cells = [] if unit.cont else model.build_pity_cells(card)
    pieces = rows[unit.start:unit.end]
    bars = ef.column(*[record_row(row, width, icons) for row in pieces], gap=ROW_GAP, padding=BARS_PAD)
    layers = None
    if unit.cont:
        # .pool-card.is-cont .pool-head{background:var(--block-2)}: a band as tall as the head.
        total = layout.height + 2 * BARS_PAD + sum(row_height(row, width) for row in pieces) \
            + ROW_GAP * max(len(pieces) - 1, 0)
        share = round(layout.height / total, 6)
        layers = [b.gradient_layer([{"color": "#eef1f3", "at": 0}, {"color": "#eef1f3", "at": share},
                                    {"color": PANEL, "at": share}, {"color": PANEL, "at": 1}], angle=180)]
    else:
        layers = card_layers(layout, card, cont=False)
    return b.stack(pool_head_node(head, layout, card, width), pity_node(cells, width), bars, background=layers,
                   style={"radius": 12, "background": "panel", "gap": 0, "shadow": CARD_SHADOW})


def _slim(content: str, *, kind: str):
    if kind == "note":
        return ef.row(_text(content, 14, color="text3", line=1.45, minWidth=0, shrink=1),
                      padding=NOTE_PAD, radius=14, background="block")
    if kind == "hint":
        return ef.row(_text(content, 14, color="text3"), justify="center", padding=HINT_PAD, radius=10,
                      background="block", border={"width": 1, "color": "neutral", "stroke": "dashed"})
    return ef.row(_text(content, 14, color="text3"), justify="center", padding=EMPTY_PAD, radius=14,
                  background="block")


def unit_node(unit: GachaUnit, rows: dict[str, list[GachaRow]], width: float, icons: dict[str, str],
              page_no: int, page_units: Sequence[GachaUnit]):
    if unit.kind == "card":
        return pool_piece(unit, rows[unit.card.key], width, icons, page_no)
    if unit.kind == "divider":
        return divider(unit, model.divider_lines(unit, page_units, page_no))
    return _slim(unit.text, kind=unit.kind)


def column_node(column: GachaColumn, units: Sequence[GachaUnit], rows: dict[str, list[GachaRow]], width: float,
                icons: dict[str, str], page_no: int):
    head = column_head(column, model.column_lines(column, units, page_no), cont=page_no > 1)
    stack = ef.column(*[unit_node(unit, rows, width, icons, page_no, units) for unit in units], gap=STACK_GAP)
    return ef.column(head, stack, width=width, shrink=0)


# --- summary ------------------------------------------------------------------------------------------------------


def _value_line(name: str, value: str, unit: str):
    space = text_width(" ", 14) + 2          # the space around ``<b>`` and its 2px margin
    if value in model.PENDING_VALUES:
        # ``b.pending`` is 14px: the line is a pixel shorter and sits 1.5px lower than the others.
        return ef.row(_text(name, 14, color="text2", wrap=False), _text(value, 14, color="text3", wrap=False),
                      gap=space, align="baseline", height=EXP_LINE - 1, margin=[PENDING_DROP, 0, -PENDING_DROP, 0])
    lift = LIFT["exp_values"]
    return ef.row(_text(name, 14, color="text2", wrap=False), _text(value, 17, weight=700, wrap=False),
                  _text(unit, 14, color="text2", wrap=False), gap=space, align="baseline", height=EXP_LINE,
                  margin=[-lift, 0, lift, 0])


def _expectation_row(row: model.ExpectationRow):
    label = ef.column(_text(row.label, 16, weight=700, line=1.3, wrap=False, lift=LIFT["exp_label"]),
                      _text(row.scope, 14, color="text3", line=1.35, wrap=False, margin=[3, 0, 0, 0]),
                      grow=1, minWidth=0)
    values = ef.column(*[_value_line(*value) for value in row.values], gap=4, align="end", shrink=0)
    return ef.row(label, values, gap=24, align="center", padding=EXP_PAD, radius=10, background="block")


def summary_tile(tile: SummaryTile, *, total: bool):
    head = ef.row(
        ef.column(_text(tile.kicker, 14, weight=700, color="text3", line=1.3),
                  _text(tile.title, 22, weight=700, line=1.15, wrap=False, margin=[3, 0, 0, 0]),
                  grow=1, minWidth=0),
        _text(str(tile.total), 42, weight=700, line=1.0, wrap=False, lift=LIFT["tile_total"]),
        align="end", gap=12, padding=[0, 0, 12, 0],
        border={"bottom": {"width": 1, "color": "line" if total else "lineSoft"}},
    )
    return ef.column(
        head,
        _text(tile.caption, 14, color="text2", line=1.5, margin=[10, 0, 0, 0], lift=LIFT["caption"]),
        ef.column(*[_expectation_row(row) for row in tile.rows], gap=8, margin=[14, 0, 0, 0]),
        width=0, grow=1, minWidth=0, padding=TILE_PAD, radius=18, background="panel", shadow="panel",
    )


def summary(view: GachaAnalysis, columns: Sequence[GachaColumn]):
    tiles = model.summary_tiles(view, columns)
    return ef.row(*[summary_tile(tile, total=index == 0) for index, tile in enumerate(tiles)], gap=GAP,
                  align="start")


# --- page -----------------------------------------------------------------------------------------------------------


PENDING_DROP = 1.5
HEAD_NOTE = 22           # .x-head-note 22px (the design kept it at 22 when the header grew to 1.5x)
HEAD_SIDE_GAP = 17.5


def _header(view: GachaAnalysis, uid: str, *, cont: bool):
    server = server_label(view.role.server_name) or "默认服务器"
    side = ef.row(ef.head_tag(model.header_state(view), scale=SCALE),
                  _text(f"同步 {format_timestamp(view.last_sync_at)}", HEAD_NOTE, color="headText2", wrap=False),
                  gap=HEAD_SIDE_GAP, margin=[2.5, 0, 0, 0])
    return ef.header(f"{view.role.nickname} · 抽卡分析" + ("（续）" if cont else ""), source="OFFICIAL",
                     watermark="HEADHUNT", subtitle=f"{server} · {uid}", side=side, width=WIDTH)


def header_height(view: GachaAnalysis, uid: str, *, cont: bool) -> float:
    """The header's box: paddings, kicker, title lines (it wraps beside the right side) and subtitle."""
    s = SCALE
    side = (text_width(model.header_state(view), 16 * s, bold=True, spacing=1.9 * s) + 24 * s + 2
            + HEAD_SIDE_GAP + text_width(f"同步 {format_timestamp(view.last_sync_at)}", HEAD_NOTE))
    title = f"{view.role.nickname} · 抽卡分析" + ("（续）" if cont else "")
    room = CONTENT - 2 * 36 * s - 24 * s - side
    lines = line_count(title, 44 * s, room, bold=True)
    pad = round(30 * s * 2) / 2 + round(28 * s * 2) / 2 + round(7 * s * 2) / 2
    return (pad + _px(15 * s) + round(8 * s * 2) / 2 + lines * _px(44 * s, 1.1)
            + round(8 * s * 2) / 2 + _px(19 * s))


def _footer(view: GachaAnalysis, page_no: int, page_count: int):
    right = model.FREE_NOTE + (f" · {page_no} / {page_count}" if page_count > 1 else "")
    return ef.row(_text(model.source_note(view), 14, color="text3"), ef.spacer(),
                  _text(right, 14, color="text3", wrap=False), padding=[0, 6])


def _warning(view: GachaAnalysis):
    return ef.row(_text(f"有 {len(view.errors)} 个卡池同步失败，其他成功数据已保留。", 17, weight=700, color="bad"),
                  padding=[12, 16], radius=10, background="badSoft")


WARNING = 12 * 2 + _px(17)


def page_document(view: GachaAnalysis, columns: Sequence[GachaColumn], page_units: Sequence[Sequence[GachaUnit]],
                  rows: dict[str, list[GachaRow]], icons: dict[str, str], *, uid: str, page_no: int,
                  page_count: int) -> PortableDocument:
    widths = column_widths(columns)
    first = page_no == 1
    body = ef.row(*[column_node(column, units, rows, width, icons, page_no)
                    for column, units, width in zip(columns, page_units, widths)], gap=GAP, align="start")
    return ef.page(
        first and summary(view, columns),
        first and bool(view.errors) and _warning(view),
        body,
        _footer(view, page_no, page_count),
        header=_header(view, uid, cont=not first),
        title="抽卡分析",
    )


# --- pagination measure -------------------------------------------------------------------------------------------


def build_measure(view: GachaAnalysis, columns: Sequence[GachaColumn], rows: dict[str, list[GachaRow]],
                  *, uid: str) -> model.GachaMeasure:
    """Every block's height from the layout constants above: the document draws exactly these boxes."""
    widths = column_widths(columns)
    pools: dict[str, model.PoolMeasure] = {}
    for column, width in zip(columns, widths):
        for section in column.sections:
            for card in section.cards:
                card_rows = rows[card.key]
                head = model.pool_head(card, show_kind=section.spec.show_kind)
                full = head_layout(head, card, width).height + pity_height(model.build_pity_cells(card), width)
                cont_head = model.pool_head(card, show_kind=section.spec.show_kind, rows=999, start=998, end=999,
                                            cont=True, prev_page=99)
                heights = [row_height(row, width) for row in card_rows]
                prefix = [0.0]
                for value in heights:
                    prefix.append(prefix[-1] + value)
                pools[card.key] = model.PoolMeasure(full, head_layout(cont_head, card, width).height,
                                                    2 * BARS_PAD, tuple(prefix))
    narrow = min(widths)
    other = next((section for column in columns for section in column.sections if section.spec.divider), None)
    note_text = model.hidden_note(other) if other is not None and other.hidden else \
        "基础寻访已按设置隐藏：99999 抽 · 999 个六星，仍计入总数与角色寻访"
    note = NOTE_PAD[0] * 2 + line_count(note_text, 14, narrow - 2 * NOTE_PAD[1]) * LINE["note"]
    empty = EMPTY_PAD[0] * 2 + LINE["small"]
    hint = HINT_PAD[0] * 2 + 2 + LINE["small"]
    column_fixed = COLUMN_HEAD + COLUMN_HEAD_MARGIN
    heads = {(index, cont): column_fixed for index in range(len(columns)) for cont in (False, True)}
    outer = 2 * PADDING + GAP + FOOTER
    first = outer + header_height(view, uid, cont=False) + GAP + TILE + GAP + (
        WARNING + GAP if view.errors else 0)
    cont = outer + header_height(view, uid, cont=True) + GAP
    return model.GachaMeasure(
        pools=pools, row_gap=ROW_GAP, stack_gap=STACK_GAP, divider=DIVIDER, divider_cont=DIVIDER, note=note,
        empty=empty, hint=hint, done=empty, heads=heads, overhead_first=first, overhead_cont=cont,
    )


# --- entry ----------------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class GachaPages:
    documents: tuple[PortableDocument, ...]
    heights: tuple[float, ...]          # predicted page heights (logical px)
    info: dict


def collect_icons(rows: dict[str, list[GachaRow]]) -> dict[str, str]:
    """Row icons by their cache path, 44px at ``PIXEL_RATIO``, inline; unreadable ones are left out (the frame
    shows text)."""
    icons: dict[str, str] = {}
    for path in dict.fromkeys(row.icon_path for items in rows.values() for row in items if row.icon_path):
        src = icon_src(path)
        if src:
            icons[path] = src
    return icons


def gacha_pages(view: GachaAnalysis, *, uid: str, rerun_side: str | None = None,
                max_height: int | None = None) -> GachaPages:
    """Lay the analysis out in pages and build their documents. Blocking (reads and bakes art): run it in a
    thread."""
    columns = model.build_gacha_columns(view, rerun_side=rerun_side)
    rows = {card.key: model.render_pool_rows(card) for column in columns for section in column.sections
            for card in section.cards}
    measure = build_measure(view, columns, rows, uid=uid)
    unit_lists = [model.column_units(column, {key: len(items) for key, items in rows.items()})
                  for column in columns]
    pages, info = model.paginate_gacha(columns, unit_lists, measure, max_height=max_height)
    icons = collect_icons(rows)
    documents = tuple(
        page_document(view, columns, page_units, rows, icons, uid=uid, page_no=index, page_count=len(pages))
        for index, page_units in enumerate(pages, start=1)
    )
    heights = []
    for index, page_units in enumerate(pages):
        overhead = measure.overhead_first if index == 0 else measure.overhead_cont
        heights.append(overhead + max(
            model.column_height(units, measure.heads[(column.index, index > 0)], measure)
            for column, units in zip(columns, page_units)
        ))
    info["columns"] = [column.spec.key for column in columns]
    return GachaPages(documents, tuple(heights), info)


async def draw_gacha_analysis_cards(view: GachaAnalysis, *, uid: str) -> tuple[bytes, ...]:
    """v3 抽卡分析图，一页一张；``uid`` 由调用方打码。"""
    started = perf_counter()
    pages = await asyncio.to_thread(gacha_pages, view, uid=uid)
    built = perf_counter()
    count = len(pages.documents)
    pngs = await render_pages([
        (lambda document=document, index=index:
         ef.render(document, width=WIDTH, padding=PADDING, pixel_ratio=PIXEL_RATIO,
                   label=f"gacha-analysis {index}/{count}"))
        for index, document in enumerate(pages.documents, start=1)
    ])
    logger.info(
        f"[endfield-gacha] v3 pages={count} columns={'|'.join(pages.info['columns'])} width={WIDTH} "
        f"level={pages.info.get('level')} tries={pages.info.get('tries')} build={built - started:.2f}s "
        f"total={perf_counter() - started:.2f}s"
    )
    return pngs


__all__ = [
    "WIDTH",
    "build_measure",
    "column_widths",
    "draw_gacha_analysis_cards",
    "gacha_pages",
    "line_count",
    "page_document",
    "text_width",
]
