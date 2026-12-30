"""资源来源分布。每个环以该资源的总量为分母，图表在本地以双倍输出分辨率绘制。"""

from __future__ import annotations

from collections import Counter
from collections.abc import Sequence

from PIL import Image, ImageDraw

from . import shell as ef
from .currency import CURRENCY_COLORS, PANEL_INNER
from .donut import (
    INK,
    JADE,
    LINE,
    MUTED,
    PAPER,
    SCALE,
    STANDARD,
    STONE,
    STRIPE,
    draw_ring,
    draw_text,
    font_at,
    image_node,
    scaled,
    shades,
)
from .resource_models import Reward

MAIN_HEIGHT = 368
SMALL_HEIGHT = 296

VERSION_GROUPS = {
    "活动与签到": ("版本活动与玩法", "活动商店", "活动签到", "免费月卡", "版本末签到", "网页活动"),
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


def _ring(draw, cx, cy, name, unit, entries, palette, number_color, *, main=False):
    radius = 153 if main else 104
    total = sum(n for _, n in entries)
    count = len(entries)
    colors = shades(palette, count)
    if count == 1:
        draw_text(draw, cx, cy - 42, name, 19, MUTED, "center")
        draw_text(draw, cx, cy, f"{total:,} {unit}", 32, number_color, "center")
        draw_text(draw, cx, cy + 42, entries[0][0], 18, INK, "center")
        return
    labels = draw_ring(draw, cx, cy, radius, entries, colors, reach=40 if main else 25,
                       spacing=31 if main else 52, seam=.9 if main else .85)
    draw_text(draw, cx, cy - (22 if main else 16), name, 19 if main else 17, MUTED, "center")
    if main:
        draw_text(draw, cx, cy + 17, f"{total:,}", 37, INK, "center")
    else:
        width = font_at(32, True).getlength(f"{total:,}") / SCALE
        x = cx - (width + 20) / 2
        draw_text(draw, x, cy + 14, f"{total:,}", 32, number_color)
        draw_text(draw, x + width + 4, cy + 19, unit, 16, MUTED, bold=False)

    for x, y, align, label, value in labels:
        if main:
            draw_text(draw, x, y, f"{value / total:.1%}", 20, INK, align)
        else:
            draw_text(draw, x, y - 12, label, 16, INK, align, width=143)
            draw_text(draw, x, y + 12, f"{value:,} {unit} · {value / total:.1%}", 16,
                      number_color, align, width=143)

    if main:
        step = min(60, (MAIN_HEIGHT - 4) / count)
        for i, ((label, value), color) in enumerate(zip(entries, colors, strict=True)):
            y = cy + (i - (count - 1) / 2) * step
            if i % 2 == 0:
                draw.rounded_rectangle(scaled(568, y - 24, PANEL_INNER, y + 24), radius=8 * SCALE, fill=STRIPE)
            draw.rounded_rectangle(scaled(584, y - 7, 598, y + 7), radius=3 * SCALE, fill=color)
            draw_text(draw, 612, y, label, 20, width=245)
            draw_text(draw, 1032, y, f"{value:,} 玉", 20, number_color, "right")
            draw_text(draw, 1146, y, f"{value / total:.1%}", 20, INK, "right")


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
        draw.rectangle(scaled(0, 390, PANEL_INNER, 390.75), fill=LINE)
    if len(small) == 2:
        draw.rectangle(scaled(582, height - SMALL_HEIGHT, 582.75, height - 4), fill=LINE)
    for x, (name, unit, entries, colors, tone) in zip((282, 882) if len(small) == 2 else (582,), small):
        _ring(draw, x, height - 150, name, unit, entries, colors, tone)
    title = "常驻资源分布" if permanent else f"{tier}资源分布"
    return ef.panel(ef.section_title(title), image_node(image, title), extra)
