from __future__ import annotations

import json
import unittest
from unittest.mock import AsyncMock, patch

import plugins.endfield.stages.handlers as stage_handlers
from plugins.endfield.rendering import stage_catalog as card
from plugins.endfield.rendering import stage_common as common
from plugins.endfield.stages.models import (
    StageCatalogGroup,
    StageCatalogItem,
    StageCatalogView,
)


def _item(title: str, name: str, family: str = "other", **fields) -> StageCatalogItem:
    return StageCatalogItem(title, name, family, "", "1.6.4@r", "2026-11-14T10:02:38+08:00", source="akedata",
                            **fields)


def _view(*groups: StageCatalogGroup) -> StageCatalogView:
    return StageCatalogView(groups, "AkeData", "1.6.4@r", "2026-11-14T10:02:38+08:00")


def _wire(document) -> str:
    return json.dumps(document.model_dump(by_alias=True, exclude_none=True), ensure_ascii=False)


def _monument() -> StageCatalogGroup:
    items = [
        _item("indie_hard002", "矢影环伺", "monument", region="无机造物", series_id="indie_group_h01",
              recommended_level=90),
        _item("indie_hard001", "狂冲盾止", "monument", region="无机造物", series_id="indie_group_h01",
              recommended_level=90),
        _item("indie_hard030", "受缚之影", "monument", region="深林呓语", series_id="indie_group_h08",
              recommended_level=90),
    ]
    return StageCatalogGroup("monument", "影拓丰碑", tuple(items))


def _other() -> StageCatalogGroup:
    items = [
        _item("dung01_puzzle03", "乘风", series_id="dung01_group_puzzle04", series_name="密境初显",
              category="dungeon_challenge"),
        _item("dung02_puzzle01", "驱水行路", series_id="dung02_group_puzzle01", series_name="行探险窟",
              category="dungeon_challenge"),
        _item("dung_ss02", "高危材料收集处", series_id="dung_group_ss02", series_name="协议空间·高阶培养Ⅰ",
              category="dungeon_ss", recommended_level=80),
        _item("dung_ss01", "高危材料填埋场", series_id="dung_group_ss01", series_name="协议空间·高阶培养Ⅱ",
              category="dungeon_ss", recommended_level=80),
        _item("dung02_rcdg001", "登楼阁", series_id="dung02_group_rcdg01", series_name="登楼阁",
              category="dungeon_wuling_racing"),
        _item("dung01_wrdg001", "谷地像差", series_id="dung01_group_wrdg001", series_name="谷地像差",
              category="dungeon_weeklyraid"),
        _item("dung_wuling_01", "武陵城 1", series_id="dung_group_wuling01", category="dungeon_wuling_A"),
        _item("dung_train01", "攻势截断", series_id="dung_group_train01", series_name="基础训练",
              category="dungeon_train"),
    ]
    return StageCatalogGroup("other", "其他玩法", tuple(items))


class StageCatalogLayoutTests(unittest.TestCase):
    def test_monument_rows_are_periods_newest_first_in_id_order(self):
        sections = card.build_sections(_view(_monument()))
        monument = sections[0]
        self.assertTrue(monument.grouped)
        self.assertEqual([row.label for row in monument.rows], ["深林呓语", "无机造物"])
        self.assertEqual([item.name for item in monument.rows[1].items], ["狂冲盾止", "矢影环伺"])
        self.assertEqual(monument.meta, "3 关 · 2 期 · 推荐 Lv.90")
        self.assertFalse(monument.rows[0].show_level)

    def test_other_rows_follow_series_with_a_catch_all_row_last(self):
        sections = card.build_sections(_view(_other()))
        rows = sections[0].rows
        self.assertEqual([row.label for row in rows],
                         ["协议空间 · 高阶培养", "密境初显", "行探险窟", "基础训练", "活动与剧情"])
        # 协议空间 keeps the stage-ID order; the catch-all row keeps the catalog's.
        self.assertEqual([item.title for item in rows[0].items], ["dung_ss01", "dung_ss02"])
        self.assertEqual([item.name for item in rows[-1].items], ["登楼阁", "谷地像差", "武陵城 1"])
        self.assertEqual(sections[0].meta, "8 关 · 5 个系列")

    def test_series_label(self):
        self.assertEqual(card.series_label(_item("a", "高危材料研究所", series_name="协议空间·高阶培养VI")),
                         "协议空间 · 高阶培养")
        self.assertEqual(card.series_label(_item("b", "谷地像差 2", series_name="谷地像差")), "活动与剧情")
        # The guided run keeps the series' row (its name only adds 「（引导）」).
        self.assertEqual(card.series_label(_item("b", "谷地像差（引导）", series_name="谷地像差")), "活动与剧情")
        self.assertEqual(card.series_label(_item("c", "破阵")), "活动与剧情")
        self.assertEqual(card.series_label(_item("d", "干员教学·伊冯", series_name="干员教学")), "干员教学")

    def test_flat_families_and_levels(self):
        echoes = StageCatalogGroup("war_echo", "战争回响", tuple(
            _item(f"indie_battletower{index:03d}", name, "war_echo", recommended_level=90)
            for index, name in [(3, "弓弩表象"), (1, "白刃穿水"), (2, "野性旧事")]))
        challenge = StageCatalogGroup("challenge_activity", "挑战活动", (
            _item("dung01_actmonster06", "城堡准则", "challenge_activity", recommended_level=0),
            _item("dung01_actmonster04", "多向爆破", "challenge_activity"),
        ))
        mixed = StageCatalogGroup("resource", "资源副本", (
            _item("r1", "干员经验", "resource", recommended_level=85),
            _item("r2", "干员进阶", "resource", recommended_level=70),
        ))
        sections = card.build_sections(_view(echoes, challenge, mixed))
        self.assertEqual([item.name for item in sections[0].rows[0]], ["白刃穿水", "野性旧事", "弓弩表象"])
        self.assertEqual((sections[0].meta, sections[0].show_level), ("3 关 · 推荐 Lv.90", False))
        self.assertEqual((sections[1].meta, sections[2].meta), ("2 关", "2 关"))
        wire = _wire(card.catalog_document(_view(echoes, challenge, mixed)))
        self.assertNotIn("Lv.0", wire)
        self.assertNotIn("Lv.90", wire.replace("推荐 Lv.90", ""))
        self.assertIn("Lv.85", wire)
        self.assertIn("Lv.70", wire)

    def test_pending_stages_are_marked_and_counted(self):
        group = StageCatalogGroup("boss_rush", "危境再现", (
            _item("a", "罗丹", "boss_rush", recommended_level=90),
            _item("b", "阮一", "boss_rush", recommended_level=90, queryable=False),
        ))
        view = _view(group)
        self.assertEqual(card.build_sections(view)[0].meta, "2 关 · 推荐 Lv.90 · 1 待完善")
        wire = _wire(card.catalog_document(view))
        self.assertIn("待完善", wire)
        self.assertIn('"dashed"', wire)

    def test_document_texts(self):
        wire = _wire(card.catalog_document(_view(_monument(), _other())))
        for expected in ("关卡资料目录", "2 个玩法 · 数据版本 1.6.4@r", "ENDFIELD / AKEDATA", "可查询关卡",
                         "/ef 副本 关卡名", "更新 2026-11-14 10:02"):
            self.assertIn(expected, wire)
        self.assertNotIn(" / 1", wire)

    def test_empty_catalog(self):
        wire = _wire(card.catalog_document(_view()))
        self.assertIn("数据源暂未提供关卡资料目录", wire)
        self.assertEqual(card.paginate(card.build_sections(_view())), [[]])

    def test_updated_text(self):
        self.assertEqual(common.updated_text("2026-11-14T10:02:38+08:00"), "更新 2026-11-14 10:02")
        self.assertEqual(common.updated_text(""), "")


def _huge(copies: int) -> StageCatalogView:
    monument = _monument()
    other = _other()
    return _view(
        StageCatalogGroup("monument", "影拓丰碑", tuple(
            _item(f"{item.title}#{copy}", item.name, "monument", region=item.region,
                  series_id=f"{item.series_id}{copy:03d}", recommended_level=90)
            for copy in range(copies) for item in monument.items)),
        StageCatalogGroup("war_echo", "战争回响", tuple(
            _item(f"bt{index:04d}", f"回响 {index}", "war_echo", recommended_level=90) for index in range(copies * 6))),
        StageCatalogGroup("other", "其他玩法", tuple(
            _item(f"{item.title}#{copy}", item.name, series_id=item.series_id, series_name=item.series_name,
                  category=item.category) for copy in range(copies) for item in other.items)),
    )


class StageCatalogPaginationTests(unittest.IsolatedAsyncioTestCase):
    def test_one_page_while_it_fits(self):
        sections = card.build_sections(_view(_monument(), _other()))
        self.assertEqual(card.paginate(sections), [sections])

    def test_pages_stay_within_the_limit_and_keep_every_stage_in_order(self):
        sections = card.build_sections(_huge(40))
        self.assertGreater(card.page_height(sections), card.PAGE_MAX_HEIGHT)
        pages = card.paginate(sections)
        self.assertGreater(len(pages), 1)
        for page in pages:
            self.assertLessEqual(card.page_height(page), card.PAGE_MAX_HEIGHT)
        flat = [item.title for page in pages for group in card._groups(page) for item in group.items]
        self.assertEqual(flat, [item.title for group in card._groups(sections) for item in group.items])

    def test_a_family_split_across_pages_is_continued(self):
        pages = card.paginate(card.build_sections(_huge(40)))
        names = [section.name for page in pages for section in page]
        self.assertTrue(any(name.endswith("（续）") for name in names))
        self.assertFalse(any(section.name.endswith("（续）") for section in pages[0]))

    def test_every_page_reports_whole_catalog_counts_and_its_number(self):
        view = _huge(40)
        documents = card.catalog_documents(view)
        self.assertGreater(len(documents), 1)
        for index, document in enumerate(documents, 1):
            wire = _wire(document)
            self.assertIn(f"{index} / {len(documents)} · 更新", wire)
            self.assertIn(f'"{view.queryable_count}"', wire)

    async def test_draw_renders_every_page(self):
        render = AsyncMock(side_effect=lambda document, **kwargs: kwargs["label"].encode())
        with patch.object(card.sc, "render", render):
            single = await card.draw_stage_catalog_cards(_view(_monument()))
            pages = await card.draw_stage_catalog_cards(_huge(40))
        self.assertEqual(single, (b"stage-catalog-1",))
        self.assertGreater(len(pages), 1)
        self.assertEqual(pages, tuple(f"stage-catalog-{index}".encode() for index in range(1, len(pages) + 1)))
        self.assertEqual({call.kwargs["width"] for call in render.await_args_list}, {card.WIDTH})

    async def test_stage_handler_uses_the_new_card(self):
        view = _view(_monument())
        with patch.object(stage_handlers.stage_service, "get_catalog_view", AsyncMock(return_value=view)), \
                patch.object(stage_handlers, "draw_stage_catalog_cards", AsyncMock(return_value=(b"png",))) as draw:
            self.assertEqual(await stage_handlers._render_stage_catalog("", "akedata"), (b"png",))
        draw.assert_awaited_once_with(view)


if __name__ == "__main__":
    unittest.main()
