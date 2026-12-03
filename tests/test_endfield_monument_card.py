"""影拓丰碑卡（Afterglow）：总览（对照表、通关进度、历届主题、行高拉伸）、单关详情（双档卡、最高记录、机制差异、
敌方情报）、历史（分页页脚、当期标签）、格子状态、烘焙素材与调用方接线。"""

from __future__ import annotations

import asyncio
import base64
import io
import json
import unittest
from unittest import mock

from plugins.endfield.account.challenge import handlers
from plugins.endfield.account.challenge.draw import ChallengeIdentity, parse_monument
from plugins.endfield.rendering import challenge_common as cc
from plugins.endfield.rendering import monument as card

IDENTITY = ChallengeIdentity("脱敏账号", "国服", "****1234", updated_at="2026-11-21 10:20")
URL = "https://assets.invalid"


def png_bytes(size=(60, 60), color=(200, 30, 30, 255)) -> bytes:
    from PIL import Image

    buffer = io.BytesIO()
    Image.new("RGBA", size, color).save(buffer, format="PNG")
    return buffer.getvalue()


def chars(*names, potential=5):
    return [{"charId": name, "avatarUrl": f"{URL}/{name}.png", "potentialLevel": potential} for name in names]


def stage(name, normal: dict, hard: dict) -> dict:
    return {"normalDungeon": {"id": f"{name}-n", "name": name, "recommendLevel": 60, **normal},
            "hardDungeon": {"id": f"{name}-h", "name": f"{name}·苦难", "recommendLevel": 90, **hard}}


def fixture(stages: list[dict] | None = None, *, history: int = 1) -> dict:
    """The current theme (record on 普通 only, as tests/test_endfield_challenge.py) and ``history`` older themes."""
    stages = stages or [stage("清波访客",
                              {"isPass": True, "bestRecord": {"chars": chars("a", "b", "c", "d"), "ts": "1800000000",
                                                              "passTs": "65"},
                               "desc": "第一句。\n第二句。",
                               "feature": " - 敌人周期性获得护盾。\n<@ba.info> - 敌人属性提升。</>",
                               "enemies": [{"name": "幽林之怒", "level": 90, "imageUrl": f"{URL}/enemy.png",
                                            "ability": "幽林之怒会在地面留下藤蔓。之后的句子不会出现。"}]},
                              {"isPass": False, "feature": " - 敌人周期性获得护盾。\n - 苦难独有的规则。"})]
    groups = [{"id": "active", "name": "当前主题", "pic": f"{URL}/poster.png", "isInActivity": True,
               "activityStartTs": "1700000000", "activityEndTs": "1900000000",
               "achieve": {"level": 2, "isPlated": True, "achievementData": {
                   "initIcon": f"{URL}/medal.png", "platedIcon": f"{URL}/medal_plated.png"}},
               "dungeonGroups": stages}]
    for index in range(history):
        groups.append({"id": f"old{index}", "name": f"旧主题{index}", "isInActivity": False,
                       "activityStartTs": str(1600000000 - index * 4000000),
                       "activityEndTs": str(1603000000 - index * 4000000),
                       "dungeonGroups": [stage(f"旧关{index}", {"isPass": True}, {"isPass": True})]})
    return {"indieHardGroups": groups}


def walk(node):
    yield node
    for child in node.get("children", ()):
        yield from walk(child)


def texts(doc) -> list[str]:
    out = []
    for node in walk(doc["root"]):
        if node.get("type") == "Text":
            out.append(node.get("content") or "".join(
                span if isinstance(span, str) else span.get("text", "") for span in node.get("spans", ())))
    return out


def images(doc) -> list[str]:
    return [node["src"] for node in walk(doc["root"]) if node.get("type") == "Image"]


def overview(raw=None, art=None):
    payload = parse_monument(raw or fixture())
    return card.overview_document(IDENTITY, payload, payload.current(), art or cc.ChallengeArt()).to_dict()


class OverviewTests(unittest.TestCase):
    def test_table_progress_and_history_cards(self):
        content = texts(overview(fixture(history=3)))
        for expected in ("影拓丰碑 · 当前主题", "关卡记录", "1 关 · 2 档", "#", "关卡", "普通", "苦难", "01", "清波访客",
                         "推荐等级 90", "01:05", "未通关", "通关进度", "1", "/ 2", "50%", "最快 01:05 · 合计 01:05",
                         "暂无记录", "历届主题", "4 期", "当期", "2/2", "数据来源 森空岛 · 个人挑战档案",
                         "更新时间 2026-11-21 10:20"):
            self.assertIn(expected, content)
        # Only the current theme carries the tag; the others show both tiers' total.
        self.assertEqual(content.count("当期"), 1)
        self.assertEqual(content.count("2/2"), 3)
        subtitle = next(item for item in content if item.startswith("常驻挑战 · "))
        self.assertIn("活动中 · 脱敏账号 · 国服 · UID ****1234", subtitle)

    def test_no_time_is_dashes_kerned_like_the_design(self):
        content = texts(overview())
        self.assertGreaterEqual(content.count("--"), 2)
        self.assertIn(":", content)

    def test_cell_reasons(self):
        raw = fixture([
            stage("缺员", {"isPass": True, "bestRecord": {"chars": chars("a", "b"), "passTs": "70"}},
                  {"isPass": True, "bestRecord": {"chars": [], "ts": "1800000000", "passTs": "90"}}),
            stage("无记录", {"isPass": True}, {"isPass": False}),
        ])
        content = texts(overview(raw))
        for expected in ("01:10", "01:30", "队伍未返回", "无记录返回", "未通关"):
            self.assertIn(expected, content)

    def test_rows_share_the_rail_height_only_when_the_rail_is_taller(self):
        four = fixture([stage(f"关{index}", {"isPass": True}, {"isPass": False}) for index in range(4)])
        six = fixture([stage(f"关{index}", {"isPass": True}, {"isPass": False}) for index in range(6)])
        self.assertIn('"minHeight": 103', json.dumps(overview(four)))
        self.assertNotIn('"minHeight": 103', json.dumps(overview(six)))

    def test_medal_and_poster_are_baked_inline(self):
        art = cc.ChallengeArt({f"{URL}/poster.png": png_bytes((96, 120)), f"{URL}/medal_plated.png": png_bytes(),
                               f"{URL}/a.png": png_bytes()})
        doc = overview(art=art)
        sources = images(doc)
        self.assertTrue(sources and all(src.startswith("data:image/") for src in sources))
        self.assertNotIn(URL, json.dumps(doc))
        self.assertNotIn("file:", json.dumps(doc))
        # The plated medal (the plain one is not fetched), the poster and the team.
        payload = parse_monument(fixture())
        urls = card.overview_urls(payload, payload.current())
        self.assertIn(f"{URL}/medal_plated.png", urls)
        self.assertNotIn(f"{URL}/medal.png", urls)
        self.assertIn(f"{URL}/poster.png", urls)

    def test_missing_art(self):
        content = texts(overview())
        self.assertIn("主题图未返回", content)


class DetailTests(unittest.TestCase):
    def document(self, tier: int, raw=None):
        group = parse_monument(raw or fixture()).current()
        dungeon = group.stages[0][tier]
        return card.detail_document(IDENTITY, group, dungeon, cc.ChallengeArt()).to_dict()

    def test_both_tiers_and_the_viewed_one(self):
        content = texts(self.document(0))
        for expected in ("影拓丰碑 · 清波访客", "本关双档记录", "主题进度 1/2", "推荐 Lv.60", "推荐 Lv.90", "01:05",
                         "未通关", "暂无记录", "暂无通关配队记录", "活动中", "最高通关记录", "关卡档案",
                         "普通模式", "关卡描述", "第一句。 第二句。", "机制特性", "敌人周期性获得护盾", "敌人属性提升",
                         "敌方情报", "1 个单位", "幽林之怒", "Lv.90", "幽林之怒会在地面留下藤蔓。"):
            self.assertIn(expected, content)
        self.assertEqual(content.count("当前查看"), 1)
        self.assertTrue(any(item.startswith("周期 ") for item in content))
        subtitle = next(item for item in content if item.startswith("当前主题 · "))
        self.assertIn("第 01/01 关 · 普通难度", subtitle)
        self.assertNotIn("之后的句子不会出现", "".join(content))

    def test_best_record_and_rules_of_the_viewed_tier(self):
        content = texts(self.document(1))
        self.assertIn("苦难模式", content)
        self.assertIn("苦难独有", content)
        self.assertIn("苦难独有的规则", content)
        # The header answers the best cleared tier, not the viewed one.
        self.assertIn("01:05", content)
        self.assertTrue(any(item.startswith("普通 · ") for item in content))

    def test_nothing_known(self):
        raw = fixture([stage("空关", {"isPass": False}, {"isPass": False})])
        content = texts(self.document(1, raw))
        for expected in ("--", "尚无通关记录", "暂无公开描述", "暂无公开机制说明", "暂无敌方情报", "0 个单位"):
            self.assertIn(expected, content)

    def test_enemy_columns(self):
        self.assertEqual([cc.enemy_columns(count) for count in range(1, 7)], [1, 2, 3, 2, 3, 3])


class HistoryTests(unittest.TestCase):
    def test_a_stage_without_recommended_level_still_draws(self):
        raw = {"indieHardGroups": [{"id": "g", "name": "深林呓语", "isInActivity": True, "dungeonGroups": [
            {"normalDungeon": {"id": "n", "name": "关", "isPass": True},
             "hardDungeon": {"id": "h", "name": "关·苦难", "isPass": False}}]}]}
        payload = parse_monument(raw)
        page = texts(card.history_document(IDENTITY, payload.groups, cc.ChallengeArt(), page=1, page_count=1).to_dict())
        self.assertIn("关", page)
        self.assertFalse(any(item.startswith("推荐") for item in page))

    def test_page_number_in_the_footer(self):
        payload = parse_monument(fixture(history=3))
        pages = payload.history_pages()
        self.assertEqual(len(pages), 2)
        first = texts(card.history_document(IDENTITY, pages[0], cc.ChallengeArt(), page=1, page_count=2).to_dict())
        self.assertIn("更新时间 2026-11-21 10:20 · 1 / 2", first)
        self.assertIn("影拓丰碑 · 历史", first)
        self.assertTrue(any(item.endswith("本页 2 个主题") for item in first))
        self.assertEqual(first.count("当期"), 1)
        self.assertIn("1", first)
        self.assertIn("/2", first)
        single = texts(card.history_document(IDENTITY, pages[0], cc.ChallengeArt(), page=1, page_count=1).to_dict())
        self.assertIn("更新时间 2026-11-21 10:20", single)

    def test_dates_under_the_durations(self):
        payload = parse_monument(fixture())
        content = texts(card.history_document(IDENTITY, payload.groups[:1], cc.ChallengeArt(), page=1,
                                              page_count=1).to_dict())
        self.assertIn(cc.day(1800000000), content)
        self.assertIn("推荐 Lv.90", content)

    def test_records(self):
        payload = parse_monument(fixture())
        self.assertTrue(card.history_has_records(payload.groups[:1]))
        empty = parse_monument(fixture([stage("空关", {"isPass": False}, {"isPass": False})], history=0))
        self.assertFalse(card.history_has_records(empty.groups))


class ArtTests(unittest.TestCase):
    def test_avatar_is_baked_at_display_size(self):
        from PIL import Image

        art = cc.ChallengeArt({f"{URL}/a.png": png_bytes((200, 200))})
        src = cc.avatar_src(art, f"{URL}/a.png", size=74, radius=10, pip=24, potential=5)
        self.assertTrue(src.startswith("data:image/webp;base64,"))
        image = Image.open(io.BytesIO(base64.b64decode(src.split(",", 1)[1])))
        self.assertEqual(image.size, (148, 148))
        # Rounded corners are transparent; the middle is the avatar.
        rgba = image.convert("RGBA")
        self.assertLess(rgba.getpixel((0, 0))[3], 40)
        self.assertGreater(rgba.getpixel((74, 40))[0], 150)

    def test_missing_or_broken_avatar_is_an_empty_frame(self):
        art = cc.ChallengeArt({f"{URL}/bad.png": b"not an image"})
        self.assertEqual(cc.avatar_src(art, f"{URL}/bad.png", size=74, radius=10, pip=24, potential=3),
                         cc.avatar_src(art, "", size=74, radius=10, pip=24, potential=None))


class WiringTests(unittest.TestCase):
    def test_handler_uses_the_afterglow_cards(self):
        self.assertIs(handlers.draw_monument_overview, card.draw_monument_overview)
        self.assertIs(handlers.draw_monument_detail, card.draw_monument_detail)
        self.assertIs(handlers.draw_monument_history, card.draw_monument_history)
        self.assertIs(handlers.draw_monument_history_pages, card.draw_monument_history_pages)

    def test_cards_render_through_the_shell(self):
        payload = parse_monument(fixture(history=3))
        group = payload.current()
        render = mock.AsyncMock(side_effect=[b"o", b"d", b"h", b"p1", b"p2"])
        load = mock.AsyncMock(return_value=cc.ChallengeArt())
        with mock.patch.object(cc, "load_art", load), mock.patch.object(card.ef, "render", render):
            self.assertEqual(asyncio.run(card.draw_monument_overview(IDENTITY, payload)), b"o")
            self.assertEqual(asyncio.run(card.draw_monument_detail(IDENTITY, group, group.stages[0][1])), b"d")
            pages = payload.history_pages()
            self.assertEqual(asyncio.run(card.draw_monument_history(IDENTITY, pages[0], page=1, page_count=2)), b"h")
            self.assertEqual(asyncio.run(card.draw_monument_history_pages(IDENTITY, pages)), (b"p1", b"p2"))
        self.assertEqual([call.kwargs["width"] for call in render.await_args_list], [1600, 1280, 1280, 1280, 1280])
        # The batch fetches the art of every page once.
        self.assertEqual(load.await_count, 4)

    def test_empty_states_keep_the_shared_receipt(self):
        empty = parse_monument(fixture([stage("空关", {"isPass": False}, {"isPass": False})], history=0))
        receipt = mock.AsyncMock(return_value=b"empty")
        with mock.patch.object(card, "draw_challenge_empty", receipt):
            self.assertEqual(asyncio.run(card.draw_monument_overview(IDENTITY, empty)), b"empty")
            self.assertEqual(asyncio.run(card.draw_monument_history(IDENTITY, empty.groups, page=1, page_count=1)),
                             b"empty")
        self.assertEqual(receipt.await_count, 2)


if __name__ == "__main__":
    unittest.main()
