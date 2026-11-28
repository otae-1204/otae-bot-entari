"""干员持有率卡（Afterglow）：拆页、样本概况、6 星收集概况与分布、平均收集率、排行与折叠格、潜能条文字缩短、
旧统计无分布、头像处理与调用方接线。"""

from __future__ import annotations

import asyncio
import base64
import io
import json
import unittest
from dataclasses import replace
from unittest import mock

from plugins.endfield import state
from plugins.endfield.ownership.service import (
    CollectionSummary,
    HoldingDistribution,
    OperatorOwnership,
    OwnershipStatsReport,
    OwnershipStatsSegment,
    PotentialBucket,
)
from plugins.endfield.rendering import ownership as card

ORDER = card.BUCKET_ORDER
NOW = 1_795_011_480


def png_bytes(size=(40, 40), color=(200, 30, 30, 255)) -> bytes:
    from PIL import Image

    buffer = io.BytesIO()
    Image.new("RGBA", size, color).save(buffer, format="PNG")
    return buffer.getvalue()


def operator(name, *, rarity=6, owned=8, sample=10, profession="先锋", source_id="chr_0001_demo", counts=None,
             sort=1) -> OperatorOwnership:
    values = dict.fromkeys(ORDER, 0)
    values.update(counts or {"potential_2": owned})
    held = sum(count for key, count in values.items() if key != "unowned")
    values["unowned"] = sample - held
    return OperatorOwnership(
        f"key-{name}", source_id, name, rarity, profession, sort, held, sample, held / sample if sample else None,
        tuple(PotentialBucket(key, key, values[key], values[key] / sample if sample else None) for key in ORDER))


def segment(region, operators, *, sample=10, distributions=None) -> OwnershipStatsSegment:
    keys = tuple(op.operator_key for op in operators if op.rarity >= 6)
    if distributions is None:
        distributions = (HoldingDistribution("six_star", "全部 6 星", keys, (1,) + (0,) * (len(keys) - 1) + (sample - 1,)),)
    return OwnershipStatsSegment(
        region, sample, sample, 0, tuple(operators),
        (CollectionSummary("profession", "先锋", len(operators), 8, sample * len(operators), 0.8),),
        (CollectionSummary("rarity", "6", 2, 16, 20, 0.8), CollectionSummary("rarity", "0", 1, 3, 10, 0.3)),
        distributions)


def roster():
    return [
        operator("甲", owned=9, source_id="chr_a"),
        operator("乙", owned=6, source_id="chr_b", counts={"potential_5": 3, "potential_0": 3}),
        operator("管理员·男", owned=10, source_id="chr_0002_endminm"),
        operator("丙", rarity=5, owned=10, source_id="chr_c"),
    ]


def report(*segments, **overrides) -> OwnershipStatsReport:
    if not segments:
        cn = segment("cn", roster())
        segments = (replace(cn, region="all"), cn, OwnershipStatsSegment("asia", 0, 0, 0, (), (), ()))
    values = {"scope": "global", "generated_at": NOW, "catalog_version": "v20261112",
              "snapshot_updated_at": NOW - 3600, "segments": segments}
    values.update(overrides)
    return OwnershipStatsReport(**values)


def walk(node):
    yield node
    for child in node.get("children", ()):
        yield from walk(child)


def texts(doc) -> list[str]:
    return [node["content"] for node in walk(doc["root"]) if node.get("type") == "Text"]


def docs(data=None, art=None) -> list[dict]:
    return [doc.to_dict() for doc in card.documents(data or report(), art or card.OwnershipArt())]


class OwnershipPagesTests(unittest.TestCase):
    def test_single_server_overview_then_its_list(self):
        overview, listing = docs()
        content = texts(overview)
        self.assertIn("干员持有率统计", content)
        self.assertIn("全局统计", content)
        self.assertTrue(any(item.startswith("快照更新 ") and "AKEData v20261112" in item for item in content))
        for title in ("样本概况", "6星干员收集概况", "不含管理员", "平均收集率", "按职业平均收集率", "按稀有度平均收集率"):
            self.assertIn(title, content)
        # Only one server: neither the total nor the empty 亚服 shows.
        self.assertIn("国服", content)
        self.assertNotIn("总计", content)
        self.assertNotIn("亚服", content)
        self.assertIn("1 / 2", content)
        self.assertIn("国服干员持有率", texts(listing))
        self.assertIn("2 / 2", texts(listing))
        self.assertIn("数据来源 森空岛 · AKEData", texts(listing))

    def test_two_servers_add_the_total_everywhere(self):
        cn = segment("cn", roster())
        asia = segment("asia", roster()[:2], sample=4)
        pages = docs(report(replace(cn, region="all"), cn, asia))
        self.assertEqual(len(pages), 4)
        overview = texts(pages[0])
        for label in ("总计", "国服", "亚服"):
            self.assertIn(label, overview)
        self.assertEqual([next(item for item in texts(page) if item.endswith("干员持有率")) for page in pages[1:]],
                         ["总计干员持有率", "国服干员持有率", "亚服干员持有率"])
        self.assertIn("4 / 4", texts(pages[3]))

    def test_no_samples_is_one_page_without_lists(self):
        empty = report(OwnershipStatsSegment("all", 5, 0, 5, (), (), ()), OwnershipStatsSegment("cn", 5, 0, 5, (), (), ()),
                       OwnershipStatsSegment("asia", 0, 0, 0, (), (), ()), snapshot_updated_at=None)
        (page,) = docs(empty)
        content = texts(page)
        self.assertIn("暂无 48 小时内的有效快照", content)
        self.assertIn("合格 5 · 已排除 5", content)
        self.assertNotIn("6星干员收集概况", content)
        self.assertTrue(any(item.startswith("暂无有效快照") for item in content))
        self.assertNotIn("1 / 1", content)

    def test_long_six_star_list_continues_on_more_pages(self):
        many = [operator(f"干员{index}", owned=9 - index % 5, sort=index) for index in range(card.ROWS_PER_PAGE + 5)]
        cn = segment("cn", many + [operator("丙", rarity=5, owned=10)])
        pages = docs(report(replace(cn, region="all"), cn, OwnershipStatsSegment("asia", 0, 0, 0, (), (), ())))
        self.assertEqual(len(pages), 3)
        second = texts(pages[2])
        self.assertIn(str(card.ROWS_PER_PAGE + 1), second)  # ranks continue
        self.assertIn("5星干员", second)
        self.assertNotIn("5星干员", texts(pages[1]))


class OwnershipOverviewTests(unittest.TestCase):
    def test_collection_rows_exclude_administrators(self):
        rows = card.collection_rows(segment("cn", roster()))
        self.assertEqual([row.label for row in rows], ["全部 6 星", "非常驻 6 星"])
        self.assertEqual([op.name for op in rows[0].operators], ["甲", "乙"])
        self.assertEqual((rows[0].most.name, rows[0].least.name), ("甲", "乙"))
        # 满潜率 among the holders: 乙 3 of 6.
        self.assertEqual(rows[0].best.name, "乙")
        self.assertAlmostEqual(card.max_potential_rate(rows[0].best), 0.5)

    def test_full_collection_and_distribution(self):
        content = texts(docs()[0])
        self.assertIn("90.0%", content)
        self.assertIn("9 / 10 人", content)
        self.assertIn("每人持有几名", content)
        self.assertIn("全", content)

    def test_histogram_heights_labels_and_full_column(self):
        bars = card.histogram_bars(HoldingDistribution("six_star", "全部 6 星", ("a", "b", "c"), (1, 0, 3, 96)))
        self.assertEqual([bar[0] for bar in bars], ["0", "1", "2", "全"])
        self.assertEqual([bar[2] for bar in bars], ["", "", "", "96%"])
        self.assertEqual(bars[1][1], 0)
        self.assertAlmostEqual(bars[0][1], 0.02 * card.HIST_AREA)  # at least 2 %
        # The tallest bar leaves room for its label above it.
        self.assertEqual(bars[3][1], card.HIST_AREA - card.HIST_LABEL)
        self.assertTrue(bars[3][3])

    def test_old_statistics_without_distribution_keep_the_rest(self):
        cn = replace(segment("cn", roster()), holding_distributions=())
        content = texts(docs(report(replace(cn, region="all"), cn, OwnershipStatsSegment("asia", 0, 0, 0, (), (), ())))[0])
        self.assertNotIn("每人持有几名", content)
        self.assertIn("全收集", content)
        self.assertIn("--", content)
        self.assertIn("最多人持有", content)
        self.assertIn("平均收集率", content)

    def test_summary_rows_show_stars_and_unknown_rarity(self):
        content = texts(docs()[0])
        self.assertIn("6★", content)
        self.assertIn("未知", content)
        self.assertIn("80.0%", content)


class OwnershipListTests(unittest.TestCase):
    def test_six_star_ranking_and_folded_groups(self):
        content = texts(docs()[1])
        self.assertIn("6星干员", content)
        self.assertIn("3 名", content)  # 甲, 乙 and the administrator stay in the ranking
        self.assertIn("管理员·男", content)
        self.assertIn("9 人持有", content)
        self.assertIn("5星干员", content)
        self.assertIn("平均持有率", content)
        self.assertIn("持有者满潜率", content)
        self.assertIn("100.0%", content)
        self.assertIn("潜能图例", content)

    def test_bar_labels_shorten_with_the_room(self):
        wide = card.bar_segments(operator("甲", sample=100, counts={"potential_1": 50, "potential_5": 50}))
        self.assertEqual([label for _, _, label in wide], ["1潜 50%", "5潜 50%"])
        narrow = card.bar_segments(operator("乙", sample=100, counts={"potential_1": 50, "potential_5": 50}), width=90)
        self.assertEqual([label for _, _, label in narrow], ["50%", "50%"])
        tiny = card.bar_segments(operator("丙", sample=1000, counts={"potential_0": 994, "potential_5": 6}))
        self.assertEqual(tiny[-1][2], "")  # under 1 %: bare
        # Every segment with samples is at least 2 wide and the bar is filled exactly.
        self.assertGreaterEqual(tiny[-1][1], 2)
        self.assertAlmostEqual(sum(width for _, width, _ in tiny), card.TRACK_WIDTH)

    def test_segment_widths_follow_the_labels_like_the_design(self):
        segments = card.bar_segments(operator("甲", sample=418, counts={
            "potential_0": 35, "potential_1": 79, "potential_2": 107, "potential_3": 75, "potential_4": 37,
            "potential_5": 84}))
        widths = [round(width, 1) for _, width, _ in segments]
        # Chrome in the approved list (艾尔黛拉): 2, 104.3, 179.58, 225.02, 173.38, 108.41, 189.33.
        self.assertEqual(widths, [2.0, 104.3, 179.6, 225.0, 173.4, 108.4, 189.3])

    def test_zero_holder_operator_and_unknown_bucket(self):
        new = operator("新干员", owned=0, counts={})
        unknown = operator("未知者", sample=10, counts={"unknown": 4})
        cn = segment("cn", roster() + [new, unknown])
        listing = docs(report(replace(cn, region="all"), cn, OwnershipStatsSegment("asia", 0, 0, 0, (), (), ())))[1]
        content = texts(listing)
        self.assertIn("未持有 100%", content)
        self.assertIn("0 人持有", content)
        self.assertIn("未知 40%", content)

    def test_missing_avatar_shows_the_initial(self):
        content = texts(docs()[1])
        self.assertIn("甲", content)
        images = [node for node in walk(docs()[1]["root"]) if node.get("type") == "Image"]
        self.assertFalse(any(node["src"].startswith("https://") for node in images))


class OwnershipArtTests(unittest.TestCase):
    def test_image_urls_cover_the_shown_servers_once(self):
        urls = card.image_urls(report())
        self.assertEqual(len(urls), 4)
        self.assertTrue(all(url.startswith(card.AKEDATA_SPRITES_BASE) for url in urls))
        self.assertEqual(card.operator_avatar_url(operator("x", source_id="")), "")

    def test_prepare_art_inlines_at_display_size(self):
        from PIL import Image

        url = card.operator_avatar_url(roster()[0])
        art = card.prepare_art({url: png_bytes((180, 180)), "https://x.invalid/b.png": b"not an image"})
        self.assertEqual(list(art.avatars), [url])
        size = Image.open(io.BytesIO(base64.b64decode(art.avatars[url].split(",", 1)[1]))).size
        self.assertEqual(size, (88, 88))
        listing = docs(art=art)[1]
        self.assertTrue(any(node.get("type") == "Image" and node["src"] == art.avatars[url]
                            for node in walk(listing["root"])))

    def test_no_remote_urls_or_local_paths(self):
        for doc in docs():
            dumped = json.dumps(doc, ensure_ascii=False)
            self.assertNotIn("file:", dumped)
            self.assertNotIn("akedata.wiki", dumped)


class OwnershipWiringTests(unittest.TestCase):
    def test_state_registers_the_afterglow_card(self):
        self.assertIs(state.draw_ownership_stats, card.draw_ownership_stats)

    def test_pages_render_through_the_shell(self):
        render = mock.AsyncMock(side_effect=[b"p1", b"p2"])
        with mock.patch.object(card, "load_art", mock.AsyncMock(return_value=card.OwnershipArt())), \
                mock.patch.object(card.ef, "render", render):
            pages = asyncio.run(card.draw_ownership_stats(report()))
        self.assertEqual(pages, (b"p1", b"p2"))
        self.assertEqual([call.kwargs["label"] for call in render.await_args_list], ["ownership-1", "ownership-2"])
        self.assertEqual(render.await_args_list[0].kwargs["width"], 1600)


if __name__ == "__main__":
    unittest.main()
