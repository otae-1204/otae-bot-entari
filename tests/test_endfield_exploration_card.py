"""地区探索卡（Afterglow）：文档内容、合计与收集度、格子状态配色、地区色条、说明行、分页、缩略图与调用方接线。"""

from __future__ import annotations

import asyncio
import base64
import io
import json
import unittest
from dataclasses import replace
from pathlib import Path
from unittest import mock

from plugins.endfield.account import handlers as account_handlers
from plugins.endfield.account.exploration.models import (
    CollectionProgress,
    ExplorationRegion,
)
from plugins.endfield.account.exploration.service import (
    OVERCOLLECTED_WARNING,
    build_exploration_view,
)
from plugins.endfield.account.exploration.thumbnails import (
    MapThumbnail,
    MapTile,
    match_official_thumbnails,
)
from plugins.endfield.rendering import exploration as card

FIXTURE = Path(__file__).parent / "fixtures/endfield/exploration/screenshot.json"
P = CollectionProgress


def view(**overrides):
    detail = json.loads(FIXTURE.read_text(encoding="utf-8"))["detail"]
    # The fixture's base.name (截图示例（非实时查询）) wins over the nickname, as in production.
    data = build_exploration_view(detail, uid="****5821", server_name="国服", version="1.2")
    return replace(data, **overrides)


def with_cells(data, region: int, level: int, cells):
    """``data`` with one area's six cells replaced."""
    regions = list(data.regions)
    levels = list(regions[region].levels)
    levels[level] = replace(levels[level], collections=tuple(cells))
    regions[region] = replace(regions[region], levels=tuple(levels))
    return replace(data, regions=tuple(regions))


def png_bytes(size=(40, 40), color=(200, 30, 30, 255)) -> bytes:
    from PIL import Image

    buffer = io.BytesIO()
    Image.new("RGBA", size, color).save(buffer, format="PNG")
    return buffer.getvalue()


def walk(node):
    yield node
    for child in node.get("children", ()):
        yield from walk(child)


def document(data=None, art=None, **pages) -> dict:
    return card.exploration_document(data or view(), art, **pages).to_dict()


def texts(doc) -> list[str]:
    return [node["content"] for node in walk(doc["root"]) if node.get("type") == "Text"]


def text_nodes(doc, content: str) -> list[dict]:
    return [node for node in walk(doc["root"]) if node.get("type") == "Text" and node.get("content") == content]


def images(doc) -> list[dict]:
    return [node for node in walk(doc["root"]) if node.get("type") == "Image"]


class ExplorationDocumentTests(unittest.TestCase):
    def test_header_panels_and_footer_follow_the_design(self):
        content = texts(document())
        for expected in ("ENDFIELD / SKLAND", "地区探索", "截图示例（非实时查询） · 国服 · UID ****5821 · 游戏版本 V1.2",
                         "总体收集度", "100", "%", "探索总览", "6 类收集要素", "储藏箱", "682", "/ 682", "塔晶",
                         "/ 62", "地区明细", "共 13 个地区", "武陵", "11 个地区", "四号谷地", "2 个地区", "遂明",
                         "28", "/ 28", "—", "数据来源 森空岛", "共 2 个大区"):
            self.assertIn(expected, content)
        # Six column heads per region bar, after the stat block's six labels.
        self.assertEqual(content.count("维修灵感点"), 3)
        # The old card's legend, kicker and version badge are gone.
        self.assertFalse(any("无此类收集物" in text or "EXPLORATION RECORD" in text or "版本未知" in text
                             for text in content))
        # No ? / ! in this data: no status line.
        self.assertFalse(any(text.startswith(("?", "!")) for text in content))

    def test_header_watermark_and_accent(self):
        header = document()["root"]["children"][0]
        self.assertEqual(header["style"]["border"]["bottom"], {"width": 7.0, "color": "accent"})
        self.assertTrue(header["background"][0]["src"].startswith("data:image/png"))

    def test_sums_flags_and_overall_leave_out_unknown_and_anomalous_cells(self):
        data = view()
        cells = list(data.regions[0].levels[2].collections)
        cells[0], cells[3] = P(None, 85), P(9, 5)
        data = with_cells(data, 0, 2, cells)
        cells = list(data.regions[0].levels[3].collections)
        cells[0] = P(19, 26)
        data = with_cells(data, 0, 3, cells)
        levels = [level for region in data.regions for level in region.levels]
        sums = card.column_sums(levels)
        self.assertEqual((sums[0].count, sums[0].total, sums[0].excluded), (682 - 85 - 7, 682 - 85, 1))
        self.assertEqual((sums[3].count, sums[3].total, sums[3].excluded), (5, 5, 1))
        # The area with an unknown / over-collected cell is left out of the percentage, rounded down.
        percent, unsure = card.overall(levels)
        self.assertEqual(unsure, 1)
        self.assertEqual(percent, 99)
        content = texts(document(data))
        self.assertIn("590", content)
        self.assertIn("/ 597", content)
        self.assertEqual(content.count("?1"), 2)
        self.assertIn("99", content)
        self.assertIn("? 表示该项数据未提供（未计入对应合计） · ! 表示已收集数超过当前总量", content)

    def test_unknown_columns_and_percentages(self):
        level = view().regions[0].levels[0]
        unknown = view(regions=(ExplorationRegion("x", "武陵", (
            replace(level, collections=(P(None, 5), P(0, 0), P(), P(1, None), P(0, 0), P(0, 0))),)),))
        content = texts(document(unknown))
        self.assertIn("--", content)  # the header percentage and the unknown columns
        self.assertEqual(content.count("?1"), 3)
        self.assertNotIn("%", content)
        self.assertEqual(card.overall([]), (None, 0))
        zero = replace(level, collections=(P(0, 10),) + level.collections[1:])
        self.assertEqual(card.overall([replace(zero, collections=(P(0, 10), P(0, 0)))]), (0, 0))

    def test_cells_are_coloured_by_state(self):
        data = with_cells(view(), 0, 0, (P(3, 28), P(None, 9), P(9, 8), P(0, 0), P(2, 2), P(1, None)))
        doc = document(data)
        self.assertEqual(card.cell_state(P(3, 28)), "pending")
        self.assertEqual(text_nodes(doc, "3")[0]["style"]["color"], "info")
        self.assertEqual(text_nodes(doc, "?")[0]["style"]["color"], "text3")
        self.assertEqual(text_nodes(doc, "9")[0]["style"]["color"], "bad")
        self.assertEqual(text_nodes(doc, "!")[0]["style"]["color"], "bad")
        self.assertIn("/ ?", texts(doc))
        self.assertEqual(text_nodes(doc, "28")[0]["style"]["color"], "text")
        # The service's over-collection warning says what the ! line says: shown once.
        warned = replace(data, warnings=(OVERCOLLECTED_WARNING, "部分地区数据格式异常，未能展示。"))
        content = texts(document(warned))
        self.assertNotIn(OVERCOLLECTED_WARNING, content)
        self.assertIn("部分地区数据格式异常，未能展示。", content)
        self.assertEqual(card.notes(replace(view(), warnings=(OVERCOLLECTED_WARNING,))), [OVERCOLLECTED_WARNING])

    def test_region_bars_take_the_region_colour_by_meaning(self):
        data = view(regions=(
            ExplorationRegion("domain_3", "Frontier", view().regions[0].levels[:1]),
            ExplorationRegion("domain_2", "Wuling", view().regions[0].levels[:1]),
            ExplorationRegion("domain_1", "Valley IV", view().regions[1].levels[:1]),
        ))
        bars = [node["style"]["background"] for node in walk(document(data)["root"])
                if node.get("style", {}).get("width") == 6 and node.get("style", {}).get("height") == 20]
        self.assertEqual(bars, ["#b6980d", "#51b8ba", "#8cb847"])  # fallback, 武陵, 四号谷地

    def test_missing_optional_data_and_empty_regions(self):
        data = view(uid="", server_name="", version="", saved_at="2026-11-16 10:24",
                    regions=(*view().regions, ExplorationRegion("domain_9", "未开放", ())))
        content = texts(document(data))
        self.assertIn("截图示例（非实时查询）", content)
        self.assertIn("档案更新 2026-11-16 10:24", content)
        self.assertIn("未开放暂无地区明细，可能尚未解锁或未公开。", content)
        self.assertNotIn("0 个地区", content)

    def test_empty_view(self):
        content = texts(document(view(regions=())))
        self.assertIn(card.EMPTY_MESSAGE, content)
        self.assertNotIn("探索总览", content)
        self.assertIn("--", content)

    def test_long_names_are_clamped(self):
        level = replace(view().regions[0].levels[0], name="一个名字特别特别长的测试地区名称用来换行")
        doc = document(view(regions=(ExplorationRegion("x", "一个名字很长的未来大区名称测试", (level,)),)))
        self.assertEqual(text_nodes(doc, level.name)[0]["maxLines"], 2)
        self.assertEqual(text_nodes(doc, "一个名字很长的未来大区名称测试")[0]["maxLines"], 1)

    def test_pages_keep_rows_and_label_the_page(self):
        original = view()
        rows = tuple(replace(original.regions[0].levels[0], level_id=str(i), name=f"区域{i}") for i in range(75))
        data = replace(original, regions=(ExplorationRegion("future", "未来", rows),
                                          ExplorationRegion("empty", "未解锁", ())))
        pages = card.paginate_exploration(data)
        self.assertEqual(len(pages), 4)
        self.assertEqual([row.level_id for page in pages for region in page.regions for row in region.levels],
                         [str(i) for i in range(75)])
        self.assertEqual(pages[-1].regions[-1].name, "未解锁")
        self.assertTrue(all(page.level_count <= card.PAGE_ROWS for page in pages))
        self.assertEqual(len(card.paginate_exploration(replace(data, regions=()))), 1)
        with self.assertRaises(ValueError):
            card.paginate_exploration(data, 0)
        content = texts(document(pages[0], page_number=1, page_count=4))
        for expected in ("本页收集度", "本页 24 个地区", "1 / 4"):
            self.assertIn(expected, content)

    def test_no_remote_urls_or_local_paths(self):
        thumb = MapThumbnail(1, 1, (MapTile("https://akedata.invalid/tile.png", 0, 0),))
        key = (view().regions[0].region_id, view().regions[0].levels[0].level_id)
        art = card.prepare_art({key: thumb}, {"https://akedata.invalid/tile.png": png_bytes()})
        dumped = json.dumps(document(art=art), ensure_ascii=False)
        self.assertNotIn("file:", dumped)
        self.assertNotIn("akedata.invalid", dumped)


class ExplorationArtTests(unittest.TestCase):
    def test_official_art_is_inlined_at_display_size(self):
        from PIL import Image

        data = view()
        art = card.prepare_art(match_official_thumbnails(data), {})
        self.assertEqual(len(art.thumbnails), 13)
        self.assertEqual(len(art.official), 13)
        sizes = {Image.open(io.BytesIO(base64.b64decode(src.split(",", 1)[1]))).size
                 for src in art.thumbnails.values()}
        self.assertEqual(sizes, {(100, 100)})
        # 13 thumbnails, six stat icons and six column icons per region bar.
        self.assertEqual(len(images(document(data, art))), 13 + 6 + 6 * 2)

    def test_tile_grids_are_fitted_and_incomplete_grids_fall_back(self):
        from PIL import Image

        urls = [f"https://akedata.invalid/{index}.png" for index in range(6)]
        thumb = MapThumbnail(3, 2, tuple(MapTile(url, index % 3, index // 3) for index, url in enumerate(urls)))
        src = card.compose_thumbnail(thumb, {url: png_bytes() for url in urls})
        image = Image.open(io.BytesIO(base64.b64decode(src.split(",", 1)[1])))
        self.assertEqual(image.size, (100, 100))
        # 3 × 2 tiles fill a 100 × 67 band, centred.
        self.assertEqual(image.getbbox(), (0, 16, 100, 83))
        self.assertIsNone(card.compose_thumbnail(thumb, {url: png_bytes() for url in urls[1:]}))
        key = (view().regions[0].region_id, view().regions[0].levels[0].level_id)
        art = card.prepare_art({key: thumb}, {urls[0]: b"not an image"})
        self.assertEqual(art.thumbnails, {})
        stitched = card.prepare_art({key: thumb}, {url: png_bytes() for url in urls})
        self.assertEqual(stitched.official, set())
        backgrounds = [node["style"].get("background") for node in walk(document(art=stitched)["root"])
                       if node.get("style", {}).get("width") == card.THUMB]
        self.assertEqual(backgrounds[0], card.FALLBACK_THUMB)
        self.assertEqual(backgrounds[1], "block2")  # no art at all

    def test_collection_icons_are_baked_silhouettes(self):
        from PIL import Image

        src = card.collection_icon("trchestCount", card.STAT_ICON, card.STAT_ICON_OPACITY)
        image = Image.open(io.BytesIO(base64.b64decode(src.split(",", 1)[1]))).convert("RGBA")
        self.assertEqual(image.size, (40, 40))
        self.assertEqual({pixel[:3] for pixel in image.getdata() if pixel[3]}, {(0, 0, 0)})
        self.assertIsNone(card.collection_icon("unknownCount", 20, 1.0))

    def test_load_art_marks_missing_tiles_incomplete(self):
        from plugins.endfield.rendering import cards
        from plugins.endfield.rendering.health import track_render_health

        data = view()
        key = (data.regions[0].region_id, data.regions[0].levels[0].level_id)
        thumb = MapThumbnail(1, 1, (MapTile("https://example.test/map.png", 0, 0),))
        with (
            mock.patch.object(card, "fetch_exploration_thumbnails", mock.AsyncMock(return_value={key: thumb})),
            mock.patch.object(cards, "fetch_many_resilient", mock.AsyncMock(return_value=({}, {}))),
            mock.patch("plugins.endfield.cold_start.note_remote_assets", mock.AsyncMock()),
            track_render_health() as health,
        ):
            art = asyncio.run(card.load_art(data))
        self.assertFalse(health.complete)
        self.assertEqual(art.thumbnails, {})


class ExplorationWiringTests(unittest.TestCase):
    def test_handlers_use_the_afterglow_card(self):
        self.assertIs(account_handlers.draw_exploration_cards, card.draw_exploration_cards)

    def test_one_image_per_page_through_the_shell(self):
        original = view()
        rows = tuple(replace(original.regions[0].levels[0], level_id=str(i)) for i in range(30))
        render = mock.AsyncMock(side_effect=[b"p1", b"p2"])
        with mock.patch.object(card, "load_art", mock.AsyncMock(return_value=card.ExplorationArt())), \
                mock.patch.object(card.ef, "render", render):
            pngs = asyncio.run(card.draw_exploration_cards(
                replace(original, regions=(ExplorationRegion("x", "武陵", rows),))))
        self.assertEqual(pngs, (b"p1", b"p2"))
        self.assertEqual(render.await_count, 2)
        self.assertEqual(render.await_args.kwargs["label"], "exploration")
        footers = [texts(call.args[0].to_dict())[-1] for call in render.await_args_list]
        self.assertEqual(footers, ["1 / 2", "2 / 2"])


if __name__ == "__main__":
    unittest.main()
