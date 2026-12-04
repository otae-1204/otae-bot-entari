"""Render the Endfield 活动公告推送 card offline (style_audit C·25 ``after_announcement_r2``).

Usage: .venv/bin/python scripts/render/render_endfield_announcement_preview.py [--cases design ...]

Outputs PNGs and ``validation.json`` under output/announcement-card. Needs the render-server (otae.render.url, see
docs/operations/render_server.md). No credentials, no database: plugins/endfield is loaded as a stand-alone package.
"design" is the approved card's sample digest (style_audit render_c_announcement.py: a monument challenge, a banner,
a maintenance without artwork; artwork from the style audit's local copies).
"""

from __future__ import annotations

import argparse
import asyncio
import importlib
import json
import sys
import types
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from time import perf_counter
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
PACKAGE = "endfield_announcement_preview"
package = types.ModuleType(PACKAGE)
package.__path__ = [str(ROOT / "plugins/endfield")]
sys.modules[PACKAGE] = package
models = importlib.import_module(f"{PACKAGE}.announcements.models")
card = importlib.import_module(f"{PACKAGE}.rendering.announcement")
cc = importlib.import_module(f"{PACKAGE}.rendering.challenge_common")

from otae_bot.infrastructure.rendering.afterglow import close_render_client

AK = Path("/home/otae/style_audit/akedata")
POSTER = AK / "monument_real/deco_highdifficulty_challenge_poster_v1d6.png"
PORTRAIT = AK / "gacha_real/portraits/chr_0037_minghe.png"
OUTPUT = ROOT / "output/announcement-card"


def ts(value: str) -> int:
    return int(datetime.strptime(value, "%Y-%m-%d %H:%M").replace(tzinfo=models.BEIJING).timestamp())


def activity(key: str, title: str, kind: str, summary: str, image: str, start: str, end: str, phases: tuple[str, ...],
             url: str = "https://endfield.hypergryph.com/news/9520", **extra: Any):
    return models.ActivityCard(key=key, title=title, kind=kind, summary=summary, image_url=image,
                               start_at=ts(start) if start else 0, end_at=ts(end) if end else 0,
                               start_hint=extra.get("start_hint", ""), end_hint=extra.get("end_hint", ""),
                               published_at=ts("2026-11-15 11:00"), url=url, phases=phases)


MONUMENT = activity("act_monument_v1d6", "「丰碑留名·魇林」限时挑战开启", "activity",
                    "活动期间完成高难讨伐与蚀刻章挑战，可获得限定荣誉镀层、嵌晶玉及大量养成材料。", "local://poster",
                    "2026-11-16 10:00", "2026-11-25 11:00", ("started",))
BANNER = activity("gacha_minghe_v1d6", "特许寻访「万物更新」· 明河", "banner",
                  "限时寻访即将开启，6★电磁近卫干员「明河」获取概率大幅提升；累计寻访可领取信物与寻访凭证。",
                  "local://portrait", "2026-11-16 11:30", "2026-11-30 11:00", ("start",),
                  "https://endfield.hypergryph.com/news/9521")
MAINTENANCE = activity("maint_v1d6", "11 月 18 日停机维护公告", "maintenance",
                       "服务器将进行例行闪断与热更维护，期间无法登录游戏；维护完成后将通过游戏内邮件发放合成玉及理智补偿。",
                       "", "2026-11-18 11:00", "2026-11-18 13:00", ("maintenance",),
                       "https://endfield.hypergryph.com/news/9522")
ART = {"local://poster": POSTER.read_bytes() if POSTER.is_file() else b"",
       "local://portrait": PORTRAIT.read_bytes() if PORTRAIT.is_file() else b""}


def digest(*cards, now: str = "2026-11-16 11:00"):
    return lambda: models.AnnouncementDigest(cards=tuple(cards), generated_at=ts(now))


def many():
    kinds = ("activity", "banner", "signin", "notice", "activity", "maintenance", "activity", "banner", "signin", "notice")
    cards = [activity(f"k{n}", f"第 {n + 1} 项活动的长长的标题用来看两列时的换行", kind,
                      "活动期间完成指定任务可获得奖励。", "local://poster" if n % 3 == 0 else "",
                      "2026-11-16 10:00", "2026-11-17 09:00" if n == 4 else "2026-11-25 11:00", ("started",))
             for n, kind in enumerate(kinds)]
    return models.AnnouncementDigest(cards=tuple(cards), generated_at=ts("2026-11-16 11:00"))


CASES: dict[str, tuple[str, Callable[[], Any]]] = {
    "design": ("定稿数据 · 活动 / 卡池 / 无配图维护（after_announcement_r2）", digest(MONUMENT, BANNER, MAINTENANCE)),
    "opening": ("同期开启 · 标题「活动开启提醒」、副标写开启时间", digest(MONUMENT, now="2026-11-16 10:05")),
    "pending": ("时间未公布 · 开始 / 结束写「未公布具体时间」，倒计时「截止时间待定」",
                digest(activity("x", "长期活动", "notice", "", "", "", "", ("news",), start_hint="版本更新后"))),
    "many": ("十项 · 1600 宽两列，临期（≤24h）红色", many),
}


def _png_size(png: bytes) -> tuple[int, int]:
    return int.from_bytes(png[16:20], "big"), int.from_bytes(png[20:24], "big")


async def render_case(name: str, output: Path) -> dict:
    started = perf_counter()
    view = CASES[name][1]()
    art = cc.ChallengeArt({key: value for key, value in ART.items() if value})
    document = card.digest_document(view, art)
    built = perf_counter() - started
    tick = perf_counter()
    png = await card.sc.render(document, width=card.card_width(view), label=f"preview {name}")
    (output / f"{name}.png").write_bytes(png)
    return {"title": CASES[name][0], "build_s": round(built, 3), "file": f"{name}.png", "size": list(_png_size(png)),
            "pngBytes": len(png), "render_s": round(perf_counter() - tick, 3)}


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--output-dir", type=Path, default=OUTPUT)
    parser.add_argument("--cases", nargs="*", choices=list(CASES), default=list(CASES))
    args = parser.parse_args()
    args.output_dir.mkdir(parents=True, exist_ok=True)
    reports = {}
    try:
        for name in args.cases:
            reports[name] = report = await render_case(name, args.output_dir)
            print(f"{name}: {report['size'][0]}x{report['size'][1]} ({report['render_s']:.2f}s)")
    finally:
        await close_render_client()
    path = args.output_dir / "validation.json"
    previous = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    previous.update(reports)
    path.write_text(json.dumps(previous, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    asyncio.run(main())
