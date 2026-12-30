"""养成统计卡（/ef 养成统计）：Afterglow 版，定稿 /home/otae/style_audit/out/restyle_B/B_investment_p1_r2.png
（总览）与 B_investment_p2_r2.png（材料与排行）。

1600 宽（规范 §2 宽数据卡），两张图，与旧卡一样总是两页：

- 第一页「账号养成统计」：「投入总览」统计块（折金票、干员经验、武器经验、可折算理智、统计对象、数据覆盖），
  「五类投入」一条按理智占比分段的堆叠条与五格（色点、名称、占比、理智、注释），有未计入项时下面一行状态行。
- 第二页「材料明细 / 干员排行」：「材料明细」左右两组（可折算理智材料 / 非理智、稀有材料），各两列材料格
  （图标、名称、单价、数量），组间 1px 竖线；「前 10 干员排行」列头与圆角行（头像、名字、彩色星级标签、
  未计入项，本体 / 技能 / 武器 / 合计四列理智）。

表头按卡宽等比放大（§5）；小标 SKLAND、水印 PROGRESS；右上「N 位干员 · M 把已装备武器」描边标签。
页脚左「数据来源 森空岛 · AKEData 版本」，右页码「1 / 2」。星级按 §6 星级标记的「排行」写法：彩色星级标签
（6★ #e07b1a、5★ #c89a18、4★ #7b56b3，3★ #2c78b8），定稿如此。

图片（材料图标、干员头像）经素材通道取回，在 Pillow 里缩到显示尺寸后内联（放线程里跑）；取不到的留空框。
注释里的 ``.xxx`` 是定稿的 CSS 类。
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import Any

from afterglow_frame import PortableDocument
from afterglow_frame import builders as b
from loguru import logger

from otae_bot.infrastructure.rendering.afterglow import sniff_image_type, svg_uri
from otae_bot.infrastructure.rendering.pages import render_pages

from ..account.investment.models import (
    AccountInvestmentView,
    InvestmentCategoryView,
    InvestmentContributionView,
    InvestmentEstimate,
    InvestmentResourceView,
)
from . import shell as ef
from .account_detail import RARITY_COLORS, contain_src, cover_src

WIDTH = 1600
PADDING = 30
#: A large card (the detail page grows with the materials and portraits; the summary page goes with it):
#: rendered and its images baked at 1.5x.
PIXEL_RATIO = ef.LARGE_PIXEL_RATIO
SCALE = ef.header_scale(WIDTH)
PAGES = 2
#: ``.x-panel`` content width: 1600 - 2 × 30 page - 2 × 28 panel padding.
PANEL_INNER = WIDTH - 2 * PADDING - 2 * 28
#: ``.x-sect`` margin-bottom.
SECTION_GAP = 18
#: ``.inv-stack-seg`` colours by category, grouped by what is levelled (user's call, 2026-11-27): operator in
#: greys, skills blue, weapon in golds, the two of a group told apart by shade. The design's five colours were
#: keyed to its mock categories and put three greys side by side on real data.
CATEGORY_COLORS = {
    "character_level": "#3f454b",
    "character_growth": "#8d969e",
    "skills": "#2c63a8",
    "weapon_level": "#c89a18",
    "weapon_breakthrough": "#e6cd7a",
}
#: Categories the view may add later, in order.
FALLBACK_COLORS = ("#3f454b", "#8d969e", "#2c63a8", "#c89a18", "#e6cd7a")
OTHER_CATEGORY = "#9aa1a7"
#: ``.ranking-total``.
TOTAL_COLOR = "#c47a0e"
#: ``.resource-groups``: two columns 32 apart, a 1px --line down the middle of the gap, 4 short of each end.
GROUP_GAP = 32
GROUP_WIDTH = (PANEL_INNER - GROUP_GAP) / 2
#: ``.resource-grid``: two columns, 10 apart.
TILE_GAP = 10
TILE_WIDTH = (GROUP_WIDTH - TILE_GAP) / 2
#: ``.investment-resource``: 12 / 14 padding round a 56px icon frame (4 padding, so a 48px icon).
TILE_PADDING = [12, 14]
ICON_FRAME, ICON = 56, 48
NAME_TOP, NAME_TO_RATE = 4.75, 11.5
#: ``.ranking-head, .investment-ranking-row``: identity, then 150 / 150 / 150 / 160, 14 apart, 18 in.
RANK_COLUMNS = (150, 150, 150, 160)
RANK_GAP = 14
RANK_PADDING = [12, 18]
PORTRAIT = 56
#: ``.x-status`` lists this many missing items, then a count of the rest.
MISSING_SHOWN = 6
#: Chrome's ``.x-stats`` is 18 + 19 + 6 + 33.6 + 6 + 16 + 18 = 116.59 high and, below the 170.39 header, ends on
#: device pixel 820; here the value line lands on 33.5 and the block on 116.5, a device pixel short, which
#: moves the whole second panel up. Kept at 117 so both panels' edges fall on the design's pixels.
STATS_HEIGHT = 117
#: Card-side glyph shifts on top of shell.GLYPH_DROP (px, + raises), measured in context against the approved
#: r2 HTMLs in Chromium (ink centroid relative to its panel, same data). The shared values put these texts
#: up to a pixel off here and other cards measure the same pairs differently, so they stay local.
TITLE_LIFT = 0.5        # .x-sect 28/800
COUNT_LIFT = -1.0       # .x-sect small 17px
STAT_VALUE_LIFT = 0.5   # .x-stat b 32/700, line 1.05, with its unit
NOTE_LIFT = -0.5        # .x-stat em, .investment-resource small: 14px Regular
PCT_LIFT = 0.5          # .cat-pct 14/600
CAT_VALUE_LIFT = -0.5   # .investment-category b 30/700, line 1.1, with its unit
STATUS_LIFT = -0.5      # .x-status 17px
GROUP_LIFT = 0.5        # .resource-group h3 20/800
COUNT_STRONG_LIFT = -1.0  # .investment-resource strong 22/700
NAME_LIFT = -0.5        # .ranking-identity b 19/800 and its star tag, when no note sits under them
CELL_LIFT = -1.0        # .investment-ranking-row > strong 18/700 with its unit
TOTAL_LIFT = 0.5        # .ranking-total 20/800 with its unit
#: ``box-shadow: inset 0 0 0 1px var(--frame-line)``.
FRAME_LINE = "inset 0 0 0 1px rgba(23,27,31,0.08)"


# --- data helpers -------------------------------------------------------------------------------------------------


def number(value: float) -> str:
    return f"{value:,}"


def stamina(value: float) -> str:
    return f"{value:,.1f}"


def identity_line(view: AccountInvestmentView) -> str:
    """``.x-sub``: nickname · UID · server · 数据更新 (the old card's identity line after the nickname)."""
    parts = (view.nickname, f"UID {view.uid or '--'}", view.server_name, f"数据更新 {ef.saved_at_text(view.saved_at, view.server_name)}")
    return " · ".join(part for part in parts if part)


def badge(view: AccountInvestmentView) -> str:
    return f"{view.operator_count} 位干员 · {view.equipped_weapon_count} 把已装备武器"


def footer_left(view: AccountInvestmentView) -> str:
    revision = f" · AKEData {view.source_revision}" if view.source_revision else ""
    return f"数据来源 {ef.community_source(view.server_name)}{revision}"


def category_color(category: InvestmentCategoryView, index: int) -> str:
    color = CATEGORY_COLORS.get(category.key)
    if color:
        return color
    return FALLBACK_COLORS[index] if index < len(FALLBACK_COLORS) else OTHER_CATEGORY


def category_shares(categories: tuple[InvestmentCategoryView, ...]) -> list[float]:
    total = sum(max(0.0, category.stamina) for category in categories)
    return [max(0.0, category.stamina) / total if total > 0 else 0.0 for category in categories]


def missing_line(view: AccountInvestmentView) -> str:
    """``.x-status``: the missing items, the first few named and the rest counted."""
    shown = "、".join(view.missing[:MISSING_SHOWN])
    rest = len(view.missing) - MISSING_SHOWN
    return f"未计入完整成本：{shown}" + (f" 等 {len(view.missing)} 项" if rest > 0 else "")


def ranking_note(item: InvestmentContributionView) -> str:
    """``.ranking-note``: up to two missing items, without the operator's own name in front of them."""
    prefix = f"{item.name}："
    labels = [label.removeprefix(prefix) for label in item.missing[:2]]
    return f"未计入：{'、'.join(labels)}" if labels else ""


def ranking_title(view: AccountInvestmentView) -> str:
    count = len(view.contributions)
    return f"前 {count} 干员排行" if 0 < count < 10 else "前 10 干员排行"


def unit_rate(resource: InvestmentResourceView) -> str:
    # Rates are per material item (not per dungeon run): Protocol Space gives six items per 80-stamina run,
    # so the card says 13.3 理智/个, not 80.
    return f"{resource.stamina_cost:.1f} 理智/个" if resource.stamina_cost is not None else "暂无可靠理智价"


# --- images -------------------------------------------------------------------------------------------------------


@dataclass(slots=True)
class InvestmentArt:
    """Material icons and operator portraits as data URIs, keyed by the view's URL."""

    icons: dict[str, str] = field(default_factory=dict)
    portraits: dict[str, str] = field(default_factory=dict)


def image_urls(view: AccountInvestmentView) -> list[str]:
    urls = [resource.icon_url for resource in view.resources]
    urls += [entry.portrait_url for entry in view.contributions]
    return list(dict.fromkeys(url for url in urls if url))


def prepare_art(view: AccountInvestmentView, contents: dict[str, bytes]) -> InvestmentArt:
    """Image bytes by URL → the card's sources (Pillow work: run it off the event loop).
    A missing or unreadable image leaves its frame empty."""
    art = InvestmentArt()

    def put(target: dict[str, str], url: str, work) -> None:
        content = contents.get(url) if url else None
        if url in target or not content or sniff_image_type(content) in (None, "image/svg+xml"):
            return
        try:
            target[url] = work(content)
        except (OSError, ValueError) as error:  # Pillow: truncated or unreadable image
            logger.debug(f"[endfield] investment image skipped: {error}")

    for resource in view.resources:
        put(art.icons, resource.icon_url, lambda content: contain_src(content, ICON, PIXEL_RATIO))
    for entry in view.contributions:
        put(art.portraits, entry.portrait_url, lambda content: cover_src(content, PORTRAIT, PIXEL_RATIO))
    return art


# --- shared pieces ------------------------------------------------------------------------------------------------


def _raised(by: float, top: float = 0, right: float = 0, bottom: float = 0, left: float = 0) -> list[float]:
    """A margin that moves a text's glyphs up by ``by`` and keeps its box where it was."""
    return [top - by, right, bottom + by, left]


def _valued(value: str, unit: str | None, size: float, line: float | None, *, weight: int = 700,
            color: str = "text", unit_size: float = 16, unit_color: str = "text3", unit_gap: float = 4,
            lift: float = 0, **style: Any):
    """A number with its unit in a smaller weak run on the same baseline (``b small``). The row is lifted as a
    whole: a lift on one text of a baseline row moves its box, not its glyphs."""
    value_style = {"fontSize": size, "fontWeight": weight, "color": color, "lineHeight": ef.lh(size, line)}
    parts = [b.text(value, style={**value_style, "wrap": False})]
    if unit:
        parts.append(b.text(unit, style={"fontSize": unit_size, "fontWeight": 400, "color": unit_color,
                                         "lineHeight": ef.lh(unit_size, line), "wrap": False,
                                         "margin": [0, 0, 0, unit_gap]}))
    top, right, bottom, left = style.pop("margin", None) or (0, 0, 0, 0)
    style["margin"] = _raised(lift, top, right, bottom, left)
    return b.stack(*parts, direction="row", style=ef.lifted(size, line, {"align": "baseline", "gap": 0, **style}))


def _frame(src: str | None, size: int, *, inner: int | None = None, cover: bool = False):
    """``.x-frame.md``: 56px white, radius 12, the frame hairline; the image covers it (portraits) or sits in
    it, contained (material icons, 4 padding). A plain Card clips the image to the radius."""
    side = inner or size
    content = b.image(src, alt="", fit="cover" if cover else "contain",
                      style={"width": side, "height": side}) if src else None
    return b.card(content, style={"width": size, "height": size, "radius": 12, "background": "panel",
                                  "shadow": FRAME_LINE, "padding": 0, "gap": 0, "shrink": 0,
                                  "align": "center", "justify": "center"})


def _header(view: AccountInvestmentView, title: str):
    return ef.header(
        title, source=ef.community_tag(view.server_name), watermark="PROGRESS", subtitle=identity_line(view),
        side=ef.head_tag(badge(view), scale=SCALE), width=WIDTH,
    )


def _panel(*children: Any):
    return ef.panel(*children, gap=0)


def _section(title: str, count: str, count_lift: float = COUNT_LIFT):
    """shell.section_title (28/800, a fading hairline, 17px --text-3 count) with this card's measured lifts;
    18 above what follows."""
    fade = b.stack(style={"grow": 1, "height": 1, "background": "transparent", "gap": 0},
                   background=[b.gradient_layer(["#e1e6ea", "rgba(225,230,234,0)"], angle=90)])
    return ef.row(ef.text(title, 28, weight=700, margin=_raised(TITLE_LIFT)), fade,
                  ef.text(count, 17, color="text3", margin=_raised(count_lift)),
                  gap=16, margin=[0, 0, SECTION_GAP, 0])


# --- page 1: summary ----------------------------------------------------------------------------------------------


def _stats(view: AccountInvestmentView):
    """``.x-stats`` with the card's overrides: cells 18 / 18, label 16 (600, Bold) --text-2, value 32/700 at line
    height 1.05 (units 16px Regular --text-3, 4 after), note 14 --text-3, each 6 under the one above."""
    if view.declared_operator_count and view.declared_operator_count != view.operator_count:
        coverage = (f"{view.operator_count} / {view.declared_operator_count}", "人", "已返回干员")
    elif view.expected_components > 0:
        coverage = (f"{view.covered_components} / {view.expected_components}", "项", "静态成本表映射")
    else:
        coverage = ("--", None, view.coverage_label)
    items = (
        ("折金票", number(view.gold), None, "等级、技能与突破"),
        ("干员经验", number(view.character_exp), None, "按经验值统计"),
        ("武器经验", number(view.weapon_exp), None, "按经验值统计"),
        ("可折算理智", stamina(view.stamina), "理智", "理论最低等价"),
        ("统计对象", f"{view.operator_count} / {view.equipped_weapon_count}", None, "干员 / 已装备武器"),
        ("数据覆盖", *coverage),
    )
    cells: list[Any] = []
    for index, (caption, value, unit, note) in enumerate(items):
        if index:
            cells.append(ef.vline())
        cells.append(ef.column(
            ef.text(caption, 16, weight=700, color="text2"),
            _valued(value, unit, 32, 1.05, lift=STAT_VALUE_LIFT, margin=[6, 0, 0, 0]),
            ef.text(note, 14, color="text3", margin=_raised(NOTE_LIFT, top=6)),
            width=0, grow=1, minWidth=0, padding=[18, 18],
        ))
    return ef.row(*cells, align="stretch", background="block", radius=14, minHeight=STATS_HEIGHT)


def stack_bar_svg(shares: list[float], width: float, *, colors: list[str] | None = None, height: int = 12, gap: int = 3,
                  min_width: int = 8) -> str:
    """``.inv-stack-bar``: the non-zero categories as segments (``flex: <理智> 0 0``, at least 8 wide, radius 2),
    3 apart, the whole bar clipped to a pill. Widths are shared out like Chrome's flexbox."""
    shown = [(index, share) for index, share in enumerate(shares) if share > 0]
    free = width - gap * (len(shown) - 1)
    # Clamp to min-width, then share what is left among the others (flexbox's freeze loop).
    frozen: dict[int, float] = {}
    while True:
        loose = {index: share for index, share in shown if index not in frozen}
        room = free - sum(frozen.values())
        total = sum(loose.values())
        widths = {index: room * share / total for index, share in loose.items()} if total else {}
        small = {index for index, value in widths.items() if value < min_width}
        if not small:
            break
        frozen.update({index: float(min_width) for index in small})
    widths.update(frozen)
    x, rects = 0.0, []
    for index, _share in shown:
        rects.append(f'<rect x="{x:.3f}" width="{widths[index]:.3f}" height="{height}" rx="2" '
                     f'fill="{(colors or FALLBACK_COLORS)[index] if index < len(colors or FALLBACK_COLORS) else OTHER_CATEGORY}"/>')
        x += widths[index] + gap
    body = "".join(rects) or f'<rect width="{width:g}" height="{height}" fill="#e3e8eb"/>'
    radius = height / 2
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width:g}" height="{height}" '
        f'viewBox="0 0 {width:g} {height}"><defs><clipPath id="c"><rect width="{width:g}" height="{height}" '
        f'rx="{radius:g}"/></clipPath></defs><g clip-path="url(#c)">{body}</g></svg>'
    )


def _stack_bar(view: AccountInvestmentView):
    # ``margin: 2px 0 14px``: the 2 collapses into the section title's 18.
    svg = stack_bar_svg(category_shares(view.categories), PANEL_INNER,
                        colors=[category_color(category, index) for index, category in enumerate(view.categories)])
    return b.image(svg_uri(svg, pixel_ratio=PIXEL_RATIO), alt="", fit="fill",
                   style={"width": PANEL_INNER, "height": 12, "margin": [0, 0, 14, 0], "shrink": 0})


def _category(category: InvestmentCategoryView, share: float, color: str, width: float):
    """``.investment-category``: --block, radius 14, 18 / 20 padding. A 9px dot, 7, the name 16 (600, Bold)
    --text-2 and the share 14 (600) on the right; 8 under them the 30/700 value (line 1.1, unit 16px); 6 under
    that the note 14 (900, Bold) --text-3."""
    dot = b.stack(style={"width": 9, "height": 9, "radius": 4.5, "background": color, "gap": 0, "shrink": 0})
    top = ef.row(
        ef.row(dot, ef.text(category.label, 16, weight=700, color="text2", max_lines=1, shrink=1, minWidth=0),
               gap=7, shrink=1, minWidth=0),
        ef.spacer(),
        ef.text(f"{share * 100:.1f}%", 14, weight=700, color="text2", wrap=False, shrink=0,
                margin=_raised(PCT_LIFT)),
        gap=8,
    )
    return ef.column(
        top,
        _valued(stamina(category.stamina), "理智", 30, 1.1, lift=CAT_VALUE_LIFT, margin=[8, 0, 0, 0]),
        ef.text(category.note, 14, weight=700, color="text3", max_lines=1, margin=[6, 0, 0, 0]) if category.note else None,
        width=width, shrink=0, padding=[18, 20], background="block", radius=14,
    )


def _categories(view: AccountInvestmentView):
    shares = category_shares(view.categories)
    count = max(1, len(view.categories))
    width = (PANEL_INNER - 12 * (count - 1)) / count
    cells = [_category(category, share, category_color(category, index), width)
             for index, (category, share) in enumerate(zip(view.categories, shares))]
    return ef.row(*cells, gap=12, align="stretch")


def _status(message: str):
    """``.x-status``: white, radius 10, panel shadow, 12 / 20 padding; a 9px --accent dot, 10, 17px --text-2."""
    dot = b.stack(style={"width": 9, "height": 9, "radius": 4.5, "background": "accent", "gap": 0, "shrink": 0})
    words = ef.text(message, 17, color="text2", shrink=1, minWidth=0, margin=_raised(STATUS_LIFT))
    return b.stack(dot, words, direction="row", style={
        "gap": 10, "align": "center", "padding": [12, 20], "radius": 10, "background": "panel", "shadow": "panel",
    })


def _estimate(estimate: InvestmentEstimate):
    def cell(label, number, unit, note, highlight=False):
        return ef.column(
            ef.text(label, 15, color="text2"),
            _valued(f"{number:,.0f}", unit, 32, 1.05, color="info" if highlight else "text"),
            ef.text(note, 14, color="text2") if note else None, gap=6, padding=[14, 20], width=0, grow=1,
        )

    def group(title, meta, label, expected, limit, unit, detail):
        return ef.column(
            ef.row(ef.text(title, 19, weight=700), ef.spacer(), ef.text(meta, 15, color="text2")),
            ef.row(cell(label + "（期望）", expected, unit, detail, True), ef.vline(),
                   cell("保底上限", limit, unit, "每阶均触发保底"), align="stretch", radius=12, background="panel"),
            padding=[18, 20], gap=14, radius=14, background="block", width=0, grow=1,
        )

    materials = " · ".join(f"{name} {count:,.0f}" for name, count in estimate.materials)
    return _panel(
        _section("预估消耗", "基质蚀刻与装备精锻"),
        ef.row(group("基质蚀刻", f"穿戴 {estimate.gems} 枚基质 · 累计 {estimate.gem_steps} 级",
                     estimate.gem_label, estimate.gem_expected, estimate.gem_limit, "个", "已计入冷却脂保底"),
               group("装备精锻", f"已精锻 {estimate.equips} 件装备 · 累计 {estimate.forge_steps} 级",
                     "精锻消耗", estimate.forge_expected, estimate.forge_limit, "次", materials),
               gap=16, align="stretch"),
        ef.text("部分词条或地区材料缺少配置，仅统计已知消耗。", 15, color="text2",
                margin=[14,0,0,0]) if estimate.incomplete else None,
    )


def summary_document(view: AccountInvestmentView) -> PortableDocument:
    overview = _panel(_section("投入总览", view.total_label), _stats(view))
    categories = _panel(
        # Chrome sets this count a pixel higher than the other three: its line box starts 0.48 into a pixel
        # (theirs 0.89) and the glyphs snap to whole pixels.
        _section("五类投入", "占总折算理智比例", count_lift=0),
        *((_stack_bar(view), _categories(view)) if view.categories else (ef.empty_block("暂无可折算理智的投入"),)),
    )
    return ef.page(
        overview,
        categories,
        _status(missing_line(view)) if view.missing else None,
        _estimate(view.estimate) if view.estimate else None,
        header=_header(view, "账号养成统计"),
        footer_left=footer_left(view),
        footer_right=f"1 / {PAGES}",
        title="账号养成统计",
    )


# --- page 2: materials and ranking --------------------------------------------------------------------------------


def _resource(resource: InvestmentResourceView, art: InvestmentArt):
    """``.investment-resource``: --block, radius 14, 12 / 14 padding; the icon frame, 12, name 16/700 over the
    rate 14px --text-3 (2 apart), the count 22/700 on the right, all centred on the frame."""
    # A two-row grid (auto rows) with the 56px frame spanning both: Chrome shares the frame's spare 19px
    # between the rows, then centres each text in its row: the name 4.75 down, the rate 35.25 (2 margin).
    copy = ef.column(
        ef.text(resource.name, 16, weight=700, max_lines=1),
        ef.text(unit_rate(resource), 14, color="text3", max_lines=1, margin=_raised(NOTE_LIFT, top=NAME_TO_RATE)),
        grow=1, minWidth=0, height=ICON_FRAME, padding=[NAME_TOP, 0, 0, 0],
    )
    return ef.row(
        _frame(art.icons.get(resource.icon_url), ICON_FRAME, inner=ICON),
        copy,
        ef.text(f"×{number(resource.count)}", 22, weight=700, wrap=False, shrink=0, margin=_raised(COUNT_STRONG_LIFT)),
        gap=12, width=TILE_WIDTH, shrink=0, padding=TILE_PADDING, background="block", radius=14,
    )


def _fade_line():
    return b.stack(style={"grow": 1, "height": 1, "background": "transparent", "gap": 0},
                   background=[b.gradient_layer(["#e1e6ea", "rgba(225,230,234,0)"], angle=90)])


def _group(title: str, resources: list[InvestmentResourceView], art: InvestmentArt):
    """``.resource-group``: the title 20/800 with a fading hairline after it (12 apart), 12 above the grid."""
    head = ef.row(ef.text(title, 20, weight=700, wrap=False, margin=_raised(GROUP_LIFT)), _fade_line(), gap=12,
                  margin=[0, 0, 12, 0])
    if resources:
        rows = [ef.row(*(_resource(item, art) for item in resources[start:start + 2]), gap=TILE_GAP,
                       align="stretch")
                for start in range(0, len(resources), 2)]
        body = ef.column(*rows, gap=TILE_GAP)
    else:
        body = ef.text("暂无", 14, weight=700, color="text3")
    return ef.column(head, body, width=GROUP_WIDTH, shrink=0)


def _divider():
    """``.resource-groups::before``: 1px --line at 50 %, 4 short of the top and bottom."""
    line = b.stack(style={"width": 1, "grow": 1, "background": "line", "gap": 0})
    return b.stack(line, style={"width": GROUP_GAP, "shrink": 0, "padding": [4, 0, 4, GROUP_GAP / 2], "gap": 0})


def _materials(view: AccountInvestmentView, art: InvestmentArt):
    if not view.resources:
        body = ef.empty_block("当前档案没有可展示的资源投入")
    else:
        farmable = [item for item in view.resources if item.stamina_cost is not None]
        rare = [item for item in view.resources if item.stamina_cost is None]
        body = ef.row(_group("可折算理智材料", farmable, art), _divider(), _group("非理智 / 稀有材料", rare, art),
                      align="stretch")
    return _panel(_section("材料明细", "原始配方数量"), body)


def _rarity_chip(rarity: int, lift: float = 0):
    """``.rarity-chip``: 14/700 white, line 1.35, padded 2 / 7, radius 6."""
    return b.stack(ef.text(f"{rarity}★", 14, weight=700, color="#ffffff", line=1.35, wrap=False,
                           margin=_raised(lift)),
                   style={"padding": [2, 7], "radius": 6, "background": RARITY_COLORS.get(rarity, "fill"),
                          "gap": 0, "shrink": 0})


def _ranking_row(item: InvestmentContributionView, art: InvestmentArt, identity_width: float):
    """``.investment-ranking-row``: --block, radius 14, 12 / 18 padding; portrait, 14, the name 19/800 with its
    star tag (8 apart) and the missing note 14px --text-2 under it (3); four right-aligned 18/700 columns
    (unit 14px --text-3, 3 after), the total 20/800 in amber with a --text-2 unit."""
    note = ranking_note(item)
    # Alone, the 23px name line is centred on a half pixel (16.5 down); Chrome sets it lower.
    lift = 0 if note else NAME_LIFT
    names = ef.row(
        _rarity_chip(item.rarity, lift) if item.rarity else None,
        ef.text(item.name, 19, weight=700, max_lines=1, shrink=1, minWidth=0, margin=_raised(lift)),
        gap=8,
    )
    identity = ef.row(
        _frame(art.portraits.get(item.portrait_url), PORTRAIT, cover=True),
        ef.column(names, ef.text(note, 14, color="text2", max_lines=1, margin=[3, 0, 0, 0]) if note else None,
                  grow=1, minWidth=0),
        gap=14, width=identity_width, shrink=0,
    )
    values = [(item.body_stamina, RANK_COLUMNS[0]), (item.skill_stamina, RANK_COLUMNS[1]),
              (item.weapon_stamina, RANK_COLUMNS[2])]
    cells = [ef.row(_valued(stamina(value), "理智", 18, None, unit_size=14, unit_gap=3, lift=CELL_LIFT),
                    justify="end", width=width, shrink=0) for value, width in values]
    cells.append(ef.row(_valued(stamina(item.total_stamina), "理智", 20, None, color=TOTAL_COLOR, unit_size=14,
                                unit_color="text2", unit_gap=3, lift=TOTAL_LIFT),
                        justify="end", width=RANK_COLUMNS[3], shrink=0))
    return ef.row(identity, *cells, gap=RANK_GAP, padding=RANK_PADDING, background="block", radius=14)


def _ranking(view: AccountInvestmentView, art: InvestmentArt):
    identity_width = PANEL_INNER - 2 * RANK_PADDING[1] - sum(RANK_COLUMNS) - RANK_GAP * len(RANK_COLUMNS)
    if not view.contributions:
        body = ef.empty_block("暂无可折算理智的干员排行")
    else:
        def caption(content: str, width: float, align: str = "end"):
            return ef.text(content, 16, weight=700, color="text2", wrap=False, width=width, shrink=0,
                           textAlign=align)

        head = ef.row(caption("干员", identity_width, "start"),
                      *(caption(label, width) for label, width in zip(("本体", "技能", "武器", "合计"), RANK_COLUMNS)),
                      gap=RANK_GAP, padding=[0, RANK_PADDING[1], 10, RANK_PADDING[1]])
        rows = ef.column(*(_ranking_row(item, art, identity_width) for item in view.contributions), gap=8)
        body = ef.column(head, rows)
    return _panel(_section(ranking_title(view), "按可折算理智"), body)


def detail_document(view: AccountInvestmentView, art: InvestmentArt | None = None) -> PortableDocument:
    art = art or InvestmentArt()
    return ef.page(
        _materials(view, art),
        _ranking(view, art),
        header=_header(view, "材料明细 / 干员排行"),
        footer_left=footer_left(view),
        footer_right=f"2 / {PAGES}",
        title="材料明细 / 干员排行",
    )


# --- drawing ------------------------------------------------------------------------------------------------------


async def load_art(view: AccountInvestmentView) -> InvestmentArt:
    """The card's images through the asset lane (inline bytes), scaled off the loop. A miss leaves its frame empty
    and marks the render incomplete (``rendering.health``), so it is not cached."""
    from ..cold_start import REMOTE_ASSET_NAMESPACE, note_remote_assets
    from .cards import _prepare_assets

    urls = image_urls(view)
    await note_remote_assets(urls, namespace=REMOTE_ASSET_NAMESPACE)
    assets = await _prepare_assets(urls, inline=True)
    return await asyncio.to_thread(prepare_art, view, assets.contents)


async def render_investment_pages(view: AccountInvestmentView, art: InvestmentArt) -> tuple[bytes, ...]:
    """Both pages, rendered at once. The first build bakes the header watermark with Pillow (cached afterwards)."""
    summary = await asyncio.to_thread(summary_document, view)
    detail = await asyncio.to_thread(detail_document, view, art)
    return await render_pages([
        lambda: ef.render(summary, width=WIDTH, padding=PADDING, pixel_ratio=PIXEL_RATIO, label="investment-summary"),
        lambda: ef.render(detail, width=WIDTH, padding=PADDING, pixel_ratio=PIXEL_RATIO, label="investment-detail"),
    ])


async def draw_account_investment_cards(view: AccountInvestmentView) -> tuple[bytes, ...]:
    """Always two images: the summary, then the materials and the operator ranking (top 10)."""
    return await render_investment_pages(view, await load_art(view))


__all__ = [
    "InvestmentArt",
    "detail_document",
    "draw_account_investment_cards",
    "image_urls",
    "load_art",
    "prepare_art",
    "render_investment_pages",
    "stack_bar_svg",
    "summary_document",
]
