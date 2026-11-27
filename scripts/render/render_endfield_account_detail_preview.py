"""Render synthetic Endfield account detail cards (/ef 账号) offline, without credentials or the account store.

Usage: .venv/bin/python scripts/render/render_endfield_account_detail_preview.py [--only CASE]
Outputs PNGs and a size report under output/account-detail-card. Needs the render-server (otae.render.url, see
docs/operations/render_server.md). Images come from --akedata (the style audit's AKEData 1.6.4 download,
b_real/icons). The "mockup" case has the data of the approved design (style_audit B_account_detail_final: twelve
operators, real AKEData art, synthetic levels) for a side-by-side check; the others are edge cases (a roster that
paginates, one operator without stats, missing images, long names, every rarity, missing optional data, empty).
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
PACKAGE = "endfield_account_detail_preview"
package = types.ModuleType(PACKAGE)
package.__path__ = [str(ROOT / "plugins/endfield")]
sys.modules[PACKAGE] = package
models = importlib.import_module(f"{PACKAGE}.account.detail.models")
assets = importlib.import_module(f"{PACKAGE}.providers.assets")
card = importlib.import_module(f"{PACKAGE}.rendering.account_detail")

from otae_bot.infrastructure.rendering.afterglow import close_render_client

ELEMENT_COLORS = {"物理": "#969a99", "灼热": "#ec654d", "寒冷": "#2f86c4", "自然": "#77c92f", "电磁": "#f0cf2f"}
ELEMENT_STEMS = {"物理": "physical", "灼热": "fire", "寒冷": "cold", "自然": "nature", "电磁": "pulse"}
#: name, rarity, level, potential, profession, element, weapon type, weapon, weapon rarity,
#: portrait file, weapon file, attack icon weapon, skill slug (the files of the approved design).
ROSTER = (
    ("莱万汀", 6, 90, 2, "近卫", "灼热", "单手剑", "熔铸火焰", 6, "icon_chr_0016_laevat", "wpn_sword_0006", "sword", "laevat"),
    ("别礼", 6, 90, 1, "近卫", "寒冷", "双手剑", "赫拉芬格", 6, "icon_chr_0026_lastrite", "wpn_claym_0013", "claym", "lastrite"),
    ("佩丽卡", 6, 80, 5, "术师", "电磁", "施术单元", "使命必达", 6, "char_chr_0004_pelica", "wpn_funnel_0011", "funnel", "pelica"),
    ("陈千语", 6, 80, 0, "突击", "物理", "单手剑", "仰止", 6, "icon_chr_0005_chen", "wpn_sword_0015", "sword", "chen"),
    ("艾尔黛拉", 5, 80, 3, "辅助", "自然", "施术单元", "爆破单元", 5, "charremote_chr_0025_ardelia", "wpn_funnel_0010", "funnel", "ardelia"),
    ("余烬", 5, 70, 4, "重装", "灼热", "双手剑", "古渠", 5, "char_chr_0009_azrila", "wpn_claym_0014", "claym", "azrila"),
    ("洛茜", 5, 70, 2, "突击", "物理", "单手剑", "钢铁余音", 5, "icon_chr_0028_wulfa", "wpn_sword_0005", "sword", "wulfa"),
    ("赛希", 5, 60, 5, "辅助", "寒冷", "施术单元", "布道自由", 5, "icon_chr_0011_seraph", "wpn_funnel_0012", "funnel", "seraph"),
    ("弧光", 5, 60, 1, "先锋", "电磁", "长柄武器", "嵌合正义", 5, "icon_chr_0007_ikut", "wpn_lance_0004", "sword", "ikut"),
    ("黎风", 4, 60, 5, "近卫", "物理", "长柄武器", "天使杀手", 4, "icon_chr_0015_lifeng", "wpn_lance_0008", "lance", "lifeng"),
    ("狼卫", 5, 50, 0, "术师", "灼热", "手铳", "望乡", 5, "icon_chr_0006_wolfgd", "wpn_pistol_0007", "pistol", "wolfgd"),
    ("骏卫", 5, 40, 2, "近卫", "物理", "单手剑", "坚城铸造者", 5, "char_chr_0029_pograni", "wpn_sword_0007", "sword", "pograni"),
)
EQUIPS = (
    ("护甲", "动火用外骨骼", "item_equip_t4_suit_fire_natr01_body_01"),
    ("护手", "动火用手套", "item_equip_t4_suit_fire_natr01_hand_01"),
    ("配件Ⅰ", "动火用电力匣", "item_equip_t4_suit_fire_natr01_edc_03"),
    ("配件Ⅱ", "动火用隔温板", "item_equip_t4_suit_fire_natr01_edc_04"),
)
SKILLS = (("普通攻击", "attack_{weapon}"), ("战技", "skill_{slug}_01"), ("连携技", "combo_skill_{slug}_01"),
          ("终结技", "ultimate_skill_{slug}_01"))
TACTICAL = "item_bottled_rec_hp_5"
STATS = (
    ("理智", "182 / 240", "约 4 小时 48 分回满"), ("日常", "80 / 100", "活跃度"), ("周常", "1200 / 1500", "分数"),
    ("通行证", "34 / 60", "等级"), ("嵌晶玉", "12,680", "当前持有"), ("源石", "37", "当前持有"),
    ("武库配额", "4,250", "当前持有"),
)


def url(name: str) -> str:
    return f"https://akedata.preview/{name}.png"


def operator(index: int, row: tuple, *, images: bool = True):
    name, rarity, level, potential, prof, element, wtype, weapon, wrarity, portrait, wicon, attack, slug = row
    color = ELEMENT_COLORS[element]
    # The generator's levels (render_b_detail_real.py): Lv9, then the M1–M3 marks and Lv7–Lv8 pills.
    levels = (9 + index % 4, 8 + (index * 3) % 5, 7 + index % 6, 10 + index % 3)
    skills = tuple(
        models.AccountSkillView(label, url("skill_icon_" + stem.format(weapon=attack, slug=slug)) if images else "",
                                level, 12, label, element if position else "物理",
                                color if position else "#969a99", position == 3)
        for position, ((label, stem), level) in enumerate(zip(SKILLS, levels))
    )
    equips = tuple(
        None if (index + slot) % 5 == 4 else models.AccountEquipView(
            slot_label=label, name=equip, icon_url=url(f"item_{icon}") if images else "",
            rarity=5 if slot % 2 else 4, type_label=label, suit_name="动火用")
        for slot, (label, equip, icon) in enumerate(EQUIPS)
    )
    return models.AccountOperatorView(
        name=name, rarity=rarity, level=level, evolve_phase=min(4, level // 20), potential_level=potential,
        profession=prof, element=element, element_color=color, weapon_type=wtype,
        portrait_url=url(portrait) if images else "", skills=skills,
        weapon=models.AccountWeaponView(name=weapon, icon_url=url(f"item_{wicon}") if images else "",
                                        rarity=wrarity, level=level, potential_level=index % 6,
                                        breakthrough_level=min(4, level // 20), type_label=wtype),
        equips=equips,
        tactical_name="优质芽针针剂" if index % 2 == 0 else "",
        tactical_icon_url=url(f"item_{TACTICAL}") if index % 2 == 0 and images else "",
    )


def mockup(**overrides):
    view = models.AccountDetailView(
        nickname="塔卫二巡检员", uid="****5821", server_name="China", level=52, world_level=6, main_mission="余晖未却",
        avatar_url=url("avatar_endmin"), saved_at="2026-11-16 10:24",
        stats=tuple(models.AccountStatView(*stat) for stat in STATS),
        operators=tuple(operator(index, row) for index, row in enumerate(ROSTER)),
    )
    return replace(view, **overrides)


def big_roster(count: int):
    rows = [replace(operator(index, ROSTER[index % len(ROSTER)]), name=f"{ROSTER[index % len(ROSTER)][0]}{index + 1}")
            for index in range(count)]
    return mockup(operators=tuple(rows))


def edge_cases() -> dict:
    base = mockup()
    long_op = replace(base.operators[4], name="艾尔黛拉·超长名字测试干员",
                      weapon=replace(base.operators[4].weapon, name="一把名字长得放不下的测试武器"),
                      equips=tuple(replace(equip, suit_name="很长的套组名字测试") if equip and slot % 2 else equip
                                   for slot, equip in enumerate(base.operators[4].equips)))
    rarities = tuple(replace(base.operators[index % 4], rarity=rarity,
                             weapon=replace(base.operators[index % 4].weapon, rarity=rarity))
                     for index, rarity in enumerate((6, 5, 4, 3, 0)))
    bare = models.AccountOperatorView(name="空白干员")
    no_weapon = replace(base.operators[1], weapon=None, skills=(), tactical_icon_url="", tactical_name="",
                        equips=(None, None, None, None))
    no_potential = replace(base.operators[2], potential_level=None, level=None, element="", profession="")
    return {
        "mockup": base,
        "many": big_roster(130),
        "single": mockup(operators=base.operators[:1], stats=()),
        "missing-images": mockup(avatar_url="", operators=tuple(operator(i, row, images=False)
                                                              for i, row in enumerate(ROSTER[:4]))),
        "long-names": mockup(nickname="一个很长很长的管理员昵称测试", main_mission="一条非常长的主线任务名称用来测试副标题",
                             operators=(long_op, *base.operators[:2])),
        "rarities": mockup(operators=rarities),
        "missing-data": mockup(level=None, world_level=None, main_mission="", server_name="",
                               stats=base.stats[:3], operators=(bare, no_weapon, no_potential)),
        "empty": mockup(operators=(), stats=()),
    }


def contents(akedata: Path) -> dict[str, bytes]:
    icons = akedata / "b_real" / "icons"
    found = {url(path.stem): path.read_bytes() for path in icons.glob("*.png")}
    for element, stem in ELEMENT_STEMS.items():
        for candidate in assets.element_icon_urls(element):
            found[candidate] = (icons / f"icon_charattrtype_{stem}.png").read_bytes()
    return found


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--akedata", type=Path, default=Path("/home/otae/style_audit/akedata"))
    parser.add_argument("--output-dir", type=Path, default=ROOT / "output/account-detail-card")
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
            pages = (card.paginate_operators(view, models.ACCOUNT_DETAIL_PAGE_LIMIT)
                     if len(view.operators) > models.ACCOUNT_DETAIL_PAGE_LIMIT else (view,))
            for index, page in enumerate(pages, 1):
                png = await card.render_account_detail(page, art)
                suffix = f"-p{index}" if len(pages) > 1 else ""
                path = args.output_dir / f"{name}{suffix}.png"
                path.write_bytes(png)
                with Image.open(io.BytesIO(png)) as image:
                    report[f"{name}{suffix}"] = list(image.size)
                print(f"{path.relative_to(ROOT)} {report[f'{name}{suffix}']}")
    finally:
        await close_render_client()
    (args.output_dir / "sizes.json").write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n",
                                                encoding="utf-8")


if __name__ == "__main__":
    asyncio.run(main())
