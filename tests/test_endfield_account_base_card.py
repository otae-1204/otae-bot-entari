"""基建卡（Afterglow）：文档内容、地区色条、满仓 / 待采样 / 心情三档、空数据、图片处理与调用方接线。"""

from __future__ import annotations

import io
import json
import unittest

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


    def test_mood_thresholds(self):
        self.assertEqual([card.mood_state(value) for value in (0, 34.9, 35, 64.9, 65, 100)],
                         ["critical", "critical", "warning", "warning", "normal", "normal"])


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


    def test_unreadable_or_missing_images_fall_back(self):
        art = card.prepare_art(view(), {OFFICER: b"not an image", AVATAR: b"\x89PNG\r\n\x1a\nbroken"})
        self.assertEqual(art.avatars, {})
        doc = document(art=art)
        self.assertEqual([node for node in walk(doc["root"]) if node.get("type") == "Image"], [])
        self.assertEqual(texts(doc).count("暂无头像"), 4 + 3)


if __name__ == "__main__":
    unittest.main()
