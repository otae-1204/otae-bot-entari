"""资源流水卡（Afterglow）：文档内容、数额格式与颜色、类型筛选、空数据、页脚、一张图与调用方接线。"""

from __future__ import annotations

import asyncio
import json
import unittest
from datetime import date
from unittest import mock

from plugins.endfield.account import handlers as account_handlers
from plugins.endfield.account.client import CurrencyLogItem
from plugins.endfield.account.currency.service import (
    CurrencyLogSummary,
    CurrencyReasonSummary,
)
from plugins.endfield.rendering import currency

ITEM = CurrencyLogItem(1, 1, "0", 0, 0, 0, 0)


def reason(label: str, kind: str, count: int, amount: int) -> CurrencyReasonSummary:
    return CurrencyReasonSummary("0", label, kind, count, amount)


def summary(currency_type: int, records: int, closing, opening, reasons=(), net=None) -> CurrencyLogSummary:
    gain = sum(row.amount for row in reasons if row.kind == "gain")
    consume = sum(row.amount for row in reasons if row.kind != "gain")
    return CurrencyLogSummary(currency_type, (ITEM,) * records, opening, closing, gain, consume,
                              gain - consume if net is None else net, tuple(reasons))


SUMMARIES = (
    summary(1, 30, 60, 120, (reason("采购中心-源石交易所", "gain", 7, 202), reason("购买月卡立得", "gain", 8, 39),
                             reason("源石兑换嵌晶玉", "consume", 5, 292), reason("源石恢复理智", "consume", 10, 10)),
            net=-60),
    summary(2, 59, 27776, 17296, (reason("协议通行证奖励", "gain", 9, 14975), reason("干员寻访", "consume", 7, 3614)),
            net=10480),
    summary(3, 22, 39, 2556, (reason("衍质源石兑换武库配额", "gain", 4, 1182),
                              reason("武库交易所消耗", "consume", 9, 17564)), net=-2517),
)
OPTIONS = {"role_label": "夜岚 · CN · UID ****1024", "start": date(2026, 11, 1), "end": date(2026, 11, 15),
           "change_type": 0}


def walk(node):
    yield node
    for child in node.get("children", ()):
        yield from walk(child)


def document(summaries=SUMMARIES, **options):
    return currency.currency_log_document(summaries, **{**OPTIONS, **options}).to_dict()


def texts(doc) -> list[str]:
    return [node["content"] for node in walk(doc["root"]) if node.get("type") == "Text"]


def color_of(doc, content: str) -> str:
    return next(node["style"]["color"] for node in walk(doc["root"])
                if node.get("type") == "Text" and node["content"] == content)


class CurrencyDocumentTests(unittest.TestCase):
    def test_header_summary_detail_and_footer(self):
        content = texts(document())
        for expected in ("ENDFIELD / OFFICIAL", "资源流水汇总",
                         "夜岚 · CN · UID ****1024 · 2026-11-01 ~ 2026-11-15 · 类型 全部", "111", "条",
                         "源石", "30 条", "60", "期末 · 期初 120", "获取", "+241", "消耗", "−302", "净变化",
                         "−60", "嵌晶玉", "27,776", "期末 · 期初 17,296", "+10,480",
                         "流水类型明细", "按获取 / 消耗原因合计", "按原因汇总 · 4 类", "获取类型", "消耗类型",
                         "采购中心-源石交易所", "7 次", "+202", "源石恢复理智", "10 次", "−10",
                         "武库交易所消耗", "−17,564", "数据来自官方资源流水接口", currency.RANGE_NOTE):
            self.assertIn(expected, content)
        # 页脚不重复表头与统计格里的数（§6）。
        self.assertNotIn("111", content[content.index("数据来自官方资源流水接口"):])

    def test_watermark_and_accent_line(self):
        header = document()["root"]["children"][0]
        self.assertEqual(header["style"]["border"]["bottom"], {"width": 7, "color": "accent"})
        self.assertTrue(header["background"][0]["src"].startswith("data:image/png"))

    def test_amount_colours(self):
        doc = document()
        self.assertEqual(color_of(doc, "+241"), currency.GAIN)
        self.assertEqual(color_of(doc, "−302"), currency.CONSUME)
        self.assertEqual(color_of(doc, "+10,480"), currency.NET_UP)
        self.assertEqual(color_of(doc, "−60"), currency.CONSUME)

    def test_signed_numbers(self):
        self.assertEqual(currency.signed(1234), "+1,234")
        self.assertEqual(currency.signed(-1234), "−1,234")
        self.assertEqual(currency.signed(0), "0")

    def test_change_type_filter_hides_the_other_group(self):
        gains = texts(document(change_type=1))
        self.assertIn("获取类型", gains)
        self.assertNotIn("消耗类型", gains)
        self.assertIn("类型 获取", gains[2])
        consumes = texts(document(change_type=2))
        self.assertNotIn("获取类型", consumes)
        self.assertIn("消耗类型", consumes)

    def test_no_records(self):
        empty = tuple(summary(kind, 0, None, None) for kind in (1, 2, 3))
        content = texts(document(empty))
        self.assertIn("0", content)
        self.assertIn("--", content)
        self.assertIn("期末 · 期初 --", content)
        self.assertIn("所选时间段内没有流水记录", content)
        self.assertNotIn("获取类型", content)

    def test_resource_without_records_beside_others(self):
        content = texts(document((SUMMARIES[0], summary(3, 0, None, None))))
        self.assertIn("无获取记录", content)
        self.assertIn("无消耗记录", content)

    def test_all_history_note_goes_to_the_footer(self):
        content = texts(document(period_label="2025-01-22 ~ 如今", quota_start=date(2026, 10, 28)))
        self.assertIn("夜岚 · CN · UID ****1024 · 2025-01-22 ~ 如今 · 类型 全部", content)
        self.assertIn(f"武库配额最早 2026-10-28；{currency.RANGE_NOTE}", content)

    def test_number_columns_fit_their_widest_cell(self):
        # Whole-pixel glyph advances, as Chrome sized the design's columns.
        self.assertEqual(currency.text_width("+5,279", 17, 700), 55)
        self.assertEqual(currency.text_width("11 次", 14), 34)

    def test_no_local_paths(self):
        dumped = json.dumps(document(), ensure_ascii=False)
        self.assertNotIn("file:", dumped)
        self.assertNotIn("http", dumped)


class CurrencyDrawTests(unittest.TestCase):
    def test_draw_renders_one_page(self):
        render = mock.AsyncMock(return_value=b"png")
        with mock.patch.object(currency.ef, "render", render):
            pngs = asyncio.run(currency.draw_currency_log_cards(SUMMARIES, **OPTIONS))
        self.assertEqual(pngs, (b"png",))
        render.assert_awaited_once()
        self.assertEqual(render.await_args.kwargs["label"], "currency-log")

    def test_handlers_use_the_afterglow_card(self):
        self.assertIs(account_handlers.draw_currency_log_cards, currency.draw_currency_log_cards)


if __name__ == "__main__":
    unittest.main()
