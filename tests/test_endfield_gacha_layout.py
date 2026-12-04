"""抽卡分析图 v3 的版面模型（gacha/draw.py）：重构侧栏与两栏折叠、排序、保底格、记录行、分页纯函数。

出图（Afterglow 文档、按版面算高度、入口与回退）见 tests/test_endfield_gacha_analysis_card.py。"""

from __future__ import annotations

import importlib
import importlib.util
import sys
import types
import unittest
from dataclasses import replace
from itertools import accumulate
from pathlib import Path
from unittest import mock

from otae_bot.config import settings


ROOT = Path(__file__).resolve().parents[1]
PACKAGE = "endfield_gacha_layout_for_test"


def _endfield(**values):
    return settings.override({"plugins": {"plugins.endfield": values}})


def _load(name: str, relative_path: str):
    if "." in name:
        importlib.import_module(name.rpartition(".")[0])
    spec = importlib.util.spec_from_file_location(name, ROOT / relative_path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


if PACKAGE not in sys.modules:
    package = types.ModuleType(PACKAGE)
    package.__path__ = [str(ROOT / "plugins/endfield")]
    sys.modules[PACKAGE] = package

store_module = _load(f"{PACKAGE}.account.store", "plugins/endfield/account/store.py")
gacha_module = _load(f"{PACKAGE}.gacha.service", "plugins/endfield/gacha/service.py")
draw = _load(f"{PACKAGE}.gacha.draw", "plugins/endfield/gacha/draw.py")
models = sys.modules[f"{PACKAGE}.gacha.models"]

PoolAnalysis = models.PoolAnalysis
SixStarEvent = models.SixStarEvent
KeepsakeGift = models.KeepsakeGift
FreePullBatch = models.FreePullBatch
NextReward = models.NextReward
GachaRecord = store_module.GachaRecord
TS = 1_790_000_000
DAY = 86_400


def _role(nickname: str = "示例玩家"):
    return store_module.EndfieldRole(1, 1, "qq", "bind", "100000001234", "1", nickname, "示例服务器", True)


def _six(name: str, position: int, *, interval: int = 50, ts: int = TS, labels=(), up: str = ""):
    return SixStarEvent(name, "池", "角色", ts, item_id=name, interval=interval, pool_position=position,
                        pity_labels=tuple(labels), up_status=up)


def _pool(card_key: str, name: str, kind: str, *, item_type: str = "角色", current: bool = False,
          latest: int = TS, sixes: int = 0, series_key: str = "", **fields) -> PoolAnalysis:
    pool_id, _, version = card_key.partition("#")
    return PoolAnalysis(
        pool_id, name, item_type, fields.pop("total", 100), fields.pop("since", 5),
        latest_ts=latest, is_current=current, paid_total=fields.pop("paid", 100),
        six_stars=fields.pop("six_stars", tuple(_six(f"{name}六星{index}", 100 - index) for index in range(sixes))),
        card_key=card_key, pool_version=int(version or 0), kind_key=kind,
        series_key=series_key or f"pool:{pool_id}", **fields,
    )


def _view(pools, **fields):
    return gacha_module.GachaAnalysis(
        role=fields.pop("role", _role()), total=sum(pool.total for pool in pools), rarity_counts={6: 1},
        pools=tuple(pools), six_stars=(), intervals=(), average_interval=None, last_sync_at=TS,
        complete=True, errors=(), **fields,
    )


def _layout(view, **kwargs):
    columns = draw.build_gacha_columns(view, **kwargs)
    rows = {card.key: draw.render_pool_rows(card) for column in columns for section in column.sections
            for card in section.cards}
    return columns, rows


def _column(columns, key: str):
    return next(column for column in columns if column.spec.key == key)


def _other_section(columns):
    return next(section for column in columns for section in column.sections if section.spec.divider)


def _fake_measure(columns, rows, *, row=50.0, head=110.0, head_cont=60.0, base=20.0,
                  overhead_first=520.0, overhead_cont=260.0):
    pools = {
        key: draw.PoolMeasure(head, head_cont, base, tuple(accumulate([0.0] + [row] * len(items))))
        for key, items in rows.items()
    }
    heads = {(index, cont): 70.0 for index in range(len(columns)) for cont in (False, True)}
    return draw.GachaMeasure(pools, 6.0, 10.0, 60.0, 60.0, 40.0, 50.0, 30.0, 50.0, heads, overhead_first,
                             overhead_cont)


def _heavy_view(*, pools_per_column: int = 14, sixes: int = 9, rerun: bool = True):
    pools = [_pool("special_cur#0", "特许当期", "special", current=True, sixes=sixes, latest=TS + 99 * DAY,
                   small_pity_limit=80, small_pity_progress=10)]
    pools += [_pool(f"special_{index}#0", f"特许历史{index}", "special", sixes=sixes, latest=TS + index * DAY)
              for index in range(pools_per_column)]
    if rerun:
        pools += [_pool(f"rerun_{index}#1", f"重构{index}", "rerun", sixes=sixes // 2, latest=TS + index * DAY,
                        series_key=f"rerun:{index}") for index in range(pools_per_column // 2)]
    pools += [_pool("joint_a#0", "特殊寻访甲", "joint", sixes=3, latest=TS),
              _pool("standard#0", "基础寻访", "standard", sixes=sixes * 3, latest=TS + DAY)]
    pools += [_pool(f"weponbox_{index}#0", f"武库{index}", "weapon_limited", item_type="武器", sixes=sixes,
                    latest=TS + index * DAY) for index in range(pools_per_column)]
    return _view(pools)


class GachaColumnLayoutTests(unittest.TestCase):
    ALL_KINDS = [
        _pool("special_a#0", "特许甲", "special"),
        _pool("rerun_a#1", "重构甲", "rerun", series_key="rerun:a"),
        _pool("joint_a#0", "特殊甲", "joint"),
        _pool("standard#0", "基础寻访", "standard"),
        _pool("beginner#0", "启程寻访", "beginner"),
        _pool("collab#0", "联动寻访", "unknown_char"),
        _pool("weponbox_a#0", "限时甲", "weapon_limited", item_type="武器"),
        _pool("rerun_wpn_a#1", "点绘申领", "weapon_rerun", item_type="武器", series_key="weapon_rerun:a"),
        _pool("weaponbox_constant_a#0", "常驻申领", "weapon_constant", item_type="武器"),
        _pool("odd#0", "奇怪申领", "unknown_weapon", item_type="武器"),
    ]

    def _keys(self, columns):
        return [[[card.pool.pool_id for card in section.cards] for section in column.sections] for column in columns]

    def test_rerun_side_right_puts_rerun_and_other_in_the_last_column(self):
        columns = draw.build_gacha_columns(_view(self.ALL_KINDS), rerun_side="right")
        self.assertEqual([column.spec.key for column in columns], ["special", "weapon", "rerun"])
        self.assertEqual([column.spec.title for column in columns], ["特许寻访", "武器申领", "重构寻访"])
        keys = self._keys(columns)
        self.assertEqual(keys[0], [["special_a"]])
        self.assertEqual(set(keys[1][0]), {"weponbox_a", "rerun_wpn_a", "weaponbox_constant_a", "odd"})
        self.assertEqual(keys[2][0], ["rerun_a"])
        self.assertEqual(set(keys[2][1]), {"joint_a", "standard", "beginner", "collab"})
        self.assertEqual(columns[2].sections[1].spec.divider, "其他寻访")
        self.assertEqual([column.index for column in columns], [0, 1, 2])

    def test_rerun_side_left_puts_rerun_and_other_in_the_first_column(self):
        columns = draw.build_gacha_columns(_view(self.ALL_KINDS), rerun_side="left")
        self.assertEqual([column.spec.key for column in columns], ["rerun", "special", "weapon"])
        keys = self._keys(columns)
        self.assertEqual(keys[0][0], ["rerun_a"])
        self.assertEqual(set(keys[0][1]), {"joint_a", "standard", "beginner", "collab"})
        self.assertEqual(keys[1], [["special_a"]])
        self.assertEqual(set(keys[2][0]), {"weponbox_a", "rerun_wpn_a", "weaponbox_constant_a", "odd"})

    def test_rerun_side_comes_from_settings_and_defaults_to_right(self):
        view = _view(self.ALL_KINDS)
        cases = {"": "special", "right": "special", " LEFT ": "rerun", "middle": "special"}
        for raw, first in cases.items():
            with self.subTest(raw=raw), _endfield(gacha_rerun_side=raw):
                self.assertEqual(draw.build_gacha_columns(view)[0].spec.key, first)
        self.assertEqual(draw.GACHA_RERUN_SIDE_DEFAULT, "right")
        with self.assertRaises(ValueError):
            draw.build_gacha_columns(view, rerun_side="middle")

    def test_side_column_is_narrower_than_the_main_columns(self):
        for side in draw.GACHA_RERUN_SIDES:
            columns = draw.build_gacha_columns(_view(self.ALL_KINDS), rerun_side=side)
            shares = {column.spec.key: column.spec.share for column in columns}
            self.assertEqual(shares["special"], shares["weapon"])
            self.assertLess(shares["rerun"], shares["special"])
            self.assertEqual(shares["rerun"], draw.SIDE_COLUMN_SHARE)

    def test_no_rerun_collapses_to_two_columns_on_both_sides(self):
        pools = [pool for pool in self.ALL_KINDS if pool.kind_key != "rerun"]
        for side in draw.GACHA_RERUN_SIDES:
            with self.subTest(side=side):
                columns = draw.build_gacha_columns(_view(pools), rerun_side=side)
                self.assertEqual([column.spec.key for column in columns], ["special", "weapon"])
                keys = self._keys(columns)
                # 「其他寻访」接在特许寻访下方，两栏宽度相同、没有空的重构栏
                self.assertEqual(keys[0][0], ["special_a"])
                self.assertEqual(set(keys[0][1]), {"joint_a", "standard", "beginner", "collab"})
                self.assertEqual(columns[0].sections[1].spec.divider, "其他寻访")
                self.assertEqual(set(keys[1][0]), {"weponbox_a", "rerun_wpn_a", "weaponbox_constant_a", "odd"})
                self.assertEqual([column.spec.share for column in columns], [1.0, 1.0])
                self.assertFalse(any(section.spec.empty == "暂无重构寻访记录"
                                     for column in columns for section in column.sections))

    def test_weapon_rerun_alone_does_not_make_a_rerun_column(self):
        view = _view([_pool("rerun_wpn_a#1", "点绘申领", "weapon_rerun", item_type="武器",
                            series_key="weapon_rerun:a")])
        self.assertEqual([column.spec.key for column in draw.build_gacha_columns(view)], ["special", "weapon"])

    def test_every_registry_kind_has_a_column(self):
        registry = set(sys.modules[f"{PACKAGE}.gacha.pools"].KINDS_BY_KEY)
        for name, columns in draw.GACHA_LAYOUTS.items():
            mapped = {kind for column in columns for section in column.sections for kind in section.kinds}
            self.assertEqual(mapped, registry - ({"rerun"} if name == "two" else set()), name)

    def test_kind_label_is_hidden_where_the_column_title_says_it(self):
        columns = draw.build_gacha_columns(_view([pool for pool in self.ALL_KINDS if pool.kind_key != "rerun"]))
        special, other = columns[0].sections
        self.assertFalse(special.spec.show_kind)
        self.assertTrue(other.spec.show_kind)
        self.assertTrue(all(section.spec.show_kind for section in columns[1].sections))
        rerun, other = _column(draw.build_gacha_columns(_view(self.ALL_KINDS)), "rerun").sections
        self.assertFalse(rerun.spec.show_kind)
        self.assertTrue(other.spec.show_kind)
        card = rerun.cards[0]
        self.assertNotIn("重构寻访", draw.pool_head(card, show_kind=rerun.spec.show_kind).meta)

    def test_current_first_then_series_adjacent_newest_period_first(self):
        view = _view([
            _pool("rerun_old#1", "流光回响", "rerun", latest=TS + 50 * DAY, series_key="rerun:old"),
            _pool("rerun_x#1", "绚丽异彩", "rerun", latest=TS + 10 * DAY, series_key="rerun:x",
                  series_index=1, series_run_count=2, series_inherited_to=2),
            _pool("rerun_x#2", "绚丽异彩", "rerun", latest=TS + 90 * DAY, series_key="rerun:x", current=True,
                  series_index=2, series_run_count=2),
            _pool("rerun_long#1", "名字很长的重构", "rerun", latest=TS + 30 * DAY, series_key="rerun:long"),
        ])
        cards = _column(draw.build_gacha_columns(view), "rerun").sections[0].cards
        self.assertEqual([card.key for card in cards], ["rerun_x#2", "rerun_x#1", "rerun_old#1", "rerun_long#1"])
        self.assertEqual([card.featured for card in cards], [True, False, False, False])

    def test_rerun_same_pool_id_and_new_pool_id_give_the_same_layout(self):
        def records(second_pool_id: str, second_version: int):
            items = [GachaRecord("role", "server", "rerun_chr_x", "绚丽异彩", "E_CharacterGachaPoolType_Rerun",
                                 str(seq), seq, f"r{seq}", "结果", 4, "角色", pool_version=1) for seq in range(1, 41)]
            items += [GachaRecord("role", "server", second_pool_id, "绚丽异彩", "E_CharacterGachaPoolType_Rerun",
                                  str(seq), 10_000 + seq, f"r{seq}", "结果", 4, "角色", pool_version=second_version)
                      for seq in range(41, 81)]
            return items

        rules = {
            pool_id: sys.modules[f"{PACKAGE}.gacha.assets"].GachaPoolRule(pool_id, ("chr_up",), 0)
            for pool_id in ("rerun_chr_x", "rerun_chr_x_b")
        }
        layouts = []
        for pool_id, version in (("rerun_chr_x", 2), ("rerun_chr_x_b", 1)):
            view = gacha_module.build_gacha_analysis(_role(), records(pool_id, version), [], pool_rules=rules)
            cards = _column(draw.build_gacha_columns(view), "rerun").sections[0].cards
            layouts.append([(card.pool.series_index, card.featured, card.pool.series_inherited_to) for card in cards])
            heads = [draw.pool_head(card, show_kind=True) for card in cards]
            self.assertIn("第 2 期", heads[0].meta)
            self.assertIn("累计已继承至第 2 期", heads[1].meta)
            self.assertEqual([head.current for head in heads], [True, False])
        self.assertEqual(layouts[0], layouts[1])
        self.assertEqual(layouts[0], [(2, True, 0), (1, False, 2)])

    def test_show_standard_off_leaves_only_a_note_and_keeps_totals(self):
        view = _view([
            _pool("standard#0", "基础寻访", "standard", total=210, sixes=2),
            _pool("joint_a#0", "特殊甲", "joint"),
        ], show_standard_pools=False)
        columns, rows = _layout(view)
        other = _other_section(columns)
        self.assertEqual([card.pool.pool_id for card in other.cards], ["joint_a"])
        self.assertEqual([card.pool.pool_id for card in other.hidden], ["standard"])
        # 没有重构池 → 两栏，「其他寻访」在特许寻访栏：暂无特许 → 分组标题 → 卡片 → 隐藏说明
        units = draw.column_units(_column(columns, "special"), {key: len(items) for key, items in rows.items()})
        self.assertEqual([unit.kind for unit in units], ["empty", "divider", "card", "note"])
        self.assertIn("基础寻访已按设置隐藏：210 抽 · 2 个六星，仍计入总数与角色寻访", units[-1].text)
        self.assertEqual(view.total, 310)
        shown = _other_section(draw.build_gacha_columns(view, show_standard=True))
        self.assertEqual({card.pool.pool_id for card in shown.cards}, {"joint_a", "standard"})

    def test_only_hidden_standard_keeps_the_other_section(self):
        view = _view([_pool("standard#0", "基础寻访", "standard", sixes=1)], show_standard_pools=False)
        columns, rows = _layout(view)
        units = draw.column_units(_column(columns, "special"), {key: len(items) for key, items in rows.items()})
        self.assertEqual([unit.kind for unit in units], ["empty", "divider", "note"])
        rerun_view = _view([_pool("standard#0", "基础寻访", "standard", sixes=1),
                            _pool("rerun_a#1", "重构甲", "rerun", series_key="rerun:a")], show_standard_pools=False)
        columns, rows = _layout(rerun_view)
        units = draw.column_units(_column(columns, "rerun"), {key: len(items) for key, items in rows.items()})
        self.assertEqual([unit.kind for unit in units], ["card", "divider", "note"])

    def test_missing_kind_key_falls_back_to_registry_detection(self):
        view = _view([
            PoolAnalysis("special_old", "旧限定", "角色", 10, 0, is_current=True),
            PoolAnalysis("weapon", "武器池", "武器", 20, 0),
            PoolAnalysis("pool", "联合寻访", "角色", 12, 4),
        ])
        columns = draw.build_gacha_columns(view)
        self.assertEqual([card.pool.pool_id for card in columns[0].sections[0].cards], ["special_old"])
        self.assertTrue(columns[0].sections[0].cards[0].featured)
        self.assertEqual([card.pool.pool_id for card in columns[0].sections[1].cards], ["pool"])
        self.assertEqual([card.pool.pool_id for card in columns[1].sections[0].cards], ["weapon"])

    def test_duplicate_card_keys_are_made_unique(self):
        view = _view([PoolAnalysis("same", "甲", "角色", 1, 0), PoolAnalysis("same", "乙", "武器", 1, 0)])
        keys = [card.key for column in draw.build_gacha_columns(view) for section in column.sections
                for card in section.cards]
        self.assertEqual(len(keys), len(set(keys)))


class GachaPityCellTests(unittest.TestCase):
    def _cells(self, pool):
        return draw.build_pity_cells(draw._gacha_cards([pool])[0])

    def test_special_has_three_cells(self):
        cells = self._cells(_pool("special_a#0", "特许", "special", current=True, small_pity_limit=80,
                                  small_pity_progress=67, soft_pity_active=True, soft_pity_start=66,
                                  large_pity_limit=120, large_pity_known=True, large_pity_progress=67,
                                  keepsake_progress=20, keepsake_claims=1))
        self.assertEqual([cell.label for cell in cells], ["距小保底", "距大保底", "距下次信物"])
        self.assertEqual(cells[0].value, "13 抽")
        # 每格只留一行说明（定稿删掉了「特许间共享继承」这类固定规则说明）；软保底仍要写出来
        self.assertEqual(cells[0].note, "进度 67/80 · 第 66 抽起软保底")
        self.assertEqual((cells[1].value, cells[1].note), ("53 抽", "进度 67/120"))
        self.assertEqual((cells[2].value, cells[2].note), ("220 抽", "进度 260/480 · 已赠 1 次"))

    def test_rerun_is_two_by_two_with_large_pity_rush_and_inherited_keepsake(self):
        cells = self._cells(_pool(
            "rerun_x#2", "绚丽异彩", "rerun", current=True, small_pity_limit=80, small_pity_progress=31,
            large_pity_limit=120, large_pity_known=True, large_pity_consumed=True, large_pity_consumed_at=120,
            large_pity_up_name="示例重构UP", rush_thresholds=(30, 60, 90), rush_claimed=3, rush_used=2,
            series_total=260, series_inherited_total=200, keepsake_progress=20, keepsake_claims=1,
        ))
        # 加急招募在定稿里统一写作「免费十连」
        self.assertEqual([cell.label for cell in cells], ["距六星保底", "距大保底", "免费十连", "距下次信物"])
        self.assertEqual((cells[1].value, cells[1].note), ("已消耗", "第120抽获得示例重构UP"))
        self.assertEqual((cells[2].value, cells[2].note), ("已领完", "已获 3/3 次 · 未用 1"))
        self.assertEqual(cells[3].note, "累计 260/480 · 含继承 200 抽")
        self.assertFalse(any("待确认" in cell.value for cell in cells))

    def test_rerun_rush_countdown(self):
        cells = self._cells(_pool("rerun_x#1", "绚丽异彩", "rerun", current=True, small_pity_limit=80,
                                  rush_thresholds=(30, 60, 90), rush_claimed=2, rush_used=2, series_total=64,
                                  rush_next_threshold=90, rush_next_remaining=26))
        self.assertEqual((cells[2].label, cells[2].value), ("距下次免费十连", "26 抽"))
        self.assertEqual(cells[2].note, "累计 64/90 · 已获 2/3 次")

    def test_weapon_limited_two_cells_and_weapon_rerun_two_by_two(self):
        limited = self._cells(_pool(
            "weponbox_a#0", "限时", "weapon_limited", item_type="武器", current=True, small_pity_limit=4,
            small_pity_progress=1, large_pity_limit=80, large_pity_known=True, large_pity_progress=30,
        ))
        self.assertEqual([(cell.label, cell.value) for cell in limited], [("距小保底", "3 次十连"), ("距大保底", "50 抽")])
        rerun = self._cells(_pool(
            "rerun_wpn_a#2", "点绘申领", "weapon_rerun", item_type="武器", current=True, small_pity_limit=4,
            small_pity_progress=2, large_pity_limit=80, large_pity_known=True, large_pity_progress=80,
            six_stars=(SixStarEvent("艺术暴君", "点绘申领", "武器", TS, pool_position=40, up_status="up"),),
            series_claims=26, series_inherited_claims=10,
            next_rewards=(NextReward("up_weapon", "点绘赠礼", 34, 8, "次申领"),
                          NextReward("weapon_box", "武库赠礼", 42, 16, "次申领")),
        ))
        self.assertEqual([cell.label for cell in rerun], ["距小保底", "距大保底", "距武库赠礼", "距点绘赠礼"])
        self.assertEqual((rerun[0].value, rerun[0].note), ("2 次十连", "进度 2/4"))
        self.assertEqual((rerun[1].value, rerun[1].note), ("已触发", "第40抽获得UP"))
        self.assertEqual((rerun[2].value, rerun[2].note), ("16 次申领", "累计 26/42 · 含继承 10 次"))
        self.assertEqual((rerun[3].value, rerun[3].note), ("8 次申领", "累计 26/34 · 含继承 10 次"))

    def test_history_constant_and_other_pools_have_no_cells(self):
        self.assertEqual(self._cells(_pool("special_b#0", "特许旧", "special")), [])
        self.assertEqual(self._cells(_pool("weaponbox_constant_a#0", "常驻", "weapon_constant", item_type="武器",
                                           current=True, small_pity_limit=4)), [])
        self.assertEqual(self._cells(_pool("joint#0", "特殊", "joint", current=True, small_pity_limit=80)), [])

    def test_missing_progress_fields_render_placeholders(self):
        cells = self._cells(_pool("rerun_x#1", "重构", "rerun", current=True))
        self.assertEqual([cell.value for cell in cells], ["--", "无", "--", "240 抽"])


class GachaRowTests(unittest.TestCase):
    def test_rows_order_labels_and_one_key_per_record(self):
        pool = _pool(
            "rerun_x#2", "绚丽异彩", "rerun", current=True, since=7,
            six_stars=(_six("示例重构UP", 120, labels=("大保底",), up="up"), _six("示例常驻角色", 60, labels=("歪",))),
            keepsake_gifts=(KeepsakeGift("示例重构UP的信物", "k", TS, 40, gift_kind="keepsake", series_position=240),),
            free_batches=(FreePullBatch(TS, 10, (), source="rush", threshold=60),
                          FreePullBatch(TS - DAY, 10, (_six("免费六星", 0),), source="rush", threshold=30)),
        )
        card = draw._gacha_cards([pool])[0]
        rows = draw.render_pool_rows(card)
        self.assertEqual([row.kind for row in rows], ["current", "six", "six", "gift", "free", "free"])
        self.assertEqual(len({row.key for row in rows}), len(rows))
        self.assertEqual((rows[0].title, rows[0].value), ("当前累计", "7 抽"))
        self.assertEqual(rows[3].detail, "累计第240抽赠送信物")
        self.assertEqual(rows[3].value, "第240抽")
        # 加急招募也写「免费十连」；小保底 / 大保底不再标，歪了的标在名字后
        self.assertEqual(rows[4].title, "免费十连 · 未出六星")
        self.assertIn("累计 60 抽获得 · 不计保底", rows[4].detail)
        self.assertEqual(rows[5].title, "免费十连 · 免费六星")
        self.assertEqual([row.miss for row in rows[1:3]], [False, True])
        self.assertEqual(rows[1].fraction, 0.625)
        self.assertEqual(draw.render_pool_rows(draw._gacha_cards([replace(pool, since_six_star=1)])[0])[0].fraction,
                         0.08)

    def test_weapon_gift_labels_follow_kind_and_gift_kind(self):
        gifts = (KeepsakeGift("艺术暴君", "w", TS, 180, gift_kind="up_weapon", claim_count=18),
                 KeepsakeGift("自选武库箱", "", TS, 100, gift_kind="weapon_box", claim_count=10))
        rerun = draw._gacha_cards([_pool("rerun_wpn#1", "点绘申领", "weapon_rerun", item_type="武器",
                                         keepsake_gifts=gifts)])[0]
        limited = draw._gacha_cards([_pool("weponbox#0", "限时", "weapon_limited", item_type="武器",
                                           keepsake_gifts=gifts[:1])])[0]
        details = [row.detail for row in draw.render_pool_rows(rerun)]
        self.assertIn("累计第18次申领赠送点绘赠礼", details)
        self.assertIn("累计第10次申领赠送武库赠礼", details)
        self.assertEqual(draw.render_pool_rows(limited)[0].detail, "累计第18次申领赠送UP武器")
        self.assertEqual(draw.render_pool_rows(limited)[0].fallback, "赠送")

    def test_empty_pool_has_a_placeholder_row(self):
        rows = draw.render_pool_rows(draw._gacha_cards([_pool("beginner#0", "启程寻访", "beginner")])[0])
        self.assertEqual([(row.kind, row.title) for row in rows], [("empty", "本池记录中尚无六星")])

    def test_pool_head_drops_the_paid_six_star_count(self):
        card = draw._gacha_cards([_pool("weponbox#0", "月映申领", "weapon_limited", item_type="武器", sixes=3,
                                        free_pull_count=0, paid=60, total=60, since=26)])[0]
        head = draw.pool_head(card, show_kind=True)
        self.assertEqual(head.meta, f"限时申领 · {draw._date(TS)}")
        self.assertNotIn("付费六星", head.meta)
        self.assertEqual(head.lines, ("付费 60 · 免费 0", "垫抽 26"))
        cont = draw.pool_head(card, show_kind=True, rows=12, start=4, end=9, cont=True, prev_page=1)
        self.assertEqual((cont.meta, cont.lines, cont.cont), ("接第 1 页 · 第 5–9 / 12 条", ("全池合计",), True))


class GachaPaginationTests(unittest.TestCase):
    def _paginate(self, view, **measure_kwargs):
        columns, rows = _layout(view)
        measure = _fake_measure(columns, rows, **measure_kwargs)
        units = [draw.column_units(column, {key: len(items) for key, items in rows.items()}) for column in columns]
        pages, info = draw.paginate_gacha(columns, units, measure)
        return columns, rows, measure, pages, info

    def _check_pages(self, rows, measure, pages, cap):
        """每页（开销 + 最高一栏）≤ cap − 余量；每条记录行恰好出现一次。"""
        seen = []
        for page_index, page in enumerate(pages):
            heights = [draw.column_height(units, measure.heads[(index, page_index > 0)], measure)
                       for index, units in enumerate(page)]
            overhead = measure.overhead_cont if page_index else measure.overhead_first
            self.assertLessEqual(overhead + max(heights), cap - draw.GACHA_PAGE_SAFETY + 0.01)
            seen.extend((unit.card.key, row) for units in page for unit in units if unit.kind == "card"
                        for row in range(unit.start, unit.end))
        self.assertEqual(sorted(seen), sorted((key, row) for key, items in rows.items() for row in range(len(items))))
        self.assertEqual(len(seen), len(set(seen)))

    def test_page_height_cap_comes_from_the_module_constant(self):
        columns, rows = _layout(_heavy_view())
        measure = _fake_measure(columns, rows)
        units = [draw.column_units(column, {key: len(items) for key, items in rows.items()}) for column in columns]
        default_pages, _ = draw.paginate_gacha(columns, units, measure)
        self.assertGreater(len(default_pages), 2)
        self._check_pages(rows, measure, default_pages, draw.GACHA_PAGE_MAX_HEIGHT)
        low_pages, info = draw.paginate_gacha(columns, units, measure, max_height=3000)
        self.assertGreater(len(low_pages), len(default_pages))
        self.assertEqual(info["budget_first"], round(3000 - measure.overhead_first - draw.GACHA_PAGE_SAFETY, 1))
        self._check_pages(rows, measure, low_pages, 3000)
        with mock.patch.object(draw, "GACHA_PAGE_MAX_HEIGHT", 3000):
            patched_pages, _ = draw.paginate_gacha(columns, units, measure)
        self.assertEqual(len(patched_pages), len(low_pages))

    def test_two_column_layout_paginates_with_other_section_under_special(self):
        columns, rows, measure, pages, info = self._paginate(_heavy_view(rerun=False))
        self.assertEqual([column.spec.key for column in columns], ["special", "weapon"])
        self.assertGreater(len(pages), 1)
        self.assertTrue(all(len(page) == 2 for page in pages))
        self._check_pages(rows, measure, pages, draw.GACHA_PAGE_MAX_HEIGHT)
        dividers = [unit for page in pages for unit in page[0] if unit.kind == "divider"]
        self.assertEqual([unit.section.spec.divider for unit in dividers if not unit.cont], ["其他寻访"])
        self.assertFalse(any(unit.kind == "divider" for page in pages for unit in page[1]))

    def test_single_page_when_it_fits(self):
        view = _view([_pool("special_a#0", "特许", "special", current=True, sixes=3)])
        _, _, _, pages, info = self._paginate(view)
        self.assertEqual(len(pages), 1)
        self.assertEqual(info["tries"], 0)
        self.assertFalse(any(unit.kind in ("hint", "done") for column in pages[0] for unit in column))

    def test_minimum_page_count_and_balanced_heights(self):
        columns, rows, measure, pages, info = self._paginate(_heavy_view())
        self.assertEqual(len(pages), max(info["column_pages"]))
        # 用最宽松的栏高也装不进 N−1 页：N 是最少页数
        budget_first = draw.GACHA_PAGE_MAX_HEIGHT - measure.overhead_first - draw.GACHA_PAGE_SAFETY
        budget_cont = draw.GACHA_PAGE_MAX_HEIGHT - measure.overhead_cont - draw.GACHA_PAGE_SAFETY
        units = [draw.column_units(column, {key: len(items) for key, items in rows.items()}) for column in columns]
        fewer = [
            draw._pack_column(column, column_units, measure,
                              lambda page: budget_first if page == 0 else budget_cont, len(pages) - 1)
            for column, column_units in zip(columns, units)
        ]
        self.assertIn(None, fewer)
        totals = []
        for page_index, page in enumerate(pages):
            overhead = measure.overhead_cont if page_index else measure.overhead_first
            totals.append(overhead + max(
                draw.column_height(units, measure.heads[(index, page_index > 0)], measure)
                for index, units in enumerate(page)
            ))
        # 统一栏高：各页总高度相差不超过一行记录加一个池头
        self.assertLessEqual(max(totals) - min(totals), 110 + 50 + 6)

    def test_split_rules_continuation_heads_hints_and_dividers(self):
        columns, rows, measure, pages, info = self._paginate(_heavy_view())
        for column_index, column_pages in enumerate(info["column_pages"]):
            for page_index, page in enumerate(pages):
                units = page[column_index]
                kinds = [unit.kind for unit in units]
                if page_index >= column_pages:
                    self.assertEqual(kinds, ["done"])
                    self.assertIn(f"本栏已在第 {column_pages} 页展示完毕", units[0].text)
                    continue
                if page_index < column_pages - 1:
                    self.assertEqual(kinds[-1], "hint")
                    self.assertRegex(units[-1].text, rf"续见第 {page_index + 2} 页")
                    if units[-2].open_end:
                        self.assertIn("本池未完", units[-1].text)
                else:
                    self.assertNotIn("hint", kinds)
                for position, unit in enumerate(units):
                    if unit.kind == "card" and (unit.cont or unit.open_end):
                        self.assertGreaterEqual(len(rows[unit.card.key]), draw.SPLIT_MIN_ROWS)
                        self.assertGreaterEqual(unit.end - unit.start, draw.SPLIT_KEEP_ROWS)
                    if unit.kind == "card" and unit.cont:
                        self.assertGreater(page_index, 0)
                        self.assertEqual(position, 1 if kinds[0] == "divider" else 0)
                    if unit.kind == "divider":       # 分组标题不落单：后面紧跟本组的卡片或说明
                        self.assertLess(position + 1, len(units))
                        self.assertIn(kinds[position + 1], ("card", "note"))
                if page_index and units[0].kind in ("card", "note") and units[0].section.spec.divider:
                    self.fail("续页从「其他寻访」中间开始时必须先补「其他寻访（续）」")
        side = _column(columns, "rerun").index
        split_standard = any(unit.cont for page in pages[1:] for unit in page[side]
                             if unit.kind == "card" and unit.card.kind.key == "standard")
        self.assertTrue(split_standard)
        self.assertTrue(any(page[side][0].kind == "divider" and page[side][0].cont for page in pages[1:]))

    def test_small_cards_move_whole_and_pagination_is_deterministic(self):
        view = _heavy_view(sixes=2)
        first = self._paginate(view)[3]
        second = self._paginate(view)[3]
        self.assertEqual(
            [[[(u.kind, u.card.key if u.card else u.text, u.start, u.end) for u in col] for col in page] for page in first],
            [[[(u.kind, u.card.key if u.card else u.text, u.start, u.end) for u in col] for col in page] for page in second],
        )
        rows = _layout(view)[1]
        for page in first:
            for units in page:
                for unit in units:
                    if unit.kind == "card" and unit.end - unit.start < len(rows[unit.card.key]):
                        self.assertGreaterEqual(len(rows[unit.card.key]), draw.SPLIT_MIN_ROWS)


if __name__ == "__main__":
    unittest.main()
