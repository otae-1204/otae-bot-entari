"""账号详情卡（Afterglow）：文档内容、星级与属性色、技能标记、缺数据占位、图片处理、分页与调用方接线。"""

from __future__ import annotations

import asyncio
import io
import json
import unittest
from unittest import mock

from afterglow_frame import PageTooLargeError

from otae_bot.infrastructure.rendering.afterglow import RenderError
from plugins.endfield.account.detail import models
from plugins.endfield.providers.assets import element_icon_urls
from plugins.endfield.rendering import account_detail as card

SKILL_URL = "https://assets.invalid/skill.png"


def png_bytes(size=(40, 40), color=(200, 30, 30, 255)) -> bytes:
    from PIL import Image

    buffer = io.BytesIO()
    Image.new("RGBA", size, color).save(buffer, format="PNG")
    return buffer.getvalue()


def operator(name="测试干员", **overrides) -> models.AccountOperatorView:
    equip = models.AccountEquipView(slot_label="护甲", name="测试护甲", icon_url="https://assets.invalid/equip.png",
                                    rarity=5, type_label="护甲", suit_name="测试套组")
    values = {
        "name": name, "rarity": 6, "level": 90, "evolve_phase": 4, "potential_level": 5, "profession": "近卫", "element": "寒冷",
        "element_color": "#2f86c4", "weapon_type": "单手剑", "portrait_url": "https://assets.invalid/portrait.png",
        "skills": (
            models.AccountSkillView("普通攻击", SKILL_URL, 9, 12, "普通攻击", "物理", "#969a99"),
            models.AccountSkillView("战技", SKILL_URL, 8, 12, "战技", "灼热", "#ec654d"),
            models.AccountSkillView("连携技", SKILL_URL, 11, 12, "连携技", "自然", "#77c92f"),
            models.AccountSkillView("终结技", SKILL_URL, 12, 12, "终结技", "寒冷", "#2bcbd8", True),
        ),
        "weapon": models.AccountWeaponView(name="测试武器", icon_url="https://assets.invalid/weapon.png", rarity=6,
                                        level=90, potential_level=5, gem_name="测试基质",
                                        gem_icon_url="https://assets.invalid/gem.png"),
        "equips": (equip, None, None, equip),
        "tactical_name": "测试道具", "tactical_icon_url": "https://assets.invalid/tactical.png",
    }
    values.update(overrides)
    return models.AccountOperatorView(**values)


def view(**overrides) -> models.AccountDetailView:
    values = {
        "nickname": "测试管理员", "uid": "****1234", "server_name": "China", "level": 60, "world_level": 7, "main_mission": "余晖未却",
        "avatar_url": "https://assets.invalid/avatar.png", "saved_at": "2026-07-20 09:00",
        "stats": (models.AccountStatView("理智", "182 / 240", "约 4 小时回满"),
               models.AccountStatView("源石", "37", "当前持有")),
        "operators": (operator(),),
    }
    values.update(overrides)
    return models.AccountDetailView(**values)


def walk(node):
    yield node
    for child in node.get("children", ()):
        yield from walk(child)


def document(detail=None, art=None) -> dict:
    return card.account_detail_document(detail or view(), art).to_dict()


def texts(doc) -> list[str]:
    return [node["content"] for node in walk(doc["root"]) if node.get("type") == "Text"]


def stack_with_text(doc, content: str) -> dict:
    """The innermost box holding a Text ``content``."""
    for node in walk(doc["root"]):
        if any(child.get("type") == "Text" and child.get("content") == content for child in node.get("children", ())):
            return node
    raise AssertionError(content)


class AccountDetailDocumentTests(unittest.TestCase):
    def test_header_stats_columns_and_footer(self):
        content = texts(document())
        for expected in ("ENDFIELD / SKLAND", "测试管理员", "UID ****1234 · 国服 · 权限等级 60 · 探索等级 7 · 主线「余晖未却」",
                         "1 位干员", "理智", "182 / 240", "约 4 小时回满", "干员数据", "干员", "属性 / 等级", "武器",
                         "普攻", "战技", "连携", "终结", "护甲", "护手", "配件Ⅰ", "配件Ⅱ", "道具", "套装",
                         "测试干员", "6★", "Lv.90", "寒冷", "近卫", "单手剑", "潜能", "5", "测试武器", "Lv.90 · 潜能 5",
                         "Lv8", "测试套组", "×2", "数据来源 森空岛", "数据更新 2026-07-20 09:00"):
            self.assertIn(expected, content)
        # Gems are not drawn; neither are the old card's notes.
        self.assertNotIn("测试基质", content)
        self.assertFalse(any("按稀有度" in text for text in content))

    def test_wide_header_scales_and_carries_the_watermark(self):
        header = document()["root"]["children"][0]
        self.assertEqual(header["style"]["border"]["bottom"], {"width": 9.0, "color": "accent"})
        self.assertTrue(header["background"][0]["src"].startswith("data:image/png"))

    def test_rarity_tags_and_lines_use_the_design_colours(self):
        doc = document(view(operators=(operator(rarity=5, weapon=operator().weapon),)))
        self.assertEqual(stack_with_text(doc, "5★")["style"]["background"], card.RARITY_COLORS[5])
        self.assertEqual(stack_with_text(doc, "Lv.90")["style"]["background"], "fill")
        frames = [node for node in walk(doc["root"])
                  if node.get("style", {}).get("border", {}).get("bottom", {}).get("width") == 4]
        self.assertEqual(frames[0]["style"]["border"]["bottom"]["color"], card.RARITY_COLORS[6])

    def test_row_bar_and_skill_wedges_follow_the_element_palette(self):
        self.assertEqual(card.element_color(operator(element="物理", element_color="#a8865c")), "#969a99")
        self.assertEqual(card.element_color(operator(element="异能", element_color="#B23F7C")), "#b23f7c")
        skill = models.AccountSkillView("终结技", damage_type="寒冷", damage_color="#2bcbd8")
        self.assertEqual(card.skill_color(skill), "#2f86c4")
        rows = [node for node in walk(document()["root"])
                if node.get("style", {}).get("border", {}).get("left", {}).get("width") == card.ROW_BAR]
        self.assertEqual(rows[0]["style"]["border"]["left"]["color"], "#2f86c4")
        self.assertEqual(rows[0]["style"]["minHeight"], card.ROW_HEIGHT)

    def test_skill_marks(self):
        self.assertEqual([card.skill_level_label(level) for level in (None, 1, 9, 10, 11, 12)],
                         ["", "Lv1", "Lv9", "M1", "M2", "M3"])
        lit = [card.mastery_svg(mastery).count('fill="#ffffff"') for mastery in range(4)]
        self.assertEqual(lit, [0, 1, 2, 3])
        images = [node for node in walk(document()["root"]) if node.get("type") == "Image"]
        marks = [node for node in images if node.get("alt") in ("Lv9", "M2", "M3")]
        self.assertEqual(len(marks), 3)  # Lv8 is a text pill

    def test_missing_values_render_placeholders(self):
        bare = models.AccountOperatorView(name="空白干员")
        content = texts(document(view(operators=(bare,), level=None, world_level=None, main_mission="",
                                      server_name="", stats=())))
        for expected in ("UID ****1234 · 权限等级 -- · 探索等级 --", "Lv.--", "--", "未装备武器", "技能数据缺失",
                         "未成套", "暂无头像", "护甲", "道具"):
            self.assertIn(expected, content)
        self.assertNotIn("理智", content)
        self.assertNotIn("0★", content)

    def test_empty_roster(self):
        content = texts(document(view(operators=())))
        self.assertIn("该账号暂无可展示的干员数据", content)
        self.assertNotIn("属性 / 等级", content)

    def test_avatar_fallback_without_image(self):
        self.assertIn("管理员", texts(document(view(avatar_url=""))))

    def test_no_remote_urls_or_local_paths(self):
        dumped = json.dumps(document(), ensure_ascii=False)
        self.assertNotIn("file:", dumped)
        self.assertNotIn("https://assets.invalid", dumped)


class AccountDetailArtTests(unittest.TestCase):
    def test_image_urls_cover_every_drawn_image_but_gems(self):
        urls = card.image_urls(view())
        self.assertEqual(len(urls), len(set(urls)))
        for expected in ("https://assets.invalid/avatar.png", "https://assets.invalid/portrait.png", SKILL_URL,
                         "https://assets.invalid/weapon.png", "https://assets.invalid/equip.png",
                         "https://assets.invalid/tactical.png", *element_icon_urls("寒冷")):
            self.assertIn(expected, urls)
        self.assertNotIn("https://assets.invalid/gem.png", urls)

    def test_prepare_art_inlines_and_bakes(self):
        contents = {url: png_bytes() for url in card.image_urls(view())}
        art = card.prepare_art(view(), contents)
        self.assertTrue(art.avatar.startswith("data:image/png"))
        self.assertIn("https://assets.invalid/portrait.png", art.portraits)
        self.assertIn("寒冷", art.elements)
        self.assertEqual(len(art.skills), 4)  # same icon, four colours / ultimate flags
        dumped = json.dumps(document(art=art), ensure_ascii=False)
        self.assertNotIn("暂无头像", dumped)

    def test_unreadable_or_missing_images_fall_back(self):
        contents = {"https://assets.invalid/portrait.png": b"not an image",
                    "https://assets.invalid/avatar.png": b"\x89PNG\r\n\x1a\nbroken"}
        art = card.prepare_art(view(), contents)
        self.assertIsNone(art.avatar)
        self.assertEqual(art.portraits, {})
        # Skills still get their disc and wedge without an icon.
        self.assertEqual(len(art.skills), 4)
        self.assertIn("暂无头像", texts(document(art=art)))

    def test_baked_sizes(self):
        from PIL import Image

        def size(src: str):
            import base64

            return Image.open(io.BytesIO(base64.b64decode(src.split(",", 1)[1]))).size

        # A large card: baked at 1.5x like its render (56 → 84, 72 → 108).
        self.assertEqual(card.PIXEL_RATIO, 1.5)
        self.assertEqual(size(card.skill_icon_src(png_bytes(), "#ec654d", False)), (84, 84))
        self.assertEqual(size(card.cover_src(png_bytes((300, 200)), 72, card.PIXEL_RATIO)), (108, 108))
        self.assertEqual(size(card.contain_src(png_bytes((300, 200)), 56, card.PIXEL_RATIO)), (84, 84))
        # The small cards sharing the helpers (account base) keep 2x.
        self.assertEqual(size(card.cover_src(png_bytes((300, 200)), 72, 2)), (144, 144))


class AccountDetailPaginationTests(unittest.IsolatedAsyncioTestCase):
    def roster(self, count: int) -> models.AccountDetailView:
        return view(operators=tuple(models.AccountOperatorView(name=f"干员{index}") for index in range(count)))

    def test_pages_keep_every_operator_and_stats_only_first(self):
        detail = self.roster(130)
        pages = card.paginate_operators(detail, 60)
        self.assertEqual(len(pages), 3)
        self.assertEqual([op.name for page in pages for op in page.operators], [op.name for op in detail.operators])
        self.assertTrue(pages[0].stats)
        self.assertTrue(all(not page.stats for page in pages[1:]))
        for index, page in enumerate(pages, 1):
            self.assertEqual((page.page_number, page.page_count, page.operator_count), (index, 3, 130))
            content = texts(document(page))
            self.assertIn("130 位干员", content)
            self.assertIn(f"数据更新 2026-07-20 09:00 · {index} / 3", content)

    def test_single_page_has_no_page_number(self):
        content = texts(document(self.roster(3)))
        self.assertIn("数据更新 2026-07-20 09:00", content)
        self.assertFalse(any(" / 1" in text for text in content if text.startswith("数据更新")))

    async def draw(self, count: int, renderer):
        with mock.patch.object(card, "load_art", mock.AsyncMock(return_value=card.DetailArt())) as load, \
                mock.patch.object(card, "render_account_detail", renderer):
            pages = await card.draw_account_detail_cards(self.roster(count))
        load.assert_awaited_once()  # images are fetched once for every page
        return pages

    async def test_one_image_while_the_roster_fits(self):
        renderer = mock.AsyncMock(return_value=b"single")
        self.assertEqual(await self.draw(10, renderer), (b"single",))
        self.assertEqual(renderer.await_count, 1)

    async def test_splits_a_large_roster_without_waiting_for_the_ceiling(self):
        renderer = mock.AsyncMock(side_effect=[b"page-1", b"page-2"])
        self.assertEqual(await self.draw(120, renderer), (b"page-1", b"page-2"))
        self.assertEqual(renderer.await_args_list[0].args[0].page_count, 2)
        self.assertEqual(renderer.await_args_list[0].args[0].roster_count, 120)

    async def test_a_page_too_large_falls_through_to_smaller_budgets(self):
        def too_large():
            error = RenderError("卡片过大")
            error.__cause__ = PageTooLargeError(413, "too large")
            return error

        async def render(page, _art):
            if len(page.operators) > 40:
                raise too_large()
            return f"{page.page_number}/{page.page_count}".encode()

        pages = await self.draw(50, mock.AsyncMock(side_effect=render))
        self.assertEqual(pages, (b"1/2", b"2/2"))

    async def test_other_render_errors_are_not_swallowed(self):
        renderer = mock.AsyncMock(side_effect=RenderError("出图失败"))
        with self.assertRaisesRegex(RenderError, "出图失败"):
            await self.draw(10, renderer)
        self.assertEqual(renderer.await_count, 1)


class AccountDetailWiringTests(unittest.TestCase):

    def test_render_goes_through_the_shell(self):
        render = mock.AsyncMock(return_value=b"png")
        with mock.patch.object(card.ef, "render", render):
            png = asyncio.run(card.render_account_detail(view(), card.DetailArt()))
        self.assertEqual(png, b"png")
        self.assertEqual(render.await_args.kwargs,
                         {"width": 1600, "padding": 30, "pixel_ratio": 1.5, "label": "account-detail"})


if __name__ == "__main__":
    unittest.main()
