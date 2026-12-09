"""抽卡记录卡（Afterglow）：文档内容、星级色条、空页与图标内联。"""

from __future__ import annotations

import base64
import io
import json
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from PIL import Image

from plugins.endfield.catalog.models import GachaHistoryItemView, GachaHistoryView
from plugins.endfield.rendering import gacha_history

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

    def test_detail_falls_back_to_type(self):
        names = [node["content"] for node in walk(document(view(SIX, FOUR))["root"]) if node.get("type") == "Text"]
        # A character has no weapon type: its second line repeats the type, like the old card and the design.
        self.assertEqual(names.count("角色"), 2)
        self.assertIn("单手剑", names)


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


if __name__ == "__main__":
    unittest.main()
