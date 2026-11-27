"""养成统计卡（Afterglow）：两页的文档内容、分段条、星级标签、缺数据与空档案、图片处理与调用方接线。"""

from __future__ import annotations

import asyncio
import io
import json
import re
import unittest
from unittest import mock

from plugins.endfield.account import handlers as account_handlers
from plugins.endfield.account.investment import models
from plugins.endfield.rendering import investment as card

PORTRAIT = "https://assets.invalid/portrait.png"
ICON = "https://assets.invalid/icon.png"


def png_bytes(size=(40, 40), color=(200, 30, 30, 255)) -> bytes:
    from PIL import Image

    buffer = io.BytesIO()
    Image.new("RGBA", size, color).save(buffer, format="PNG")
    return buffer.getvalue()


def contribution(name="测试干员", **overrides) -> models.InvestmentContributionView:
    values = {"operator_id": "chr_test", "name": name, "portrait_url": PORTRAIT, "rarity": 6,
              "body_stamina": 2840.0, "skill_stamina": 3360.0, "weapon_stamina": 1980.0}
    values.update(overrides)
    return models.InvestmentContributionView(**values)


def view(**overrides) -> models.AccountInvestmentView:
    values = {
        "nickname": "测试管理员", "uid": "****1234", "server_name": "国服", "saved_at": "2026-07-20 09:00",
        "source_revision": "v20261112", "operator_count": 21, "equipped_weapon_count": 18,
        "character_exp": 4_826_300, "weapon_exp": 2_174_900, "gold": 3_412_850, "stamina": 43_420.5,
        "categories": (
            models.InvestmentCategoryView("character_level", "干员升级", 17_140.0),
            models.InvestmentCategoryView("character_growth", "干员突破 / 成长节点", 17_100.5, "精英化"),
            models.InvestmentCategoryView("skills", "技能升级", 9_160.0),
            models.InvestmentCategoryView("weapon_level", "武器升级", 420.0),
            models.InvestmentCategoryView("weapon_breakthrough", "武器突破", 0.0),
        ),
        "resources": (
            models.InvestmentResourceView("item_a", "超距辉映管", 18, ICON, 40 / 3),
            models.InvestmentResourceView("item_b", "三相纳米片", 12, ICON, None),
        ),
        "contributions": (contribution(missing=("测试干员：武器突破",)),),
        "covered_components": 118, "expected_components": 121,
        "missing": ("测试干员：武器突破", "狼卫：技能专精"),
    }
    values.update(overrides)
    return models.AccountInvestmentView(**values)


def walk(node):
    yield node
    for child in node.get("children", ()):
        yield from walk(child)


def summary(data=None) -> dict:
    return card.summary_document(data or view()).to_dict()


def detail(data=None, art=None) -> dict:
    return card.detail_document(data or view(), art).to_dict()


def texts(doc) -> list[str]:
    return [node["content"] for node in walk(doc["root"]) if node.get("type") == "Text"]


def stack_with_text(doc, content: str) -> dict:
    for node in walk(doc["root"]):
        if any(child.get("type") == "Text" and child.get("content") == content for child in node.get("children", ())):
            return node
    raise AssertionError(content)


class InvestmentSummaryTests(unittest.TestCase):
    def test_header_stats_categories_status_and_footer(self):
        content = texts(summary())
        for expected in ("ENDFIELD / SKLAND", "账号养成统计", "测试管理员 · UID ****1234 · 国服 · 数据更新 2026-07-20 09:00",
                         "21 位干员 · 18 把已装备武器", "投入总览", "已知投入至少", "折金票", "3,412,850", "干员经验",
                         "4,826,300", "武器经验", "2,174,900", "可折算理智", "43,420.5", "理智", "统计对象", "21 / 18",
                         "数据覆盖", "118 / 121", "项", "静态成本表映射", "五类投入", "占总折算理智比例", "干员升级",
                         "39.1%", "17,140.0", "可折算理智", "精英化", "0.0%",
                         "未计入完整成本：测试干员：武器突破、狼卫：技能专精",
                         "数据来源 森空岛 · AKEData v20261112", "1 / 2"):
            self.assertIn(expected, content)
        # The old card's prose note and duplicate footer are gone.
        self.assertFalse(any("口径说明" in text or "未装备武器不计" in text for text in content))

    def test_wide_header_scales_and_carries_the_watermark(self):
        header = summary()["root"]["children"][0]
        self.assertEqual(header["style"]["border"]["bottom"], {"width": 9.0, "color": "accent"})
        self.assertTrue(header["background"][0]["src"].startswith("data:image/png"))

    def test_stack_bar_shares_like_flexbox(self):
        svg = card.stack_bar_svg([0.391, 0.39, 0.209, 0.0096, 0.0], 1484)
        widths = [float(value) for value in re.findall(r'<rect x="[\d.]+" width="([\d.]+)"', svg)]
        self.assertEqual(len(widths), 4)  # zero shares draw no segment
        self.assertAlmostEqual(sum(widths) + 3 * 3, 1484, places=2)
        self.assertGreaterEqual(min(widths), 8)
        tiny = card.stack_bar_svg([0.999, 0.001], 1000)
        self.assertIn('width="8.000"', tiny)  # min-width 8 wins, the rest shares what is left
        self.assertIn("#e3e8eb", card.stack_bar_svg([0.0, 0.0], 500))  # empty: the track

    def test_category_colours_group_operator_skill_weapon(self):
        doc = summary()
        dots = [node["style"]["background"] for node in walk(doc["root"])
                if node.get("type") == "Stack" and node.get("style", {}).get("width") == 9
                and node["style"].get("radius") == 4.5]
        self.assertEqual(dots[:3], [card.CATEGORY_COLORS[key] for key in ("character_level", "character_growth", "skills")])
        self.assertEqual(dots[5], "accent")  # the status line's dot

    def test_complete_account_has_no_status_line(self):
        content = texts(summary(view(missing=(), covered_components=121)))
        self.assertIn("当前档案可见养成投入", content)
        self.assertFalse(any(text.startswith("未计入完整成本") for text in content))

    def test_long_missing_list_is_counted(self):
        missing = tuple(f"干员{index}：技能" for index in range(9))
        line = card.missing_line(view(missing=missing))
        self.assertTrue(line.endswith(" 等 9 项"))
        self.assertIn("干员5：技能", line)
        self.assertNotIn("干员6：技能", line)

    def test_empty_account(self):
        empty = view(operator_count=0, equipped_weapon_count=0, gold=0, character_exp=0, weapon_exp=0, stamina=0.0,
                     categories=(), resources=(), contributions=(), covered_components=0, expected_components=0,
                     missing=())
        content = texts(summary(empty))
        for expected in ("0 位干员 · 0 把已装备武器", "--", "暂无可统计的养成对象", "暂无可折算理智的投入"):
            self.assertIn(expected, content)


class InvestmentDetailTests(unittest.TestCase):
    def test_materials_ranking_and_footer(self):
        content = texts(detail())
        for expected in ("材料明细 / 干员排行", "材料明细", "原始配方数量", "可折算理智材料", "非理智 / 稀有材料",
                         "超距辉映管", "13.3 理智/个", "×18", "三相纳米片", "暂无可靠理智价", "×12",
                         "前 1 干员排行", "按可折算理智", "干员", "本体", "技能", "武器", "合计", "测试干员", "6★",
                         "未计入：武器突破", "2,840.0", "3,360.0", "1,980.0", "8,180.0", "2 / 2"):
            self.assertIn(expected, content)
        self.assertNotIn("80.0 理智/个", content)
        self.assertNotIn("item_a", content)  # the raw item id is not drawn

    def test_rarity_tags_use_the_ranking_colours(self):
        doc = detail(view(contributions=(contribution(rarity=5), contribution("四星", rarity=4))))
        self.assertEqual(stack_with_text(doc, "5★")["style"]["background"], "#c89a18")
        self.assertEqual(stack_with_text(doc, "4★")["style"]["background"], "#7b56b3")
        self.assertNotIn("0★", texts(detail(view(contributions=(contribution(rarity=0),)))))

    def test_total_column_is_amber(self):
        doc = detail()
        total = next(node for node in walk(doc["root"]) if node.get("type") == "Text" and node["content"] == "8,180.0")
        self.assertEqual(total["style"]["color"], card.TOTAL_COLOR)

    def test_ranking_title_follows_the_count(self):
        many = tuple(contribution(f"干员{index}") for index in range(10))
        self.assertIn("前 10 干员排行", texts(detail(view(contributions=many))))
        self.assertIn("前 3 干员排行", texts(detail(view(contributions=many[:3]))))

    def test_empty_detail(self):
        content = texts(detail(view(resources=(), contributions=())))
        self.assertIn("当前档案没有可展示的资源投入", content)
        self.assertIn("暂无可折算理智的干员排行", content)
        self.assertNotIn("本体", content)

    def test_empty_group_says_so(self):
        content = texts(detail(view(resources=view().resources[1:])))
        self.assertIn("暂无", content)

    def test_no_remote_urls_or_local_paths(self):
        for doc in (summary(), detail()):
            dumped = json.dumps(doc, ensure_ascii=False)
            self.assertNotIn("file:", dumped)
            self.assertNotIn("https://assets.invalid", dumped)


class InvestmentArtTests(unittest.TestCase):
    def test_image_urls(self):
        self.assertEqual(card.image_urls(view()), [ICON, PORTRAIT])

    def test_prepare_art_inlines_at_display_size(self):
        import base64

        from PIL import Image

        art = card.prepare_art(view(), {ICON: png_bytes((300, 200)), PORTRAIT: png_bytes((200, 200))})
        sizes = [Image.open(io.BytesIO(base64.b64decode(src.split(",", 1)[1]))).size
                 for src in (art.icons[ICON], art.portraits[PORTRAIT])]
        self.assertEqual(sizes, [(96, 96), (112, 112)])
        images = [node for node in walk(detail(art=art)["root"]) if node.get("type") == "Image"]
        self.assertEqual(len(images), 3)  # two material icons, one portrait

    def test_unreadable_or_missing_images_leave_frames_empty(self):
        art = card.prepare_art(view(), {ICON: b"not an image", PORTRAIT: b"\x89PNG\r\n\x1a\nbroken"})
        self.assertEqual((art.icons, art.portraits), ({}, {}))
        images = [node for node in walk(detail(art=art)["root"]) if node.get("type") == "Image"]
        self.assertEqual(images, [])


class InvestmentWiringTests(unittest.TestCase):
    def test_handlers_use_the_afterglow_card(self):
        self.assertIs(account_handlers.draw_account_investment_cards, card.draw_account_investment_cards)

    def test_two_pages_through_the_shell(self):
        render = mock.AsyncMock(side_effect=[b"p1", b"p2"])
        with mock.patch.object(card, "load_art", mock.AsyncMock(return_value=card.InvestmentArt())), \
                mock.patch.object(card.ef, "render", render):
            pages = asyncio.run(card.draw_account_investment_cards(view()))
        self.assertEqual(pages, (b"p1", b"p2"))
        self.assertEqual([call.kwargs["label"] for call in render.await_args_list],
                         ["investment-summary", "investment-detail"])
        self.assertEqual(render.await_args_list[0].kwargs["width"], 1600)


if __name__ == "__main__":
    unittest.main()
