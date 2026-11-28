"""战争回响卡（Afterglow）：总览（最高通关档、未通关组、荣誉横带）、单关详情（三档卡、当前查看、最高记录、
本档独有条目的颜色）、历史（轮换由新到旧、当期标签、页脚页码）、取图范围、官方星标与评级章、空态回执与调用方接线。"""

from __future__ import annotations

import asyncio
import json
import unittest
from pathlib import Path
from unittest import mock

from plugins.endfield.account.challenge import draw as challenge_text
from plugins.endfield.account.challenge import handlers
from plugins.endfield.account.challenge.draw import ChallengeIdentity, parse_war_echoes
from plugins.endfield.rendering import challenge_common as cc
from plugins.endfield.rendering import war_echoes as card

IDENTITY = ChallengeIdentity("脱敏账号", "国服", "****1234", updated_at="2026-11-21 12:00")
URL = "https://assets.invalid"
#: Inside the running season and its third rotation.
NOW = 1850000000


def chars(*names, potential=5):
    return [{"charId": name, "avatarUrl": f"{URL}/{name}.png", "potentialLevel": potential} for name in names]


def dungeon(did: str, name: str, *, passed: bool, seconds: int = 0, team=(), level: int = 60, **extra) -> dict:
    item = {"id": did, "name": name, "isPass": passed, "recommendLevel": level, **extra}
    if passed:
        item["bestRecord"] = {"chars": chars(*team), "ts": "1800000000", **({"passTs": str(seconds)} if seconds else {})}
    return item


def group(name: str, *, star=3, plus=False, normal=61, hard=72, cruel=0, team=("a", "b", "c", "d")) -> dict:
    return {
        "name": name, "star": star, "plusTask": plus,
        "normalDungeon": dungeon(f"{name}-n", name, passed=bool(normal), seconds=normal, team=team),
        "hardDungeon": dungeon(f"{name}-h", name, passed=bool(hard), seconds=hard, team=team, level=75),
        "cruelDungeon": dungeon(f"{name}-c", name, passed=bool(cruel), seconds=cruel, team=team, level=90),
    }


def fixture(*, honors: int = 4) -> dict:
    """A past season and the running one (three rotations, the third current)."""
    weeks = [
        {"id": "w1", "name": "轮换Ⅰ", "startTs": "1700000000", "endTs": "1750000000", "stars": 9,
         "dungeonGroups": [group("白刃穿水", cruel=165)]},
        {"id": "w2", "name": "轮换Ⅱ", "startTs": "1750000000", "endTs": "1800000000", "stars": 6,
         "dungeonGroups": [group("斧柄纪年", cruel=184)]},
        {"id": "w3", "name": "轮换Ⅲ", "startTs": "1800000000", "endTs": "1900000000", "stars": 5,
         "dungeonGroups": [group("战争简史", plus=True, cruel=205), group("掩埋阵线", star=2),
                           group("尚未挑战", star=0, normal=0, hard=0)]},
    ]
    return {
        "seasons": [
            {"id": "past", "name": "谵妄赛季", "startTs": "1500000000", "endTs": "1600000000", "stars": 9,
             "allPlusTasks": True,
             "weeks": [{"id": "p1", "name": "谵妄轮换Ⅰ", "startTs": "1500000000", "endTs": "1600000000", "stars": 9,
                        "dungeonGroups": [group("裂地旧创", cruel=198)]}]},
            {"id": "cur", "name": "错视赛季", "startTs": "1700000000", "endTs": "1900000000", "stars": 5,
             "allPlusTasks": False, "weeks": weeks},
        ],
        "achieves": [{"name": f"荣誉{index}", "star": index % 4} for index in range(honors)],
    }


def walk(node):
    yield node
    for child in node.get("children", ()):
        yield from walk(child)


def texts(doc) -> list[str]:
    return [node.get("content", "") for node in walk(doc["root"]) if node.get("type") == "Text"]


def payload(raw=None):
    return parse_war_echoes(raw or fixture())


def overview(raw=None, art=None):
    data = payload(raw)
    season = data.current(NOW)
    return card.overview_document(IDENTITY, data, season, art or cc.ChallengeArt(), now_ts=NOW).to_dict()


def detail(name: str, tier: str, raw=None):
    data = payload(raw)
    season = data.current(NOW)
    week = card.current_week(season, NOW)
    war_group = next(item for item in week.groups if item.name == name)
    return card.detail_document(IDENTITY, season, week, war_group, war_group.dungeon(tier), cc.ChallengeArt(),
                                now_ts=NOW).to_dict()


def history(index: int, raw=None):
    data = payload(raw)
    seasons = [season for (season,) in data.history_pages()]
    return card.history_document(IDENTITY, seasons[index - 1], data.achievements, cc.ChallengeArt(), page=index,
                                 page_count=len(seasons), now_ts=NOW).to_dict()


class OverviewTests(unittest.TestCase):
    def test_rotation_cards_and_honours(self):
        content = texts(overview())
        for expected in ("战争回响 · 错视赛季", "轮换Ⅲ", "3 关卡组 · 共 3 期轮换", "战争简史", "残酷", "03", ":", "25",
                         "掩埋阵线", "困难", "尚未挑战", "未通关", "--:--", "暂无通关记录", "荣誉记录", "4 项",
                         "荣誉0", "更新时间 2026-11-21 12:00",
                         "数据来源 森空岛 · 个人挑战档案 · 当前轮换仅展示各组最高通关难度"):
            self.assertIn(expected, content)
        subtitle = next(item for item in content if item.startswith("轮换Ⅲ · "))
        self.assertEqual(subtitle, "轮换Ⅲ · 赛季进行中 · 全部追加目标 未全清 · 脱敏账号 · 国服 · UID ****1234")

    def test_only_the_highest_cleared_tier(self):
        raw = fixture()
        content = texts(overview(raw))
        # 掩埋阵线: 普通 01:01 and 困难 01:12 cleared, 残酷 not → only 困难 and its time.
        self.assertIn("12", content)
        self.assertNotIn("普通", content)
        week = payload(raw).current(NOW).weeks[-1]
        self.assertEqual(card.best_cleared(week.groups[1]).difficulty, "hard")
        self.assertEqual(card.best_cleared(week.groups[0]).difficulty, "cruel")
        # Nothing cleared: no tier is named (the old card claimed 残酷 with 「队伍未返回」).
        self.assertIsNone(card.best_cleared(week.groups[2]))

    def test_honours_wrap_in_rows_of_four(self):
        doc = json.dumps(overview(fixture(honors=6)), ensure_ascii=False)
        self.assertIn("6 项", doc)
        # The second row sits under a 1px rule and is lifted to 3 % white.
        self.assertIn("rgba(255,255,255,0.08)", doc)
        self.assertIn("rgba(255,255,255,0.03)", doc)
        empty = texts(overview(fixture(honors=0)))
        self.assertIn("暂无荣誉记录", empty)

    def test_war_colours(self):
        self.assertEqual(card.HARD, "#d6453a")
        self.assertEqual(card.TIER_BAR["cruel"], "#d6453a")
        self.assertEqual(card.ACCENT, "#2c63a8")
        self.assertEqual(card.HEAD_BLUE, "#3d7fd1")
        doc = json.dumps(overview(), ensure_ascii=False)
        self.assertIn("#3d7fd1", doc)
        self.assertNotIn("#d64035", doc)


class DetailTests(unittest.TestCase):
    def test_three_tiers_and_the_viewed_one(self):
        for tier in ("normal", "hard", "cruel"):
            with self.subTest(tier=tier):
                content = texts(detail("战争简史", tier))
                self.assertEqual(content.count("当前查看"), 1)
                for expected in ("本组三档记录", "普通", "困难", "残酷", "推荐 Lv.60", "推荐 Lv.75", "推荐 Lv.90",
                                 "关卡档案", "敌方情报", "0 个单位", "最高通关记录"):
                    self.assertIn(expected, content)
                subtitle = next(item for item in content if item.startswith("错视赛季 · "))
                self.assertIn("轮换Ⅲ · 第 01/03 组", subtitle)

    def test_header_reports_the_highest_cleared_tier(self):
        content = texts(detail("掩埋阵线", "cruel"))
        # 困难 cleared in 01:12 on 2027-01-15 (1800000000 in Asia/Shanghai is 2027-01-15).
        self.assertTrue(any(item.startswith("困难 · ") for item in content))
        self.assertIn("未通关", content)
        self.assertIn("暂无通关配队记录", content)
        nothing = texts(detail("尚未挑战", "normal"))
        self.assertIn("暂无通关记录", nothing)
        self.assertIn("--:--", nothing)

    def test_recommend_level_zero_is_hidden(self):
        raw = fixture()
        raw["seasons"][1]["weeks"][2]["dungeonGroups"][0]["normalDungeon"]["recommendLevel"] = 0
        content = texts(detail("战争简史", "normal", raw))
        self.assertNotIn("推荐 Lv.0", content)

    def test_rules_only_the_viewed_tier_has_take_its_colour(self):
        raw = fixture()
        tiers = raw["seasons"][1]["weeks"][2]["dungeonGroups"][0]
        tiers["normalDungeon"]["feature"] = " - 共同规则。"
        tiers["hardDungeon"]["feature"] = " - 共同规则。\n - 困难规则。"
        tiers["cruelDungeon"]["feature"] = " - 共同规则。\n - 残酷规则。"
        hard = json.dumps(detail("战争简史", "hard", raw), ensure_ascii=False)
        self.assertIn("困难独有", hard)
        self.assertIn("rgba(44,99,168,0.06)", hard)
        cruel = json.dumps(detail("战争简史", "cruel", raw), ensure_ascii=False)
        self.assertIn("残酷独有", cruel)
        self.assertIn("rgba(214,69,58,0.06)", cruel)


class HistoryTests(unittest.TestCase):
    def test_rotations_newest_first_with_the_current_tag(self):
        content = texts(history(2))
        names = [item for item in content if item in ("轮换Ⅰ", "轮换Ⅱ", "轮换Ⅲ")]
        self.assertEqual(names, ["轮换Ⅲ", "轮换Ⅱ", "轮换Ⅰ"])
        self.assertEqual(content.count("当期"), 1)
        self.assertIn("更新时间 2026-11-21 12:00 · 2 / 2", content)
        self.assertIn("数据来源 森空岛 · 个人挑战档案 · 各轮换仅展示每组最高通关难度", content)

    def test_past_season_has_no_current_tag_and_keeps_years(self):
        content = texts(history(1))
        self.assertNotIn("当期", content)
        period = next(item for item in content if item.endswith(" 星"))
        self.assertTrue(period.startswith("2017-"), period)

    def test_single_page_has_no_page_number(self):
        raw = fixture()
        raw["seasons"] = raw["seasons"][1:]
        self.assertIn("更新时间 2026-11-21 12:00", texts(history(1, raw)))


class AssetTests(unittest.TestCase):
    def test_only_the_highest_cleared_teams_are_fetched(self):
        raw = fixture()
        cruel_team = raw["seasons"][1]["weeks"][2]["dungeonGroups"][0]
        cruel_team["normalDungeon"]["bestRecord"]["chars"] = chars("normal-only")
        cruel_team["cruelDungeon"]["enemies"] = [{"name": "敌人", "imageUrl": f"{URL}/enemy.png"}]
        season = payload(raw).current(NOW)
        urls = card.history_urls((season,))
        self.assertIn(f"{URL}/a.png", urls)
        self.assertNotIn(f"{URL}/normal-only.png", urls)
        self.assertNotIn(f"{URL}/enemy.png", urls)
        self.assertNotIn(f"{URL}/enemy.png", card.overview_urls(season, now_ts=NOW))
        week = card.current_week(season, NOW)
        war_group = week.groups[0]
        self.assertIn(f"{URL}/enemy.png", card.detail_urls(war_group, war_group.cruel))
        self.assertIn(f"{URL}/normal-only.png", card.detail_urls(war_group, war_group.cruel))

    def test_star_marks_are_deframed_and_baked_as_one_row(self):
        node = cc.star_marks(2, lit=card.STAR_LIT, empty=card.STAR_EMPTY).to_dict()
        # Three 28px stars 2px into each other: a 72-wide row, the image overhanging it by 2 on each side.
        self.assertEqual((node["style"]["width"], node["style"]["height"]), (72, 28))
        image = node["children"][0]["children"][0]
        self.assertEqual(image["style"]["width"], 76)
        from PIL import Image

        art = cc._star_art("empty")
        with Image.open(cc.WAR_STAR_DIR / "empty.png") as source:
            raw = source.convert("RGBA")
        # The black plate is gone: wherever the source is pure black, the mark is transparent.
        black = [(x, y) for x in range(raw.width) for y in range(raw.height) if raw.getpixel((x, y))[:3] == (0, 0, 0)]
        self.assertTrue(black)
        self.assertTrue(all(art.getpixel(point)[3] == 0 for point in black[:50]))
        with mock.patch.object(cc, "WAR_STAR_DIR", cc.WAR_STAR_DIR / "missing"):
            cc._star_art.cache_clear()
            cc._star_row.cache_clear()
            try:
                self.assertIsNone(cc.star_marks(2, lit=card.STAR_LIT, empty=card.STAR_EMPTY))
            finally:
                cc._star_art.cache_clear()
                cc._star_row.cache_clear()

    def test_rating_badge_and_its_fallback(self):
        season = payload().current(NOW)
        self.assertEqual(challenge_text._war_rating_key(season), "b")
        badge = card.rating_badge(season).to_dict()
        self.assertEqual(badge["style"]["height"], 78)
        with mock.patch.object(card, "RATING_DIR", card.RATING_DIR / "missing"):
            card._rating_art.cache_clear()
            try:
                fallback = json.dumps(card.rating_badge(season).to_dict(), ensure_ascii=False)
            finally:
                card._rating_art.cache_clear()
        self.assertIn("5/9 星", fallback)


class EmptyReceiptTests(unittest.TestCase):
    def test_receipt_per_mode(self):
        war = cc.empty_document(IDENTITY, "战争回响", query="暂无历史赛季").to_dict()
        content = texts(war)
        for expected in ("战争回响 · 查询回执", "没有可展示的记录", "暂无历史赛季", cc.EMPTY_LEAD, "01", "02", "下一步",
                         cc.NEXT_STEP_HINT, *cc.EMPTY_REASONS, "无记录", "脱敏账号 · 国服 · UID ****1234"):
            self.assertIn(expected, content)
        self.assertIn("#3d7fd1", json.dumps(war))
        monument = json.dumps(cc.empty_document(IDENTITY, "影拓丰碑").to_dict(), ensure_ascii=False)
        self.assertIn("影拓丰碑 · 查询回执", monument)
        self.assertIn("#ffb300", monument)


class WiringTests(unittest.TestCase):
    def test_handler_uses_the_afterglow_cards(self):
        self.assertIs(handlers.draw_war_overview, card.draw_war_overview)
        self.assertIs(handlers.draw_war_detail, card.draw_war_detail)
        self.assertIs(handlers.draw_war_history, card.draw_war_history)
        self.assertIs(handlers.draw_war_history_pages, card.draw_war_history_pages)
        self.assertIs(handlers.draw_challenge_empty, cc.draw_challenge_empty)

    def test_no_browser_left_in_the_challenge_package(self):
        source = Path(challenge_text.__file__).read_text(encoding="utf-8")
        for gone in ("screenshot", "_render_challenge", "<html", "_css(", "playwright"):
            self.assertNotIn(gone, source)

    def test_cards_render_through_the_shell(self):
        data = payload()
        season = data.current()
        week = card.current_week(season, None)
        async def fake_render(document, *, width, padding, label):
            return {"war-overview": b"o", "war-detail": b"d"}.get(label, label.encode())

        render = mock.AsyncMock(side_effect=fake_render)
        load = mock.AsyncMock(return_value=cc.ChallengeArt())
        with mock.patch.object(cc, "load_art", load), mock.patch.object(card.ef, "render", render):
            self.assertEqual(asyncio.run(card.draw_war_overview(IDENTITY, data)), b"o")
            self.assertEqual(asyncio.run(card.draw_war_detail(IDENTITY, season, week, week.groups[0],
                                                              week.groups[0].cruel)), b"d")
            self.assertEqual(asyncio.run(card.draw_war_history(IDENTITY, season, page=1, page_count=2,
                                                               achievements=data.achievements)), b"war-history-1")
            self.assertEqual(asyncio.run(card.draw_war_history_pages(IDENTITY, data.seasons,
                                                                     achievements=data.achievements)),
                             (b"war-history-1", b"war-history-2"))
        self.assertEqual({call.kwargs["width"] for call in render.await_args_list}, {1280})
        # The batch fetches the art of every page once.
        self.assertEqual(load.await_count, 4)

    def test_empty_states_use_the_receipt(self):
        empty = parse_war_echoes({"seasons": [{"name": "空赛季", "weeks": [{"name": "空轮换", "dungeonGroups": [
            {"name": "空关卡", "normalDungeon": {"name": "N", "isPass": False}}]}]}]})
        receipt = mock.AsyncMock(return_value=b"empty")
        with mock.patch.object(card, "draw_challenge_empty", receipt):
            self.assertEqual(asyncio.run(card.draw_war_overview(IDENTITY, empty)), b"empty")
            self.assertEqual(asyncio.run(card.draw_war_history(IDENTITY, empty.seasons[0], page=1, page_count=1)),
                             b"empty")
            self.assertEqual(asyncio.run(card.draw_war_history_pages(IDENTITY, empty.seasons)), (b"empty",))
        self.assertEqual(receipt.await_count, 3)

    def test_receipt_renders_at_1280(self):
        render = mock.AsyncMock(return_value=b"r")
        with mock.patch.object(cc.ef, "render", render):
            self.assertEqual(asyncio.run(cc.draw_challenge_empty(IDENTITY, "战争回响", query="暂无个人挑战记录")), b"r")
        self.assertEqual(render.await_args.kwargs["width"], 1280)


if __name__ == "__main__":
    unittest.main()
