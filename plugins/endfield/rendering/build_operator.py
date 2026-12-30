from __future__ import annotations

import asyncio

from ..account.build.models import BuildReport, OperatorBuild
from ..account.detail.service import EQUIP_SLOTS
from ..account.investment.service import AKEDATA_SPRITES
from ..catalog.views.constants import EQUIPMENT_ABILITY_ATTRIBUTES as ABILITIES
from . import account_detail as ad
from . import build_common as ui
from . import shell as ef
from .loadout import pill, pill_label, pill_value


def _talent_url(icon):
    folder = "skillicon" if icon.startswith("icon_talent_") else "talenttreeicon"
    if icon.startswith("icon_attribute_"):
        folder = "attributeicon"
    return f"{AKEDATA_SPRITES}/{folder}/{icon}.png" if icon else ""


def _head(report, build, art):
    op, score, panel = build.operator, build.score, build.panel
    attributes = pill(pill_label("主"), pill_value(ABILITIES[panel.main], "accent"),
                      pill_label("副"), pill_value(ABILITIES[panel.sub]))
    rating = ui.badge(score.stage, 58) if score.stage else ef.row(
        ef.text("—", 30, weight=700, color="headText3"), justify="center", width=108, height=54,
        radius=9, background="rgba(255,255,255,0.06)", border={"width": 1, "color": "headLine"},
    )
    return ui.header(
        op.name, score.english if score.english != op.name else "",
        f"{report.account.nickname} · UID {report.uid} · {report.server}",
        [ui.chip("等级", f"Lv.{op.level}"), ui.chip("潜能", f"{score.potential}潜"), attributes, ui.chip("", score.category)],
        [ui.kpi(f"{score.body_pct:.0f}%", "干员本体", size=60),
         ui.kpi(f"{score.gear_pct:.0f}%", "当前配装", highlight=score.gear_pct >= 95, size=60),
         ui.kpi(rating, "养成评级", size=60)],
        "OPERATOR", source=ef.community_tag(report.server), portrait=ui.portrait(art, op.portrait_url, op.name),
    )


def _attributes(build):
    p, score = build.panel, build.score

    def value(label, number, note, blue=False):
        return ef.column(ef.text(label, 16, color="text2"),
                         ef.text(f"{number:,}", 31, weight=700, line=1.05, color="info" if blue else "text"),
                         ef.text(note, 13, color="text2", max_lines=1), gap=4, radius=12,
                         background="#f3f7ff" if blue else "block", padding=[12, 14], width=0, grow=1)

    def ability(k, name):
        master = k == p.main
        tag = "主" if master else "副" if k == p.sub else ""
        selected = (score.active_form == "阵诀·意" and k == "Will") or (score.active_form == "阵诀·智" and k == "Wisd")
        color = "#6933ba" if selected else ui.GOLD if master else "text"
        return ef.row(ef.text(name, 15, weight=700), ef.tag(tag, "solid" if master else "soft", 12) if tag else None,
                      ef.text(score.active_form[-1] + "诀", 13, weight=700, color=color) if selected else None,
                      ef.spacer(), ef.text(str(p.abilities[k]), 24, weight=700, color=color),
                      background="#f6f1ff" if selected else "hlRow" if master else "block",
                      gap=6, radius=10, padding=[10, 12], width=0, grow=1)

    def pair(label, number):
        return ef.row(ef.text(label, 14, color="text2"), ef.spacer(), ef.text(number, 15, weight=700, color="info"),
                      width=0, grow=1, padding=[9, 12], background="rowAlt", radius=8)

    return ui.panel(
        ui.section("属性面板"),
        ef.row(value("攻击力", p.attack, f"{p.base_attack} + {p.weapon_attack} · 攻击 {p.attack_bonus:+.0%} · 能力 {p.ability_bonus:+.0%}", True),
               value("生命值", p.hp, f"基础 {p.base_hp:,} · 力量 +{p.abilities['Str']*5}"),
               value("防御力", p.defense, "装备基础防御"), gap=10),
        ef.row(*(ability(k, name) for k, name in ABILITIES.items()), gap=10),
        ef.hline(),
        *(ef.row(*(pair(*item) for item in p.advanced[i:i+4]), gap=10) for i in (0, 4)),
        width=814,
    )


def _talent_level(t):
    if not t.level:
        label, bg, color = "未解锁", "#e8ecef", "#8c96a0"
    elif t.level < t.maximum:
        label, bg, color = f"Lv{t.level}", "#555b5e", "headText"
    else:
        label, bg, color = f"Lv{t.level}", "fill", "accent"
    return ef.text(label, 12, weight=700, color=color, background=bg, padding=[2, 5], radius=5, wrap=False)


def _talents(build, art):
    icons = ad.DetailArt()
    skills = []
    for skill in build.operator.skills:
        color = ad.skill_color(skill)
        content = art.get(skill.icon_url)
        if content:
            try:
                icons.skills[skill.icon_url, color, skill.is_ultimate] = ad.skill_icon_src(content, color, skill.is_ultimate)
            except (OSError, ValueError):
                pass
        skills.append(ef.column(ad._skill(skill, icons),
                                ef.text("普攻" if skill.type_label == "普通攻击" else skill.type_label,
                                        13, color="text2"), align="center", gap=3))

    def talent(t, trust=False):
        bars = [ef.column(width=0, grow=1, height=5, radius=3, background=(
            ("#eba700" if trust else "fill") if i < t.level else "track"
        )) for i in range(t.maximum)]
        icon_bg = "fill" if t.level else "#a4acb4"
        bonus = None
        if trust:
            if not t.level:
                bonus = ef.text(f"未激活 0/{t.maximum}", 13, color="#8c96a0")
            elif build.trust_bonus:
                bonus = ef.text(build.trust_bonus, 13, weight=700)
        title = ef.text(t.name, 13 if len(t.name) > 4 else 14, weight=700,
                        color="text" if t.level or trust else "text3", grow=1, minWidth=0, max_lines=2)
        return ef.row(
            ui.avatar(art, _talent_url(t.icon), t.name, 28, cover=False, background=icon_bg, color=icon_bg),
            ef.column(ef.row(title, None if trust else _talent_level(t), gap=3),
                      ef.row(*bars, gap=4), gap=5, minWidth=0, grow=1),
            bonus, gap=8, background="panel", radius=10, padding=[8, 9], grow=1, width=0,
        )

    return ef.row(ef.row(*skills, justify="between", width=268),
                  ef.column(width=1, height=92, background="line"),
                  ef.column(ef.row(*(talent(t) for t in build.talents), gap=8),
                            ef.row(talent(build.trust, True)), gap=9, grow=1, minWidth=0),
                  padding=[14, 16], gap=14, radius=14, background="block")


def _equipment_bar(label, value, *, effective=False):
    return ef.row(ef.text(label, 14, color="text" if effective else "text2", weight=700 if effective else 400, max_lines=1, minWidth=0, shrink=1), ef.spacer(), value,
                  gap=6, padding=[6, 10], radius=8, background="panel")


def _weapon(build, art):
    weapon, score = build.operator.weapon, build.score
    if not weapon:
        return ef.empty_block("未装备武器")
    controlled = any(t.relevance == "hold" for t in build.terms)
    match = f"基质 {build.matched}/{build.required}" + ("（意诀）" if controlled else "")
    meta = [f"Lv.{weapon.level}"]
    if score.weapon_potential >= 5:
        meta.append("满潜")
    elif score.weapon_potential > 0:
        meta.append(f"{score.weapon_potential} 潜")
    meta.append(f"基础攻击 +{build.panel.weapon_attack}")
    title = ef.row(ui.avatar(art, weapon.icon_url, weapon.name, 48, cover=False, rarity=weapon.rarity),
                   ef.column(ef.text(weapon.name, 19, weight=700),
                             ef.text(" · ".join(meta), 13, color="text2"), gap=4, grow=1),
                   ef.tag(match, "bad" if build.matched < build.required else "line", 14) if build.required else None, gap=12)
    rows = [_equipment_bar(t.name,
                           ef.row(ef.text("无需蚀刻", 13, weight=700, color="info") if t.relevance == "hold"
                                  else ef.text("无需蚀刻", 13, color="text3") if t.exempt else None,
                                  ef.text(f"Lv.{t.level} / {t.maximum}", 14, weight=700), gap=9),
                           effective=t.matched and not t.exempt)
            for t in build.terms]
    return ef.column(title, *rows, gap=6, background="block", radius=14, padding=[14, 16])


def _stat(stat):
    if stat.relevance == "hold":
        end = ef.text("无需精锻", 13, color="info", weight=700)
    elif stat.relevance == "skip":
        label = "非主副" if stat.level and stat.label in ABILITIES.values() else "无需精锻"
        if stat.level:
            label += f" · +{stat.level}"
        end = ef.text(label, 13, color="#8c96a0", background="block2", radius=5, padding=[2, 6], wrap=False)
    elif stat.maximum:
        full = stat.level == stat.maximum
        color = ui.GOLD if full else "fill"
        end = ef.row(*(ef.column(width=7, height=7, radius=2, background=color if i < stat.level else "track")
                       for i in range(stat.maximum)), ef.text(f"+{stat.level}", 14, weight=700, color=color), gap=3)
    else:
        end = None
    return _equipment_bar(f"{stat.label} {stat.value}", end, effective=stat.relevance == "core" and stat.level > 0)


def _equipment(build, art):
    score = build.score
    cards = []
    for (_, label), equip, stats in zip(EQUIP_SLOTS, build.operator.equips, build.slots):
        if equip:
            top = ef.row(ui.avatar(art, equip.icon_url, equip.name, 48, cover=False, rarity=equip.rarity),
                         ef.column(ef.text(f"{label} · {equip.suit_name or '散件'}", 13, color="text2"),
                                   ef.text(equip.name, 18, weight=700, max_lines=1), gap=3), gap=12)
        else:
            top = ef.text(label + " · 未装备", 17, color="text2")
        cards.append(ef.column(top, *(_stat(s) for s in stats), gap=6, background="block", padding=[14, 15],
                               radius=14, width=0, grow=1))
    mismatch = any(s.relevance == "mismatch" for slot in build.slots for s in slot)
    note = f"有效词条 {score.forge} / {score.forge_max} 锻 · 全词条 {score.all_forge} / {score.all_max} 锻"
    if not score.all_max:
        note = ""
    return ui.panel(
        ui.section("装备与精锻", ef.tag(build.suit_label, "line" if score.active_suit else "bad"),
                   ef.tag(score.active_form) if score.active_form else None, ef.tag(build.direction),
                   ef.tag("含异系伤害词条", "bad") if mismatch else None, note=note),
        ef.row(*cards, gap=12, align="stretch"),
    )


def _suggestions(build):
    cards = []
    for i, (kind, message, hint) in enumerate(build.suggestions, 1):
        color = {"body": "info", "gap": "bad", "rng": "#ce7800"}[kind]
        cards.append(ef.row(
            ef.text(str(i), 14, color="headText", weight=700, padding=[3, 7], background=color, radius=6),
            ef.column(ef.text(message, 15, weight=700), ef.text(hint, 14, color=color), gap=9),
            gap=12, padding=[12, 15], background="block", radius=12, border={"left": {"width": 5, "color": color}},
            align="start", width=0, grow=1,
        ))
    return ui.panel(ui.section("提升建议"), ef.row(*cards, gap=12, align="stretch")) if cards else None


def operator_document(report: BuildReport, build: OperatorBuild, art: dict):
    return ef.page(
        ef.row(_attributes(build), ui.panel(ui.section("干员本体与武器"), _talents(build, art),
                                            _weapon(build, art), width=0, grow=1), gap=16, align="stretch"),
        _equipment(build, art), _suggestions(build),
        header=_head(report, build, art), footer_left=ui.source(report),
        footer_right=f"/ef 练度 {build.operator.name}", title="干员练度",
    )


async def draw_operator(report: BuildReport, build: OperatorBuild):
    op = build.operator
    art = await ui.load_images([op.portrait_url, op.weapon.icon_url if op.weapon else "",
                                *(s.icon_url for s in op.skills), *(e.icon_url for e in op.equips if e),
                                *(_talent_url(t.icon) for t in (*build.talents, build.trust))])
    doc = await asyncio.to_thread(operator_document, report, build, art)
    return await ef.render(doc, width=ui.WIDTH, label="build-operator")
