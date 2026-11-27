"""Render synthetic Endfield currency-log cards (/ef 资源流水) offline, without credentials or the account store.

Usage: .venv/bin/python scripts/render/render_endfield_currency_preview.py
Outputs PNGs and a size report under output/currency-card. Needs the render-server (otae.render.url, see
docs/operations/render_server.md). The "mockup" case has the data of the approved design (style_audit
A_currency_r4, synthetic records) for a side-by-side check; the others are edge cases (no records, one record,
one resource, gain / consume filter, all reasons, long names and thousands, all-history footer note).
"""

from __future__ import annotations

import argparse
import asyncio
import importlib
import io
import json
import sys
import types
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
# Load plugins/endfield as a stand-alone package: its __init__ opens the account store.
PACKAGE = "endfield_currency_preview"
package = types.ModuleType(PACKAGE)
package.__path__ = [str(ROOT / "plugins/endfield")]
sys.modules[PACKAGE] = package
client = importlib.import_module(f"{PACKAGE}.account.client")
service = importlib.import_module(f"{PACKAGE}.account.currency.service")
currency = importlib.import_module(f"{PACKAGE}.rendering.currency")

from otae_bot.infrastructure.rendering.afterglow import close_render_client

START, END = date(2026, 11, 1), date(2026, 11, 15)
ROLE = "夜岚 · CN · UID ****1024"


def reason(label: str, kind: str, count: int, amount: int, code: str = "0"):
    return service.CurrencyReasonSummary(code, label, kind, count, amount)


def summary(currency_type: int, records: int, closing: int | None, opening: int | None, reasons=(), *,
            net: int | None = None):
    gain = sum(row.amount for row in reasons if row.kind == "gain")
    consume = sum(row.amount for row in reasons if row.kind != "gain")
    item = client.CurrencyLogItem(currency_type, 1, "0", 0, 0, 0, 0)
    return service.CurrencyLogSummary(
        currency_type=currency_type, records=(item,) * records, opening=opening, closing=closing,
        gain=gain, consume=consume, net=gain - consume if net is None else net, reasons=tuple(reasons),
    )


def mockup() -> tuple:
    return (
        summary(1, 30, 60, 120, (
            reason("采购中心-源石交易所", "gain", 7, 202), reason("购买月卡立得", "gain", 8, 39),
            reason("源石兑换嵌晶玉", "consume", 5, 292), reason("源石恢复理智", "consume", 10, 10),
        ), net=-60),
        summary(2, 59, 27776, 17296, (
            reason("协议通行证奖励", "gain", 9, 5279), reason("活动中心奖励", "gain", 7, 3374),
            reason("任务奖励", "gain", 8, 2378), reason("源石兑换嵌晶玉", "gain", 11, 2191),
            reason("月卡每日领取", "gain", 9, 894), reason("世界探索奖励", "gain", 8, 859),
            reason("干员寻访", "consume", 7, 3614),
        ), net=10480),
        summary(3, 22, 39, 2556, (
            reason("衍质源石兑换武库配额", "gain", 4, 764), reason("寻访自动兑换找零", "gain", 9, 418),
            reason("武库交易所消耗", "consume", 9, 17564),
        ), net=-2517),
    )


def every_reason() -> tuple:
    """All known reason codes on 嵌晶玉, split between gain and consume (the tallest column real data allows)."""
    rows = [reason(label, "gain" if int(code) % 3 else "consume", int(code) + 1, (int(code) + 1) * 137, code)
            for code, label in service.CHANGE_REASON_NAMES.items()]
    rows.sort(key=lambda row: (row.kind != "gain", -row.amount))
    return (summary(1, 12, 297, 120, rows[:4]), summary(2, 400, 52780, 30111, rows),
            summary(3, 3, 7500, 7000, rows[:2]))


def cases() -> dict[str, tuple[tuple, dict]]:
    designed = mockup()
    one = (summary(2, 1, 80, 0, (reason("邮件领取", "gain", 1, 80),)),)
    long_names = (
        summary(1, 3, 1234567, 987654, (
            reason("未知原因(12345678901234567890)", "gain", 1, 1234567),
            reason("行动手册日常活跃度奖励", "gain", 1, 25),
            reason("信用交易所/活动商店兑换（危机合约「机密圣所」）", "consume", 1, 987654),
        )),
        summary(2, 12345, 9876543, 1234567, (
            reason("信用交易所/活动商店兑换", "gain", 12000, 8765432), reason("干员寻访", "consume", 345, 123456),
        )),
        summary(3, 0, None, None),
    )
    return {
        "mockup": (designed, {}),
        "empty": (tuple(summary(kind, 0, None, None) for kind in (1, 2, 3)), {}),
        "one-record": (one, {}),
        "two-resources": (designed[:2], {}),
        "gain-only": (tuple(summary(row.currency_type, len(row.records), row.closing, row.opening,
                                    [r for r in row.reasons if r.kind == "gain"]) for row in designed),
                      {"change_type": 1}),
        "consume-only": (tuple(summary(row.currency_type, len(row.records), row.closing, row.opening,
                                       [r for r in row.reasons if r.kind != "gain"]) for row in designed),
                         {"change_type": 2}),
        "every-reason": (every_reason(), {}),
        "long-names": (long_names, {"role_label": "一个非常非常长的终末地玩家昵称用于测试表头 · CN · UID 1234567890"}),
        "all-history": (designed, {"period_label": "2025-01-22 ~ 如今", "quota_start": date(2026, 10, 28)}),
        "missing-quota-records": ((designed[0], designed[1], summary(3, 0, None, None)), {}),
    }


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, default=ROOT / "output/currency-card")
    args = parser.parse_args()
    args.output_dir.mkdir(parents=True, exist_ok=True)

    from PIL import Image

    reports = {}
    try:
        for name, (summaries, options) in cases().items():
            kwargs = {"role_label": ROLE, "start": START, "end": END, "change_type": 0, **options}
            pngs = await currency.draw_currency_log_cards(summaries, **kwargs)
            sizes = []
            for index, png in enumerate(pngs, 1):
                suffix = "" if len(pngs) == 1 else f"-{index}"
                (args.output_dir / f"{name}{suffix}.png").write_bytes(png)
                with Image.open(io.BytesIO(png)) as image:
                    sizes.append(list(image.size))
            reports[name] = {"pages": len(pngs), "sizes": sizes,
                             "records": sum(len(item.records) for item in summaries)}
            print(f"{name}: {json.dumps(reports[name], ensure_ascii=False)}")
    finally:
        await close_render_client()
    (args.output_dir / "validation.json").write_text(
        json.dumps(reports, ensure_ascii=False, indent=2) + "\n", encoding="utf-8",
    )


if __name__ == "__main__":
    asyncio.run(main())
