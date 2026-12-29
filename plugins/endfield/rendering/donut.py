"""资源卡和流水卡共用的环形图。扇区和引线超采样后以 PNG 交给 Afterglow。"""

from __future__ import annotations

import io
import math
from collections.abc import Sequence
from functools import lru_cache

from afterglow_frame import builders as b
from PIL import Image, ImageColor, ImageDraw, ImageFont

from otae_bot.infrastructure.rendering.afterglow import data_uri

from . import shell as ef

# 同一色阶由深至浅，对应由大至小的来源。
JADE = ("#4b132e", "#831541", "#b82554", "#df4766", "#f8747d", "#ffa89a", "#ffdbca")
STONE = ("#925408", "#b4700b", "#d69520", "#efb44b", "#f9d891")
STANDARD = ("#214d8b", "#326cb1", "#5793d6", "#83b3e8", "#b5d4f5")
INK, MUTED, PAPER, STRIPE, LINE = "#242a30", "#6f777d", "#fefefe", "#f4f6f8", "#e1e6ea"
SCALE = 4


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


@lru_cache(maxsize=24)
def font_at(size: int, bold: bool):
    path = ef.BOLD_FONT if bold else ef.BOLD_FONT.with_name("HarmonyOS_Sans_SC_Medium.ttf")
    return ImageFont.truetype(str(path), size * SCALE)


def draw_text(draw, x, y, label, size, color=INK, align="left", *, bold=True, width=None):
    font = font_at(size, bold)
    if width is not None and font.getlength(label) > width * SCALE:
        font = font_at(14, bold)
        if font.getlength(label) > width * SCALE:
            while label and font.getlength(label + "…") > width * SCALE:
                label = label[:-1]
            label += "…"
    left, top, right, bottom = draw.textbbox((0, 0), label, font=font)
    dx = {"left": left, "center": (left + right) / 2, "right": right}[align]
    draw.text((round(x * SCALE - dx), round(y * SCALE - (top + bottom) / 2)), label, font=font, fill=color)


def scaled(*coords):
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


def shades(palette: Sequence[str], count: int) -> list[str]:
    return [palette[round(i * (len(palette) - 1) / max(1, count - 1))] for i in range(count)]


def draw_ring(draw: ImageDraw.ImageDraw, cx: float, cy: float, radius: int,
              entries: Sequence[tuple[str, int]], colors: Sequence[str], *,
              reach: int, spacing: int, seam: float) -> list[tuple[float, float, str, str, int]]:
    """画环和引线，返回各个标注的坐标、对齐方向、名称与金额。"""
    total = sum(n for _, n in entries)
    sides = {-1: [], 1: []}
    start = -90
    outer = scaled(cx - radius, cy - radius, cx + radius, cy + radius)
    for (label, value), color in zip(entries, colors, strict=True):
        angle = 360 * value / total
        mid = math.radians(start + angle / 2)
        gap = min(seam, angle * .12)
        draw.pieslice(outer, start + gap, start + angle - gap, fill=color)
        start += angle
        dx, dy = math.cos(mid), math.sin(mid)
        sides[1 if dx >= 0 else -1].append((cy + (radius + 15) * dy, dx, dy, label, value, color))
    inner = radius * .625
    draw.ellipse(scaled(cx - inner, cy - inner, cx + inner, cy + inner), fill=PAPER)
    labels = []
    for side, points in sides.items():
        for (_, dx, dy, label, value, color), y in _labels(points, cy, radius, spacing):
            ax, ay = cx + (radius - 8) * dx, cy + (radius - 8) * dy
            # 折点在外圆之外，水平段不会盖住相邻扇区。
            elbow = math.sqrt(max(0, (radius + 15) ** 2 - (y - cy) ** 2))
            bend = cx + side * max(abs(dx) * (radius + 15), elbow)
            end = cx + side * (radius + reach)
            line = tuple(min(round(.68 * n + 38), n) for n in ImageColor.getrgb(color))
            draw.line([scaled(ax, ay), scaled(bend, y), scaled(end, y)], fill=line, width=6, joint="curve")
            draw.ellipse(scaled(ax - 4, ay - 4, ax + 4, ay + 4), fill=PAPER)
            draw.ellipse(scaled(ax - 2, ay - 2, ax + 2, ay + 2), fill=color)
            align = "left" if side > 0 else "right"
            x = end + side * 7
            labels.append((x, y, align, label, value))
    return labels


def image_node(image: Image.Image, alt: str):
    width, height = image.width // SCALE, image.height // SCALE
    px = ef.device_px(width), ef.device_px(height)
    buffer = io.BytesIO()
    image.resize(px, Image.Resampling.LANCZOS).save(buffer, "PNG")
    return b.image(data_uri(buffer.getvalue(), "image/png"), alt=alt,
                   style={"width": width, "height": height})
