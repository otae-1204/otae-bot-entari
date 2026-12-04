"""Render synthetic Endfield missing-medal cards (/ef 奖章 缺章) offline, without credentials or the medal store.

Usage: .venv/bin/python scripts/render/render_endfield_medal_missing_preview.py
Outputs PNGs and a size report under output/medal-missing-card. Needs the render-server
(otae.render.url, see docs/operations/render_server.md). The "mockup" case has the data of the approved
design (style_audit A_medal_missing_real_r5: AKEData 1.6.4 medals, synthetic player progress, a nine-medal
wall with slot 7 unused) for a side-by-side check; the others are edge cases (all collected, one section,
many medals over several pages, long text, missing art, wall states).

Medal art is the AKEData original the asset lane caches (``<achv id>_lv<level>[_plating].png``, 400px square),
read from --icon-dir (default output/medal-missing-real-icons). A missing file shows the 「无图」 fallback
(in the wall: dashed outline and 「图标暂缺」).
"""

from __future__ import annotations

import argparse
import asyncio
import base64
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
PACKAGE = "endfield_medal_missing_preview"
package = types.ModuleType(PACKAGE)
package.__path__ = [str(ROOT / "plugins/endfield")]
sys.modules[PACKAGE] = package
models = importlib.import_module(f"{PACKAGE}.catalog.models")
akedata = importlib.import_module(f"{PACKAGE}.providers.akedata")
medal_common = importlib.import_module(f"{PACKAGE}.rendering.medal_common")
medal_missing = importlib.import_module(f"{PACKAGE}.rendering.medal_missing")

from otae_bot.infrastructure.rendering.afterglow import close_render_client

#: (group, icon, next icon, name, category, upgradable, platable, description, condition, next description,
#: next condition): the medals of the approved design, in view order (icons without ``.png``).
MOCKUP = (
    # not_obtained
    ('not_obtained', 'achv_adv_wuling_blackhole_clean_lv03', '', '裂隙缝合奖章', '地区奖章', False, False, '现实的裂痕被您缝合，人心中的创伤被您治愈。', '于北部禁区消灭5个裂隙', '', ''),
    ('not_obtained', 'achv_adv_wuling_arrow_lv02', '', '“安玛的指引”', '地区奖章', False, False, '白矢破空，得益于安玛的馈赠，您已击碎所有迷雾。', '使用提弗洛斯的弓箭，击破雪松林所有的符文', '', ''),
    ('not_obtained', 'achv_adv_wuling_minimap_1_lv02', '', '遂明储藏家奖章', '地区奖章', False, False, '您已开启了遂明的所有储藏箱。哪怕它们只存在于往昔的故事之中。', '于遂明开启28个储藏箱', '', ''),
    ('not_obtained', 'achv_adv_wuling_campfire_4_lv01', '', '锚定武陵奖章·Ⅳ', '地区奖章', False, False, '您已更深度地唤醒了武陵的协议网络。即便它身在异境。', '于雪松林和祀的画解锁18个协议传送点', '', ''),
    ('not_obtained', 'achv_adv_wuling_ether_4_lv02', '', '“碎片的重聚”·Ⅳ', '地区奖章', False, False, '初始之物的大量遗失片段正于您手中重聚。或许它们仅是异境的几缕光影，但这些旧物仍理应归顺于您。', '于雪松林和祀的画收集41个醚质', '', ''),
    ('not_obtained', 'achv_adv_wuling_box_4_lv02', '', '异境储藏家奖章', '地区奖章', False, False, '您已开启了武陵的大部分储藏箱。您回收了不少飘散的光点。', '于雪松林和祀的画开启140个储藏箱', '', ''),
    ('not_obtained', 'achv_adv_wuling_password_lv02', '', '“妙笔连珠”', '地区奖章', False, False, '您解开了祀留下的诸多小谜题。久在画中游，须知墨魉亦有童心。', '于祀的画中解开11个灯柱机关', '', ''),
    ('not_obtained', 'achv_adv_wuling_paint_lv02', '', '“补画匠”', '地区奖章', False, False, '您从那些贪吃的小家伙口中找回了画卷缺失的部分。巧施妙手，换得画中太平。', '于祀的画中还原16副祀的旧作', '', ''),
    # not_maxed
    ('not_maxed', 'achv_fac_spaceship_fever_point_lv02', 'achv_fac_spaceship_fever_point_lv03', '深情厚谊奖章', '建设奖章', True, False, '您结识了多位性命相托的伙伴。\n您拥有吸引同行者的能力。', '累计将10名干员信赖度提升至100%', '您结识了许多性命相托的伙伴。\n终有一日，这颗星球都将信任您。', '累计将20名干员信赖度提升至100%'),
    ('not_maxed', 'achv_fac_coupon_tundra_lv02', 'achv_fac_coupon_tundra_lv03', '谷地调度专家奖章', '建设奖章', True, False, '您已获得了许多谷地调度券。', '累计获得40,000,000张谷地调度券', '您已获得了大量谷地调度券。\n越多的票券出现在您手中，就代表着越多的人获得了急需的物资，您厥功至伟。', '累计获得80,000,000张谷地调度券'),
    ('not_maxed', 'achv_fac_blackbox_1_lv02', 'achv_fac_blackbox_1_lv03', '模拟空间奖章', '建设奖章', True, False, '您完成了许多模拟空间。', '累计手动完成10个模拟空间', '您完成了大量模拟空间，感谢您对工业知识的热情。', '累计手动完成20个模拟空间'),
    # not_plated
    ('not_plated', 'achv_fac_domain_shop_lv02', 'achv_fac_domain_shop_lv02_plating', '稳定出售奖章', '建设奖章', False, True, '您已成功出售了多次物资。\n仰赖于您的直觉与敏锐观察能力，在您的及时调度下，各地都没有出现物资持续严重匮乏的情况。', '在物资调度累计进行15次物资出售', '您已成功出售了多次物资。\n仰赖于您的直觉与敏锐观察能力，在您的及时调度下，各地都没有出现物资持续严重匮乏的情况。', '在1次物资出售中，对应货物的卖出收益率大于等于500%'),
    ('not_plated', 'achv_fac_domain_depot_lv02', 'achv_fac_domain_depot_lv02_plating', '货物运送奖章', '建设奖章', False, True, '您已完成了多次货物运送。\n即便拥有协议技术，但在运输货物上，您仍坚持亲力亲为，这令您的“客户们”无比感动。', '累计完成20次货物运送', '您已完成了多次货物运送。\n即便拥有协议技术，但在运输货物上，您仍坚持亲力亲为，这令您的“客户们”无比感动。', '在不损失货物完整度的情况下，累计完成20次精密制品货箱（极易损）的运送'),
    ('not_plated', 'achv_fac_kite_station_lv02', 'achv_fac_kite_station_lv02_plating', '环境监测奖章', '建设奖章', False, True, '您已进行了多次环境监测。\n武陵方面代受保护的动物向您表示感谢。', '累计完成5次环境监测委托', '您已进行了多次环境监测。\n武陵方面代受保护的动物向您表示感谢。', '完成武陵城郊监测终端的生态总录进度'),
)
#: (slot, name, icon, plated): the approved design's wall; slot 7 is unused.
WALL = (
    (1, "“枯枝忿怒，复归凋零”", "achv_bat_defeat_ruanyi_lv03_plating", True),
    (2, "锚定武陵奖章·Ⅰ", "achv_adv_wuling_campfire_1_lv01", False),
    (3, "“熄灭火炬”", "achv_bat_defeat_fdcentur_lv03_plating", True),
    (4, "锚定谷地奖章", "achv_adv_tundra_campfire_lv02", False),
    (5, "“星体的残肢”", "achv_bat_defeat_agtrinit_lv03_plating", True),
    (6, "“碎片的再会”", "achv_adv_tundra_ether_lv03", False),
    (8, "谷地储藏家奖章", "achv_adv_tundra_box_lv03", False),
    (9, "“征服者的遗恨”", "achv_bat_defeat_nefarp_lv03_plating", True),
    (10, "“Delta救星”", "achv_adv_tundra_fixablerobot_lv03", False),
)


def url(icon: str) -> str:
    return f"{akedata.AKEDATA_ICON_BASE}/{icon}.png" if icon else ""


def mockup_view():
    groups: dict[str, list] = {"not_obtained": [], "not_maxed": [], "not_plated": []}
    for (group, icon, next_icon, name, category, upgradable, platable, description, condition, next_description,
         next_condition) in MOCKUP:
        groups[group].append(models.MedalItemView(
            medal_id=icon.rsplit("_lv", 1)[0], name=name, category_name=category, can_be_upgraded=upgradable,
            can_be_plated=platable, description=description, condition=condition, icon_url=url(icon),
            next_description=next_description, next_condition=next_condition, next_icon_url=url(next_icon),
        ))
    wall = [models.MedalWallItemView(slot=slot, name=name, icon_url=url(icon), plated=plated,
                                     fallback_icon_url=url(icon) if plated else "")
            for slot, name, icon, plated in WALL]
    return models.MedalMissingView(
        nickname="夜岚", uid="****1024", server_name="国服", snapshot_version="1.6", total_count=174,
        owned_count=166, level_counts={1: 29, 2: 78, 3: 59}, shown_count=14, wall=wall,
        not_obtained_count=len(groups["not_obtained"]), not_maxed_count=len(groups["not_maxed"]),
        not_plated_count=len(groups["not_plated"]), **groups,
    )


def cases() -> dict[str, object]:
    mockup = mockup_view()
    obtained, maxed = mockup.not_obtained, mockup.not_maxed
    many = [replace(medal, medal_id=f"{medal.medal_id}#{index}") for index in range(12) for medal in obtained][:83]
    long = replace(
        obtained[4], name="“碎片的重聚”·Ⅳ 超长奖章名称用于测试换行与截断效果的示例",
        description=obtained[4].description * 3, condition=obtained[4].condition * 3,
    )
    long_pair = replace(maxed[1], next_description=maxed[1].next_description * 2,
                        next_condition=maxed[1].next_condition * 2)
    return {
        "mockup": mockup,
        "all-collected": replace(mockup, owned_count=174, not_obtained=[], not_maxed=[], not_plated=[],
                                 not_obtained_count=0, not_maxed_count=0, not_plated_count=0, shown_count=0),
        "one-section": replace(mockup, not_obtained=[], not_maxed=[], not_obtained_count=0, not_maxed_count=0,
                               shown_count=3, owned_count=174),
        "one-obtained": replace(mockup, not_obtained=obtained[:1], not_obtained_count=1, not_maxed=maxed[:1],
                                not_maxed_count=1, not_plated=[], not_plated_count=0, shown_count=2, wall=[]),
        "many": replace(mockup, not_obtained=many, not_obtained_count=120, not_maxed=maxed * 4,
                        not_maxed_count=12, shown_count=len(many) + 12 + 3, truncated=True, owned_count=40),
        "long-text": replace(mockup, nickname="长昵称测试・" * 6, not_obtained=[long, obtained[0], long],
                             not_obtained_count=3, not_maxed=[long_pair], not_maxed_count=1, shown_count=7),
        "missing-art": replace(mockup, not_obtained=[replace(medal, icon_url="https://example.invalid/x.png")
                                                     for medal in obtained[:3]], not_obtained_count=3,
                               not_maxed=[replace(maxed[0], next_icon_url="")], not_maxed_count=1,
                               wall=[replace(item, icon_url="", fallback_icon_url="") for item in mockup.wall[:2]]
                               + mockup.wall[2:], shown_count=7),
        "wall-partial": replace(mockup, wall=[item for item in mockup.wall if item.slot in (1, 4, 9)]),
        "wall-few-empty": replace(mockup, wall=[item for item in mockup.wall if item.slot not in (2, 10)]),
    }


def icons_for(view, icon_dir: Path) -> tuple[dict[str, str], dict[str, str]]:
    def read(urls):
        found = {}
        for item in urls:
            path = icon_dir / item.rsplit("/", 1)[1] if item else None
            if path is not None and path.is_file():
                found[item] = "data:image/png;base64," + base64.b64encode(path.read_bytes()).decode()
        return found

    medals = [medal for _, medal in medal_missing.entries(view)]
    listed = read([url for medal in medals for url in (medal.icon_url, medal.next_icon_url)])
    wall = read([url for item in view.wall for url in (item.icon_url, item.fallback_icon_url)])
    return medal_common.fitted_icons(listed), medal_common.fitted_icons(wall, medal_missing.WALL_ICON)


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, default=ROOT / "output/medal-missing-card")
    parser.add_argument("--icon-dir", type=Path, default=ROOT / "output/medal-missing-real-icons")
    parser.add_argument("--only", help="render just this case")
    args = parser.parse_args()
    args.output_dir.mkdir(parents=True, exist_ok=True)

    from PIL import Image

    reports = {}
    grades = medal_common.grade_icons()
    try:
        for name, card in cases().items():
            if args.only and name != args.only:
                continue
            icons, wall_icons = icons_for(card, args.icon_dir)
            chunks = medal_missing.paginate(medal_missing.entries(card))
            sizes = []
            for page, chunk in enumerate(chunks, 1):
                document = medal_missing.medal_missing_document(card, chunk, page=page, pages=len(chunks),
                                                                icons=icons, wall_icons=wall_icons, grades=grades)
                png = await medal_missing.ef.render(document, pixel_ratio=medal_missing.mc.PIXEL_RATIO,
                                                    label=f"medal-missing-preview {name} p{page}")
                suffix = f"-p{page}" if len(chunks) > 1 else ""
                (args.output_dir / f"{name}{suffix}.png").write_bytes(png)
                with Image.open(io.BytesIO(png)) as image:
                    sizes.append(list(image.size))
            reports[name] = {"pages": len(chunks), "sizes": sizes, "medals": len(medal_missing.entries(card)),
                             "icons": len(icons), "wall": len(card.wall)}
            print(f"{name}: {json.dumps(reports[name], ensure_ascii=False)}")
    finally:
        await close_render_client()
    (args.output_dir / "validation.json").write_text(
        json.dumps(reports, ensure_ascii=False, indent=2) + "\n", encoding="utf-8",
    )


if __name__ == "__main__":
    asyncio.run(main())
