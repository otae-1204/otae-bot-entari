"""Render synthetic Endfield investment cards (/ef 养成统计) offline, without credentials or the account store.

Usage: .venv/bin/python scripts/render/render_endfield_investment_preview.py [--only CASE]
Outputs PNGs (two per case, ``-p1`` / ``-p2``) and a size report under output/investment-card. Needs the
render-server (otae.render.url, see docs/operations/render_server.md). Images come from --akedata (the style
audit's AKEData download, b_real/icons). The "mockup" case has the data of the approved design (style_audit
render_b_investment_real.py: eleven materials, ten operators, real AKEData art) for a side-by-side check; the
others are edge cases (empty account, few operators, many materials, missing images, long names, every rarity,
missing optional data).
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
PACKAGE = "endfield_investment_preview"
package = types.ModuleType(PACKAGE)
package.__path__ = [str(ROOT / "plugins/endfield")]
sys.modules[PACKAGE] = package
models = importlib.import_module(f"{PACKAGE}.account.investment.models")
card = importlib.import_module(f"{PACKAGE}.rendering.investment")

from otae_bot.infrastructure.rendering.afterglow import close_render_client

#: name, count, stamina per item, icon file (the approved design's materials).
MATERIALS = (
    ("协议棱柱", 186, 7.5, "item_char_skill_level_1_6"),
    ("协议圆盘组", 72, 22.5, "item_char_break_stage_3_4"),
    ("轻黯石", 412, 3.3, "item_plant_spcstone_1_1"),
    ("重黯石", 96, 13.3, "item_plant_spcstone_1_3"),
    ("超距辉映管", 18, 40 / 3, "item_char_skill_specialize_1"),
    ("强固模具", 54, 10.0, "item_weapon_break_low"),
    ("荞花", 230, 2.5, "item_plant_moss_1"),
    ("灼壳虫", 88, 5.0, "item_plant_tundra_insect_2"),
    ("三相纳米片", 12, None, "item_char_skill_specialize_5"),
    ("D96钢样品四", 6, None, "item_char_skill_specialize_2"),
    ("象限拟合液", 9, None, "item_char_skill_specialize_4"),
)
#: name, character id, rarity, body / skill / weapon stamina, missing items.
OPERATORS = (
    ("莱万汀", "chr_0016_laevat", 6, 2840.0, 3360.0, 1980.0, ()),
    ("别礼", "chr_0026_lastrite", 6, 2840.0, 2710.5, 1980.0, ()),
    ("佩丽卡", "chr_0004_pelica", 6, 2120.0, 2480.0, 1210.0, ()),
    ("陈千语", "chr_0005_chen", 6, 2120.0, 1640.0, 1210.0, ()),
    ("艾尔黛拉", "chr_0025_ardelia", 5, 1740.0, 1830.0, 980.0, ()),
    ("余烬", "chr_0009_azrila", 5, 1380.0, 1520.0, 640.0, ()),
    ("赛希", "chr_0011_seraph", 5, 980.0, 1210.0, 420.0, ()),
    ("洛茜", "chr_0028_wulfa", 5, 1380.0, 920.0, 0.0, ("洛茜：武器突破",)),
    ("弧光", "chr_0007_ikut", 5, 980.0, 860.0, 420.0, ()),
    ("黎风", "chr_0015_lifeng", 4, 760.0, 610.0, 300.0, ()),
)
CATEGORIES = (
    ("body", "干员本体", 17_140.0, "精英化与等级"),
    ("skill", "技能", 17_100.5, "技能升级与专精"),
    ("weapon", "武器", 9_160.0, "武器突破"),
    ("factory", "基建技能", 420.0, "帝江号技能"),
    ("exp", "经验", 0.0, "仅计经验值"),
)
#: The five categories production builds (account/investment/service.py), with plausible shares.
REAL_CATEGORIES = (
    ("character_level", "干员升级", 13_026.0, "等级经验与折金票"),
    ("character_growth", "干员突破 / 成长节点", 6_513.0, "精英化与天赋、基建节点"),
    ("skills", "技能升级", 10_855.0, "技能等级与专精"),
    ("weapon_level", "武器升级", 8_684.0, "武器经验与折金票"),
    ("weapon_breakthrough", "武器突破", 4_342.5, "突破材料与折金票"),
)


def url(name: str) -> str:
    return f"https://akedata.preview/{name}.png"


def resources(*, images: bool = True):
    return tuple(models.InvestmentResourceView(icon, name, count, url(f"mat_{icon}") if images else "", cost)
                 for name, count, cost, icon in MATERIALS)


def operators(*, images: bool = True):
    return tuple(
        models.InvestmentContributionView(cid, name, url(f"char_{cid}") if images else "", rarity,
                                          body_stamina=body, skill_stamina=skill, weapon_stamina=weapon,
                                          missing=missing)
        for name, cid, rarity, body, skill, weapon, missing in OPERATORS
    )


def mockup(**overrides):
    contributions = operators()
    view = models.AccountInvestmentView(
        nickname="塔卫二巡检员", uid="****5821", server_name="国服", saved_at="2026-11-16 10:24",
        source_revision="v20261112", operator_count=21, equipped_weapon_count=18,
        character_exp=4_826_300, weapon_exp=2_174_900, gold=3_412_850,
        stamina=sum(item.total_stamina for item in contributions),
        categories=tuple(models.InvestmentCategoryView(*row) for row in CATEGORIES),
        resources=resources(), contributions=contributions,
        covered_components=118, expected_components=121,
        missing=("洛茜·武器突破", "狼卫·技能专精", "骏卫·精英化"),
    )
    return replace(view, **overrides)


def edge_cases() -> dict:
    base = mockup()
    many = tuple(replace(item, item_id=f"{item.item_id}_{index}", name=f"{item.name}{index}")
                 for index in range(4) for item in base.resources)
    long_op = replace(base.contributions[4], name="艾尔黛拉·超长名字测试干员",
                      missing=("艾尔黛拉·超长名字测试干员：技能 skill_0025_01 Lv9", "艾尔黛拉·超长名字测试干员：武器等级 80"))
    long_res = replace(base.resources[0], name="一个名字长得放不下的测试材料")
    rarities = tuple(replace(base.contributions[index], rarity=rarity) for index, rarity in enumerate((6, 5, 4, 3, 0)))
    missing = tuple(f"干员{index}：技能 skill_{index:02d}" for index in range(14))
    return {
        "mockup": base,
        "complete": mockup(missing=(), covered_components=121),
        "empty": mockup(operator_count=0, equipped_weapon_count=0, character_exp=0, weapon_exp=0, gold=0, stamina=0.0,
                        categories=tuple(replace(item, stamina=0.0) for item in base.categories), resources=(),
                        contributions=(), covered_components=0, expected_components=0, missing=()),
        "few": mockup(contributions=base.contributions[:3], resources=base.resources[8:]),
        "many-materials": mockup(resources=many),
        "missing-images": mockup(resources=resources(images=False), contributions=operators(images=False)),
        "long-names": mockup(nickname="一个很长很长的管理员昵称测试", resources=(long_res, *base.resources[1:]),
                             contributions=(long_op, *base.contributions[:3]), missing=missing),
        "rarities": mockup(contributions=rarities),
        "missing-data": mockup(server_name="", saved_at="", source_revision="", uid=""),
        "real-categories": mockup(categories=tuple(models.InvestmentCategoryView(*row) for row in REAL_CATEGORIES)),
    }


def contents(akedata: Path) -> dict[str, bytes]:
    icons = akedata / "b_real" / "icons"
    return {url(path.stem): path.read_bytes() for path in icons.glob("*.png")}


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--akedata", type=Path, default=Path("/home/otae/style_audit/akedata"))
    parser.add_argument("--output-dir", type=Path, default=ROOT / "output/investment-card")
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
            pages = await card.render_investment_pages(view, art)
            for index, png in enumerate(pages, 1):
                path = args.output_dir / f"{name}-p{index}.png"
                path.write_bytes(png)
                with Image.open(io.BytesIO(png)) as image:
                    report[f"{name}-p{index}"] = list(image.size)
                print(f"{path.relative_to(ROOT)} {report[f'{name}-p{index}']}")
    finally:
        await close_render_client()
    if not args.only:
        (args.output_dir / "sizes.json").write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n",
                                                    encoding="utf-8")


if __name__ == "__main__":
    asyncio.run(main())
