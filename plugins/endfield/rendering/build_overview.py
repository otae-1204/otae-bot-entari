from __future__ import annotations

import asyncio
import math
from collections import Counter
from statistics import mean

from afterglow_frame import builders as b

from otae_bot.infrastructure.rendering.afterglow import svg_uri

from ..account.build.models import TEAM_SIZE, BuildReport
from . import build_common as ui
from . import shell as ef
from .account_detail import ELEMENT_COLORS, element_color
from .investment import _rarity_chip


def _header(report, art):
    a = report.account
    meta = f"UID {report.uid} · {report.server} · 权限等级 {a.authority} · 探索等级 {report.world_level}"
    return ui.header(
        a.nickname, "", meta,
        [ui.chip("干员", str(a.operator_count)), ui.chip("高练", str(a.high_count), True),
         ui.chip("专三技能", str(a.m3_total)), ui.chip("理智投入", f"{a.stamina:,.0f}" if a.stamina is not None else "—")],
        ui.stage_counts(a.stages), "ENDMIN", source=ef.community_tag(report.server), portrait=ui.portrait(art, a.avatar, a.nickname),
    )


def _summary(report):
    a = report.account
    ops = report.operators
    weapons = [o.operator.weapon for o in ops if o.operator.weapon]
    maxed = sum((w.level or 0) >= 90 for w in weapons)
    gems = sum(bool(w.gem_icon_url or w.gem_name) for w in weapons)
    matched = sum(o.required > 0 and o.matched == o.required for o in ops)
    gold = sum(any(s.maximum for s in slot) for o in ops for slot in o.slots)
    full = sum(o.score.body_pct == 100 for o in ops)
    return ef.row(
        ui.panel(ui.section("主力练度", note="干员本体"), ef.stat_block([
            (f"主力 {min(4,len(ops))} 人", f"{a.top4_body_avg:.1f}%", "本体均值"),
            (f"主力 {min(TEAM_SIZE,len(ops))} 人", f"{a.team_body_avg:.1f}%", "本体均值"),
            ("高练干员", f"{a.high_count} 位", f"本体满练 {full} 位"),
        ], value=31, padding=(12, 18)), width=0, grow=1),
        ui.panel(ui.section("已穿戴装备与基质"), ef.stat_block([
            ("Lv.90 武器", f"{maxed} 把", f"共穿戴 {len(weapons)} 把"),
            ("有效词条全匹配", f"{matched} 枚", f"满蚀刻 {a.gem_maxed} / {gems} 枚"),
            ("有效满锻装备", f"{a.full_equips} 件", f"可精锻装备 {gold} 件"),
        ], value=31, padding=(12, 18)), width=0, grow=1),
        gap=16,
    )


_AXES = ("等级与突破", "信赖强化", "技能专精", "武器与基质", "装备精锻")
_RADAR_WIDTH, _RADAR_HEIGHT = 518, 294


def _radar_svg(ratios: tuple[float, ...], all_ratios: tuple[float, ...] | None = None) -> str:
    cx, cy, radius = _RADAR_WIDTH / 2, 159, 94
    angles = [i * math.tau / len(_AXES) for i in range(len(_AXES))]

    def point(angle, scale):
        return cx + radius * scale * math.sin(angle), cy - radius * scale * math.cos(angle)

    def polygon(points, style):
        coords = " ".join(f"{x:.2f},{y:.2f}" for x, y in points)
        return f'<polygon points="{coords}" {style}/>'

    outer = [point(a, 1) for a in angles]
    values = [point(a, ratio) for a, ratio in zip(angles, ratios, strict=True)]
    parts = [
        (f'<svg xmlns="http://www.w3.org/2000/svg" width="{_RADAR_WIDTH}" height="{_RADAR_HEIGHT}" '
         f'viewBox="0 0 {_RADAR_WIDTH} {_RADAR_HEIGHT}" stroke-linejoin="round">'),
        polygon(outer, 'fill="#f8fafc" stroke="#cbd5df" stroke-width="1.5"'),
    ]
    for scale in (.25, .5, .75):
        parts.append(polygon((point(a, scale) for a in angles), 'fill="none" stroke="#e1e6ea"'))
    parts.extend(f'<line x1="{cx}" y1="{cy}" x2="{x:.2f}" y2="{y:.2f}" stroke="#dce3ea"/>'
                 for x, y in outer)
    parts.append(polygon(values, 'fill="#efb119" fill-opacity=".22" stroke="#d49600" stroke-width="2.5"'))
    if all_ratios is not None:
        all_values = [point(a, ratio) for a, ratio in zip(angles, all_ratios, strict=True)]
        parts.append(polygon(
            all_values,
            'fill="#2c63a8" fill-opacity=".10" stroke="#3b78c2" stroke-width="1.8" stroke-dasharray="4 3"',
        ))
        parts.extend(f'<circle cx="{x:.2f}" cy="{y:.2f}" r="3" fill="#3b78c2" stroke="white" stroke-width="1.5"/>'
                     for x, y in all_values)
    parts.extend(f'<circle cx="{x:.2f}" cy="{y:.2f}" r="4.5" fill="#dfa200" stroke="white" stroke-width="2"/>'
                 for x, y in values)
    return "".join(parts) + "</svg>"

def _progress(report: BuildReport):
    top = report.operators[:TEAM_SIZE]
    ratios = tuple(mean(o.progress[i] for o in top) for i in range(len(_AXES)))
    show_all = len(report.operators) > len(top)
    all_ratios = tuple(mean(o.progress[i] for o in report.operators) for i in range(len(_AXES))) if show_all else None

    def label(i, align, width):
        percent = round(ratios[i] * 100)
        color = ui.GOLD if percent == 100 else "info" if percent >= 80 else "warning"
        value = ef.text(f"{percent}%", 16, weight=700, color=color, wrap=False)
        if all_ratios is not None:
            value = ef.row(
                value,
                ef.text(f"/ {round(all_ratios[i] * 100)}%", 12, weight=600, color="#527199", wrap=False),
                gap=4, align="baseline",
            )
        return ef.column(ef.text(_AXES[i], 14, weight=700, wrap=False), value, align=align, width=width, gap=2)

    def swatch(color, text):
        return ef.row(b.stack(style={"width": 10, "height": 10, "radius": 3, "gap": 0, "background": color}),
                      ef.text(text, 14, color="text2", wrap=False), gap=6)

    note = (ef.row(swatch("#efb119", f"主力 {len(top)} 人"), swatch("#3b78c2", f"全 {len(report.operators)} 位"), gap=12)
            if show_all else f"主力 {len(top)} 人")
    # 标签固定在外圈之外，数值变化只改变雷达图的填充区域。
    chart = b.stack(
        ef.row(label(0, "center", 148), justify="center", height=36),
        ef.row(label(4, "end", 140), label(1, "start", 140), justify="between", height=36, margin=[46, 0, 0, 0]),
        ef.row(label(3, "end", 170), label(2, "start", 170), justify="between", height=36, margin=[136, 0, 0, 0]),
        background=[b.image_layer(svg_uri(_radar_svg(ratios, all_ratios)), fit="fill")],
        style={"width": _RADAR_WIDTH, "height": _RADAR_HEIGHT, "gap": 0},
    )
    return ui.panel(ui.section("养成进度", note=note), chart)

def _elements(report):
    counts = Counter(o.operator.element for o in report.operators if o.score.body_pct >= 80)
    cells = [ef.column(
        ef.text(name, 14, color="text2"), ef.text(str(counts[name]), 23, weight=700), gap=5, padding=[10, 0],
        align="center", width=0, grow=1, radius=10, background="rowAlt",
        border={"top": {"width": 4, "color": ELEMENT_COLORS.get(name, "neutral")}},
    ) for name in ("灼热", "物理", "自然", "电磁", "寒冷", "异质") if name in counts or name != "异质"]
    a = report.account
    return ui.panel(ui.section("属性分布", note=f"高练 {a.high_count} 位"), ef.row(*cells, gap=9),
                    ef.row(ef.tag(f"专三 {a.m3_total} 项"), ef.tag(f"满蚀刻 {a.gem_maxed} 枚"),
                           ef.tag(f"有效满锻 {a.full_equips} 件"), gap=10), grow=1)


def _gaps(o):
    s, weapon = o.score, o.operator.weapon
    items = []
    if not weapon:
        items.append("武器空缺")
    elif (weapon.level or 0) < 90:
        items.append(f"武器 Lv.{weapon.level}")
    if o.trust.level < o.trust.maximum:
        items.append(f"信赖 {o.trust.level}/{o.trust.maximum}")
    if s.skill_gap:
        items.append(f"{s.skill_gap} 技能未满专")
    if o.matched < o.required:
        items.append(f"基质 {o.matched}/{o.required}")
    elif not o.gem_maxed:
        items.append("基质未满蚀刻")
    if o.unforgeable_slots:
        items.append("、".join(o.unforgeable_slots) + "不可精锻")
    if s.forge < s.forge_max:
        items.append(f"有效 {s.forge}/{s.forge_max} 锻")
    if any(t.level < t.maximum for t in o.talents):
        items.append("战斗天赋")
    if o.operator.equipped_count < 4:
        items.append("装备未齐")
    elif not s.active_suit:
        items.append(o.suit_label)
    return " · ".join(items[:2]) or ("已满练" if s.body_pct == s.gear_pct == 100 else "等级与突破")


def _roster(report, art):
    top = report.operators[:TEAM_SIZE]
    def row(cells, hl=False, *, stripe="", header=False):
        widths = (184, 72, 92, 92, 150, 0)
        return ef.row(
            *(ef.row(cell, justify="center" if i in (1, 2, 3) else "start", width=w, grow=int(not w),
                     minWidth=0, shrink=0) for i,(cell,w) in enumerate(zip(cells, widths))),
            padding=[4 if header else 7, 10, 4 if header else 7, 10 if stripe else 15],
            background=None if header else "hlRow" if hl else "block",
            border={"left": {"color": stripe, "width": 5}} if stripe else None, radius=10, gap=5,
        )

    head = row([ef.text(c, 14, color="text2", weight=700) for c in
                ("干员", "评级", "干员本体", "当前配装", "套装状态", "待提升项")], header=True)
    rows = []
    for o in top:
        s = o.score
        identity = ef.row(ui.avatar(art, s.portrait, s.name, 32), _rarity_chip(o.operator.rarity),
                          ef.text(s.name, 16, weight=700, max_lines=1), gap=7)
        rows.append(row([
            identity, ui.badge(s.stage, 26), ef.text(f"{s.body_pct:.0f}%", 16, weight=700),
            ef.text(f"{s.gear_pct:.0f}%", 16, weight=700, color="info" if s.gear_pct >= 80 else "warning"),
            ef.text(o.suit_label, 15, max_lines=1), ef.text(_gaps(o), 14, color="text2", max_lines=1),
        ], s.body_pct >= 93 and s.gear_pct >= 95, stripe=element_color(o.operator)))
    return ui.panel(ui.section("干员练度", note=f"前 {len(top)} / {len(report.operators)} 位"),
                    ef.column(head, *rows, gap=6), width=0, grow=1)


def overview_document(report: BuildReport, art: dict):
    footer = ui.source(report)
    if report.missing:
        names = "、".join(report.missing[:4])
        extra = f"等 {len(report.missing)} 位" if len(report.missing) > 4 else ""
        footer += f" · 养成表未收录 {names}{extra}，未计入练度"
    return ef.page(_summary(report),
                   ef.row(ef.column(_progress(report), _elements(report), gap=16, width=562),
                          _roster(report, art), gap=16, align="stretch"),
                   header=_header(report, art), footer_left=footer,
                   footer_right="/ef 练度 · /ef 养成统计", title="养成总览")


async def draw_overview(report: BuildReport):
    art = await ui.load_images([report.account.avatar, *(o.score.portrait for o in report.operators[:TEAM_SIZE])])
    doc = await asyncio.to_thread(overview_document, report, art)
    return await ef.render(doc, width=ui.WIDTH, label="build-overview")
