"""资源来源分布。每个环以该资源的总量为分母，图表在本地以双倍输出分辨率绘制。"""

from __future__ import annotations

import io
import math
from collections import Counter
from collections.abc import Sequence
from functools import lru_cache

from afterglow_frame import builders as b
from PIL import Image, ImageColor, ImageDraw, ImageFont

from otae_bot.infrastructure.rendering.afterglow import data_uri

from . import shell as ef
from .currency import CURRENCY_COLORS, PANEL_INNER
from .resource_models import Reward

# 同一色阶由深至浅，对应由大至小的来源。
JADE = ("#4b132e", "#831541", "#b82554", "#df4766", "#f8747d", "#ffa89a", "#ffdbca")
STONE = ("#925408", "#b4700b", "#d69520", "#efb44b", "#f9d891")
STANDARD = ("#214d8b", "#326cb1", "#5793d6", "#83b3e8", "#b5d4f5")
INK, MUTED, PAPER, STRIPE, LINE = "#242a30", "#6f777d", "#fefefe", "#f4f6f8", "#e1e6ea"
SCALE = 4
MAIN_HEIGHT = 368
SMALL_HEIGHT = 296

VERSION_GROUPS = {
    "活动与签到": ("版本活动与玩法", "活动商店", "活动签到", "版本末签到", "网页活动"),
    "公告与补偿": ("制作组谢礼", "版本导览", "维护补偿", "修复补偿", "早期公告与赠礼"),
    "探索与建设": ("地图探索", "地区建设与醚质"),
    "剧情、任务与玩法": ("干员剧情与试用", "简制手册", "档案调查", "任务与教学", "模拟空间", "蚀像寻遗"),
    "通行证与问卷": ("协议通行证", "版本问卷"),
}
PERMANENT_GROUPS = {
    "玩法、寻遗与模拟": ("常驻玩法与挑战", "版本活动与玩法", "蚀像寻遗", "模拟空间"),
    "手册与档案": ("简制手册", "档案调查"),
}
SHORT_NAMES = {"新手寻访（仅新手池）": "新手池专用", "早期公告与赠礼": "开服赠礼"}
Series = list[tuple[str, int]]


@lru_cache(maxsize=1)
def grid_src() -> str:
    """与外壳的 40 px 网格同尺寸，图表卡送入渲染器的图片均为 PNG。"""
    step = ef.device_px(1)
    edge = ef.device_px(40)
    tile = Image.new("RGBA", (edge, edge), (29, 34, 39, 0))
    draw = ImageDraw.Draw(tile)
    draw.rectangle((0, 0, step - 1, edge - 1), fill=(29, 34, 39, 11))
    draw.rectangle((0, edge - step, edge - 1, edge - 1), fill=(29, 34, 39, 11))
    buffer = io.BytesIO()
    tile.save(buffer, "PNG")
    return data_uri(buffer.getvalue(), "image/png")


def _ranked(parts: Counter[str], limit: int) -> Series:
    entries = sorted(((k, v) for k, v in parts.items() if v > 0), key=lambda item: (-item[1], item[0]))
    if len(entries) > limit:
        # 为所选档位的增量保留独立扇区，避免较小的协议定制奖励被并入“其他”。
        entries.sort(key=lambda item: item[0] not in {"小月卡", "协议定制"})
        rest = sum(n for _, n in entries[limit - 1:])
        entries = entries[:limit - 1] + [("其他", rest)]
        entries.sort(key=lambda item: (-item[1], item[0]))
    return entries


def distribution(rows: Sequence[Reward], *, permanent: bool) -> tuple[Series, Series, Series]:
    """嵌晶玉按大类聚合，源石和普池按奖励来源展示。细项仍由明细表逐项列出。"""
    groups = PERMANENT_GROUPS if permanent else VERSION_GROUPS
    aliases = {key: group for group, keys in groups.items() for key in keys}
    jade, stone, standard = Counter(), Counter(), Counter()
    for row in rows:
        label = SHORT_NAMES.get(row.label, row.label)
        jade[aliases.get(row.label, label)] += row.diamond
        stone[label] += row.originium
        standard[label] += row.standard_ticket
    return _ranked(jade, len(JADE)), _ranked(stone, len(STONE)), _ranked(standard, len(STANDARD))


@lru_cache(maxsize=24)
def _font(size: int, bold: bool):
    path = ef.BOLD_FONT if bold else ef.BOLD_FONT.with_name("HarmonyOS_Sans_SC_Medium.ttf")
    return ImageFont.truetype(str(path), size * SCALE)


def _text(draw, x, y, label, size, color=INK, align="left", *, bold=True, width=None):
    font = _font(size, bold)
    if width is not None and font.getlength(label) > width * SCALE:
        font = _font(14, bold)
        if font.getlength(label) > width * SCALE:
            while label and font.getlength(label + "…") > width * SCALE:
                label = label[:-1]
            label += "…"
    left, top, right, bottom = draw.textbbox((0, 0), label, font=font)
    dx = {"left": left, "center": (left + right) / 2, "right": right}[align]
    draw.text((round(x * SCALE - dx), round(y * SCALE - (top + bottom) / 2)), label, font=font, fill=color)


def _box(*coords):
    return tuple(round(n * SCALE) for n in coords)


def _labels(points, cy, radius, spacing):
    """同侧折线从上到下排，前后各扫一遍，保证文字间距并限制上下边界。"""
    points.sort(key=lambda p: p[0])
    top, bottom = cy - radius - 11, cy + radius + 11
    ys = []
    for y, *_ in points:
        ys.append(max(y, ys[-1] + spacing if ys else top))
    for i in reversed(range(len(ys))):
        ys[i] = min(ys[i], bottom)
        bottom = ys[i] - spacing
    return zip(points, ys, strict=True)


def _ring(draw, cx, cy, name, unit, entries, palette, number_color, *, main=False):
    radius = 153 if main else 104
    total = sum(n for _, n in entries)
    count = len(entries)
    colors = [palette[round(i * (len(palette) - 1) / max(1, count - 1))] for i in range(count)]
    if count == 1:
        _text(draw, cx, cy - 42, name, 19, MUTED, "center")
        _text(draw, cx, cy, f"{total:,} {unit}", 32, number_color, "center")
        _text(draw, cx, cy + 42, entries[0][0], 18, INK, "center")
        return
    sides = {-1: [], 1: []}
    start = -90
    outer = _box(cx - radius, cy - radius, cx + radius, cy + radius)
    for (label, value), color in zip(entries, colors, strict=True):
        angle = 360 * value / total
        mid = math.radians(start + angle / 2)
        gap = min(.9 if main else .85, angle * .12)
        draw.pieslice(outer, start + gap, start + angle - gap, fill=color)
        start += angle
        dx, dy = math.cos(mid), math.sin(mid)
        sides[1 if dx >= 0 else -1].append((cy + (radius + 15) * dy, dx, dy, label, value, color))
    inner = radius * .625
    draw.ellipse(_box(cx - inner, cy - inner, cx + inner, cy + inner), fill=PAPER)
    _text(draw, cx, cy - (22 if main else 16), name, 19 if main else 17, MUTED, "center")
    if main:
        _text(draw, cx, cy + 17, f"{total:,}", 37, INK, "center")
    else:
        width = _font(32, True).getlength(f"{total:,}") / SCALE
        x = cx - (width + 20) / 2
        _text(draw, x, cy + 14, f"{total:,}", 32, number_color)
        _text(draw, x + width + 4, cy + 19, unit, 16, MUTED, bold=False)

    for side, points in sides.items():
        for (_, dx, dy, label, value, color), y in _labels(points, cy, radius, 31 if main else 52):
            ax, ay = cx + (radius - 8) * dx, cy + (radius - 8) * dy
            # 折点在外圆之外，水平段不会盖住相邻扇区。
            elbow = math.sqrt(max(0, (radius + 15) ** 2 - (y - cy) ** 2))
            bend = cx + side * max(abs(dx) * (radius + 15), elbow)
            end = cx + side * (radius + (40 if main else 25))
            line = tuple(min(round(.68 * n + 38), n) for n in ImageColor.getrgb(color))
            draw.line([_box(ax, ay), _box(bend, y), _box(end, y)], fill=line, width=6, joint="curve")
            draw.ellipse(_box(ax - 4, ay - 4, ax + 4, ay + 4), fill=PAPER)
            draw.ellipse(_box(ax - 2, ay - 2, ax + 2, ay + 2), fill=color)
            align = "left" if side > 0 else "right"
            x = end + side * 7
            if main:
                _text(draw, x, y, f"{value / total:.1%}", 20, INK, align)
            else:
                _text(draw, x, y - 12, label, 16, INK, align, width=143)
                _text(draw, x, y + 12, f"{value:,} {unit} · {value / total:.1%}", 16,
                      number_color, align, width=143)

    if main:
        step = min(60, (MAIN_HEIGHT - 4) / count)
        for i, ((label, value), color) in enumerate(zip(entries, colors, strict=True)):
            y = cy + (i - (count - 1) / 2) * step
            if i % 2 == 0:
                draw.rounded_rectangle(_box(568, y - 24, PANEL_INNER, y + 24), radius=8 * SCALE, fill=STRIPE)
            draw.rounded_rectangle(_box(584, y - 7, 598, y + 7), radius=3 * SCALE, fill=color)
            _text(draw, 612, y, label, 20, width=245)
            _text(draw, 1032, y, f"{value:,} 玉", 20, number_color, "right")
            _text(draw, 1146, y, f"{value / total:.1%}", 20, INK, "right")


def chart_panel(rows: Sequence[Reward], *, tier: str = "零氪", permanent: bool = False, extra=None):
    jade, stone, tickets = distribution(rows, permanent=permanent)
    small = []
    if stone:
        small.append(("衍质源石", "颗", stone, STONE, CURRENCY_COLORS[1]))
    if tickets:
        name = "普池与新手池" if any(r.label.startswith("新手寻访") and r.standard_ticket for r in rows) else "普池"
        small.append((name, "抽", tickets, STANDARD, CURRENCY_COLORS[3]))
    if not jade and not small:
        return None

    height = (MAIN_HEIGHT if jade else 0) + (SMALL_HEIGHT if small else 0) + (46 if jade and small else 0)
    image = Image.new("RGB", (PANEL_INNER * SCALE, height * SCALE), PAPER)
    draw = ImageDraw.Draw(image)
    if jade:
        _ring(draw, 275 if len(jade) > 1 else PANEL_INNER / 2, MAIN_HEIGHT / 2,
              "嵌晶玉", "玉", jade, JADE, CURRENCY_COLORS[2], main=True)
    if jade and small:
        draw.rectangle(_box(0, 390, PANEL_INNER, 390.75), fill=LINE)
    if len(small) == 2:
        draw.rectangle(_box(582, height - SMALL_HEIGHT, 582.75, height - 4), fill=LINE)
    for x, (name, unit, entries, colors, tone) in zip((282, 882) if len(small) == 2 else (582,), small):
        _ring(draw, x, height - 150, name, unit, entries, colors, tone)
    px = ef.device_px(PANEL_INNER), ef.device_px(height)
    buffer = io.BytesIO()
    image.resize(px, Image.Resampling.LANCZOS).save(buffer, "PNG")
    title = "常驻资源分布" if permanent else f"{tier}资源分布"
    node = b.image(data_uri(buffer.getvalue(), "image/png"), alt=title,
                   style={"width": PANEL_INNER, "height": height})
    return ef.panel(ef.section_title(title), node, extra)
