"""账号详情卡（Afterglow）：文档内容、星级与属性色、技能标记、缺数据占位、图片处理、分页与调用方接线。"""

from __future__ import annotations

import io
import json
import unittest
from unittest import mock

from afterglow_frame import PageTooLargeError

from otae_bot.infrastructure.rendering.afterglow import RenderError
from plugins.endfield.account.detail import models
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


    def test_save_time_marks_the_americas_europe_offset_only_for_known_times(self):
        stamp = "2026-07-20 09:00"
        for server, saved, expected in (
            ("欧美服", stamp, f"{stamp} (UTC-5)"), ("欧美服", "--", "--"), ("亚服", stamp, stamp),
        ):
            with self.subTest(server=server, saved=saved):
                self.assertIn(f"数据更新 {expected}", texts(document(view(server_name=server, saved_at=saved))))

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


if __name__ == "__main__":
    unittest.main()
