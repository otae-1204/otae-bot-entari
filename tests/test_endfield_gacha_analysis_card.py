"""抽卡分析卡 v3（Afterglow）：1920 宽文档、按版面常量算出的页高与分页、定稿要点（歪、免费十连、赠礼行、
CURRENT、保底格一行说明）、立绘 / 图标的烘焙、入口与 v1 回退。"""

from __future__ import annotations

import asyncio
import base64
import io
import json
import unittest
from dataclasses import replace
from unittest import mock

from PIL import Image

from otae_bot.config import settings
from otae_bot.infrastructure.rendering.afterglow import RenderError, RenderUnavailable
from plugins.endfield.account.store import EndfieldRole
from plugins.endfield.gacha import draw as model
from plugins.endfield.gacha.assets import GachaPoolBanner
from plugins.endfield.gacha.models import (
    FreePullBatch,
    GachaAnalysis,
    KeepsakeGift,
    PoolAnalysis,
    SixStarEvent,
)
from plugins.endfield.rendering import cards
from plugins.endfield.rendering import gacha_analysis as card

TS = 1_790_000_000
DAY = 86_400


def _role(nickname: str = "示例玩家") -> EndfieldRole:
    return EndfieldRole(1, 1, "qq", "bind", "100000001234", "1", nickname, "示例服务器", True)


def _six(name: str, position: int, *, interval: int = 50, labels=(), up: str = "", icon: str = "") -> SixStarEvent:
    return SixStarEvent(name, "池", "角色", TS, item_id=name, interval=interval, pool_position=position,
                        pity_labels=tuple(labels), up_status=up, icon_path=icon)


def _pool(card_key: str, name: str, kind: str, *, item_type: str = "角色", current: bool = False, sixes: int = 0,
          latest: int = TS, **fields) -> PoolAnalysis:
    pool_id, _, version = card_key.partition("#")
    return PoolAnalysis(
        pool_id, name, item_type, fields.pop("total", 100), fields.pop("since", 5), latest_ts=latest,
        is_current=current, paid_total=fields.pop("paid", 100),
        six_stars=fields.pop("six_stars", tuple(_six(f"{name}·六星{index}", 100 - index) for index in range(sixes))),
        card_key=card_key, pool_version=int(version or 0), kind_key=kind,
        series_key=fields.pop("series_key", f"pool:{pool_id}"), **fields,
    )


def _view(pools, **fields) -> GachaAnalysis:
    return GachaAnalysis(
        role=fields.pop("role", _role()), total=sum(pool.total for pool in pools), rarity_counts={6: 1},
        pools=tuple(pools), six_stars=(), intervals=(), average_interval=None, last_sync_at=TS,
        complete=fields.pop("complete", True), errors=fields.pop("errors", ()), **fields,
    )


def _design_view(**fields) -> GachaAnalysis:
    """The shapes of the approved design: special with a free ten, weapon pools with a gift, a rerun."""
    return _view([
        _pool("special_1_6_2#0", "烟火邀星河", "special", current=True, total=142, paid=132, free_pull_count=10,
              since=22, small_pity_limit=80, small_pity_progress=22, large_pity_limit=120, large_pity_known=True,
              large_pity_consumed=True, large_pity_consumed_at=76, large_pity_up_name="明河", keepsake_progress=132,
              six_stars=(_six("余烬", 110, interval=20, labels=("歪",)), _six("明河", 76, interval=68, up="up")),
              free_batches=(FreePullBatch(TS - DAY, 10, (_six("艾尔黛拉", 0),), source="free_ten"),)),
        _pool("weaponbox_1_6_2#0", "月映申领", "weapon_limited", item_type="武器", current=True, total=60, paid=60,
              since=26, small_pity_limit=4, small_pity_progress=2, large_pity_limit=80, large_pity_known=True,
              six_stars=(_six("唤月", 2, interval=2, up="up"),),
              keepsake_gifts=(KeepsakeGift("自选武库箱", "", TS, 100, gift_kind="weapon_box", claim_count=10),)),
        _pool("rerun_chr_yvonne#1", "绚丽异彩", "rerun", current=True, total=84, paid=64, free_pull_count=20,
              since=64, series_key="rerun:yvonne", small_pity_limit=80, small_pity_progress=64,
              rush_thresholds=(30, 60, 90), rush_claimed=2, rush_used=2, series_total=64, rush_next_threshold=90,
              rush_next_remaining=26, free_batches=(FreePullBatch(TS, 10, (), source="rush", threshold=60),)),
        _pool("standard#0", "基础寻访", "standard", sixes=2, latest=TS - 5 * DAY),
    ], **fields)


def _heavy_view() -> GachaAnalysis:
    pools = [_pool("special_cur#0", "特许当期", "special", current=True, sixes=9, latest=TS + 99 * DAY,
                   small_pity_limit=80, small_pity_progress=10)]
    pools += [_pool(f"special_{index}#0", f"特许历史{index}", "special", sixes=9, latest=TS + index * DAY)
              for index in range(14)]
    pools += [_pool(f"rerun_{index}#1", f"重构{index}", "rerun", sixes=4, latest=TS + index * DAY,
                    series_key=f"rerun:{index}") for index in range(7)]
    pools += [_pool("standard#0", "基础寻访", "standard", sixes=27, latest=TS + DAY)]
    pools += [_pool(f"weponbox_{index}#0", f"武库{index}", "weapon_limited", item_type="武器", sixes=9,
                    latest=TS + index * DAY) for index in range(14)]
    return _view(pools)


def walk(node):
    yield node
    for child in node.get("children", ()) or ():
        yield from walk(child)


def texts(document) -> list[str]:
    return [node.get("content", "") for node in walk(document.to_dict()["root"]) if node.get("type") == "Text"]


def _png(size=(200, 200), color=(200, 40, 40, 255)) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGBA", size, color).save(buffer, format="PNG")
    return buffer.getvalue()


def _decoded(src: str) -> Image.Image:
    return Image.open(io.BytesIO(base64.b64decode(src.split(",", 1)[1])))


class DocumentTests(unittest.TestCase):
    def test_one_page_at_1920_with_the_design_texts(self):
        pages = card.gacha_pages(_design_view(), uid="****1234", rerun_side="right")
        self.assertEqual(len(pages.documents), 1)
        self.assertEqual(card.WIDTH, 1920)
        self.assertEqual(card.SCALE, 1.5)
        content = texts(pages.documents[0])
        for expected in ("示例玩家 · 抽卡分析", "示例服务器 · ****1234", "同步正常", "ENDFIELD / OFFICIAL",
                         "卡池总数", "特许寻访", "武器申领", "重构寻访", "其他寻访", "CURRENT", "当前累计", "歪",
                         "免费十连 · 艾尔黛拉", "免费十连 · 未出六星", "自选武库箱", "第10次申领", "距下次免费十连",
                         "累计 64/90 · 已获 2/3 次", "免费十连单列展示，不计入任何保底"):
            self.assertIn(expected, content)
        # 定稿删掉的重复信息与旧名
        joined = "".join(content)
        for dropped in ("付费六星", "加急招募", "特许间共享继承", "第 1/1 页"):
            self.assertNotIn(dropped, joined)
        self.assertEqual(pages.info["columns"], ["special", "weapon", "rerun"])

    def test_predicted_height_follows_the_layout_constants(self):
        self.assertEqual(card.ROW, 54)
        self.assertEqual(card.PITY_CELL, 79.5)
        self.assertEqual(card.FREE_ROW, 68.5)
        self.assertEqual(card.COLUMN_HEAD, 65.5)
        self.assertEqual(card.TILE, 288.5)
        view = _design_view()
        pages = card.gacha_pages(view, uid="****1234", rerun_side="right")
        columns = model.build_gacha_columns(view, rerun_side="right")
        rows = {c.key: model.render_pool_rows(c) for column in columns for s in column.sections for c in s.cards}
        measure = card.build_measure(view, columns, rows, uid="****1234")
        special = rows["special_1_6_2#0"]
        # 池头 96 + 三格保底 79.5 + 上下 10 + 当前累计 / 两行六星（54）+ 免费十连 68.5 与 10 下边距 + 行间距 8
        self.assertEqual(measure.piece("special_1_6_2#0", 0, len(special), False),
                         96 + 79.5 + 20 + 3 * 54 + 68.5 + 10 + 3 * 8)
        self.assertEqual(round(pages.heights[0], 2), round(measure.overhead_first + max(
            model.column_height(units, measure.heads[(index, False)], measure)
            for index, units in enumerate(model.column_units(column, {k: len(v) for k, v in rows.items()})
                                          for column in columns)), 2))

    def test_columns_share_the_content_width(self):
        three = model.build_gacha_columns(_design_view(), rerun_side="right")
        widths = card.column_widths(three)
        self.assertAlmostEqual(sum(widths) + 2 * card.GAP, card.CONTENT)
        self.assertAlmostEqual(widths[0], 639.16, places=1)
        self.assertAlmostEqual(widths[2], 549.69, places=1)
        two = model.build_gacha_columns(_view([_pool("special#0", "特许", "special", sixes=1)]))
        self.assertEqual([round(width, 1) for width in card.column_widths(two)], [922.0, 922.0])

    def test_rerun_side_left_and_two_columns(self):
        with settings.override({"plugins": {"plugins.endfield": {"gacha_rerun_side": "left"}}}):
            self.assertEqual(card.gacha_pages(_design_view(), uid="u").info["columns"], ["rerun", "special", "weapon"])
        no_rerun = _view([pool for pool in _design_view().pools if pool.kind_key != "rerun"])
        pages = card.gacha_pages(no_rerun, uid="u")
        self.assertEqual(pages.info["columns"], ["special", "weapon"])
        self.assertNotIn("重构寻访", texts(pages.documents[0]))

    def test_heavy_account_paginates_under_the_cap_and_numbers_pages(self):
        pages = card.gacha_pages(_heavy_view(), uid="****1234")
        count = len(pages.documents)
        self.assertGreater(count, 2)
        self.assertTrue(all(height <= model.GACHA_PAGE_MAX_HEIGHT for height in pages.heights))
        first, second = texts(pages.documents[0]), texts(pages.documents[1])
        self.assertIn(f"免费十连单列展示，不计入任何保底 · 1 / {count}", first)
        self.assertIn(f"免费十连单列展示，不计入任何保底 · 2 / {count}", second)
        self.assertIn("示例玩家 · 抽卡分析（续）", second)
        self.assertIn("卡池总数", first)
        self.assertNotIn("卡池总数", second)
        self.assertIn("（续）", second)
        self.assertTrue(any(text.startswith(("本池未完", "本栏续见")) for text in first))

    def test_every_record_appears_once_across_pages(self):
        view = _heavy_view()
        pages = card.gacha_pages(view, uid="u")
        names = [text for document in pages.documents for text in texts(document)]
        expected = sum(len(pool.six_stars) for pool in view.pools)
        records = [text for text in names if "·六星" in text]
        self.assertEqual(len(records), expected)
        self.assertEqual(len(set(records)), len({six.name for pool in view.pools for six in pool.six_stars}))

    def test_warning_and_partial_state(self):
        view = _design_view(errors=("启程寻访：接口超时",), complete=False)
        content = texts(card.gacha_pages(view, uid="u").documents[0])
        self.assertIn("部分数据", content)
        self.assertIn("有 1 个卡池同步失败，其他成功数据已保留。", content)

    def test_long_names_wrap_in_the_head_and_rows_stay_54_high(self):
        long = "特许寻访·名字非常非常长的历史卡池用于换行测试再长一点"
        pool = _pool("special_x#0", long, "special", sixes=1, current=True)
        column = model.build_gacha_columns(_view([pool]))[0]
        head = model.pool_head(column.sections[0].cards[0], show_kind=False)
        layout = card.head_layout(head, column.sections[0].cards[0], 922.0)
        self.assertEqual(layout.height, 96)
        narrow = card.head_layout(head, column.sections[0].cards[0], 549.69)
        self.assertEqual(narrow.name_lines, 2)
        self.assertGreater(narrow.height, 96)
        rows = model.render_pool_rows(column.sections[0].cards[0])
        self.assertEqual([card.row_height(row, 549.69) for row in rows], [card.ROW, card.ROW])

    def test_text_measurement(self):
        self.assertGreater(card.text_width("烟火邀星河", 19, bold=True), 90)
        self.assertEqual(card.line_count("短", 18, 100), 1)
        self.assertEqual(card.line_count("很长的名字" * 6, 18, 200), 3)
        self.assertGreaterEqual(card.line_count("LONG_WEAPON_NAME " * 4, 14, 120), 4)


class StyleTests(unittest.TestCase):
    def _nodes(self, view):
        return list(walk(card.gacha_pages(view, uid="u").documents[0].to_dict()["root"]))

    def test_bars_and_tags_follow_the_design(self):
        nodes = self._nodes(_design_view())
        dumped = json.dumps(nodes, ensure_ascii=False)
        self.assertIn('"background": "bad"', dumped)                 # 实心红「歪」
        self.assertIn("#fffbe6", dumped)                             # 赠礼行浅黄底，不画条
        self.assertIn("#f8d52e", dumped)                             # 当前累计黄色
        self.assertIn('"stroke": "dashed"', dumped)                  # 免费十连上方虚线
        tracks = [node for node in nodes if node.get("style", {}).get("height") == card.BAR]
        self.assertTrue(tracks)
        self.assertTrue(all(node["style"]["radius"] == 5 for node in tracks))
        fills = {stop["color"] for node in tracks for layer in node.get("background", ())
                 for stop in layer.get("stops", ())}
        self.assertLessEqual(fills, {card.FILL, card.TRACK, "#f8d52e"})
        # 条最短 76px：1 抽的条也包得住文字
        row = model.render_pool_rows(model._gacha_cards([_pool("s#0", "特许", "special",
                                                                six_stars=(_six("甲", 1, interval=1),))])[0])[0]
        track = card._track(row, 300).to_dict()
        self.assertAlmostEqual(track["background"][0]["stops"][1]["at"], round(76 / 300, 5))

    def test_no_clipping_cards_or_local_paths(self):
        dumped = json.dumps(self._nodes(_design_view()), ensure_ascii=False)
        self.assertNotIn('"type": "Card"', dumped)
        self.assertNotIn("file:", dumped)
        self.assertNotIn("/home/", dumped)

    def test_wrap_false_reaches_the_document(self):
        nodes = self._nodes(_design_view())
        totals = [node for node in nodes if node.get("type") == "Text" and node.get("content") == "142"]
        self.assertEqual(totals[0]["style"]["wrap"], False)


class ArtTests(unittest.TestCase):
    def setUp(self):
        import tempfile
        from pathlib import Path

        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.addCleanup(self.tmp.cleanup)

    def test_icons_are_display_sized_with_round_corners(self):
        path = self.dir / "icon.png"
        path.write_bytes(_png((200, 200)))
        image = _decoded(card.icon_src(str(path)))
        self.assertEqual(image.size, (66, 66))                       # 44px，大卡按 1.5x 烘
        self.assertEqual(image.getpixel((0, 0))[3], 0)               # 圆角烤进图里
        self.assertEqual(image.getpixel((33, 33))[3], 255)
        self.assertIsNone(card.icon_src(str(self.dir / "missing.png")))
        (self.dir / "broken.png").write_bytes(b"not an image")
        self.assertIsNone(card.icon_src(str(self.dir / "broken.png")))

    def test_portrait_is_cropped_faded_and_flattened(self):
        path = self.dir / "bust.png"
        path.write_bytes(_png((526, 489), (20, 40, 200, 255)))
        image = _decoded(card.portrait_src(str(path), 255.66, 96)).convert("RGB")
        self.assertEqual(image.size, (383, 144))                     # 255.66 × 96，1.5x
        left, right = image.getpixel((8, 72)), image.getpixel((378, 72))
        self.assertLess(left[0], 40)                                 # 左侧不透明
        self.assertGreater(right[0], 240)                            # 右端淡出到卡片白

    def test_a_wide_pool_head_keeps_the_face_in_view(self):
        """Fewer columns make the head box wider; the face must not slide to the bottom edge (prod 12-04)."""
        from PIL import Image

        bust = Image.new("RGBA", (600, 558), (30, 30, 30, 255))
        face_x, face_y = round(600 * 0.48), round(558 * 0.32)
        bust.paste((230, 20, 20, 255), (face_x - 12, face_y - 12, face_x + 12, face_y + 12))
        path = self.dir / "wide.png"
        bust.save(path)
        for width in (255.66, 400, 520):
            image = _decoded(card.portrait_src(str(path), width, 96)).convert("RGB")
            rows = [y for y in range(image.height) if image.getpixel((round(image.width * 0.48), y))[0] > 200]
            self.assertTrue(rows, width)
            middle = (rows[0] + rows[-1]) / 2 / image.height
            self.assertGreater(middle, 0.3, width)
            self.assertLess(middle, 0.75, width)

    def test_portrait_and_weapon_banners_in_the_document(self):
        bust, weapon = self.dir / "bust.png", self.dir / "weapon.png"
        bust.write_bytes(_png((526, 489)))
        weapon.write_bytes(_png((256, 256)))
        view = _design_view()
        pools = tuple(
            replace(pool, banners=(GachaPoolBanner("chr", "明河", "角色", str(bust)),)) if pool.kind_key == "special"
            else replace(pool, banners=(GachaPoolBanner("wpn", "唤月", "武器", str(weapon)),))
            if pool.kind_key == "weapon_limited" else pool
            for pool in view.pools
        )
        nodes = list(walk(card.gacha_pages(replace(view, pools=pools), uid="u").documents[0].to_dict()["root"]))
        layers = [layer for node in nodes for layer in node.get("background", ()) if layer.get("kind") == "image"]
        self.assertTrue(any(layer["src"].startswith("data:image/jpeg") for layer in layers))
        images = [node for node in nodes if node.get("type") == "Image"]
        self.assertTrue(any(node["style"]["width"] == card.WEAPON_BOX - 2 * card.WEAPON_PAD for node in images))


class EntryTests(unittest.TestCase):
    def test_renders_each_page_through_the_shell(self):
        render = mock.AsyncMock(return_value=b"png")
        with mock.patch.object(card.ef, "render", render):
            pngs = asyncio.run(card.draw_gacha_analysis_cards(_heavy_view(), uid="****1234"))
        self.assertGreater(len(pngs), 2)
        self.assertEqual(render.await_count, len(pngs))
        self.assertTrue(all(call.kwargs["width"] == 1920 for call in render.await_args_list))

    def test_dispatcher_falls_back_to_v1(self):
        view = _design_view()
        v1 = mock.AsyncMock(return_value=(b"v1",))
        cases = [
            (mock.AsyncMock(return_value=(b"v3",)), (b"v3",)),
            (mock.AsyncMock(side_effect=RenderUnavailable("down")), (b"v1",)),
            (mock.AsyncMock(side_effect=RenderError("refused")), (b"v1",)),
        ]
        with mock.patch.object(cards, "_draw_gacha_analysis_cards_v1", v1):
            for v3, expected in cases:
                with self.subTest(v3=v3), mock.patch.object(card, "draw_gacha_analysis_cards", v3):
                    self.assertEqual(asyncio.run(cards.draw_gacha_analysis_cards(view, uid="u")), expected)
            with settings.override({"plugins": {"plugins.endfield": {"gacha_layout": "v1"}}}), \
                    mock.patch.object(card, "draw_gacha_analysis_cards", mock.AsyncMock()) as v3:
                self.assertEqual(asyncio.run(cards.draw_gacha_analysis_cards(view, uid="u")), (b"v1",))
                v3.assert_not_awaited()

    def test_other_failures_propagate(self):
        boom = mock.AsyncMock(side_effect=ValueError("bug"))
        with mock.patch.object(card, "draw_gacha_analysis_cards", boom), self.assertRaises(ValueError):
            asyncio.run(cards.draw_gacha_analysis_cards(_design_view(), uid="u"))


if __name__ == "__main__":
    unittest.main()
