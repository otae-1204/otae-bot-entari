"""基建卡（Afterglow）：文档内容、地区色条、满仓 / 待采样 / 心情三档、空数据、图片处理与调用方接线。"""

from __future__ import annotations

import asyncio
import base64
import io
import json
import unittest
from unittest import mock

from plugins.endfield.account.base import models
from plugins.endfield.rendering import account_base as card

AVATAR = "https://assets.invalid/avatar.png"
OFFICER = "https://assets.invalid/officer.png"


def png_bytes(size=(40, 40), color=(200, 30, 30, 255)) -> bytes:
    from PIL import Image

    buffer = io.BytesIO()
    Image.new("RGBA", size, color).save(buffer, format="PNG")
    return buffer.getvalue()


def settlement(name="枢纽区援建点", current=8_400, cap=12_000, rate=620.0, confidence="high", **overrides):
    values = {
        "settlement_id": name, "name": name, "level": 5, "current_money": current, "money_max": cap,
        "officer_name": "佩丽卡", "officer_avatar_url": OFFICER,
        "rate": models.SettlementRate(rate, "sampled", confidence, 6, 3600) if rate else models.SettlementRate(),
    }
    values.update(overrides)
    return models.SettlementView(**values)


def operator(name="佩丽卡", mood=92.0, effect="回复 +12%", **overrides):
    values = {
        "char_id": "chr_0004_pelica", "name": name, "avatar_url": AVATAR, "mood_percent": mood,
        "skills": (models.MoodSkillView("温柔中枢·γ", "", "", effect),), "drain_percent_per_hour": 7.2,
        "recovery_percent_per_hour": 13.44,
    }
    values.update(overrides)
    return models.MoodOperatorView(**values)


def view(**overrides) -> models.AccountBaseView:
    values = {
        "nickname": "测试管理员", "uid": "****1234", "server_name": "国服", "saved_at": "2026-07-20 09:00",
        "regions": (
            models.SettlementRegionView("四号谷地", "domain_1", (
                settlement(),
                settlement("谷地通道补给站", 10_000, 10_000, 540.0),
                settlement("源石研究园", 2_150, 8_000, None),
            )),
            models.SettlementRegionView("武陵", "domain_2", (settlement("武陵城驿站", 960, 6_000, 300.0, "low"),)),
        ),
        "rooms": (
            models.SpaceshipRoomView(0, "总控中枢", 5, (operator(), operator("别礼", 64.0, "回复 +8%"))),
            models.SpaceshipRoomView(5, "会客室", 2, ()),
            models.SpaceshipRoomView(1, "制造舱 I", 3, (operator("洛茜", 22.5, ""),)),
        ),
    }
    values.update(overrides)
    return models.AccountBaseView(**values)


def walk(node):
    yield node
    for child in node.get("children", ()):
        yield from walk(child)


def document(data=None, art=None) -> dict:
    return card.account_base_document(data or view(), art).to_dict()


def texts(doc) -> list[str]:
    return [node["content"] for node in walk(doc["root"]) if node.get("type") == "Text"]


def text_node(doc, content: str) -> dict:
    return next(node for node in walk(doc["root"]) if node.get("type") == "Text" and node.get("content") == content)


def stack_with_text(doc, content: str) -> dict:
    for node in walk(doc["root"]):
        if any(child.get("type") == "Text" and child.get("content") == content for child in node.get("children", ())):
            return node
    raise AssertionError(content)


class AccountBaseDocumentTests(unittest.TestCase):
    def test_header_sections_and_footer(self):
        content = texts(document())
        for expected in ("ENDFIELD / SKLAND", "基建与帝江号", "测试管理员 · 国服 · UID ****1234", "4 个据点 · 3 个舱室",
                         "据点存票", "增长速率基于历史快照", "四号谷地", "3 个据点", "武陵", "1 个据点", "枢纽区援建点",
                         "Lv.5", "实测 · 高可信", "实测 · 低可信", "待采样", "当前存票", "8,400", "/ 12,000", "70%",
                         "增长速度", "+620", "/ 小时", "预计满仓", "约 5 小时 48 分", "已满仓", "等待采样",
                         "帝江号心情", "连续工作/休息理论值", "总控中枢", "2 人进驻", "会客室", "空闲", "暂无进驻干员",
                         "佩丽卡", "温柔中枢·γ（回复 +12%）", "心情", "92%", "数据来源 森空岛",
                         "数据更新 2026-07-20 09:00"):
            self.assertIn(expected, content)
        # The old card's legend and long footer notes are gone (spec §1).
        self.assertFalse(any("历史快照有效增量" in text or "ⓘ" in text for text in content))

    def test_wide_header_scales_and_carries_the_watermark(self):
        header = document()["root"]["children"][0]
        self.assertEqual(header["style"]["border"]["bottom"], {"width": 9.0, "color": "accent"})
        self.assertTrue(header["background"][0]["src"].startswith("data:image/png"))

    def test_region_bars_mix_the_region_colour_like_the_design(self):
        regions = view().regions
        self.assertEqual(card.region_color(regions[0]), "#8cb847")  # 四号谷地 #c1ff55
        self.assertEqual(card.region_color(regions[1]), "#51b8ba")  # 武陵 #6bffff
        unknown = models.SettlementRegionView("新地区", "domain_9", ())
        self.assertEqual(card.region_color(unknown), "#848b91")  # fallback #b6bdc2 (theme neutral)

    def test_region_fallback_is_the_theme_neutral_not_the_accent(self):
        from otae_bot.hypergryph.card_shell import CARD_THEME_PATH
        from plugins.endfield.account.regions import REGION_FALLBACK_COLOR

        colors = json.loads(CARD_THEME_PATH.read_text(encoding="utf-8"))["tokens"]["colors"]
        self.assertEqual(REGION_FALLBACK_COLOR, colors["neutral"])
        self.assertNotEqual(REGION_FALLBACK_COLOR, colors["accent"])

    def test_full_pending_and_mood_states_are_coloured(self):
        doc = document()
        self.assertEqual(text_node(doc, "100%")["style"]["color"], card.INFO)
        self.assertEqual(text_node(doc, "已满仓")["style"]["color"], card.AMBER)
        self.assertEqual(text_node(doc, "等待采样")["style"]["color"], "text3")
        self.assertEqual(text_node(doc, "92%")["style"]["color"], "text")
        self.assertEqual(text_node(doc, "64%")["style"]["color"], card.AMBER)
        self.assertEqual(text_node(doc, "22%")["style"]["color"], "bad")
        self.assertEqual(stack_with_text(doc, "实测 · 高可信")["style"]["background"], "rgba(44,99,168,0.11)")
        self.assertEqual(stack_with_text(doc, "待采样")["style"]["background"], "block2")

    def test_mood_thresholds(self):
        self.assertEqual([card.mood_state(value) for value in (0, 34.9, 35, 64.9, 65, 100)],
                         ["critical", "critical", "warning", "warning", "normal", "normal"])

    def test_text_helpers(self):
        self.assertEqual(card.duration(5.8), "约 5 小时 48 分")
        self.assertEqual(card.duration(30), "约 1 天 6 小时")
        self.assertEqual(card.duration(0.25), "约 15 分钟")
        self.assertEqual(card.hours(None), "--")
        self.assertEqual(card.hours(12.6), "13 小时")
        self.assertEqual(card.hours(0.6), "0.6 小时")
        no_skill = operator(skills=())
        self.assertEqual(card.skill_line(no_skill), "无心情技能")
        two = operator(skills=(models.MoodSkillView("甲", "", "", "消耗 -18%"), models.MoodSkillView("乙"),
                               models.MoodSkillView("丙", "", "", "回复 +8%")))
        self.assertEqual(card.skill_line(two), "甲（消耗 -18%） · 丙（回复 +8%）")

    def test_rooms_pair_into_two_columns(self):
        doc = document()
        grid_rows = [node for node in walk(doc["root"]) if node.get("direction") == "row"
                     and node.get("style", {}).get("gap") == card.ROOM_GAP and node.get("style", {}).get("align") == "stretch"]
        self.assertEqual(len(grid_rows), 2)  # three rooms: a pair, then one beside an empty cell
        self.assertEqual([len(row["children"]) for row in grid_rows], [2, 2])

    def test_empty_snapshot(self):
        content = texts(document(view(regions=(), rooms=())))
        self.assertIn("森空岛快照中暂无据点数据", content)
        self.assertIn("森空岛快照中暂无帝江号舱室数据", content)
        self.assertIn("0 个据点 · 0 个舱室", content)

    def test_missing_optional_data(self):
        content = texts(document(view(server_name="", saved_at="", uid="")))
        self.assertIn("测试管理员 · UID --", content)
        self.assertIn("数据更新 --", content)
        level0 = view(regions=(models.SettlementRegionView("武陵", "domain_2", (settlement(level=0),)),))
        self.assertIn("Lv.--", texts(document(level0)))

    def test_no_remote_urls_or_local_paths(self):
        dumped = json.dumps(document(), ensure_ascii=False)
        self.assertNotIn("file:", dumped)
        self.assertNotIn("https://assets.invalid", dumped)


class AccountBaseArtTests(unittest.TestCase):
    def test_image_urls_are_the_avatars_once(self):
        self.assertEqual(card.image_urls(view()), [OFFICER, AVATAR])

    def test_prepare_art_inlines_at_display_size(self):
        from PIL import Image

        art = card.prepare_art(view(), {OFFICER: png_bytes((300, 200)), AVATAR: png_bytes((200, 200))})
        sizes = [Image.open(io.BytesIO(base64.b64decode(art.avatars[url].split(",", 1)[1]))).size
                 for url in (OFFICER, AVATAR)]
        self.assertEqual(sizes, [(144, 144), (144, 144)])
        images = [node for node in walk(document(art=art)["root"]) if node.get("type") == "Image"]
        self.assertEqual(len(images), 4 + 3)  # four settlements, three operators

    def test_unreadable_or_missing_images_fall_back(self):
        art = card.prepare_art(view(), {OFFICER: b"not an image", AVATAR: b"\x89PNG\r\n\x1a\nbroken"})
        self.assertEqual(art.avatars, {})
        doc = document(art=art)
        self.assertEqual([node for node in walk(doc["root"]) if node.get("type") == "Image"], [])
        self.assertEqual(texts(doc).count("暂无头像"), 4 + 3)


class AccountBaseWiringTests(unittest.TestCase):

    def test_one_image_through_the_shell(self):
        render = mock.AsyncMock(return_value=b"png")
        with mock.patch.object(card, "load_art", mock.AsyncMock(return_value=card.BaseArt())), \
                mock.patch.object(card.ef, "render", render):
            png = asyncio.run(card.draw_account_base_card(view()))
        self.assertEqual(png, b"png")
        self.assertEqual(render.await_args.kwargs["label"], "account-base")
        self.assertEqual(render.await_args.kwargs["width"], 1600)


if __name__ == "__main__":
    unittest.main()
