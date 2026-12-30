"""蚀刻章缺章卡（/ef 奖章 缺章）：Afterglow 版，定稿 /home/otae/style_audit/out/restyle_A/A_medal_missing_real_r5.png。

表头（古铜底线，水印 MEDALS）左边是账号与「未获得 / 未升满 / 未镀层」计数小块，右边是账号名片上的奖章墙
（十格蜂窝，一张内嵌奖章图的 SVG）；下面一块统计面板（已拥有 / 总数 + 进度细条，金 / 银 / 铁三档），再按
未获得（两列）、未升满、未镀层（当前档 → 升级后 / 镀层前 → 镀层后 对照）分面板。条目已按小节分组，
不再加逐条的分类色条（§4）。奖章图是素材通道取回的 AKEData 原图，在 Pillow 里缩到显示尺寸后内联。
缺得多时按枚数分页，每页都带统计面板；奖章墙和计数小块只在第一页，页码写在页脚右侧（§6 分页）。
"""

from __future__ import annotations

from functools import lru_cache

import asyncio
import math
from dataclasses import dataclass

from afterglow_frame import builders as b

from otae_bot.infrastructure.http.asset_policy import asset_render_budget
from otae_bot.infrastructure.rendering.afterglow import svg_uri

from ..account.i18n import server_label
from ..catalog.models import (
    MEDAL_WALL_MAX_SLOTS,
    MedalItemView,
    MedalMissingView,
    MedalWallItemView,
)
from . import medal_common as mc
from . import shell as ef

SOURCE_NOTE = "进度：{source} SDK · 元数据：AKEData"
EMPTY_NOTE = "统计口径内未发现缺漏，蚀刻章已全部集齐。"
TRUNCATED_NOTE = "缺章清单仅展示部分，完整清单请在游戏内查看。"
GROUPS = (("not_obtained", "未获得"), ("not_maxed", "未升满"), ("not_plated", "未镀层"))
#: 表头计数小块的左条颜色；为 0 时整块弱化、左条改灰。
CHIP_COLORS = {"not_obtained": "#8b939a", "not_maxed": "#c5cbd0", "not_plated": mc.ACCENT}
CHIP_ZERO = "#5a5a5c"
#: 条目块的左内边距：定稿给分类色条让出的 22px，色条去掉后保留了这个缩进。
ITEM_PADDING = [16, 20, 16, 22]
#: ``.medal-upgrade``：两张卡夹 30px 的箭头列。
ARROW_COLUMN = 30
PAIR_CARD = (mc.PANEL_INNER - ARROW_COLUMN) / 2
ARROW_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" width="12" height="18" viewBox="0 0 12 18">'
    '<path d="M0 0L12 9L0 18Z" fill="#b6bdc2"/></svg>'
)


# --- medal wall -----------------------------------------------------------------------------------------------------

#: 蜂窝几何（与游戏名片逐格核对）：奇数槽位上排、偶数槽位下排，同列两格相邻；格 80×92，横向步距 88，
#: 下排右错半个步距，上下两排咬合 72。原图 400px 方形画布，章面约 330×380，缩到 97px 正好填满一格。
WALL_COLUMNS = 5
SLOT_WIDTH, SLOT_HEIGHT = 80, 92
WALL_STRIDE = 88
WALL_ROW_HEIGHT = 72
WALL_ROW_INDENT = WALL_STRIDE // 2
WALL_ICON = 97
#: 背板比格子外扩 9px（``.medal-wall`` 的内边距），上下再各留 1px 给背板的明暗描边。
WALL_INSET = 9
WALL_EDGE = 1
WALL_GRID = (WALL_STRIDE * (WALL_COLUMNS - 1) + WALL_ROW_INDENT + SLOT_WIDTH, WALL_ROW_HEIGHT + SLOT_HEIGHT)
WALL_SIZE = (WALL_GRID[0] + 2 * WALL_INSET, WALL_GRID[1] + 2 * WALL_INSET + 2 * WALL_EDGE)
#: ``.medal-missing-card .medal-wall{margin:0 -6px 0 0}``：墙伸进表头右内边距 6px。
WALL_MARGIN = [-WALL_EDGE, -6, -WALL_EDGE, 0]

#: 空槽刻线里的 END / FIELD 字样（定稿 SVG 用 Arial Bold 8px，Chromium 落到 Liberation Sans Bold）和缺图格的
#: 「图标暂缺」（HarmonyOS Sans SC Regular 12px，在 80×92 的格里居中）预先转成路径：SVG 里不放文字。
_ETCHING_LETTERS = (
    "M8.54 70V64.5H12.86V65.39H9.69V66.77H12.62V67.66H9.69V69.11H13.02V70ZM16.72 70 14.32 65.76Q14.39 66.38 14.39 "
    "66.75V70H13.37V64.5H14.69L17.12 68.77Q17.05 68.18 17.05 67.7V64.5H18.07V70ZM23.55 67.21Q23.55 68.06 23.22 "
    "68.69Q22.89 69.33 22.28 69.66Q21.66 70 20.88 70H18.65V64.5H20.64Q22.03 64.5 22.79 65.2Q23.55 65.9 23.55 "
    "67.21ZM22.39 67.21Q22.39 66.32 21.93 65.85Q21.47 65.39 20.62 65.39H19.8V69.11H20.78Q21.52 69.11 21.96 "
    "68.6Q22.39 68.09 22.39 67.21ZM9.69 73.39V75.09H12.5V75.98H9.69V78H8.54V72.5H12.59V73.39ZM12.82 78V72.5H13.97V78Z"
    "M14.44 78V72.5H18.77V73.39H15.6V74.77H18.53V75.66H15.6V77.11H18.93V78ZM19.18 78V72.5H20.33V77.11H23.29V78Z"
    "M28.37 75.21Q28.37 76.06 28.04 76.69Q27.71 77.33 27.09 77.66Q26.48 78 25.69 78H23.47V72.5H25.46Q26.85 72.5 "
    "27.61 73.2Q28.37 73.9 28.37 75.21ZM27.21 75.21Q27.21 74.32 26.75 73.85Q26.29 73.39 25.44 73.39H24.62V77.11H25.6"
    "Q26.34 77.11 26.78 76.6Q27.21 76.09 27.21 75.21Z"
)
_UNAVAILABLE_LETTERS = (
    "M17.18 50.92V40.46H26.82V50.92H25.94V50.3H18.08V50.92ZM18.08 41.32V49.47H25.94V41.32Z"
    "M25.64 45.54 25.31 46.32Q23.19 45.74 22 45.14Q20.74 45.78 18.69 46.4L18.36 45.66Q20.01 45.2 21.2 44.68Q20.58 44.29 19.97 43.68Q19.46 44.19 18.93 44.6L18.46 44.02Q19.11 43.51 19.72 42.8Q20.33 42.09 20.72 41.46L21.45 41.73Q21.24 42.09 20.97 42.48H24.74V43.16Q23.78 44.1 22.78 44.71Q23.8 45.14 25.64 45.54"
    "ZM20.45 43.16Q21.09 43.83 21.96 44.32Q23 43.76 23.6 43.16Z"
    "M20.45 46 21.98 46.32Q23.03 46.52 23.76 46.68L23.66 47.41Q23 47.25 20.75 46.8Q20.62 46.77 20.52 46.75Q20.42 46.72 20.33 46.71"
    "ZM19.37 47.41Q22.1 47.92 24.32 48.4L24.18 49.11Q20.6 48.37 19.26 48.12Z"
    "M32.27 46.74Q31.78 46 31.18 45.25V50.9H30.22V45.3Q29.49 47.13 28.78 48.19L28.3 47.2Q28.88 46.38 29.38 45.33Q29.88 44.28 30.22 43.18V43.1H28.72V42.22H30.22V40.05H31.18V42.22H32.56V43.1H31.18V44.12Q31.5 44.44 32.05 45.05Q32.6 45.66 32.88 46.02"
    "ZM33.3 40.71H38.94V41.6H33.3Z"
    "M39.48 44.54H36.52V49.59Q36.52 50.28 36.2 50.52Q35.87 50.77 35.1 50.77Q34.62 50.77 34.13 50.7L33.93 49.78Q34.55 49.89 35 49.89Q35.33 49.89 35.44 49.74Q35.55 49.58 35.55 49.17V44.54H32.75V43.65H39.48"
    "Z"
    "M34.67 45.88Q34.37 46.81 33.86 47.96Q33.34 49.11 32.86 49.93L32.04 49.46Q32.55 48.64 33.04 47.55Q33.53 46.45 33.83 45.52"
    "Z"
    "M37.94 45.55Q38.3 46.23 38.84 47.47Q39.39 48.7 39.68 49.48L38.8 49.86Q38.52 49.08 38 47.83Q37.48 46.59 37.14 45.92"
    "Z"
    "M43.4 46.05V45.22Q41.68 45.37 40.72 45.43L40.67 44.67Q42.42 44.55 43.4 44.48V43.57H41.19V42.92Q41.55 42.49 42.06 41.59H40.8V40.86H42.46Q42.82 40.15 42.94 39.8L43.84 40Q43.62 40.52 43.44 40.86H46.05V41.59H43.06Q42.68 42.3 42.26 42.85H43.4V41.96H44.31V42.85H45.89V43.57H44.31V44.4Q45.41 44.3 45.96 44.24L45.98 44.97Q44.92 45.09 44.31 45.14V46.05"
    "Z"
    "M51.39 42.87V43.68H49.91V45.98H49V43.68H47.4Q47.36 44.46 47.16 45Q46.97 45.54 46.53 46.17L45.77 45.73Q46.13 45.2 46.29 44.82Q46.44 44.44 46.5 43.99Q46.55 43.54 46.55 42.73V40.86Q48.51 40.75 50.79 40.21L51.05 41.04Q49.17 41.5 47.43 41.67V42.87"
    "ZM43.13 50.88H42.16V46.36H49.86V50.86H48.88V50.32H43.13ZM48.88 48V47.1H43.13V48Z"
    "M43.13 48.72V49.63H48.88V48.72Z"
    "M53.01 45.99H53.84V49.12L54.63 49.05V45.24H52.54V44.34H54.63V42.3H54Q53.62 43.16 53.2 43.81L52.42 43.34Q52.97 42.54 53.36 41.6Q53.75 40.66 53.96 39.84L54.81 39.99Q54.65 40.66 54.38 41.38H57.29V42.3H55.48V44.34H57.56V45.24H55.48V48.98L56.25 48.91V45.99H57.08V49.81L53.01 50.1"
    "Z"
    "M60.5 46.36Q61.14 48.72 63.54 50.05L62.94 50.92Q60.74 49.56 59.98 47.32Q59.69 48.38 59.03 49.27Q58.37 50.17 57.24 51.01L56.63 50.25Q57.82 49.45 58.43 48.49Q59.04 47.54 59.22 46.36H57.52V45.46H59.32V45.34Q59.33 44.96 59.36 42.73H57.77V41.83H59.36V39.92H60.26Q60.26 40.96 60.24 41.83H62.55V45.46H63.46V46.36"
    "ZM60.23 45.46H61.68V42.73H60.24Q60.23 43.81 60.23 45.21Z"
)
#: 按游戏参考图重绘的低对比刻线（矢量底纹，不是游戏原始贴图），96×111 画布。
_ETCHING = (
    '<g fill="none" stroke="#667580" stroke-width=".65" opacity=".27">'
    '<path d="M49 3V50 M49 58V107 M25 20L40 44 M57 31L65 12 M60 36L75 19 M62 41L86 25 M63 46L90 34 M63 51L92 44 '
    'M62 56H92 M60 61L90 76 M58 65L82 88 M56 68L65 91"/>'
    '<path d="M9 31V58 M13 31V54 M8 61H37 M58 75L63 89" stroke-dasharray=".5 1.4"/>'
    '<circle cx="49" cy="54" r=".6"/></g>'
    f'<g fill="#697781" opacity=".32"><path d="{_ETCHING_LETTERS}"/>'
    '<path d="M35 72h6v6h-6z M36 66h1v3h-1z M39 66h1v3h-1z"/></g>'
)


def _hexagon(x: float, y: float, width: float, height: float) -> str:
    """``polygon(50% 0, 100% 25%, 100% 75%, 50% 100%, 0 75%, 0 25%)`` of a box."""
    points = ((width / 2, 0), (width, height / 4), (width, height * 3 / 4), (width / 2, height),
              (0, height * 3 / 4), (0, height / 4))
    return " ".join(f"{x + px:g},{y + py:g}" for px, py in points)


def _gradient(gradient_id: str, x: float, y: float, width: float, height: float, stops: str,
              angle: float = 145) -> str:
    """CSS ``linear-gradient(<angle>deg, ...)`` over a box, as an SVG gradient in user space."""
    radians = math.radians(angle)
    dx, dy = math.sin(radians), -math.cos(radians)
    half = (abs(width * dx) + abs(height * dy)) / 2
    cx, cy = x + width / 2, y + height / 2
    return (f'<linearGradient id="{gradient_id}" gradientUnits="userSpaceOnUse" x1="{cx - dx * half:.3f}" '
            f'y1="{cy - dy * half:.3f}" x2="{cx + dx * half:.3f}" y2="{cy + dy * half:.3f}">{stops}</linearGradient>')


def _recess_svg(prefix: str, *, etched: bool) -> str:
    """An unused (``etched``) or art-less slot, 80×92: ``.medal-wall-recess`` with its ``::before``.
    ``prefix`` keeps the ids apart, the wall SVG holds several of them."""
    w, h = SLOT_WIDTH, SLOT_HEIGHT
    scale = min(w / 96, h / 111)
    etching = (f'<g transform="translate({(w - 96 * scale) / 2:.3f} {(h - 111 * scale) / 2:.3f}) scale({scale:.5f})">'
               f'{_ETCHING}</g>') if etched else ""
    # ``::before``: inset 2px, its own hexagon, and ``box-shadow: inset 0 3px 10px #7c889340`` (blur sigma 5).
    return (
        f'<defs><clipPath id="{prefix}o"><polygon points="{_hexagon(0, 0, w, h)}"/></clipPath>'
        f'<clipPath id="{prefix}i"><polygon points="{_hexagon(2, 2, w - 4, h - 4)}"/></clipPath>'
        + _gradient(f"{prefix}g", 0, 0, w, h,
                    '<stop offset="0" stop-color="#89949c"/><stop offset="1" stop-color="#e0e5e8"/>')
        + _gradient(f"{prefix}f", 2, 2, w - 4, h - 4,
                    '<stop offset="0" stop-color="#aab3ba"/><stop offset=".7" stop-color="#c0c8cd"/>'
                    '<stop offset="1" stop-color="#c0c8cd"/>')
        # A filter region in user space: resvg clips a percentage region of this path to a quarter of the slot.
        + f'<filter id="{prefix}b" filterUnits="userSpaceOnUse" x="-20" y="-20" width="{w + 40}" height="{h + 40}">'
        '<feGaussianBlur stdDeviation="5"/></filter></defs>'
        f'<g opacity=".62" clip-path="url(#{prefix}o)">'
        f'<rect width="{w}" height="{h}" fill="url(#{prefix}g)"/>'
        f'<g clip-path="url(#{prefix}i)">'
        f'<rect x="2" y="2" width="{w - 4}" height="{h - 4}" fill="url(#{prefix}f)"/>'
        f'<path fill-rule="evenodd" fill="#7c8893" fill-opacity=".25" filter="url(#{prefix}b)" '
        f'd="M-40 -40H{w + 40}V{h + 40}H-40Z M2 5V{h + 1}H{w - 2}V5Z"/>'
        f'</g>{etching}</g>'
    )


@lru_cache(maxsize=1)
def _unavailable_svg() -> str:
    """缺图的已设置槽位，叠在凹槽上：虚线轮廓（96×111 画布等比缩进格子）+「图标暂缺」。"""
    scale = min(SLOT_WIDTH / 96, SLOT_HEIGHT / 111)
    return (
        f'<g transform="translate({(SLOT_WIDTH - 96 * scale) / 2:.3f} {(SLOT_HEIGHT - 111 * scale) / 2:.3f}) '
        f'scale({scale:.5f})"><polygon points="48,3 93,29 93,82 48,108 3,82 3,29" fill="none" stroke="#566570" '
        'stroke-width="1.2" stroke-dasharray="4 3"/></g>'
        f'<path fill="#566570" d="{_UNAVAILABLE_LETTERS}"/>'
    )


@lru_cache(maxsize=1)
def _backplate_svg() -> str:
    """十个外扩 9px 的六边形合成的蜂窝背板：金属渐变，沿整体外轮廓的内阴影，再加上 1px 暗 / 1px 亮的
    上下描边（定稿 ``filter: drop-shadow(0 -1px 0 #101316) drop-shadow(0 1px 0 #ffffff38)``）。"""
    paths = []
    for slot in range(MEDAL_WALL_MAX_SLOTS):
        row, column = slot % 2, slot // 2
        x = WALL_STRIDE * column + WALL_ROW_INDENT * row
        y = WALL_ROW_HEIGHT * row
        w, h = SLOT_WIDTH + 2 * WALL_INSET, SLOT_HEIGHT + 2 * WALL_INSET
        points = ((x + w / 2, y), (x + w, y + h / 4), (x + w, y + h * .75),
                  (x + w / 2, y + h), (x, y + h * .75), (x, y + h / 4))
        paths.append("M" + " L".join(f"{px:g},{py:g}" for px, py in points) + " Z")
    return (
        '<defs><linearGradient id="m" x1="0" y1="0" x2=".3" y2="1">'
        '<stop stop-color="#939da5"/><stop offset=".55" stop-color="#bac2c7"/>'
        '<stop offset="1" stop-color="#aab4bc"/></linearGradient>'
        '<filter id="i" x="-10%" y="-10%" width="120%" height="120%">'
        '<feOffset in="SourceAlpha" dx="0" dy="4" result="offset"/>'
        '<feGaussianBlur in="offset" stdDeviation="3" result="blur"/>'
        '<feComposite in="SourceAlpha" in2="blur" operator="out" result="edge"/>'
        '<feFlood flood-color="#101820" flood-opacity=".75" result="shade"/>'
        '<feComposite in="shade" in2="edge" operator="in" result="shadow"/>'
        '<feComposite in="shadow" in2="SourceGraphic" operator="over"/></filter>'
        # CSS filter functions work in sRGB.
        '<filter id="d" x="-2%" y="-5%" width="104%" height="110%" color-interpolation-filters="sRGB">'
        '<feOffset in="SourceAlpha" dy="-1" result="o1"/>'
        '<feFlood flood-color="#101316"/><feComposite in2="o1" operator="in" result="s1"/>'
        '<feMerge result="m1"><feMergeNode in="s1"/><feMergeNode in="SourceGraphic"/></feMerge>'
        '<feOffset in="m1" dy="1" result="o2"/>'
        '<feFlood flood-color="#ffffff" flood-opacity=".2196"/><feComposite in2="o2" operator="in" result="s2"/>'
        '<feMerge><feMergeNode in="s2"/><feMergeNode in="m1"/></feMerge></filter></defs>'
        f'<g filter="url(#d)"><path d="{" ".join(paths)}" fill="url(#m)" filter="url(#i)"/></g>'
    )


@dataclass(frozen=True, slots=True)
class WallSlot:
    """One hexagon of the wall: ``state`` is ``loaded``, ``unavailable`` (set, no art) or ``empty`` (unused)."""
    slot: int
    state: str
    name: str = ""
    plated: bool = False
    src: str = ""


def wall_slots(wall: list[MedalWallItemView], icons: dict[str, str]) -> list[WallSlot]:
    """All ten slots in order; slots outside 1–10 are ignored. Art: AKEData first, the same tier's Skland icon
    when that failed."""
    by_slot = {item.slot: item for item in wall if 1 <= item.slot <= MEDAL_WALL_MAX_SLOTS}
    slots = []
    for number in range(1, MEDAL_WALL_MAX_SLOTS + 1):
        item = by_slot.get(number)
        if item is None:
            slots.append(WallSlot(number, "empty", "未设置奖章"))
            continue
        src = icons.get(item.icon_url) or icons.get(item.fallback_icon_url) or ""
        slots.append(WallSlot(number, "loaded" if src else "unavailable", item.name, item.plated, src))
    return slots


def slot_origin(slot: int) -> tuple[float, float]:
    """Top-left of a slot in the backplate's coordinates."""
    row, column = (slot - 1) % 2, (slot - 1) // 2
    return WALL_INSET + WALL_STRIDE * column + WALL_ROW_INDENT * row, WALL_INSET + WALL_ROW_HEIGHT * row


def wall_svg(wall: list[MedalWallItemView], icons: dict[str, str]) -> str:
    """The wall as one SVG: backplate, then the slots in order (a later medal's corners overlap the earlier)."""
    width, height = WALL_SIZE
    parts = [_backplate_svg()]
    for slot in wall_slots(wall, icons):
        x, y = slot_origin(slot.slot)
        if slot.state == "loaded":
            parts.append(f'<image x="{x + (SLOT_WIDTH - WALL_ICON) / 2:g}" y="{y + (SLOT_HEIGHT - WALL_ICON) / 2:g}" '
                         f'width="{WALL_ICON}" height="{WALL_ICON}" href="{slot.src}"/>')
            continue
        inner = _recess_svg(f"s{slot.slot}", etched=slot.state == "empty")
        if slot.state == "unavailable":
            inner += _unavailable_svg()
        parts.append(f'<svg x="{x}" y="{y}" width="{SLOT_WIDTH}" height="{SLOT_HEIGHT}" '
                     f'viewBox="0 0 {SLOT_WIDTH} {SLOT_HEIGHT}">{inner}</svg>')
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
            f'viewBox="0 {-WALL_EDGE} {width} {height}">{"".join(parts)}</svg>')


def medal_wall(wall: list[MedalWallItemView], icons: dict[str, str]):
    """账号名片上的奖章墙，十格蜂窝；未设置的格是带刻线的凹槽，已设置但缺图的格是虚线轮廓 +「图标暂缺」。
    An SVG ``Image`` (rasterised at its drawn device size), not a ``Composite``: composite layers are
    rasterised at the render server's fixed SVG size, which blurs the 494px backplate."""
    width, height = WALL_SIZE
    image = b.image(svg_uri(wall_svg(wall, icons)), alt="奖章墙", fit="fill",
                    style={"width": width, "height": height, "shrink": 0})
    # The negative margin goes on a wrapper: on the image itself takumi would narrow it to the column.
    return b.stack(image, style={"margin": WALL_MARGIN, "gap": 0, "shrink": 0})


# --- header ---------------------------------------------------------------------------------------------------------


def _chip(key: str, label: str, value: int):
    """``.mm-chip``：4px 色条，15/1.5 标签 + 18/700 白色数字，基线对齐；为 0 时弱化。"""
    zero = not value
    return ef.row(
        ef.text(label, 15, color="rgba(255,255,255,0.4)" if zero else "headText2", line=1.5),
        ef.text(str(value), 18, weight=400 if zero else 700, color="rgba(255,255,255,0.5)" if zero else "headText",
                line=1.5),
        gap=8, align="baseline", padding=[4, 12], radius=6,
        background="rgba(255,255,255,0.04)" if zero else "rgba(255,255,255,0.07)",
        border={"left": {"width": 4, "color": CHIP_ZERO if zero else CHIP_COLORS[key]}},
    )


def _chips(view: MedalMissingView):
    counts = {"not_obtained": view.not_obtained_count, "not_maxed": view.not_maxed_count,
              "not_plated": view.not_plated_count}
    return b.stack(*(_chip(key, label, counts[key]) for key, label in GROUPS), direction="row", wrap=True,
                   style={"gap": 8, "margin": [14, 0, 0, 0]})


def _header(view: MedalMissingView, wall: bool, icons: dict[str, str]):
    server = server_label(view.server_name) or "默认服务器"
    subtitle = " · ".join(part for part in (view.nickname, server, view.uid) if part)
    # 计数小块只和奖章墙一起出现；没有墙（或续页）时是紧凑表头。
    return ef.header("蚀刻章缺章", source=ef.community_tag(view.server_name), watermark="MEDALS", subtitle=subtitle, accent=mc.ACCENT,
                     side=medal_wall(view.wall, icons) if wall else None, below=wall and _chips(view),
                     align="center" if wall else "start")


# --- stats ----------------------------------------------------------------------------------------------------------


def _owned(view: MedalMissingView, *, width: float):
    """``.x-stat``：「已拥有」，数值 42/700 后接 22px 的「/ 总数」，下方 6px 进度细条。"""
    value = ef.row(
        mc.stat_value(view.owned_count),
        view.total_count and ef.text(f"/ {view.total_count:,}", 22, color="text3", line=1.05, wrap=False),
        gap=4, align="baseline",
    )
    fraction = view.owned_count / view.total_count if view.total_count else None
    # 12px under the value: the cell's 6px gap and 6 more.
    progress = view.total_count and b.stack(ef.bar(fraction, height=6), style={"margin": [6, 0, 0, 0], "gap": 0})
    return mc.cell(mc.stat_label("已拥有"), value, progress, gap=6, width=width, border=False)


def _stats(view: MedalMissingView, grades: dict[int, str]):
    widths = mc.cell_widths(4)
    return mc.stats_panel(ef.row(
        _owned(view, width=widths[0]),
        *(mc.grade(level, mc.level_count(view.level_counts, level), grades, width=width)
          for level, width in zip((3, 2, 1), widths[1:])),
        align="stretch", background="block", radius=14,
    ))


# --- medal lists ----------------------------------------------------------------------------------------------------


def _stage(label: str, color: str):
    """``.medal-stage``：小三角 + 14px 字（字距 .04em，行高 1.4），下方 3px。"""
    return ef.row(mc.mark(color), ef.text(label, 14, color=color, line=1.4, letterSpacing=0.56), gap=6,
                  margin=[0, 0, 3, 0])


def _item(medal: MedalItemView, icons: dict[str, str], *, width: float | None):
    info = mc.info(mc.name(medal), mc.meta(medal), *mc.copy(medal.description, medal.condition, first_margin=6))
    return mc.tile(mc.icon_box(medal, icons), info, width=width, padding=ITEM_PADDING)


def _pair_card(medal: MedalItemView, icons: dict[str, str], *, after: bool, plating: bool):
    labels = ("镀层后" if plating else "升级后") if after else ("镀层前" if plating else "当前档位")
    color = "#6f777d" if after else "#9aa1a7"  # --text-2 / --text-3
    info = mc.info(
        _stage(labels, color),
        mc.name(medal),
        mc.meta(medal, tags=not after),
        *(mc.copy(medal.next_description, medal.next_condition, first_margin=6) if after
          else mc.copy(medal.description, medal.condition, first_margin=6)),
    )
    icon = mc.icon_box(medal, icons, medal.next_icon_url if after else medal.icon_url)
    padding = mc.TILE_PADDING if after else ITEM_PADDING
    return ef.row(icon, info, gap=18, align="start", padding=padding, width=PAIR_CARD, shrink=0)


def _pair(medal: MedalItemView, icons: dict[str, str], *, plating: bool):
    """``.medal-upgrade``：当前档（镀层前）→ 下一档（镀层后），各带描述与条件。"""
    arrow = ef.column(b.image(svg_uri(ARROW_SVG), alt="", style={"width": 12, "height": 18, "shrink": 0}),
                      width=ARROW_COLUMN, shrink=0, align="center", justify="center")
    return ef.row(
        _pair_card(medal, icons, after=False, plating=plating), arrow,
        _pair_card(medal, icons, after=True, plating=plating),
        align="stretch", background="block", radius=14,
    )


def _has_next(medal: MedalItemView) -> bool:
    return bool(medal.next_description or medal.next_condition or medal.next_icon_url)


def _list(key: str, medals: list[MedalItemView], icons: dict[str, str]):
    if key == "not_obtained":
        if len(medals) == 1:
            return _item(medals[0], icons, width=None)
        # ``grid-template-columns: repeat(2, minmax(0, 1fr))``：同一行两格拉到等高。
        rows = [ef.row(*(_item(medal, icons, width=mc.COLUMN) for medal in medals[index:index + 2]),
                       gap=mc.LIST_GAP, align="stretch")
                for index in range(0, len(medals), 2)]
        return ef.column(*rows, gap=mc.LIST_GAP)
    plating = key == "not_plated"
    return ef.column(*(_pair(medal, icons, plating=plating) if _has_next(medal) else _item(medal, icons, width=None)
                       for medal in medals), gap=mc.LIST_GAP)


def _section(key: str, title: str, medals: list[MedalItemView], total: int, icons: dict[str, str]):
    count = f"{total} 枚" if total == len(medals) else f"本页 {len(medals)} / 共 {total} 枚"
    return ef.panel(ef.section_title(title, count), _list(key, medals, icons))


def _empty():
    # ``.medal-main .empty``：--block 底，圆角 14，28/20 内边距，15/1.6 居中弱文字；放在面板里。
    return ef.panel(ef.row(ef.text(EMPTY_NOTE, 15, color="text3", line=1.6), justify="center", background="block",
                           radius=14, padding=[28, 20]))


# --- document -------------------------------------------------------------------------------------------------------


def _footer(view: MedalMissingView, page: int, pages: int):
    # 定稿的页脚离最后一块面板 16px（外边距合并），不是外壳的 12。
    right = " · ".join(part for part in (
        view.snapshot_version and f"快照版本 {view.snapshot_version}",
        f"已展示 {view.shown_count}",
        pages > 1 and f"{page} / {pages}",
    ) if part)
    return ef.row(ef.text(SOURCE_NOTE.format(source=ef.community_source(view.server_name)), 14, color="text3"), ef.spacer(), ef.text(right, 14, color="text3"),
                  padding=[0, 6])


Entry = tuple[str, MedalItemView]


def entries(view: MedalMissingView) -> list[Entry]:
    return [(key, medal) for key, _ in GROUPS for medal in getattr(view, key)]


def paginate(listed: list[Entry], size: int = mc.PAGE_SIZE) -> list[list[Entry]]:
    """Pages of at most ``size`` medal blocks, as even as the order allows: an 未获得 medal is one block (half
    a row), an 未升满 / 未镀层 one is a full-width pair of cards and counts two. A page break does not split
    an 未获得 row of two. One empty page when nothing is missing."""
    weights = [1 if key == "not_obtained" else 2 for key, _ in listed]
    total = sum(weights)
    if total <= size:
        return [list(listed)]
    limit = math.ceil(total / math.ceil(total / size))
    pages: list[list[Entry]] = [[]]
    used = obtained = 0
    for entry, weight in zip(listed, weights):
        odd_row = entry[0] == "not_obtained" and obtained % 2 == 1
        if pages[-1] and used + weight > limit and not odd_row:
            pages.append([])
            used = obtained = 0
        pages[-1].append(entry)
        used += weight
        obtained += entry[0] == "not_obtained"
    return pages


def medal_missing_document(view: MedalMissingView, page_entries: list[Entry] | None = None, *, page: int = 1,
                           pages: int = 1, icons: dict[str, str] | None = None,
                           wall_icons: dict[str, str] | None = None, grades: dict[int, str] | None = None):
    """One page: ``page_entries`` defaults to every listed medal. The wall shows on the first page only."""
    icons = icons or {}
    page_entries = entries(view) if page_entries is None else page_entries
    totals = {"not_obtained": view.not_obtained_count, "not_maxed": view.not_maxed_count,
              "not_plated": view.not_plated_count}
    sections = []
    for key, title in GROUPS:
        medals = [medal for group, medal in page_entries if group == key]
        if medals:
            sections.append(_section(key, title, medals, max(totals[key], len(medals)), icons))
    notice = view.truncated and ef.text(TRUNCATED_NOTE, 14, color="text3", line=1.6, margin=[-4, 6, 0, 6])
    wall = bool(view.wall) and page == 1
    return ef.page(
        _stats(view, grades or {}),
        notice,
        *(sections or [_empty()]),
        _footer(view, page, pages),
        header=_header(view, wall, wall_icons or {}), title="蚀刻章缺章",
    )


# --- drawing --------------------------------------------------------------------------------------------------------


def _list_urls(view: MedalMissingView) -> list[str]:
    medals = [medal for _, medal in entries(view)]
    return [*(medal.icon_url for medal in medals), *(medal.next_icon_url for medal in medals)]


def _fit(downloaded: dict[str, str], list_urls: set[str], wall_urls: set[str]):
    """Blocking (Pillow): list art at 88px, wall art at 97px."""
    icons = mc.fitted_icons({url: src for url, src in downloaded.items() if url in list_urls})
    wall = mc.fitted_icons({url: src for url, src in downloaded.items() if url in wall_urls}, WALL_ICON)
    return icons, wall


async def medal_icons(view: MedalMissingView) -> tuple[dict[str, str], dict[str, str]]:
    """(list art, wall art) by URL, inline and display-sized; missing ones are left out."""
    list_urls = {url for url in _list_urls(view) if url}
    wall_urls = {item.icon_url for item in view.wall if item.icon_url}
    with asset_render_budget():
        downloaded = await mc.download_icons([*_list_urls(view), *(item.icon_url for item in view.wall)])
        # 只在高清图缺失时加载同一档位 / 镀层的森空岛备用图，正常路径不多发请求。
        fallback = [item.fallback_icon_url for item in view.wall
                    if not downloaded.get(item.icon_url) and item.fallback_icon_url
                    and item.fallback_icon_url != item.icon_url]
        if fallback:
            downloaded.update(await mc.download_icons(fallback))
            wall_urls.update(fallback)
    if not downloaded:
        return {}, {}
    return await asyncio.to_thread(_fit, downloaded, list_urls, wall_urls)


def _build_pages(view: MedalMissingView, icons: dict[str, str], wall_icons: dict[str, str]):
    grades = mc.grade_icons()
    chunks = paginate(entries(view))
    return [medal_missing_document(view, chunk, page=index, pages=len(chunks), icons=icons, wall_icons=wall_icons,
                                   grades=grades)
            for index, chunk in enumerate(chunks, 1)]


async def draw_medal_missing_card(view: MedalMissingView) -> tuple[bytes, ...]:
    icons, wall_icons = await medal_icons(view)
    # Reads the grade badges and bakes the header watermark the first time (cached afterwards).
    documents = await asyncio.to_thread(_build_pages, view, icons, wall_icons)
    pages = []
    for index, document in enumerate(documents, 1):
        pages.append(await ef.render(document, pixel_ratio=mc.PIXEL_RATIO, label=f"medal-missing p{index}"))
    return tuple(pages)


__all__ = ["draw_medal_missing_card", "entries", "medal_icons", "medal_missing_document", "medal_wall", "paginate",
           "wall_slots"]
