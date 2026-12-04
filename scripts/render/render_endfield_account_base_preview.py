"""Render synthetic Endfield base cards (/ef 账号 基建) offline, without credentials or the account store.

Usage: .venv/bin/python scripts/render/render_endfield_account_base_preview.py [--only CASE]
Outputs PNGs and a size report under output/account-base-card. Needs the render-server (otae.render.url, see
docs/operations/render_server.md). Avatars come from --akedata (the style audit's AKEData download,
b_real/icons). The "mockup" case has the data of the approved design (style_audit render_b_base_real.py: five
settlements in two regions, four rooms, real AKEData art) for a side-by-side check; "real-categories" has the
rooms, order and skill effects production builds (account/base/service.py); the others are edge cases.
"""

from __future__ import annotations

import argparse
import asyncio
import importlib
import io
import json
import sys
import types
from dataclasses import replace
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
# Load plugins/endfield as a stand-alone package: its __init__ opens the account store.
PACKAGE = "endfield_account_base_preview"
package = types.ModuleType(PACKAGE)
package.__path__ = [str(ROOT / "plugins/endfield")]
sys.modules[PACKAGE] = package
models = importlib.import_module(f"{PACKAGE}.account.base.models")
card = importlib.import_module(f"{PACKAGE}.rendering.account_base")

from otae_bot.infrastructure.rendering.afterglow import close_render_client

CHARS = {
    "佩丽卡": "chr_0004_pelica", "陈千语": "chr_0005_chen", "艾尔黛拉": "chr_0025_ardelia", "赛希": "chr_0011_seraph",
    "黎风": "chr_0015_lifeng", "别礼": "chr_0026_lastrite", "余烬": "chr_0009_azrila", "洛茜": "chr_0028_wulfa",
    "弧光": "chr_0007_ikut", "狼卫": "chr_0006_wolfgd", "莱万汀": "chr_0016_laevat", "伊冯": "chr_0017_yvonne",
}


def url(name: str) -> str:
    return f"https://akedata.preview/char_{CHARS[name]}.png"


def settlement(sid, name, level, current, cap, officer, rate, confidence="high", *, images=True):
    return models.SettlementView(
        sid, name, level, current, cap, f"sig-{sid}", officer, url(officer) if images and officer else "",
        models.SettlementRate(rate, "sampled", confidence, 6, 6 * 3600) if rate else models.SettlementRate(),
    )


def operator(name, mood, skill, effect, drain=7.2, recovery=12.0, *, images=True):
    return models.MoodOperatorView(
        CHARS.get(name, "chr_x"), name, url(name) if images and name in CHARS else "", mood,
        (models.MoodSkillView(skill, f"{skill}：心情相关效果", "", effect),) if skill else (), drain, recovery,
    )


def mockup(*, images: bool = True, **overrides):
    """The approved design's data (render_b_base_real.build_view)."""
    s = lambda *args: settlement(*args, images=images)
    o = lambda *args: operator(*args, images=images)
    regions = (
        models.SettlementRegionView("四号谷地", "domain_1", (
            s("s1", "枢纽区援建点", 5, 8_400, 12_000, "佩丽卡", 620.0),
            s("s2", "谷地通道补给站", 4, 10_000, 10_000, "陈千语", 540.0),
            s("s3", "源石研究园", 3, 2_150, 8_000, "艾尔黛拉", None),
        )),
        models.SettlementRegionView("武陵", "domain_2", (
            s("s4", "天王坪援建点", 4, 5_320, 10_000, "赛希", 480.0),
            s("s5", "武陵城驿站", 2, 960, 6_000, "黎风", 300.0),
        )),
    )
    rooms = (
        models.SpaceshipRoomView(0, "总控中枢", 5, (
            o("佩丽卡", 92.0, "温柔中枢·γ", "恢复 +12%", 7.2, 13.4),
            o("别礼", 64.5, "指挥协调·β", "恢复 +8%"),
        )),
        models.SpaceshipRoomView(1, "制造舱 I", 3, (
            o("余烬", 48.0, "节律工作·γ", "消耗 -18%", 5.9),
            o("洛茜", 22.5, "高效流程·α", ""),
            o("弧光", 75.0, "节律工作·β", "消耗 -12%", 6.3),
        )),
        models.SpaceshipRoomView(2, "培养舱", 2, (o("狼卫", 8.0, "细致培育·α", ""),)),
        models.SpaceshipRoomView(3, "会客室", 1, ()),
    )
    view = models.AccountBaseView("塔卫二巡检员", "****5821", "国服", "2026-11-16 10:24", regions, rooms)
    return replace(view, **overrides)


def real_categories():
    """What production builds: rooms ordered 总控中枢, 会客室, 制造舱 I/II, 培养舱 (service._ROOM_ORDER), up to three
    operators each, effects written 「回复 +N%」/「消耗 -N%」 (service._mood_effect), confidences low to high, and a
    region the colour table does not know (fallback colour)."""
    base = mockup()
    regions = (
        replace(base.regions[0], settlements=(
            *base.regions[0].settlements,
            settlement("s6", "矿脉前哨", 2, 1_200, 6_000, "伊冯", 260.0, "low"),
        )),
        replace(base.regions[1], settlements=(
            settlement("s4", "天王坪援建点", 4, 5_320, 10_000, "赛希", 480.0, "medium"),
            *base.regions[1].settlements[1:],
        )),
        models.SettlementRegionView("未知地区", "domain_9", (
            settlement("s7", "新区援建点", 1, 0, 4_000, "", None),
        )),
    )
    rooms = (
        models.SpaceshipRoomView(0, "总控中枢", 5, (
            operator("佩丽卡", 92.0, "温柔中枢·γ", "回复 +12%", 7.2, 13.44),
            operator("别礼", 64.0, "指挥协调·β", "回复 +8%", 7.2, 13.44),
            operator("莱万汀", 100.0, "炽热统筹·α", "", 7.2, 13.44),
        )),
        models.SpaceshipRoomView(5, "会客室", 2, (operator("陈千语", 35.0, "交际·β", "", 7.2, 13.44),)),
        models.SpaceshipRoomView(1, "制造舱 I", 3, (
            operator("余烬", 48.0, "节律工作·γ", "消耗 -18%", 5.904, 13.44),
            operator("洛茜", 22.5, "高效流程·α", "", 5.904, 13.44),
            operator("弧光", 75.0, "节律工作·β", "消耗 -12%", 5.904, 13.44),
        )),
        models.SpaceshipRoomView(1, "制造舱 II", 2, ()),
        models.SpaceshipRoomView(2, "培养舱", 2, (operator("狼卫", 0.0, "细致培育·α", "", 7.2, 13.44),)),
    )
    return mockup(regions=regions, rooms=rooms)


def edge_cases() -> dict:
    base = mockup()
    full_regions = tuple(
        replace(region, settlements=tuple(replace(item, current_money=item.money_max) for item in region.settlements))
        for region in base.regions
    )
    full_rooms = tuple(
        replace(room, operators=tuple(replace(op, mood_percent=100.0) for op in room.operators)) for room in base.rooms
    )
    long_settlement = replace(base.regions[0].settlements[0], name="一个名字特别特别长的据点援建测试点",
                              current_money=1_234_567, money_max=9_999_999)
    long_operator = operator("别礼", 64.0, "一个名字很长的心情技能·γ", "回复 +12%")
    long_operator = replace(long_operator, name="超长名字测试干员", skills=(
        *long_operator.skills, models.MoodSkillView("另一个很长的心情技能名称·β", "", "", "消耗 -18%")))
    pending = tuple(
        replace(region, settlements=tuple(replace(item, rate=models.SettlementRate(), level=0)
                                          for item in region.settlements))
        for region in base.regions
    )
    no_skill = tuple(
        replace(room, level=0, operators=tuple(replace(op, skills=()) for op in room.operators)) for room in base.rooms
    )
    many_regions = tuple(
        models.SettlementRegionView(f"地区{index}", f"domain_{index}", tuple(
            replace(item, settlement_id=f"{item.settlement_id}-{index}") for item in
            (*base.regions[0].settlements, *base.regions[1].settlements)))
        for index in range(1, 4)
    )
    many_rooms = tuple(
        replace(room, name=f"{room.name}·{index}", operators=base.rooms[1].operators)
        for index in range(1, 4) for room in base.rooms[:2]
    )
    return {
        "mockup": base,
        "real-categories": real_categories(),
        "empty": mockup(regions=(), rooms=()),
        "all-full": mockup(regions=full_regions, rooms=full_rooms),
        "missing-images": mockup(images=False),
        "long-names": mockup(nickname="一个很长很长的管理员昵称测试", regions=(
            replace(base.regions[0], settlements=(long_settlement, *base.regions[0].settlements[1:])),
            base.regions[1]), rooms=(replace(base.rooms[0], name="一个名字很长的测试舱室名称",
                                             operators=(long_operator, *base.rooms[0].operators[1:])),
                                     *base.rooms[1:])),
        "missing-data": mockup(server_name="", saved_at="", uid="", regions=pending, rooms=no_skill),
        "single": mockup(regions=(replace(base.regions[1], settlements=base.regions[1].settlements[:1]),),
                         rooms=base.rooms[3:]),
        "many": mockup(regions=many_regions, rooms=many_rooms),
    }


def contents(akedata: Path) -> dict[str, bytes]:
    icons = akedata / "b_real" / "icons"
    return {url(name): (icons / f"char_{cid}.png").read_bytes() for name, cid in CHARS.items()
            if (icons / f"char_{cid}.png").exists()}


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--akedata", type=Path, default=Path("/home/otae/style_audit/akedata"))
    parser.add_argument("--output-dir", type=Path, default=ROOT / "output/account-base-card")
    parser.add_argument("--only", help="render just this case")
    args = parser.parse_args()
    args.output_dir.mkdir(parents=True, exist_ok=True)
    images = await asyncio.to_thread(contents, args.akedata)
    report = {}
    from PIL import Image

    try:
        for name, view in edge_cases().items():
            if args.only and name != args.only:
                continue
            art = await asyncio.to_thread(card.prepare_art, view, images)
            png = await card.render_account_base(view, art)
            path = args.output_dir / f"{name}.png"
            path.write_bytes(png)
            with Image.open(io.BytesIO(png)) as image:
                report[name] = list(image.size)
            print(f"{path.relative_to(ROOT)} {report[name]}")
    finally:
        await close_render_client()
    if not args.only:
        (args.output_dir / "sizes.json").write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n",
                                                    encoding="utf-8")


if __name__ == "__main__":
    asyncio.run(main())
