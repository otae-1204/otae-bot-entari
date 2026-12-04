"""影拓丰碑 ladder themes (1.7 「暴君武装」, ``seriesType`` STAGE_LADDER) on the monument cards.

The overview, detail and history cards keep their frame (``rendering.monument``); for a ladder theme the parts that
were 普通 / 苦难 pairs become one block per boss:

- overview 「关卡记录」: the boss (number, name, recommended and enemy level ranges, 「最高 Ⅷ · 8/8」 or its
  opening date), a row of eight tier cells (the numeral over the enemy level; cleared dark, the next one outlined,
  the key tiers — ``keyDifficultyLevels`` — in crimson) and the key tiers' best clears (time and team); a boss not
  yet open is grey, without records. 「通关进度」 counts tiers, a row per boss.
- detail: 「本首领阶梯」 lists the boss's tiers top-down (the viewed one framed) over the viewed tier's record; the
  features mark what this tier adds over the one below (「本档新增」); ladder stages have no description, so that
  block is left out.
- history: the same head, then a boss block per boss.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from afterglow_frame import PortableDocument
from afterglow_frame import builders as b

from ..account.challenge.draw import _enemy_note, _feature_entries, _feature_items
from ..account.challenge.models import (
    ChallengeIdentity,
    MonumentDungeon,
    MonumentGroup,
    MonumentLadder,
)
from . import challenge_common as cc
from . import monument as mon
from . import shell as ef
from .challenge_common import ChallengeArt, DiffMarks, text

ROMAN = "ⅠⅡⅢⅣⅤⅥⅦⅧⅨⅩⅪⅫ"
#: key tiers: cleared on deep crimson, uncleared on a pale one with crimson ink
KEY_DONE, KEY_SOFT, KEY_INK = "#9e2f3c", "#f9e3e5", "#86232f"
LOCKED_KEY = "#f3eaeb"
VIEWED = "#2c63a8"
NEW_MARKS = DiffMarks(color=KEY_DONE, ground=KEY_SOFT, ink=KEY_INK, note_ground=KEY_SOFT, note_ink=KEY_DONE)


# --- data -----------------------------------------------------------------------------------------------------------


def roman(level: int) -> str:
    return ROMAN[level - 1] if 1 <= level <= len(ROMAN) else str(level)


def enemy_level(tier: MonumentDungeon) -> int:
    return max((enemy.level for enemy in tier.enemies), default=0)


def _span(values: Sequence[int], prefix: str) -> str:
    values = [value for value in values if value > 0]
    if not values:
        return ""
    low, high = min(values), max(values)
    return f"{prefix}{low}" if low == high else f"{prefix}{low} – {high}"


def ranges(ladder: MonumentLadder) -> str:
    """「推荐等级 60 – 90 · 敌人 Lv60 – 100」 (what the tiers report)."""
    parts = [_span([tier.recommend_level for tier in ladder.tiers], "推荐等级 "),
             _span([enemy_level(tier) for tier in ladder.tiers], "敌人 Lv")]
    return " · ".join(part for part in parts if part)


def opens(ladder: MonumentLadder, now_ts: float | None = None) -> str:
    """「12-16 开放」 for a boss not open yet; empty once open."""
    if ladder.is_open(now_ts):
        return ""
    day = cc.day(ladder.open_ts)
    return f"{day[5:] if len(day) >= 10 else day} 开放"


def ladder_of(group: MonumentGroup, tier: MonumentDungeon) -> tuple[MonumentLadder | None, int]:
    for index, ladder in enumerate(group.ladders, 1):
        if any(item is tier or (item.id and item.id == tier.id) for item in ladder.tiers):
            return ladder, index
    return None, 0


def summary(group: MonumentGroup, now_ts: float | None = None) -> list[tuple[str, str]]:
    """Per boss, its short name and 「Ⅷ」 / 「—」 / 「未开放」 (history cards)."""
    result = []
    for ladder in group.ladders:
        short = ladder.name.split("·")[-1] or ladder.name
        state = roman(ladder.top) if ladder.top else ("未开放" if opens(ladder, now_ts) else "—")
        result.append((short, state))
    return result


def urls(group: MonumentGroup) -> list[str]:
    return [member.avatar_url for tier in group.dungeons if tier.passed for member in tier.record.members[:4]
            if member.avatar_url]


# --- overview -------------------------------------------------------------------------------------------------------


def _cell(ladder: MonumentLadder, tier: MonumentDungeon, locked: bool):
    key = tier.level in ladder.key_levels
    if locked:
        ground, ink, sub, border = (LOCKED_KEY if key else "block"), "text3", "text3", None
    elif tier.passed:
        ground, ink, sub, border = (KEY_DONE if key else "fill"), "#ffffff", "rgba(255,255,255,0.7)", None
    elif tier.level == ladder.top + 1:
        ground, ink, sub = (KEY_SOFT if key else "panel"), (KEY_INK if key else "text"), "text2"
        border = {"width": 2, "color": KEY_DONE if key else "fill"}
    else:
        ground, ink, sub, border = (KEY_SOFT if key else "block"), (KEY_INK if key else "text3"), \
            (KEY_INK if key else "text3"), None
    level = enemy_level(tier)
    cell = ef.column(
        text(roman(tier.level), 22, weight=700, color=ink, wrap=False),
        text(f"Lv{level}", 13, color=sub, wrap=False) if level else None,
        gap=2, align="center", justify="center", height=62, radius=10, background=ground, border=border,
    )
    return ef.column(cell, grow=1, width=0)


def strip(ladder: MonumentLadder, locked: bool):
    return ef.row(*(_cell(ladder, tier, locked) for tier in ladder.tiers), gap=6, align="start")


def _tier_tag(level: int):
    return text(roman(level), 14, weight=700, color="#ffffff", line=1, wrap=False, padding=[3, 9, 4, 9], radius=6,
                background=KEY_DONE, shrink=0)


def _record_slot(tier: MonumentDungeon, art: ChallengeArt):
    timed = tier.passed and tier.record.pass_time > 0
    figure = text(cc.clock(tier.record.pass_time) if timed else "--:--", 20, weight=700,
                  color="text" if timed else mon.EMPTY_INK, wrap=False)
    if tier.passed and tier.record.members:
        body = cc.team_row(art, tier.record.members, size=52, radius=8, pip=18, gap=5)
    else:
        blank = "未通关" if not tier.passed else "无记录返回"
        body = ef.row(text(blank, 14, weight=700, color="text3", wrap=False), justify="center", height=52, radius=8,
                      background="block", grow=1)
    return ef.column(ef.row(_tier_tag(tier.level), figure, gap=10), body, gap=8, padding=[12, 14], radius=12,
                     background="rowAlt", border={"width": 1, "color": "lineSoft"}, grow=1, width=0)


def records(ladder: MonumentLadder, art: ChallengeArt):
    """The key tiers' best clears (the API returns records for those only); every tier when none are marked."""
    levels = ladder.key_levels or tuple(tier.level for tier in ladder.tiers if tier.record.available)
    tiers = [tier for tier in ladder.tiers if tier.level in levels]
    if not tiers:
        return None
    rows = [ef.row(*(_record_slot(tier, art) for tier in tiers[start:start + 3]),
                   *([b.stack(style={"grow": 1, "width": 0, "gap": 0})] * (3 - len(tiers[start:start + 3]))),
                   gap=12, align="stretch") for start in range(0, len(tiers), 3)]
    return ef.column(*rows, gap=12)


def boss_block(index: int, ladder: MonumentLadder, art: ChallengeArt, now_ts: float | None = None):
    opening = opens(ladder, now_ts)
    if opening:
        right = cc.pill(opening, background="block")
    else:
        right = ef.row(text("最高", 15, weight=700, color="text3", wrap=False),
                       text(roman(ladder.top) if ladder.top else "—", 22, weight=700, wrap=False),
                       text(f"{ladder.passed}/{len(ladder.tiers)}", 15, weight=700, color="text3", wrap=False),
                       gap=8, align="baseline")
    detail = ranges(ladder)
    head = ef.row(text(f"{index:02d}", 20, weight=700, color="text3", wrap=False, width=36, shrink=0),
                  ef.column(text(ladder.name, 21, weight=700, max_lines=1),
                            text(detail, 14, color="text3", wrap=False) if detail else None, gap=4,
                            shrink=1, minWidth=0),
                  ef.spacer(), right, gap=12)
    return ef.column(head, strip(ladder, bool(opening)), None if opening else records(ladder, art),
                     gap=14, padding=[16, 10, 18, 10])


def stages_panel(group: MonumentGroup, art: ChallengeArt, now_ts: float | None = None):
    blocks: list[Any] = []
    for index, ladder in enumerate(group.ladders, 1):
        if index > 1:
            blocks.append(ef.hline())
        blocks.append(boss_block(index, ladder, art, now_ts))
    count = f"{len(group.ladders)} 个首领 · {group.total_stages} 档"
    return b.stack(cc.section_head("关卡记录", count, mon.OVERVIEW_SECTION), *blocks,
                   style={"background": "panel", "radius": 18, "shadow": "panel", "padding": [24, 26, 12, 26],
                          "gap": 4, "grow": 1})


def progress(group: MonumentGroup, now_ts: float | None = None):
    """「通关进度」 in tiers: the count and share, the bar, a row per boss (its tiers and 「最高 Ⅷ」 / 开放 date)."""
    passed, total = group.passed_stages, group.total_stages
    share = passed / total if total else 0.0
    hero = ef.row(
        ef.row(cc.plain(str(passed), 56, weight=700, line=1, wrap=False),
               cc.plain(f"/ {total}", 28, weight=700, color="text3", line=1, wrap=False), gap=4, align="baseline"),
        ef.spacer(),
        cc.plain(f"{round(share * 100)}%", 25, weight=700, color=mon.PERCENT_INK, wrap=False),
        align="baseline", margin=cc.raised(mon.lift("prog_hero")),
    )
    fill = share > 0 and b.stack(style={"width": f"{share * 100:.2f}%", "height": 12, "radius": 6,
                                        "background": mon.ACCENT, "gap": 0})
    track = b.stack(fill or None, style={"height": 12, "radius": 6, "background": mon.TRACK, "gap": 0,
                                         "shadow": "inset 0 0 0 1px rgba(23,27,31,0.05)"})
    rows = []
    for ladder in group.ladders:
        opening = opens(ladder, now_ts)
        note = opening or (f"最高 {roman(ladder.top)}" if ladder.top else "未通关")
        short = ladder.name.split("·")[-1] or ladder.name
        rows.append(ef.row(
            ef.row(cc.plain(short, 16, weight=700, wrap=False),
                   cc.plain(f"{ladder.passed}/{len(ladder.tiers)}", 20, weight=700, wrap=False),
                   gap=10, align="baseline"),
            ef.spacer(), text(note, 14, color="text2", wrap=False),
            gap=8, padding=[11, 14, 11, 12], radius=10, background="block",
            border={"left": {"width": 6, "color": mon.PAST_BAR if opening else "fill"}}))
    return ef.column(
        cc.section_head("通关进度", None, mon.OVERVIEW_SECTION), hero, track,
        ef.column(*rows, gap=9, margin=[2, 0, 0, 0]),
        gap=12, padding=[18, 24, 22, 24], border={"top": {"width": 1, "color": "lineSoft"}}, grow=1,
        justify="center",
    )


def history_card(item: MonumentGroup, current: bool, width: float, now_ts: float | None = None):
    """The overview's 历届主题 card of a ladder theme: 「三位一体 Ⅷ  聂菲斯 Ⅳ」 under the name."""
    right = (cc.pill("当期", background=mon.ACCENT, lift=mon.lift("pill")) if current
             else text(f"{item.passed_stages}/{item.total_stages}", 15, weight=700, color="text3", wrap=False))
    tallies = [ef.row(cc.plain(name, 15, weight=700, color="text2", wrap=False),
                      cc.plain(state, 15, weight=700, color="text" if state not in ("—", "未开放") else "text3",
                               wrap=False), gap=7, align="baseline")
               for name, state in summary(item, now_ts)]
    return b.stack(
        ef.row(text(item.name or "未命名主题", 19, weight=700, max_lines=1, shrink=1, minWidth=0), ef.spacer(),
               right, gap=8),
        ef.row(*tallies, gap=14, align="baseline"),
        style={"padding": [14, 16], "radius": 12, "background": "block", "gap": 8, "width": width, "shrink": 0,
               "minWidth": 0, "border": {"left": {"width": 6, "color": mon.ACCENT if current else mon.PAST_BAR}}},
    )


# --- detail ---------------------------------------------------------------------------------------------------------


def _tier_row(ladder: MonumentLadder, tier: MonumentDungeon, viewed: bool):
    key = tier.level in ladder.key_levels
    if tier.passed and tier.record.pass_time > 0:
        state, ink, size = cc.clock(tier.record.pass_time), "text", 17
    elif tier.passed:
        state, ink, size = "已通关", "text2", 15
    else:
        state, ink, size = "未通关", "text3", 15
    ground = (KEY_DONE if key else "fill") if tier.passed else (KEY_SOFT if key else "block")
    badge = text(roman(tier.level), 16, weight=700, color="#ffffff" if tier.passed else (KEY_INK if key else "text3"),
                 line=1, wrap=False, padding=[5, 0], width=40, textAlign="center", radius=7, background=ground,
                 shrink=0)
    level = enemy_level(tier)
    return ef.row(
        badge, text(f"敌人 Lv{level}" if level else "", 15, color="text2", wrap=False),
        cc.pill("关键", background=KEY_SOFT) if key else None, ef.spacer(),
        text(state, size, weight=700, color=ink, wrap=False),
        gap=10, padding=[8, 12], radius=10, background="#f3f7fd" if viewed else None,
        border={"width": 2, "color": VIEWED if viewed else "rgba(0,0,0,0)"})


def _tier_record(tier: MonumentDungeon, key: bool) -> cc.TierRecord:
    """The viewed tier's record card. The API returns records for the key tiers only, so a cleared tier without
    one reads 「已通关」, not 「用时未返回」."""
    record = mon._tier_record(tier, True)
    values = {name: getattr(record, name) for name in record.__dataclass_fields__}
    values.update(label=f"第 {roman(tier.level)} 档", color="text", bar=KEY_DONE if key else "fill")
    if tier.passed and tier.record.pass_time <= 0:
        values["duration"] = "已通关"
    return cc.TierRecord(**values)


def _new_rules(tier: MonumentDungeon, ladder: MonumentLadder) -> tuple[str, ...]:
    """What this tier adds over the one below (the first tier adds nothing to compare)."""
    below = next((item for item in ladder.tiers if item.level == tier.level - 1), None)
    if below is None:
        return ()
    theirs = set(_feature_items(below.feature, limit=12))
    return tuple(item for item in _feature_items(tier.feature, limit=12) if item not in theirs)


def detail_document(identity: ChallengeIdentity, group: MonumentGroup, tier: MonumentDungeon,
                    art: ChallengeArt) -> PortableDocument:
    ladder, index = ladder_of(group, tier)
    ladder = ladder or group.ladders[0]
    key = tier.level in ladder.key_levels
    lifts = mon.DETAIL_LIFTS
    left = b.stack(
        cc.section_head("本首领阶梯", f"已通关 {ladder.passed}/{len(ladder.tiers)}", mon.DETAIL_SECTION),
        ef.column(*(_tier_row(ladder, item, item is tier or item.id == tier.id) for item in ladder.tiers), gap=2),
        cc.tier_card(_tier_record(tier, key), art, lifts, avatar_size=82, avatar_gap=8),
        style={"background": "panel", "radius": 18, "shadow": "panel", "padding": [22, 24], "gap": 14,
               "width": 468, "shrink": 0},
    )
    intel = cc.intel_panel(count=f"第 {roman(tier.level)} 档", description=mon._plain_desc(tier.desc),
                           entries=_feature_entries(tier.feature, limit=12), diff=_new_rules(tier, ladder),
                           diff_label="本档", legend="本档新增", marks=NEW_MARKS, hide_empty_description=True,
                           section=mon.DETAIL_SECTION, lifts=lifts, grow=1, minWidth=0)
    enemies = cc.enemy_panel(tier.enemies, art, note=lambda enemy: _enemy_note(enemy, limit=76),
                             section=mon.DETAIL_SECTION, lifts=lifts, width=mon.WIDTH - 2 * mon.PADDING)
    timed = tier.passed and tier.record.pass_time > 0
    note = " · ".join([f"第 {roman(tier.level)} 档",
                       *([f"推荐 Lv.{tier.recommend_level}"] if tier.recommend_level else [])])
    side = cc.record_side("本档最佳用时", cc.clock(tier.record.pass_time) if timed else "--:--", note,
                          note_color=mon.ACCENT)
    subtitle = " · ".join([group.name or "未命名主题",
                           *([f"首领 {index:02d}/{len(group.ladders):02d}"] if len(group.ladders) > 1 else []),
                           f"第 {roman(tier.level)}/{roman(len(ladder.tiers))} 档", *(["关键档"] if key else []),
                           *cc.identity_parts(identity)])
    return ef.page(
        ef.row(left, intel, gap=mon.GRID_GAP, align="stretch", margin=[cc.PAGE_GAP - 16, 0, 0, 0]),
        b.stack(enemies, style={"margin": [cc.PAGE_GAP - 16, 0, 0, 0], "gap": 0}),
        cc.footer(cc.updated_text(identity), lift=mon.lift("footer")),
        header=cc.header(f"影拓丰碑 · {tier.name or ladder.name}", subtitle, family=mon.FAMILY, width=mon.WIDTH,
                         side=side, watermark=mon.WATERMARK),
        title="影拓丰碑",
    )


def detail_urls(tier: MonumentDungeon) -> list[str]:
    found = [member.avatar_url for member in tier.record.members[:4] if tier.passed and member.avatar_url]
    found.extend(enemy.image_url for enemy in tier.enemies[:6] if enemy.image_url)
    return found


# --- history --------------------------------------------------------------------------------------------------------


def history_body(group: MonumentGroup, art: ChallengeArt, now_ts: float | None = None):
    """The bosses of a ladder theme on the history page (instead of the 普通 / 苦难 table)."""
    blocks: list[Any] = []
    for index, ladder in enumerate(group.ladders, 1):
        if index > 1:
            blocks.append(ef.hline())
        blocks.append(boss_block(index, ladder, art, now_ts))
    return ef.column(*blocks) if blocks else ef.empty_block("这个主题还没有关卡")


__all__ = ["boss_block", "detail_document", "detail_urls", "history_body", "history_card", "progress", "roman",
           "stages_panel", "summary", "urls"]
