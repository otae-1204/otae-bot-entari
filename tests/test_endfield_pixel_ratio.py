"""出图倍率：大卡（长、内嵌几十张图）按 1.5x 出图，内嵌图也按 1.5x 烘；小卡保持 2x（#1144）。"""

import asyncio
import base64
import io
import unittest
from unittest import mock

from PIL import Image

from otae_bot.hypergryph import card_shell
from plugins.endfield.rendering import (
    account_base,
    account_detail,
    announcement,
    archive_progress,
    archive_stats,
    attendance,
    currency,
    daily,
    ency_catalog,
    ency_entry,
    equipment,
    equipment_catalog,
    exploration,
    gacha_analysis,
    gacha_history,
    investment,
    loadout,
    medal_common,
    monument,
    operator,
    operator_catalog,
    ownership,
    stage_catalog,
    stage_common,
    stage_detail,
    usage,
    war_echoes,
    weapon,
    weapon_catalog,
)
from plugins.endfield.rendering import shell as ef

LARGE = (account_detail, archive_stats, ency_catalog, equipment_catalog, exploration, gacha_analysis, investment,
         medal_common, operator_catalog, ownership, stage_catalog, usage, weapon_catalog)
SMALL = (account_base, announcement, archive_progress, attendance, currency, daily, ency_entry, equipment,
         gacha_history, loadout, monument, operator, stage_detail, war_echoes, weapon)


def png_bytes(size=(200, 160)) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGBA", size, (200, 40, 40, 255)).save(buffer, "PNG")
    return buffer.getvalue()


def size(src: str) -> tuple[int, int]:
    with Image.open(io.BytesIO(base64.b64decode(src.split(",", 1)[1]))) as image:
        return image.size


class RatioChoiceTests(unittest.TestCase):
    def test_large_cards_use_the_large_ratio_and_small_cards_keep_2x(self):
        self.assertEqual((ef.PIXEL_RATIO, ef.LARGE_PIXEL_RATIO), (2, 1.5))
        for module in LARGE:
            with self.subTest(module.__name__):
                self.assertEqual(module.PIXEL_RATIO, ef.LARGE_PIXEL_RATIO)
        for module in SMALL:
            with self.subTest(module.__name__):
                self.assertEqual(getattr(module, "PIXEL_RATIO", ef.PIXEL_RATIO), ef.PIXEL_RATIO)

    def test_profile_and_render_carry_the_ratio(self):
        self.assertEqual(card_shell.profile()["pixelRatio"], 2)
        self.assertEqual(card_shell.profile(1600, 30, 1.5)["pixelRatio"], 1.5)
        render_png = mock.AsyncMock(return_value=b"png")
        with mock.patch.object(card_shell, "render_png", render_png):
            asyncio.run(ef.render({}, width=1600, label="x"))
            asyncio.run(stage_common.render({}, width=1600, pixel_ratio=ef.LARGE_PIXEL_RATIO, label="y"))
        ratios = [call.kwargs["profile"]["pixelRatio"] for call in render_png.await_args_list]
        self.assertEqual(ratios, [2, 1.5])

    def test_device_px_and_rescaled(self):
        self.assertEqual(ef.device_px(84, 1.5), 126)
        self.assertEqual(ef.device_px(0.2, 1.5), 1)
        image = Image.new("RGBA", (168, 100))
        self.assertIs(ef.rescaled(image, 2), image)
        self.assertEqual(ef.rescaled(image, 1.5).size, (126, 75))


class LargeCardImageTests(unittest.TestCase):
    """The catalogs draw on the 2x grid and resample to their 1.5x (the other large cards are covered by their
    own card tests: account detail, gacha, ownership, usage, investment, medals, archive, exploration)."""

    def test_catalog_images_are_baked_at_one_and_a_half(self):
        content = png_bytes()
        self.assertEqual(size(operator_catalog._avatar(content, "#e07b1a", True)), (123, 123))       # 82
        self.assertEqual(size(operator_catalog._emblem(content, "#ec654d")), (57, 57))               # 38
        self.assertEqual(size(operator_catalog.star_src()), (36, 36))                                # 18 + 2 × 3
        self.assertEqual(size(weapon_catalog._tile(content, "#e07b1a", True)), (126, 126))           # 84
        self.assertEqual(size(equipment_catalog._tile(content, 58, (4, 4, 6, 4), 10, 3.5, "#e07b1a", "tab")),
                         (87, 87))                                                                   # 58
        self.assertEqual(size(ency_catalog._icon(content)), (72, 72))                                # 48

    def test_shared_helpers_keep_2x_for_small_cards(self):
        content = png_bytes()
        self.assertEqual(size(account_detail.cover_src(content, 72, ef.PIXEL_RATIO)), (144, 144))
        self.assertEqual(size(account_detail.cover_src(content, 72, ef.LARGE_PIXEL_RATIO)), (108, 108))


if __name__ == "__main__":
    unittest.main()
