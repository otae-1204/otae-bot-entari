"""Render synthetic Endfield medal statistics cards (/ef 奖章) offline, without the medal snapshot store.

Usage: .venv/bin/python scripts/render/render_endfield_medal_stats_preview.py
Outputs PNGs and a size report under output/medal-stats-card. Needs the render-server
(otae.render.url, see docs/operations/render_server.md). The "mockup" case has the data of the approved
design (style_audit A_medal_stats_real_r3: AKEData 1.6.4 against 1.5.3, 20 new medals) for a side-by-side
check.

Medal art is the AKEData original the asset lane caches (``<achv id>_lv<max level>.png``, 400px square),
read from --icon-dir (default output/medal-stats-real-icons). A missing file shows the 「无图」 fallback.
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
PACKAGE = "endfield_medal_stats_preview"
package = types.ModuleType(PACKAGE)
package.__path__ = [str(ROOT / "plugins/endfield")]
sys.modules[PACKAGE] = package
models = importlib.import_module(f"{PACKAGE}.catalog.models")
akedata = importlib.import_module(f"{PACKAGE}.providers.akedata")
medal_stats = importlib.import_module(f"{PACKAGE}.rendering.medal_stats")

from otae_bot.infrastructure.rendering.afterglow import close_render_client

#: (achv id, max level, name, category, upgradable, platable, description, condition): the 20 medals
#: AKEData 1.6.4 added over 1.5.3, in snapshot order.
MOCKUP = (
    ("achv_adv_wuling_campfire_4", 1, "锚定武陵奖章·Ⅳ", "地区奖章", False, False,
     "您已更深度地唤醒了武陵的协议网络。即便它身在异境。", "于雪松林和祀的画解锁18个协议传送点"),
    ("achv_adv_wuling_ether_4", 2, "“碎片的重聚”·Ⅳ", "地区奖章", False, False,
     "初始之物的大量遗失片段正于您手中重聚。或许它们仅是异境的几缕光影，但这些旧物仍理应归顺于您。",
     "于雪松林和祀的画收集41个醚质"),
    ("achv_adv_wuling_box_4", 2, "异境储藏家奖章", "地区奖章", False, False,
     "您已开启了武陵的大部分储藏箱。您回收了不少飘散的光点。", "于雪松林和祀的画开启140个储藏箱"),
    ("achv_adv_wuling_password", 2, "“妙笔连珠”", "地区奖章", False, False,
     "您解开了祀留下的诸多小谜题。久在画中游，须知墨魉亦有童心。", "于祀的画中解开11个灯柱机关"),
    ("achv_adv_wuling_paint", 2, "“补画匠”", "地区奖章", False, False,
     "您从那些贪吃的小家伙口中找回了画卷缺失的部分。巧施妙手，换得画中太平。", "于祀的画中还原16副祀的旧作"),
    ("achv_hide_spaceship_v1d6", 1, "“得见南山”", "奇想奖章", False, False,
     "几经辗转，终于得见人类科技所凝成的最高山峰。", "到达观景浮岛"),
    ("achv_hide_accidental_injury", 1, "“非自愿渡劫”", "奇想奖章", False, False,
     "或许这只是解燥用来消解暑气的一片好心？", "与解燥战斗时，被雷雨云的雷电命中陷入眩晕"),
    ("achv_hide_three_dragon", 1, "“最帅气的龙”", "奇想奖章", False, False,
     "好吧，它们仍在为谁更帅气吵个不停。", "找齐所有线条简单的龙形墨魉"),
    ("achv_fac_inn_management", 2, "老饕悦服奖章", "建设奖章", False, True,
     "这武陵已经没有哪个食客能在缘缘庄中挑战您的美食妙法。", "累计在5个不同主题中达到5星经营评星（不含试营业）"),
    ("achv_bat_hard_8", 2, "“深林呓语”", "技艺奖章", False, True,
     "您聆听了深林的愤怒低语，您再一次于丰碑上刻下了自己的名字。", "在「影拓丰碑」中，通关普通模式“深林呓语”的所有关卡"),
    ("achv_bat_jsspsi_reverse_color", 2, "“留白”", "技艺奖章", False, False,
     "知白守黑，以退为进。", "祀在天地同墨的黑白状态下施放了绘画攻击，且在绘画攻击中主控干员没有受到伤害。"),
    ("achv_bat_defeat_jsspsi", 3, "“便知万物新”", "技艺奖章", False, True,
     "在协议空间的幻影中，天地尽归佳人妙笔，而您有通明心窍，便知万物更新。", "通关“危境祸影·祀”"),
    ("achv_event_gambling_dungeon_1", 2, "“演武与计算”", "活动奖章", False, True,
     "您拥有的不仅是杰出的作战能力，还有优秀的计算能力与令人羡慕的好运气。", "单局演算中，最高奖励点≥500,000"),
    ("achv_event_wuling_challenge_dung_03", 2, "“画外遗光”", "活动奖章", False, True,
     "碎片化的协议空间被您逐一探明，画卷之外、水墨之间的众多旧事尽在您掌握之中。", "在「密境行者」中，通关所有“画外遗光”协议空间"),
    # The condition as AKEData ships it: the snapshot builder strips the icon markup.
    ("achv_event_contingency_contract_1", 3, "“洗尽浊蓝”", "活动奖章", False, True,
     "污秽的蓝色浸染了那份礼物，但有您在，重燃之火将永不熄灭。",
     ("在「危机合约 浸蓝测试作战」中，成功达成指标总计20"
      '<image="Common/icon_contingency_contract_entry_black" width=30 height=30>及以上的挑战')),
    ("achv_quest_minghe", 2, "“归野”", "章节奖章", False, False,
     "当剑脊上担得住几枚新叶、几声兽鸣，我们便能知道，自己的心总有来处。", "完成支线任务「归野」"),
    ("achv_quest_sm2l10m3", 2, "“纪念日”", "章节奖章", False, False,
     "妙哉妙哉，羽兽有诗兴，烟火在人心。", "完成支线任务「纪念日」"),
    ("achv_quest_e12m1", 3, "“入丹青”", "章节奖章", False, False,
     "却见丹青好，便向山中行。", "完成主线任务「第二章 - 进程Ⅷ - 画中客栈」"),
    ("achv_quest_e12m4", 3, "“洞我执”", "章节奖章", False, False,
     "洞我之执，愈我沉疴。", "完成主线任务「第二章 - 进程Ⅷ - 试练三・非路之路」"),
    ("achv_quest_e12m5", 3, "“着新墨”", "章节奖章", False, False,
     "晕开几分旧墨痕，挥毫便得妙笔，应见万物新。", "完成主线任务「第二章 - 进程Ⅷ - 尾声」"),
)


def mockup_medals() -> list:
    clean = importlib.import_module(f"{PACKAGE}.catalog.views.medals").plain_medal_text
    return [
        models.MedalItemView(
            medal_id=medal_id, name=name, category_name=category, max_level=level, init_level=level,
            can_be_upgraded=upgradable, can_be_plated=platable, description=clean(description),
            condition=clean(condition), icon_url=f"{akedata.AKEDATA_ICON_BASE}/{medal_id}_lv{level:02d}.png",
        )
        for medal_id, level, name, category, upgradable, platable, description, condition in MOCKUP
    ]


def view(medals: list, *, previous: str = "1.5", **current) -> object:
    snapshot = models.MedalSnapshotView(
        version="1.6", total_count=174, level_counts={3: 63, 2: 81, 1: 30}, platable_count=40,
        upgradable_count=22, source="akedata",
    )
    return models.MedalDiffView(current=replace(snapshot, **current), previous_version=previous,
                                new_medals=medals)


def icons_for(medals: list, icon_dir: Path) -> dict[str, str]:
    downloaded = {}
    for medal in medals:
        path = icon_dir / medal.icon_url.rsplit("/", 1)[1]
        if path.is_file():
            downloaded[medal.icon_url] = "data:image/png;base64," + base64.b64encode(path.read_bytes()).decode()
    return medal_stats.fitted_icons(downloaded)


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, default=ROOT / "output/medal-stats-card")
    parser.add_argument("--icon-dir", type=Path, default=ROOT / "output/medal-stats-real-icons")
    args = parser.parse_args()
    args.output_dir.mkdir(parents=True, exist_ok=True)
    medals = mockup_medals()
    many = [replace(medal, medal_id=f"{medal.medal_id}#{index}") for index in range(5) for medal in medals][:93]
    long = [
        replace(medals[14], name="“洗尽浊蓝的超长奖章名称用于测试换行与截断效果”·Ⅳ",
                description=medals[14].description * 3, condition=medals[14].condition * 2, can_be_upgraded=True),
        replace(medals[1], icon_url="https://example.invalid/missing.png",
                next_description="升级后的描述：" + medals[1].description, next_condition=medals[1].condition),
        replace(medals[10], category_name=""),
    ]
    cases = {
        "mockup": view(medals),
        "single-column": view(long),
        "long-double": view(long * 2),
        "odd": view(medals[:7]),
        "no-new": view([]),
        "no-baseline": view([], previous=""),
        "many": view(many, total_count=1234),
    }

    from PIL import Image

    reports = {}
    try:
        for name, card in cases.items():
            icons = icons_for(card.new_medals, args.icon_dir)
            grades = medal_stats.grade_icons()
            chunks = medal_stats.paginate(card.new_medals)
            sizes = []
            for page, chunk in enumerate(chunks, 1):
                document = medal_stats.medal_stats_document(card, chunk, page=page, pages=len(chunks),
                                                            icons=icons, grades=grades)
                png = await medal_stats.ef.render(document, pixel_ratio=medal_stats.mc.PIXEL_RATIO,
                                                  label=f"medal-stats-preview {name} p{page}")
                suffix = f"-p{page}" if len(chunks) > 1 else ""
                (args.output_dir / f"{name}{suffix}.png").write_bytes(png)
                with Image.open(io.BytesIO(png)) as image:
                    sizes.append(list(image.size))
            reports[name] = {"pages": len(chunks), "sizes": sizes, "medals": len(card.new_medals),
                             "icons": len(icons)}
            print(f"{name}: {json.dumps(reports[name], ensure_ascii=False)}")
    finally:
        await close_render_client()
    (args.output_dir / "validation.json").write_text(
        json.dumps(reports, ensure_ascii=False, indent=2) + "\n", encoding="utf-8",
    )


if __name__ == "__main__":
    asyncio.run(main())
