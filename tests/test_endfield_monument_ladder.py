"""影拓丰碑「阶梯」主题（1.7 暴君武装，seriesType STAGE_LADDER）的解析。

Payload shape as the Skland ``indie-hard`` endpoint returns it (captured 2026-12-03, structure only; values made up):
the ladder group's ``dungeonGroups[]`` carry ``normalDungeon: null`` / ``hardDungeon: null`` and the tiers in
``dungeons[]`` with ``difficultyLevel``; old themes keep the pair and an empty ``dungeons``.
"""

from __future__ import annotations

import unittest

from plugins.endfield.account.challenge.models import LADDER_SERIES
from plugins.endfield.account.challenge.parsing import (
    _ladder_name,
    parse_monument,
    resolve_monument_detail,
)

ROMAN = "ⅠⅡⅢⅣⅤⅥⅦⅧ"
LEVELS = (60, 65, 70, 75, 80, 90, 95, 100)


def _tier(boss: str, level: int, passed: bool, seconds: int = 0) -> dict:
    tier = {"id": f"{boss}-{level}", "name": f"凶行揭明·{boss}{ROMAN[level - 1]}", "isPass": passed,
            "bestRecord": None, "desc": "", "feature": " - 锚点冲击波无法被闪避。",
            "enemies": [{"id": "e", "name": boss, "level": LEVELS[level - 1], "imageUrl": "", "ability": ""}],
            "recommendLevel": 60, "difficultyLevel": level, "isUnlocked": True}
    if seconds:
        tier["bestRecord"] = {"chars": [{"charId": "c1", "level": 90, "potentialLevel": 1, "avatarUrl": ""}],
                              "ts": "1796000000", "passTs": str(seconds)}
    return tier


def _ladder(boss: str, cleared: int, *, open_ts: str = "1796000000") -> dict:
    tiers = [_tier(boss, level, level <= cleared, 60 + level if level in (3, 5, 8) and level <= cleared else 0)
             for level in range(8, 0, -1)]  # out of order on purpose
    return {"normalDungeon": None, "hardDungeon": None, "id": boss, "name": f"Nefarious Revealed: {boss}",
            "dungeons": tiers, "openAtTs": open_ts, "keyDifficultyLevels": [8, 3, 5]}


def _payload() -> dict:
    old_pair = {"normalDungeon": {"id": "n", "name": "受缚之影", "isPass": True},
                "hardDungeon": {"id": "h", "name": "受缚之影·苦难", "isPass": False},
                "dungeons": [], "keyDifficultyLevels": [], "openAtTs": "0"}
    return {"indieHardGroups": [
        {"id": "ladder", "name": "暴君武装", "seriesType": LADDER_SERIES, "isInActivity": True,
         "dungeonGroups": [_ladder("三位一体", 8), _ladder("聂菲斯", 4, open_ts="1797000000")]},
        {"id": "old", "name": "深林呓语", "seriesType": "INDIE_HARD_SERIES_TYPE_DEFAULT", "isInActivity": False,
         "dungeonGroups": [old_pair]},
    ]}


class MonumentLadderParsingTests(unittest.TestCase):
    def test_ladder_theme_reads_the_tiers(self):
        ladder_group, old = parse_monument(_payload()).groups
        self.assertTrue(ladder_group.is_ladder)
        self.assertEqual(ladder_group.stages, ())
        first, second = ladder_group.ladders
        self.assertEqual(first.name, "凶行揭明·三位一体")
        self.assertEqual([tier.level for tier in first.tiers], list(range(1, 9)))
        self.assertEqual(first.key_levels, (3, 5, 8))
        self.assertEqual((first.passed, first.top), (8, 8))
        self.assertEqual((second.passed, second.top, second.open_ts), (4, 4, 1797000000))
        self.assertFalse(second.is_open(now_ts=1796500000))
        self.assertEqual(first.tiers[2].record.pass_time, 63)
        self.assertEqual(first.tiers[2].enemies[0].level, 70)
        self.assertEqual((ladder_group.total_stages, ladder_group.passed_stages), (16, 12))
        # The old theme is untouched.
        self.assertFalse(old.is_ladder)
        self.assertEqual(len(old.stages), 1)
        self.assertEqual((old.total_stages, old.passed_stages), (2, 1))

    def test_a_pair_with_dungeons_is_a_ladder_even_without_the_series_type(self):
        raw = _payload()
        del raw["indieHardGroups"][0]["seriesType"]
        self.assertTrue(parse_monument(raw).groups[0].is_ladder)

    def test_has_records_counts_ladder_tiers(self):
        raw = {"indieHardGroups": [{"id": "x", "name": "暴君武装", "seriesType": LADDER_SERIES,
                                    "dungeonGroups": [_ladder("三位一体", 1)]}]}
        self.assertTrue(parse_monument(raw).has_records)

    def test_detail_resolves_ladder_tiers(self):
        payload = parse_monument(_payload())
        group, tier = resolve_monument_detail(payload, ["暴君武装"])
        self.assertEqual((group.id, tier.level), ("ladder", 8))       # the furthest cleared tier
        _group, tier = resolve_monument_detail(payload, ["暴君武装", "聂菲斯Ⅲ"])
        self.assertEqual(tier.name, "凶行揭明·聂菲斯Ⅲ")
        _group, tier = resolve_monument_detail(payload, ["三位一体Ⅴ"])
        self.assertEqual(tier.level, 5)

    def test_ladder_name_drops_the_tier_numeral(self):
        for name in ("凶行揭明·三位一体Ⅷ", "凶行揭明·三位一体 IV", "Nefarious Revealed: Triaggelos 8"):
            self.assertNotRegex(_ladder_name(name), r"(Ⅷ|IV|8)$")


if __name__ == "__main__":
    unittest.main()
