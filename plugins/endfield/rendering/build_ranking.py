from __future__ import annotations

import asyncio

from afterglow_frame import builders as b

from otae_bot.infrastructure.rendering.afterglow import svg_uri

from ..account.build.models import TEAM_SIZE, BuildEntry, Ranking
from . import build_common as ui
from . import shell as ef
from .investment import _section, _valued
from .usage import MEDALS

# 标题、数据行与置底行共用列宽和对齐方式，成员列占剩余宽度。
_OPERATOR = (("排名", 62, "center"), ("成员", 0, "start"), ("评级", 132, "center"),
             ("套装 / 面板", 262, "start"), ("本体", 166, "center"),
             ("配装", 166, "center"), ("综合分", 178, "end"))
_ACCOUNT = (("排名", 62, "center"), ("管理员", 0, "start"), ("评级分布", 324, "center"),
            ("高练 / M3", 150, "center"), ("蚀刻 / 精锻", 171, "center"),
            ("确定理智", 190, "end"), ("主力均分", 180, "end"))
_AVATARS = ("#2f86c4", "#2f9e6e", "#6c5ce7", "#db8421", "#5c6670", "#40915e")


def _stamina(value):
    return f"{value:,.0f}" if value is not None else "—"


def _head(report: Ranking, art):
    scope = "群内" if report.scope == "group" else "全局"
    label = "本群" if report.scope == "group" else "全局"
    me = report.mine
    op = report.rows[0].operator
    chips = [ui.chip("我的排名", f"第 {me.rank} / {report.total}", True)] if me else []
    if op:
        if me:
            chips.append(ui.chip("我的排行分", f"{me.operator.rank_score:.1f} 分"))
        if op.category:
            chips.append(ui.chip("", op.category))
        return ui.header(f"{op.name} · {scope}练度榜", op.english if op.english != op.name else "",
                         f"{label} {report.bindings} 位 · 持有 {report.total} 位 · 均分 {report.average:.1f}",
                         chips, ui.stage_counts(report.stages), "RANKING",
                         source=ef.community_tag(*report.servers), portrait=ui.portrait(art, op.portrait, op.name))
    mode = report.mode or "主力均分"
    if me:
        a = me.account
        chips.extend([ui.chip(f"我的主力 {min(TEAM_SIZE, a.operator_count)} 人", f"{a.team_rank_avg:.1f} 分"),
                      ui.chip("确定理智投入", _stamina(a.stamina))])
    if mode == "理智":
        middle = ui.kpi(_stamina(report.average), "平均理智投入", size=45)
    elif mode == "评级":
        middle = ui.kpi(f"{report.average:.1f}", "人均 90+")
    else:
        middle = ui.kpi(f"{report.average:.1f} 分", label + "主力均分")
    coverage = (f"{label} {report.total} 位管理员" if report.total == report.bindings
                else f"已收录 {report.total} / {report.bindings} 位")
    return ui.header(f"{scope}账号练度榜", mode, coverage, chips,
                     [ui.kpi(f"{report.bindings} 位", label + "绑定"), middle,
                      ui.kpi(f"#{me.rank}" if me else "—", "我的排名", highlight=True)], "RANKING",
                     source=ef.community_tag(*report.servers))


def _mine_mark():
    return b.stack(
        ef.text("我", 12, weight=700, color=ui.GOLD, line=1, wrap=False),
        style={"width": 26, "height": 20, "radius": 6, "gap": 0, "shrink": 0, "align": "center", "justify": "center",
               "background": "rgba(184,121,0,0.1)", "border": {"color": "rgba(184,121,0,0.45)", "width": 1}},
    )

def _weapon_note(op) -> str:
    if op.weapon_name == "未装备":
        return f"干员 {op.potential} 潜 · 未装备武器"
    if op.weapon_potential >= 5:
        return f"干员 {op.potential} 潜 · {op.weapon_name}（满潜）"
    if op.weapon_potential > 0:
        return f"干员 {op.potential} 潜 · {op.weapon_name}（{op.weapon_potential} 潜）"
    return f"干员 {op.potential} 潜 · {op.weapon_name}"

def _bonus_note(op) -> str:
    if op.pot_bonus > 0:
        return f"潜能 +{op.pot_bonus:.1f}"
    if op.pot_bonus < 0:
        return f"潜/武 {op.pot_bonus:+.1f}"
    return "0 潜" if not op.potential and not op.weapon_potential else "潜/武 +0.0"

def _member(entry: BuildEntry, art):
    a, op = entry.account, entry.operator
    note = _weapon_note(op) if op else f"权限 {a.authority} · 已评 {a.operator_count} 位"
    return ef.row(
        ui.avatar(art, a.avatar, a.nickname, color=_AVATARS[(entry.rank-1) % len(_AVATARS)]),
        ef.column(
            ef.row(ef.text(a.nickname, 19, weight=700, max_lines=1, shrink=1, minWidth=0),
                   _mine_mark() if entry.mine else None, gap=8),
            ef.text(note, 14, color="text2", max_lines=1), gap=5, grow=1, minWidth=0,
        ), gap=13, minWidth=0, grow=1,
    )


def _cell(value, note, *, align="center", size=20, unit="", primary=False):
    return ef.column(
        _valued(value, unit, size, 1.05, color="#c98600" if primary else "text", unit_size=14),
        ef.text(note, 14, color="text2", max_lines=1) if note else None,
        align=align, gap=5, minWidth=0,
    )


def _cells(entry, report, art):
    mode = report.mode
    a, op = entry.account, entry.operator
    top = entry.rank <= 3
    num = ef.text(str(entry.rank), 29 if top else 24, color=MEDALS[entry.rank-1] if top else "text3", weight=700)
    cells = [num, _member(entry, art)]
    if op:
        suit = op.active_suit + " 3 件套" if op.active_suit else "未激活套装"
        if op.active_form:
            suit += " · " + op.active_form
        skills = f"{op.skill_gap} 技未满专" if op.skill_gap else "技能全满专"
        cells.extend([
            ui.badge(op.stage, 38),
            _cell(suit, f"攻击 {op.attack:,} · {op.main_attr} {op.main_value}", align="start", size=16),
            _cell(f"{op.body_pct:.0f}%", skills),
            _cell(f"{op.gear_pct:.0f}%", f"有效 {op.forge}/{op.forge_max} 锻" if op.forge_max else ""),
            _cell(f"{op.rank_score:.1f}", _bonus_note(op),
                  align="end", size=26 if top else 23, unit="分", primary=top),
        ])
    else:
        show_60 = mode == "评级" and report.stages[-1] > 0
        badges = [ef.row(ui.badge(stage, 34, muted=not count),
                         ef.text(str(count), 18, weight=700, color="text" if count else "text3"), gap=4)
                  for stage, count in zip((4, 3, 2, 1) if show_60 else (4, 3, 2), a.stages)]
        cells.extend([
            ef.row(*badges, gap=7 if show_60 else 16),
            _cell(f"{a.high_count} 位", f"M3 技能 {a.m3_total} 项"),
            _cell(f"{a.gem_maxed} 枚", f"有效满锻 {a.full_equips} 件"),
            _cell(_stamina(a.stamina), f"约 {a.stamina/240:,.0f} 天自然恢复" if a.stamina is not None else "",
                  align="end", size=23 if mode == "理智" and top else 20, unit="理智", primary=top and mode == "理智"),
            _cell(f"{a.team_rank_avg:.1f}", f"基础 {a.team_base_avg:.1f} · 潜/武 {a.team_rank_avg-a.team_base_avg:+.1f}",
                  align="end", size=26 if top and not mode else 22, unit="分", primary=top and not mode),
        ])
    return cells


def _line(columns, order, cells=None, *, mine=False, alternate=False):
    blocks = []
    for i in order:
        name, width, align = columns[i]
        item = cells[i] if cells else ef.text(name, 15, color="fill", weight=700, wrap=False)
        blocks.append(ef.row(item, width=width, grow=int(not width), minWidth=0, shrink=0, justify=align))
    if not cells:
        return ef.row(*blocks, padding=[0,18,11,18], gap=12, border={"bottom": {"width": 1.5, "color": "line"}})
    return ef.row(*blocks, gap=12, padding=[12,18,12,12 if mine else 18], radius=13,
                  background="hlRow" if mine else "rowAlt" if alternate else "block",
                  border={"left": {"color":"accent", "width":6}} if mine else None)


def _separator():
    src = svg_uri('<svg xmlns="http://www.w3.org/2000/svg" width="660" height="2">'
                  '<path d="M0 1H660" stroke="#c7cfd5" stroke-dasharray="4 3"/></svg>')
    def dash():
        return b.image(src, alt="", style={"height": 2, "width": 660})
    return ef.row(dash(), ef.text("我的排名", 14, color="text3", weight=700), dash(), gap=14, justify="center")


def ranking_document(report: Ranking, art: dict):
    op = report.rows[0].operator
    title = "干员排行" if op else "账号排行"
    columns = list(_OPERATOR if op else _ACCOUNT)
    order = list(range(len(columns)))
    if report.mode:
        if report.mode == "评级" and report.stages[-1]:
            columns[2] = ("评级分布", 405, "center")
        order.append(order.pop(5 if report.mode == "理智" else 2))
    lines = [_line(columns, order)]
    for i, entry in enumerate(report.rows):
        lines.append(_line(columns, order, _cells(entry, report, art), mine=entry.mine, alternate=i%2))
    if report.mine and report.mine not in report.rows:
        lines.extend([_separator(), _line(columns, order, _cells(report.mine, report, art), mine=True)])
    return ef.page(
        ef.panel(_section(title, f"前 {len(report.rows)} / {report.total}"), ef.column(*lines, gap=8), gap=0),
        header=_head(report, art), title=title,
        footer_left=f"数据来源 {ef.community_source(*report.servers)} · AKEData" + ("" if report.mode else " · 含潜能与武器星级"),
        footer_right=("/ef 练度 排行 " + (op.name if op else report.mode)).strip(),
    )


async def draw_ranking(report: Ranking):
    urls = [r.account.avatar for r in report.rows]
    if report.mine:
        urls.append(report.mine.account.avatar)
    if op := report.rows[0].operator:
        urls.append(op.portrait)
    art = await ui.load_images(urls)
    doc = await asyncio.to_thread(ranking_document, report, art)
    return await ef.render(doc, width=ui.WIDTH, label="build-ranking")
