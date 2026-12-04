"""抽卡记录卡（Afterglow）：文档内容、星级色条、空页与图标内联。"""

from __future__ import annotations

import asyncio
import base64
import io
import json
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest import mock

from PIL import Image

from plugins.endfield.catalog.models import GachaHistoryItemView, GachaHistoryView
from plugins.endfield.rendering import cards, gacha_history

INLINE = "data:image/png;base64,AAAA"
SIX = GachaHistoryItemView(time="2026-11-15 18:21", pool_name="特许寻访·熔火灼痕", item_name="莱万汀", rarity=6,
                           item_type="角色", icon_path="/cache/chr_0016_laevat.png")
FIVE = replace(SIX, item_name="陈千语", rarity=5, icon_path="/cache/chr_0005_chen.png")
FOUR = replace(SIX, time="2026-11-15 19:14", pool_name="武库申领·熔铸", item_name="坚城铸造者", rarity=4,
               item_type="武器", detail="单手剑", icon_path="")
THREE = replace(FOUR, item_name="三星武器", rarity=3)


def view(*items, **changes):
    base = GachaHistoryView(nickname="夜岚", uid="****1024", server_name="国服", page=1, total_pages=12, total=236,
                            items=list(items))
    return replace(base, **changes)


def document(card, icons=None):
    return gacha_history.gacha_history_document(card, icons).to_dict()


def dump(card, icons=None) -> str:
    return json.dumps(document(card, icons), ensure_ascii=False)


def walk(node):
    yield node
    for child in node.get("children", ()):
        yield from walk(child)


def rows(doc):
    return [node for node in walk(doc["root"]) if node.get("style", {}).get("minHeight") == gacha_history.ROW_HEIGHT]


class GachaHistoryCardTests(unittest.TestCase):
    def test_header_rows_and_footer(self):
        text = dump(view(SIX, FOUR))
        for shown in ("夜岚 · 抽卡记录", "ENDFIELD / OFFICIAL", "国服 · ****1024", "236", "条",
                      "图", "时间", "卡池", "名称", "星级", "类型",
                      "2026-11-15 18:21", "特许寻访·熔火灼痕", "莱万汀", "6★", "角色",
                      "武库申领·熔铸", "坚城铸造者", "单手剑", "4★", "武器",
                      gacha_history.SOURCE_NOTE, "1 / 12"):
            self.assertIn(shown, text)
        self.assertNotIn("池：", text)
        self.assertIn("国服 · ****1024 · 池：特许寻访", dump(view(SIX, pool_filter="特许寻访")))

    def test_detail_falls_back_to_type(self):
        names = [node["content"] for node in walk(document(view(SIX, FOUR))["root"]) if node.get("type") == "Text"]
        # A character has no weapon type: its second line repeats the type, like the old card and the design.
        self.assertEqual(names.count("角色"), 2)
        self.assertIn("单手剑", names)

    def test_rarity_bars_and_grounds(self):
        styles = [row["style"] for row in rows(document(view(SIX, FIVE, FOUR, THREE, SIX)))]
        bars = [style.get("border", {}).get("left", {}).get("color") for style in styles]
        self.assertEqual(bars, ["accent", "fill", None, None, "accent"])
        # 6★ rows are highlighted wherever they fall; the others alternate --block / --row-alt.
        self.assertEqual([style["background"] for style in styles], ["hlRow", "rowAlt", "block", "rowAlt", "hlRow"])
        # Rows without a bar keep the bar's 6px as padding, so every row's content starts at the same x.
        self.assertEqual({style["padding"][3] + style.get("border", {}).get("left", {}).get("width", 0)
                          for style in styles}, {gacha_history.ROW_BAR + gacha_history.ROW_PADDING[3]})

    def test_images_inline_only(self):
        text = dump(view(SIX, FIVE, FOUR), icons={SIX.icon_path: INLINE})
        self.assertEqual(text.count(INLINE), 1)
        for scheme in ("http://", "https://", "file:", "/cache/"):
            self.assertNotIn(scheme, text)
        # No icon: the frame shows the rarity instead.
        frames = [node for node in walk(document(view(FOUR))["root"])
                  if node.get("style", {}).get("width") == gacha_history.ICON and node.get("type") == "Stack"]
        self.assertEqual([child["content"] for child in frames[0]["children"]], ["4★"])

    def test_empty_page(self):
        doc = document(view(total=0, total_pages=1))
        text = json.dumps(doc, ensure_ascii=False)
        self.assertIn("这一页没有抽卡记录", text)
        self.assertNotIn("星级", text)
        self.assertIn("1 / 1", text)
        self.assertEqual(doc["root"]["style"]["minHeight"],
                         gacha_history.CARD_MIN_HEIGHT - 2 * gacha_history.PAGE_PADDING)

    def test_header_is_the_standard_variant(self):
        head = document(view(SIX))["root"]["children"][0]
        self.assertEqual(head["style"]["border"], {"bottom": {"width": 7, "color": "accent"}})
        self.assertEqual(head["style"]["padding"], [30, 36, 28, 36])
        self.assertTrue(head["background"][0]["src"].startswith("data:image/png;base64,"))


class GachaHistoryIconTests(unittest.TestCase):
    def test_icons_are_scaled_into_a_display_square(self):
        with tempfile.TemporaryDirectory() as folder:
            weapon = Path(folder) / "wpn.png"
            Image.new("RGBA", (256, 128), (200, 30, 30, 255)).save(weapon)
            missing = Path(folder) / "missing.png"
            broken = Path(folder) / "broken.png"
            broken.write_bytes(b"not a png")
            card = view(replace(SIX, icon_path=str(weapon)), replace(FIVE, icon_path=str(missing)),
                        replace(FOUR, icon_path=str(broken)), replace(THREE, icon_path=str(weapon)))
            icons = gacha_history.history_icons(card)
        self.assertEqual(list(icons), [str(weapon)])
        with Image.open(io.BytesIO(base64.b64decode(icons[str(weapon)].partition(",")[2]))) as image:
            self.assertEqual(image.size, (gacha_history.ICON_PIXELS, gacha_history.ICON_PIXELS))
            box = image.getchannel("A").getbbox()
        # Contained and centred: full width, half height in the middle.
        self.assertEqual(box, (0, 28, 112, 84))

    def test_draw_builds_off_the_loop_and_renders(self):
        render = mock.AsyncMock(return_value=b"png")
        with (mock.patch.object(gacha_history, "history_icons", return_value={SIX.icon_path: INLINE}) as icons,
              mock.patch.object(gacha_history.ef, "render", render)):
            self.assertEqual(asyncio.run(cards.draw_gacha_history_card(view(SIX))), b"png")
        icons.assert_called_once()
        self.assertIn(INLINE, json.dumps(render.await_args.args[0].to_dict()))
        self.assertEqual(render.await_args.kwargs["label"], "gacha-history")


if __name__ == "__main__":
    unittest.main()
