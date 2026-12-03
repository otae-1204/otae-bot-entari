"""Challenge text helpers shared by the challenge cards.

Models and parsing remain re-exported for callers of the original combined API. Every challenge card is an
Afterglow document now: 影拓丰碑 in ``rendering.monument``, 战争回响 in ``rendering.war_echoes``, the empty-state
receipt in ``rendering.challenge_common``. What stays here is the text both use: feature entries and the rules only
one tier has, the best cleared record, enemy notes, the season rating rule.
"""

from __future__ import annotations

import re

from .models import (
    ChallengeAmbiguousError as ChallengeAmbiguousError,
    ChallengeEnemy as ChallengeEnemy,
    ChallengeIdentity as ChallengeIdentity,
    ChallengeMember as ChallengeMember,
    ChallengeRecord as ChallengeRecord,
    ChallengeResolutionError as ChallengeResolutionError,
    MonumentDungeon as MonumentDungeon,
    MonumentGroup as MonumentGroup,
    MonumentPayload as MonumentPayload,
    WarAchievement as WarAchievement,
    WarDungeon as WarDungeon,
    WarEchoPayload as WarEchoPayload,
    WarGroup as WarGroup,
    WarSeason as WarSeason,
    WarWeek as WarWeek,
    _chunks as _chunks,
    _current_item as _current_item,
    _int as _int,
)
from .parsing import (
    _INFO_CLOSE as _INFO_CLOSE,
    _INFO_OPEN as _INFO_OPEN,
    _date as _date,
    _dict as _dict,
    _difficulty_label as _difficulty_label,
    _display_stage_name as _display_stage_name,
    _empty_monument as _empty_monument,
    _enemies as _enemies,
    _flag as _flag,
    _format_duration as _format_duration,
    _latest_monument_record as _latest_monument_record,
    _latest_war_record as _latest_war_record,
    _list as _list,
    _localized_dungeon_plain as _localized_dungeon_plain,
    _localized_dungeon_text as _localized_dungeon_text,
    _localized_plain as _localized_plain,
    _localized_text as _localized_text,
    _member as _member,
    _monument_difficulty_label as _monument_difficulty_label,
    _monument_dungeon as _monument_dungeon,
    _multiline as _multiline,
    _normalize as _normalize,
    _period as _period,
    _period_short as _period_short,
    _pick as _pick,
    _pick_or_none as _pick_or_none,
    _plain as _plain,
    _record as _record,
    _score as _score,
    _text as _text,
    _timestamp as _timestamp,
    _unwrap_data as _unwrap_data,
    _war_dungeon as _war_dungeon,
    parse_monument as parse_monument,
    parse_war_echoes as parse_war_echoes,
    resolve_monument_detail as resolve_monument_detail,
    resolve_war_detail as resolve_war_detail,
    resolve_war_season_page as resolve_war_season_page,
)

# 官方灰字提示的哨兵边界（见 parsing._plain_feature），只在内存里流转。
_INFO_SPAN = re.compile(f"[{_INFO_OPEN}{_INFO_CLOSE}]")


def _best_cleared_html(tiers, order, label_of) -> tuple[str, str]:
    """题头大字答的是「这个组我最牛打到哪」：按难度从高到低取最高已通关档。

    与对照表当前行不再复读同一对数字——表答逐档明细，题头答代表作。
    """
    best = next(
        (item for difficulty in order for item in tiers if item.difficulty == difficulty and item.passed),
        None,
    )
    if best is None:
        return "--", "尚无通关记录"
    figure = _format_duration(best.record.pass_time) if best.record.pass_time > 0 else "用时未返回"
    stamp = best.record.record_ts or best.first_pass_ts
    tier_label = label_of(best.difficulty)
    note = f"{tier_label} · {_date(stamp)}" if stamp else tier_label
    return figure, note


def _monument_stage_context(group, dungeon):
    """取回同关的普通/苦难两档，以及它在本主题里的序号；阶梯主题取回同一首领的全部档与首领序号。"""
    for index, ladder in enumerate(getattr(group, "ladders", ()), 1):
        if any(item is dungeon or (item.id and item.id == dungeon.id) for item in ladder.tiers):
            return ladder.tiers, index, len(group.ladders)
    for index, pair in enumerate(group.stages, 1):
        if any(item.id == dungeon.id or item.name == dungeon.name for item in pair):
            return pair, index, len(group.stages)
    return (dungeon,), 0, len(group.stages)


def _feature_entries(value, limit: int = 6):
    """官方 feature 是用 " - " 串起来的一整段，拆成条目而不是压成流水账。

    返回 ``((条目, 是否官方灰字提示), ...)``：官方 ``<@ba.info>`` 段落是策划给的
    补充说明，观感上是灰字小字，解析层用哨兵标出了它的边界。
    """
    text = _plain(value)
    if not text:
        return ()
    entries: list[tuple[str, bool]] = []
    for chunk, is_note in _info_chunks(text):
        entries.extend((item, is_note) for item in _feature_bullets(chunk))
    return tuple(entries[:limit]) or ((text[:150], False),)


def _info_chunks(text: str):
    """按 info 哨兵切段，交替产出 (文本, 是否为灰字提示)。"""
    parts = _INFO_SPAN.split(text)
    for index, part in enumerate(parts):
        if part.strip():
            yield part, bool(index % 2)


def _feature_bullets(chunk: str):
    parts = re.split(r"(?:^|(?<=[。！？]))\s*[-–]\s*", chunk)
    items = [part.strip(" 。") for part in parts if part.strip(" 。")]
    if len(items) < 2 and " - " in chunk:
        items = [part.strip(" 。") for part in chunk.split(" - ") if part.strip(" 。")]
    return items


def _feature_items(value, limit: int = 6):
    """纯文本条目，供差异比对与测试使用（不区分灰字提示）。"""
    return tuple(text for text, _ in _feature_entries(value, limit=limit))


def _feature_diff(dungeon, tiers):
    """本档独有、其余各档都没有的规则条目。

    战争回响传进来的是三档，所以取「不在任何兄弟档里出现」的并集；
    丰碑传进来只有一对，结果与两档相减一致。回响三档的 name 往往完全相同，
    兄弟档只能按对象身份或「id + 难度」排除，不能按名字（按名字会把三档全排除，独有条目永远为空）。
    """
    others = [item for item in tiers if item is not dungeon
              and not (item.id and item.id == dungeon.id and item.difficulty == dungeon.difficulty)]
    if not others:
        return ()
    mine = _feature_items(dungeon.feature, limit=12)
    theirs: set[str] = set()
    for item in others:
        theirs.update(_feature_items(item.feature, limit=12))
    return tuple(entry for entry in mine if entry not in theirs)


def _enemy_note(enemy: ChallengeEnemy, limit: int = 62) -> str:
    """取官方能力说明的首句；宁可少说，也不在句中截断成半句话。"""
    text = _plain(enemy.ability or enemy.desc)
    if not text:
        return "无公开说明"
    sentence = re.split(r"(?<=[。！？])", text)[0].strip() or text
    if len(sentence) <= limit:
        return sentence
    cut = sentence[:limit]
    for separator in ("，", "、", "；", " ", ","):
        index = cut.rfind(separator)
        if index >= int(limit * 0.55):
            return cut[:index].rstrip("，、； ,") + "…"
    return cut.rstrip("，、； ,") + "…"


def _war_rating_key(season: WarSeason) -> str:
    """官方评级规则：9 星看追加目标（S+/S），其余按星数分 D–A，0 星未评级。"""
    if season.stars >= 9:
        return "s_plus" if season.all_plus_tasks else "s"
    if season.stars >= 7:
        return "a"
    if season.stars >= 5:
        return "b"
    if season.stars >= 3:
        return "c"
    if season.stars >= 1:
        return "d"
    return "unrated"
