"""资源流水卡（Afterglow）：文档内容、数额格式与颜色、类型筛选、空数据、页脚、一张图与调用方接线。"""

from __future__ import annotations

import unittest
from datetime import date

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


    def test_change_type_filter_hides_the_other_group(self):
        gains = texts(document(change_type=1))
        self.assertIn("获取类型", gains)
        self.assertNotIn("消耗类型", gains)
        self.assertIn("类型 获取", gains[2])
        consumes = texts(document(change_type=2))
        self.assertNotIn("获取类型", consumes)
        self.assertIn("消耗类型", consumes)

    def test_multi_currency_charts_use_amounts_and_follow_the_filter(self):
        # 源石的领取次数和金额占比不同。其余币种各只有一种原因，保留明细即可。
        for change_type, title, included, excluded in (
            (0, "获取来源", "83.8%", "96.7%"),
            (1, "获取来源", "83.8%", "96.7%"),
            (2, "消耗去向", "96.7%", "83.8%"),
        ):
            with self.subTest(change_type=change_type):
                doc = document(change_type=change_type)
                content = texts(doc)
                chart = content[content.index(title):content.index("流水类型明细")]
                self.assertIn(included, chart)
                self.assertNotIn(excluded, chart)
                self.assertNotIn("100.0%", chart)
                self.assertNotIn("data:image/svg", str(doc))

    def test_single_currency_separates_gain_and_spend_and_omits_one_reason(self):
        content = texts(document(SUMMARIES[:1]))
        chart = content[content.index("源石收支分布"):content.index("流水类型明细")]
        self.assertIn("83.8%", chart)
        self.assertIn("96.7%", chart)
        one = texts(document(SUMMARIES[1:2]))
        self.assertIn("干员寻访", one)
        self.assertNotIn("嵌晶玉收支分布", one)
        self.assertNotIn("100.0%", one)

    def test_small_sources_stay_in_the_total_and_detail(self):
        rows = [reason(label, "gain", 1, value) for label, value in (
            ("日常活跃", 2000), ("任务奖励", 1900), ("活动中心奖励", 1800), ("邮件领取", 1600),
            ("世界探索奖励", 1400), ("副本奖励", 1300),
        )]
        content = texts(document((summary(2, len(rows), 10000, 0, rows),)))
        chart = content[content.index("获取来源"):content.index("流水类型明细")]
        # 两个小项合计 27%，高于最大的单一来源 20%，仍排在具体来源之后。
        self.assertIn("20.0%", chart)
        self.assertIn("27.0%", chart)
        self.assertIn("2,700", chart)
        self.assertGreater(chart.index("其余 2 项"), chart.index("邮件领取"))
        self.assertNotIn("副本奖励", chart)
        detail = content[content.index("流水类型明细"):]
        for item in rows:
            self.assertIn(item.label, detail)

    def test_no_records(self):
        empty = tuple(summary(kind, 0, None, None) for kind in (1, 2, 3))
        content = texts(document(empty))
        self.assertIn("0", content)
        self.assertIn("--", content)
        self.assertIn("期末 · 期初 --", content)
        self.assertIn("所选时间段内没有流水记录", content)
        self.assertNotIn("获取类型", content)


if __name__ == "__main__":
    unittest.main()
