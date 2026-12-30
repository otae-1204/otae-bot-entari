"""基建卡（/ef 账号 基建）：Afterglow 版，定稿 /home/otae/style_audit/out/restyle_B/B_base_r2.png。

1600 宽（规范 §2 宽数据卡），一张图。表头按卡宽等比放大（§5）：小标 SKLAND、标题「基建与帝江号」、
「昵称 · 区服 · UID」、右上「N 个据点 · M 个舱室」描边标签、DIJIANG 水印。

- 「据点存票」面板：按地区分组（地区色竖条、名称、淡出细线、「N 个据点」），每组三列据点格：名称与深色
  Lv 标签、右上「实测 · 高可信」/「待采样」标签；派驻干员头像（72，白底细框）旁是「当前存票」与存票数
  （上限小一号弱色），下面一行白底进度条与百分比（满仓时蓝色）；底部两格「增长速度」（蓝色，单位弱色）
  与「预计满仓」（满仓琥珀色，未采样弱色）。
- 「帝江号心情」面板：舱室两列成对排，同一行两格等高；舱室头是名称、Lv 标签、「N 人进驻」/「空闲」，
  一条细线；每位干员一行白底圆角行：头像、名字与心情技能（单行截断），心情条（≥65 蓝、35–65 琥珀、
  <35 红），工作 / 回满 / 消耗三格。空舱室写「暂无进驻干员」。

页脚左「数据来源 森空岛」，右「数据更新 …」。与旧卡一样不分页。地区色条按地区 ID 取色（四号谷地绿、
武陵青，其他地区兜底中性灰，``regions.region_theme_color``），与定稿一样和 #1b2228 按 68 % 混合。

图片（据点派驻干员与舱室干员头像）经素材通道取回，在 Pillow 里缩到 72 显示尺寸后内联（放线程里跑）；
取不到的写「暂无头像」。注释里的 ``.xxx`` 是定稿的 CSS 类。
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import Any

from afterglow_frame import PortableDocument
from afterglow_frame import builders as b
from loguru import logger

from otae_bot.infrastructure.rendering.afterglow import sniff_image_type

from ..account.base.models import (
    AccountBaseView,
    MoodOperatorView,
    SettlementRate,
    SettlementRegionView,
    SettlementView,
    SpaceshipRoomView,
)
from ..account.regions import region_theme_color
from . import shell as ef
from .account_detail import FRAME_LINE, cover_src

WIDTH = 1600
PADDING = 30
SCALE = ef.header_scale(WIDTH)
#: ``.x-panel`` content width: 1600 - 2 × 30 page - 2 × 28 panel padding.
PANEL_INNER = WIDTH - 2 * PADDING - 2 * 28
#: ``.x-sect`` margin-bottom 18; before the first ``.region-group`` its 20 top margin wins (margins collapse).
SECTION_GAP, REGION_GAP = 18, 20
#: ``.settlement-grid`` three columns 14 apart, ``.rooms-grid`` two 16 apart.
SETTLEMENT_COLUMNS, SETTLEMENT_GAP = 3, 14
ROOM_COLUMNS, ROOM_GAP = 2, 16
AVATAR = 72
INFO = "info"
#: ``.s-stat strong.eta-full``, ``.b-mood-pct.warning``.
AMBER = "#c47a0e"
#: ``.b-mood-track`` fills by state; ``.b-mood-pct`` colours.
MOOD_FILL = {"normal": INFO, "warning": "#d49a0a", "critical": "bad"}
MOOD_TEXT = {"normal": "text", "warning": AMBER, "critical": "bad"}
#: ``.region-bar``: ``color-mix(in srgb, <region colour> 68%, #1b2228)``.
REGION_MIX, REGION_INK = 0.68, (0x1B, 0x22, 0x28)
#: Chrome's ``.settlement-top`` is the 24.89px rate badge (14px at line height 1.35 + 3 + 3) and
#: ``.settlement-stats`` 1 + 10 + 16 + 3 + 22.8 + 10 + 1 = 63.8; lines here land on half pixels (19, 23), so
#: both keep Chrome's height or every settlement card would end 0.3px low.
TOP_HEIGHT, STATS_HEIGHT = 24.89, 63.8
#: Half of ``.settlement-stats`` inside its border: a third of the panel (14 gaps), less the card's 20 / 20
#: padding and the 1 / 1 border.
STAT_CELL = ((PANEL_INNER - (SETTLEMENT_COLUMNS - 1) * SETTLEMENT_GAP) / SETTLEMENT_COLUMNS - 40 - 2) / 2
#: ``.region-head::after`` sits 11.5 down its 24px row and ``.b-mood-track`` 4.5 down its 18px one; takumi draws
#: the hairline a device pixel higher and the track one lower than Chrome (measured), so they are moved by that.
REGION_LINE_DROP, MOOD_TRACK_LIFT = 1, 0.5
#: Card-side glyph shifts on top of shell.GLYPH_DROP (px, + raises), measured in context against the approved
#: r2 HTML in Chromium (ink centroid relative to the design, the card moved by a whole number of device pixels
#: so both rasterise at the same phase; same data). The 28/800 title and 20/800 names measured the same on the
#: investment card (TITLE_LIFT / GROUP_LIFT there) but 0 on others, so they stay local like there.
TITLE_LIFT = 0.5      # .x-sect 28/800
NAME_LIFT = 0.5       # .region-head, .settlement-title-row h4, .room-title-row h3: 20/800
CAPTION_LIFT = 0.5    # .s-stat span 14/600
CHIP_LIFT = 0.5       # .lv-chip, .rate-badge 14/700, line 1.35
VALUE_LIFT = 1.0      # .s-stat strong 19/700, line 1.2, with its unit


# --- data helpers -------------------------------------------------------------------------------------------------


def identity_line(view: AccountBaseView) -> str:
    """``.x-sub``: nickname · server · UID."""
    parts = (view.nickname, view.server_name, f"UID {view.uid or '--'}")
    return " · ".join(part for part in parts if part)


def badge(view: AccountBaseView) -> str:
    return f"{view.settlement_count} 个据点 · {view.room_count} 个舱室"


def number(value: int) -> str:
    return f"{max(0, int(value)):,}"


def compact_number(value: float) -> str:
    return f"{max(0.0, value):,.0f}"


def duration(hours: float) -> str:
    total_minutes = max(0, round(hours * 60))
    days, remainder = divmod(total_minutes, 24 * 60)
    whole_hours, minutes = divmod(remainder, 60)
    if days:
        return f"约 {days} 天 {whole_hours} 小时"
    if whole_hours:
        return f"约 {whole_hours} 小时 {minutes} 分"
    return f"约 {minutes} 分钟"


def full_eta(item: SettlementView) -> str:
    if item.is_full:
        return "已满仓"
    if item.hours_to_full is None:
        return "等待采样"
    return duration(item.hours_to_full)


def hours(value: float | None) -> str:
    if value is None:
        return "--"
    if value >= 10:
        return f"{value:.0f} 小时"
    return f"{value:.1f} 小时"


def rate_label(rate: SettlementRate) -> str:
    if not rate.available:
        return "待采样"
    confidence = {"low": "低可信", "medium": "中可信", "high": "高可信"}.get(rate.confidence, "")
    return f"实测 · {confidence}" if confidence else "实测"


def mood_state(percent: float) -> str:
    return "critical" if percent < 35 else "warning" if percent < 65 else "normal"


def skill_line(operator: MoodOperatorView) -> str:
    """``.op-skill``: the skills that change mood (up to two, with their effect), else the first skill."""
    mood_skills = [skill for skill in operator.skills if skill.mood_effect]
    visible = mood_skills or list(operator.skills[:1])
    return " · ".join(
        f"{skill.name}{f'（{skill.mood_effect}）' if skill.mood_effect else ''}" for skill in visible[:2]
    ) or "无心情技能"


def room_count(room: SpaceshipRoomView) -> str:
    return f"{len(room.operators)} 人进驻" if room.operators else "空闲"


def region_color(region: SettlementRegionView) -> str:
    color = region_theme_color(region.region_id, region.name).lstrip("#")
    channels = (int(color[index:index + 2], 16) for index in (0, 2, 4))
    mixed = (round(value * REGION_MIX + ink * (1 - REGION_MIX)) for value, ink in zip(channels, REGION_INK))
    return "#" + "".join(f"{value:02x}" for value in mixed)


# --- images -------------------------------------------------------------------------------------------------------


@dataclass(slots=True)
class BaseArt:
    """Officer and operator avatars as data URIs, keyed by the view's URL."""

    avatars: dict[str, str] = field(default_factory=dict)


def image_urls(view: AccountBaseView) -> list[str]:
    """The avatars the card draws (skill icons are not drawn, so not fetched)."""
    urls = [item.officer_avatar_url for region in view.regions for item in region.settlements]
    urls += [operator.avatar_url for room in view.rooms for operator in room.operators]
    return list(dict.fromkeys(url for url in urls if url))


def prepare_art(view: AccountBaseView, contents: dict[str, bytes]) -> BaseArt:
    """Image bytes by URL → 72px cover crops at 2x (Pillow work: run it off the event loop).
    A missing or unreadable image leaves its frame to the fallback."""
    art = BaseArt()
    for url in image_urls(view):
        content = contents.get(url)
        if not content or sniff_image_type(content) in (None, "image/svg+xml"):
            continue
        try:
            art.avatars[url] = cover_src(content, AVATAR, ef.PIXEL_RATIO)
        except (OSError, ValueError) as error:  # Pillow: truncated or unreadable image
            logger.debug(f"[endfield] account base image skipped: {error}")
    return art


# --- shared pieces ------------------------------------------------------------------------------------------------


def _raised(by: float, top: float = 0, right: float = 0, bottom: float = 0, left: float = 0) -> list[float]:
    """A margin that moves a text's glyphs up by ``by`` and keeps its box where it was."""
    return [top - by, right, bottom + by, left]


def _valued(value: str, unit: str | None, size: float, line: float | None, *, color: str = "text",
            unit_size: float = 14, unit_gap: float = 4, unit_line: float | None = None, lift: float = 0,
            **style: Any):
    """A number with its unit in a smaller weak run on the same baseline (``strong small``). The row is lifted
    as a whole: a lift on one text of a baseline row moves its box, not its glyphs."""
    parts = [b.text(value, style={"fontSize": size, "fontWeight": 700, "color": color,
                                  "lineHeight": ef.lh(size, line), "wrap": False})]
    if unit:
        parts.append(b.text(unit, style={"fontSize": unit_size, "fontWeight": 400, "color": "text3",
                                         "lineHeight": ef.lh(unit_size, unit_line if unit_line else line),
                                         "wrap": False, "margin": [0, 0, 0, unit_gap]}))
    top, right, bottom, left = style.pop("margin", None) or (0, 0, 0, 0)
    style["margin"] = _raised(lift, top, right, bottom, left)
    return b.stack(*parts, direction="row", style=ef.lifted(size, line, {"align": "baseline", "gap": 0, **style}))


def _chip(content: str, *, ground: str = "fill", color: str = "#ffffff", padding=(2, 8)):
    """``.lv-chip`` (padded 2 / 8) and ``.rate-badge`` (3 / 9): 14px bold, line height 1.35, radius 6."""
    return b.stack(ef.text(content, 14, weight=700, color=color, line=1.35, wrap=False, margin=_raised(CHIP_LIFT)),
                   style={"padding": list(padding), "radius": 6, "background": ground, "gap": 0, "shrink": 0})


def _rate_badge(rate: SettlementRate):
    if rate.available:
        return _chip(rate_label(rate), ground="rgba(44,99,168,0.11)", color=INFO, padding=(3, 9))
    return _chip(rate_label(rate), ground="block2", color="text3", padding=(3, 9))


def _avatar(src: str | None, ground: str):
    """``.x-frame.lg``: 72px, radius 14, the frame hairline, the avatar covering it (a plain Card clips it)."""
    content = (b.image(src, alt="", fit="cover", style={"width": AVATAR, "height": AVATAR}) if src
               else ef.text("暂无头像", 14, weight=700, color="text3"))
    return b.card(content, style={"width": AVATAR, "height": AVATAR, "radius": 14, "background": ground,
                                  "shadow": FRAME_LINE, "padding": 0, "gap": 0, "shrink": 0,
                                  "align": "center", "justify": "center"})


def _track(fraction: float, *, height: float, ground: str, fill: str, inset: bool = False, lift: float = 0):
    """``.b-track`` / ``.b-mood-track``: a pill track, its fill a pill of the same height. ``lift`` raises it in
    its centred row (a negative top margin moves it by half)."""
    share = max(0.0, min(1.0, fraction))
    bar = share > 0 and b.stack(style={"width": f"{share * 100:.2f}%", "height": height, "radius": height / 2,
                                       "background": fill, "gap": 0})
    style = {"height": height, "radius": height / 2, "background": ground, "gap": 0, "grow": 1, "minWidth": 0}
    if lift:
        style["margin"] = [-2 * lift, 0, 0, 0]
    if inset:
        style["shadow"] = "inset 0 0 0 1px rgba(23,27,31,0.07)"
    return b.stack(bar, style=style)


def _fade_line(drop: float = 0):
    """``::after``: a 1px hairline from --line fading out; ``drop`` moves it down (margin on a centred row)."""
    return b.stack(style={"grow": 1, "height": 1, "background": "transparent", "gap": 0,
                          "margin": [drop, 0, 0, 0]},
                   background=[b.gradient_layer(["#e1e6ea", "rgba(225,230,234,0)"], angle=90)])


def _section(title: str, note: str, gap: float):
    """``.x-sect``: 28/800, a fading hairline, the 17px --text-3 note on the right; ``gap`` above what follows."""
    return ef.row(ef.text(title, 28, weight=700, margin=_raised(TITLE_LIFT)), _fade_line(),
                  ef.text(note, 17, color="text3"),
                  gap=16, margin=[0, 0, gap, 0])


def _grid(cells: list[Any], columns: int, gap: float):
    """A CSS grid of equal columns: rows of ``columns`` cells (the last padded with empty cells), each row as
    tall as its tallest cell."""
    rows = []
    for start in range(0, len(cells), columns):
        chunk = cells[start:start + columns]
        chunk += [b.stack(style={"gap": 0}) for _ in range(columns - len(chunk))]
        rows.append(ef.row(*(b.stack(cell, style={"width": 0, "grow": 1, "minWidth": 0, "gap": 0}) for cell in chunk),
                           gap=gap, align="stretch"))
    return ef.column(*rows, gap=gap)


# --- settlements --------------------------------------------------------------------------------------------------


def _stat(caption: str, value: Any, *, divided: bool = False):
    """``.s-stat``: 10 / 14 padding; the 14px (600, Bold) --text-3 caption, 3, the 19/700 value (line 1.2). The
    second cell of the ``1fr 1fr`` grid carries a 1px --line-soft left border inside its half; the first is given
    its half outright (shared by flex-grow, takumi puts the line a pixel left of Chrome's)."""
    return ef.column(ef.text(caption, 14, weight=700, color="text3", margin=_raised(CAPTION_LIFT)), value, gap=3,
                     padding=[10, 14], minWidth=0,
                     **({"grow": 1, "width": 0} if divided else {"width": STAT_CELL, "shrink": 0}),
                     border={"left": {"width": 1, "color": "lineSoft"}} if divided else None)


def _settlement(item: SettlementView, art: BaseArt):
    """``.settlement-card``: --block, radius 14, 18 / 20 padding, 14 between its three parts."""
    title = ef.row(
        ef.text(item.name, 20, weight=700, max_lines=1, shrink=1, minWidth=0, margin=_raised(NAME_LIFT)),
        _chip(f"Lv.{item.level or '--'}"),
        gap=8, shrink=1, minWidth=0,
    )
    top = ef.row(title, ef.spacer(), _rate_badge(item.rate), gap=10, height=TOP_HEIGHT)

    full = item.is_full
    stock_head = ef.row(
        ef.text("当前存票", 14, weight=700, color="text2", margin=[9, 0, 0, 0]),
        ef.spacer(),
        _valued(number(item.current_money), f"/ {number(item.money_max)}", 25, 1.1, unit_gap=5, shrink=0),
        gap=8, align="start", height=27.5, margin=[0, 0, 8, 0],
    )
    meter = ef.row(
        _track(item.fill_ratio, height=10, ground="#dce3e8", fill="fill", inset=True),
        ef.text(f"{round(item.fill_ratio * 100)}%", 14, weight=700, color=INFO if full else "text2", wrap=False,
                minWidth=42, textAlign="end", shrink=0),
        gap=10, padding=[7, 12], radius=10, background="panel", border={"width": 1, "color": "lineSoft"},
    )
    main = ef.row(
        _avatar(art.avatars.get(item.officer_avatar_url), "panel"),
        ef.column(stock_head, meter, grow=1, minWidth=0),
        gap=14,
    )

    if item.rate.available:
        rate = _valued(f"+{compact_number(item.rate.value_per_hour or 0)}", "/ 小时", 19, 1.2, color=INFO,
                       lift=VALUE_LIFT)
    else:
        rate = ef.text("待采样", 19, weight=700, color="text3", line=1.2, margin=_raised(VALUE_LIFT))
    eta = full_eta(item)
    eta_color = AMBER if full else "text3" if item.hours_to_full is None else "text"
    stats = ef.row(
        _stat("增长速度", rate),
        _stat("预计满仓", ef.text(eta, 19, weight=700, color=eta_color, line=1.2, max_lines=1,
                                margin=_raised(VALUE_LIFT)), divided=True),
        align="stretch", radius=10, background="panel", border={"width": 1, "color": "lineSoft"},
        height=STATS_HEIGHT,
    )
    return ef.column(top, main, stats, gap=14, padding=[18, 20], radius=14, background="block", grow=1)


def _region(region: SettlementRegionView, art: BaseArt, first: bool):
    """``.region-group``: the head (6×20 bar, 20/800 name, a fading hairline, 15px --text-3 count), 12, the
    settlement grid; 20 above every group."""
    bar = b.stack(style={"width": 6, "height": 20, "radius": 3, "background": region_color(region), "gap": 0,
                         "shrink": 0})
    head = ef.row(bar, ef.text(region.name, 20, weight=700, wrap=False, margin=_raised(NAME_LIFT)),
                  _fade_line(REGION_LINE_DROP),
                  ef.text(f"{len(region.settlements)} 个据点", 15, color="text3", wrap=False),
                  gap=12, margin=[0, 0, 12, 0])
    cards = [_settlement(item, art) for item in region.settlements]
    return ef.column(head, _grid(cards, SETTLEMENT_COLUMNS, SETTLEMENT_GAP),
                     margin=[0 if first else REGION_GAP, 0, 0, 0])


def _settlements(view: AccountBaseView, art: BaseArt):
    section = _section("据点存票", "增长速率基于历史快照", REGION_GAP if view.regions else SECTION_GAP)
    if not view.regions:
        return ef.panel(section, ef.empty_block(f"{ef.community_source(view.server_name)}快照中暂无据点数据"), gap=0)
    return ef.panel(section, *(_region(region, art, index == 0) for index, region in enumerate(view.regions)),
                    gap=0)


# --- spaceship rooms ----------------------------------------------------------------------------------------------


def _op_stat(label: str, value: str):
    """``.op-stats span``: --block, radius 6, 4 / 8 padding, centred 14px --text-2 label and a bold --text value."""
    words = b.text(spans=[f"{label} ", b.span(value, color="text", font_weight=700)], max_lines=1,
                   style=ef.lifted(14, None, {"fontSize": 14, "fontWeight": 400, "color": "text2",
                                              "lineHeight": ef.lh(14, None), "textAlign": "center"}))
    return b.stack(words, style={"padding": [4, 8], "radius": 6, "background": "block", "gap": 0, "width": 0,
                                 "grow": 1, "minWidth": 0, "align": "center"})


def _operator(operator: MoodOperatorView, art: BaseArt):
    """``.room-operator``: white, radius 10, 1px --line-soft, 12 / 14 padding; avatar, 14, then name / mood / stats
    8 apart."""
    state = mood_state(operator.mood_percent)
    head = ef.row(
        ef.text(operator.name, 19, weight=700, wrap=False, shrink=0),
        ef.text(skill_line(operator), 14, color="text2", line=1.35, max_lines=1, shrink=1, minWidth=0,
                margin=[4, 0, 0, 0]),
        gap=10, align="start",
    )
    mood = ef.row(
        ef.text("心情", 14, weight=700, color="text2", wrap=False, shrink=0),
        _track(operator.mood_percent / 100, height=9, ground="#d6dde3", fill=MOOD_FILL[state],
               lift=MOOD_TRACK_LIFT),
        ef.text(f"{operator.mood_percent:.0f}%", 15, weight=700, color=MOOD_TEXT[state], wrap=False, minWidth=40,
                textAlign="end", shrink=0),
        gap=10, padding=[6, 12], radius=6, background="block", border={"width": 1, "color": "lineSoft"},
    )
    stats = ef.row(
        _op_stat("工作", hours(operator.continuous_work_hours)),
        _op_stat("回满", hours(operator.full_recovery_hours)),
        _op_stat("消耗", f"-{operator.drain_percent_per_hour:.1f}%/h"),
        gap=8, align="stretch",
    )
    return ef.row(
        _avatar(art.avatars.get(operator.avatar_url), "block"),
        ef.column(head, mood, stats, gap=8, grow=1, minWidth=0),
        gap=14, padding=[12, 14], radius=10, background="panel", border={"width": 1, "color": "lineSoft"},
    )


def _room(room: SpaceshipRoomView, art: BaseArt):
    """``.room-card``: --block, radius 14, 18 / 20 padding; the head (name, Lv, count; 10 above a 1px --line),
    12, the operators 10 apart, growing to the row's height."""
    head = ef.row(
        ef.row(ef.text(room.name, 20, weight=700, max_lines=1, shrink=1, minWidth=0,
                       margin=_raised(NAME_LIFT)),
               _chip(f"Lv.{room.level or '--'}"), gap=8, shrink=1, minWidth=0),
        ef.spacer(),
        ef.text(room_count(room), 14, weight=700, color="text2", wrap=False, shrink=0),
        gap=10, padding=[0, 0, 10, 0], border={"bottom": {"width": 1, "color": "line"}},
    )
    if room.operators:
        body = ef.column(*(_operator(operator, art) for operator in room.operators), gap=10, grow=1)
    else:
        # ``.room-empty``: white, radius 10, 1px --line-soft, at least 106 high, 16px --text-3 centred.
        body = ef.column(ef.text("暂无进驻干员", 16, color="text3"), grow=1, minHeight=106, radius=10,
                         background="panel", border={"width": 1, "color": "lineSoft"}, align="center",
                         justify="center")
    return ef.column(head, body, gap=12, padding=[18, 20], radius=14, background="block", grow=1)


def _rooms(view: AccountBaseView, art: BaseArt):
    section = _section("帝江号心情", "连续工作/休息理论值", SECTION_GAP)
    if not view.rooms:
        return ef.panel(section, ef.empty_block(f"{ef.community_source(view.server_name)}快照中暂无帝江号舱室数据"), gap=0)
    return ef.panel(section, _grid([_room(room, art) for room in view.rooms], ROOM_COLUMNS, ROOM_GAP), gap=0)


# --- document -----------------------------------------------------------------------------------------------------


def account_base_document(view: AccountBaseView, art: BaseArt | None = None) -> PortableDocument:
    art = art or BaseArt()
    return ef.page(
        _settlements(view, art),
        _rooms(view, art),
        header=ef.header("基建与帝江号", source=ef.community_tag(view.server_name), watermark="DIJIANG", subtitle=identity_line(view),
                         side=ef.head_tag(badge(view), scale=SCALE), width=WIDTH),
        footer_left=f"数据来源 {ef.community_source(view.server_name)}",
        footer_right=f"数据更新 {ef.saved_at_text(view.saved_at, view.server_name)}",
        title="基建与帝江号",
    )


async def load_art(view: AccountBaseView) -> BaseArt:
    """The avatars through the asset lane (inline bytes), scaled off the loop. A miss leaves its frame to the
    fallback and marks the render incomplete (``rendering.health``), so it is not cached."""
    from ..cold_start import REMOTE_ASSET_NAMESPACE, note_remote_assets
    from .cards import _prepare_assets

    urls = image_urls(view)
    await note_remote_assets(urls, namespace=REMOTE_ASSET_NAMESPACE)
    assets = await _prepare_assets(urls, inline=True)
    return await asyncio.to_thread(prepare_art, view, assets.contents)


async def render_account_base(view: AccountBaseView, art: BaseArt) -> bytes:
    # The first build bakes the header watermark with Pillow (cached afterwards).
    document = await asyncio.to_thread(account_base_document, view, art)
    return await ef.render(document, width=WIDTH, padding=PADDING, label="account-base")


async def draw_account_base_card(view: AccountBaseView) -> bytes:
    """One image, as the old card (no pagination)."""
    return await render_account_base(view, await load_art(view))


__all__ = [
    "BaseArt",
    "account_base_document",
    "draw_account_base_card",
    "image_urls",
    "load_art",
    "prepare_art",
    "region_color",
    "render_account_base",
]
