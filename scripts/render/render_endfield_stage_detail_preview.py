"""Render the Endfield 关卡详情 card (/ef 副本 <关卡>) offline from AKEData tables and synthetic stages.

Usage: .venv/bin/python scripts/render/render_endfield_stage_detail_preview.py [--cases mockup ...]

Outputs PNGs (``<case>.png``) and ``validation.json`` (sizes, request bytes, render time) under
output/stage-detail-card. Needs the render-server (otae.render.url, see docs/operations/render_server.md). No
credentials, no database: plugins/endfield is loaded as a stand-alone package (its __init__ would open the account
store); the AKEData cases go through the real ``parse_akedata_stage`` → ``rendering.stage_detail`` path. Enemy and
item icons come from /home/otae/style_audit/akedata/stages_real/icons, the rest are downloaded once from
data.akedata.wiki into output/stage-detail-card/icons (``--offline`` skips that; missing icons draw empty frames).

"mockup" is the approved design's data (style_audit render_c_stage_detail.py: 罗丹 四级 from the AKEData
1.6.4@11775769-12 tables, parsed offline, so without spawner buffs); "poise-showcase" rebuilds poise_showcase_r5
(罗丹 / 白垩界卫 / 阮一 from the same tables) with the card's parts. The activity tables the same-named stages need
are read from the gitignored output/stage-akedata-extra/ (see render_endfield_stage_catalog_preview.py).
"""

from __future__ import annotations

import argparse
import asyncio
import importlib
import json
import sys
import types
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from time import perf_counter
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
# Load plugins/endfield as a stand-alone package: its __init__ opens the account store.
PACKAGE = "endfield_stage_detail_preview"
package = types.ModuleType(PACKAGE)
package.__path__ = [str(ROOT / "plugins/endfield")]
sys.modules[PACKAGE] = package
akedata = importlib.import_module(f"{PACKAGE}.stages.akedata")
models = importlib.import_module(f"{PACKAGE}.stages.models")
card = importlib.import_module(f"{PACKAGE}.rendering.stage_detail")
cc = importlib.import_module(f"{PACKAGE}.rendering.challenge_common")


from otae_bot.infrastructure.rendering.afterglow import close_render_client

AK = Path("/home/otae/style_audit/akedata")
TABLES = AK / "stages_real"
LOCAL_ICONS = TABLES / "icons"
EXTRA = ROOT / "output/stage-akedata-extra"
OUTPUT = ROOT / "output/stage-detail-card"
ICON_CACHE = OUTPUT / "icons"
TABLE_NAMES = ("DungeonSeriesTable", "DungeonTable", "I18nTextTable_CN", "RewardTable", "ItemTable", "EnemyTable",
               "EnemyTemplateDisplayInfoTable", "EnemyAttributeTemplateTable")
OFFLINE = False


# --- data ---------------------------------------------------------------------------------------------------------


_cache: dict[str, Any] = {}


def tables() -> tuple[Any, list[Any], dict[str, str]]:
    if not _cache:
        manifest = json.loads((AK / "manifest.json").read_text(encoding="utf-8"))
        loaded = [json.loads(((AK if name.startswith("I18n") else TABLES) / f"{name}.json").read_text(encoding="utf-8"))
                  for name in TABLE_NAMES]
        paths = [EXTRA / f"{name}.json" for name in akedata.ACTIVITY_TABLES]
        activities = (akedata.akedata_activity_names(*(json.loads(path.read_text(encoding="utf-8")) for path in paths),
                                                     loaded[2])
                      if all(path.is_file() for path in paths) else {})
        _cache.update(version=akedata.parse_akedata_version(manifest), tables=loaded, activities=activities)
    return _cache["version"], _cache["tables"], _cache["activities"]


def spawners() -> tuple[dict[str, tuple[Any, ...]], dict[str, tuple[Any, ...]]]:
    """Scene spawner configs / level scripts cached in output/stage-akedata-extra/spawners/<scene>.json
    (``{"configs": [...], "scripts": [...]}``, fetched once from AKEData): they give the enemy counts. Without
    them the cases render as before, without counts."""
    configs: dict[str, tuple[Any, ...]] = {}
    scripts: dict[str, tuple[Any, ...]] = {}
    for path in sorted((EXTRA / "spawners").glob("*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        configs[path.stem] = tuple(data.get("configs") or ())
        scripts[path.stem] = tuple(data.get("scripts") or ())
    return configs, scripts


def style_table() -> dict[str, Any]:
    """RichTextStyleTable (the tag colours) from the style audit's encyclopedia tables, if there."""
    path = AK / "ency_real" / "RichTextStyleTable.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}


def stage(key: str):
    version, loaded, activities = tables()
    configs, scripts = spawners()
    return akedata.parse_akedata_stage(version, key, *loaded, activity_names=activities,
                                       spawners_by_scene=configs, scripts_by_scene=scripts,
                                       style_table=style_table())


def view(key: str, label: str | None = None, *, mode: str = "detail"):
    parsed = stage(key)
    if mode == "overview":
        return models.StageCardView(parsed, "overview")
    variants = sorted(parsed.variants, key=lambda item: item.sort_order)
    selected = next((item for item in variants if item.label == label), variants[-1])
    return models.StageCardView(parsed, "detail", selected)


def art_for(card_view, *, missing: bool = False):
    contents: dict[str, bytes] = {}
    if missing:
        return cc.ChallengeArt(contents)
    for url in card.image_urls(card_view):
        name = url.rsplit("/", 1)[-1]
        local = LOCAL_ICONS / name
        cached = ICON_CACHE / name
        if local.is_file():
            contents[url] = local.read_bytes()
        elif cached.is_file():
            contents[url] = cached.read_bytes()
        elif not OFFLINE:
            import httpx

            try:
                response = httpx.get(url, timeout=20, follow_redirects=True)
                response.raise_for_status()
            except httpx.HTTPError as exc:
                print(f"icon unavailable {name}: {exc}")
                continue
            ICON_CACHE.mkdir(parents=True, exist_ok=True)
            cached.write_bytes(response.content)
            contents[url] = response.content
    return cc.ChallengeArt(contents)


# --- cases --------------------------------------------------------------------------------------------------------


def mockup():
    return view("series:dung01_group_bossrush01", "四级")


def poise_showcase():
    """poise_showcase_r5: one panel per boss, 「<关卡> · N 处失衡节点」 with 「<首领> · 上限 N」, then 失衡参数."""
    panels = []
    for key in ("series:dung01_group_bossrush01", "series:dung01_group_bossrush03", "series:dung02_group_bossrush01"):
        parsed = stage(key)
        boss = max(parsed.variants, key=lambda item: item.sort_order).enemies[0]
        count = len(card.knots(boss.poise))
        panels.append(card.panel(card.section_head(f"{parsed.name} · {count} 处失衡节点",
                                                   f"{boss.name} · 上限 {card.number(boss.poise.max_value)}"),
                                 card.poise_block([boss])))
    return panels


def _boss(card_view):
    return card_view.selected_variant.enemies[0]


def single_variant():
    """One variant only: no tab rail, no 变体对比, no 总览 hint; the subtitle without 「共 N 个变体」."""
    base = mockup()
    only = base.selected_variant
    return models.StageCardView(replace(base.stage, variants=(only,)), "detail", only)


def many_variants():
    """Eight variants: the rail takes two rows of four; the compare table has eight rows."""
    base = mockup()
    labels = ["一级", "二级", "三级", "四级", "五级", "六级", "七级", "八级"]
    template = base.selected_variant
    boss = _boss(base)
    variants = tuple(replace(template, id=f"v{index}", label=label, sort_order=index, recommended_level=20 + 10 * index,
                             enemies=(replace(boss, level=20 + 10 * index, hp=int(boss.hp * index / 8),
                                              attack=int(boss.attack * index / 8)),))
                     for index, label in enumerate(labels, 1))
    return models.StageCardView(replace(base.stage, variants=variants), "detail", variants[5])


def bare():
    """No drops, no enemies, no poise, no description: the stat strip alone (理智消耗 0 not written)."""
    base = mockup()
    variant = replace(base.selected_variant, enemies=(), rewards=(), reward_sets=None, mechanics=(), stamina_cost=0)
    return models.StageCardView(replace(base.stage, variants=(variant,), summary="", icon_url="",
                                        extension=None), "detail", variant)


def no_poise():
    """A boss without poise data and with resistances: the dossier without the 失衡参数 block."""
    base = mockup()
    boss = replace(_boss(base), poise=None)
    variant = replace(base.selected_variant, enemies=(boss,))
    variants = tuple(variant if item.id == variant.id else item for item in base.stage.variants)
    return models.StageCardView(replace(base.stage, variants=variants), "detail", variant)


def many_knots():
    """Six knots, two of them close (0.48 / 0.52), with float tails: values rounded, labels squeezed apart; and a
    boss without a ceiling (percentages with one decimal)."""
    base = mockup()
    poise = replace(_boss(base).poise, max_value=1050.0,
                    knots=(0.1666666716337204, 0.33000001311302185, 0.48, 0.52, 0.6666666865348816, 0.875, 1.0),
                    recover_scalar=1.8)
    boss = replace(_boss(base), poise=poise)
    variant = replace(base.selected_variant, enemies=(boss,))
    variants = tuple(variant if item.id == variant.id else item for item in base.stage.variants)
    return models.StageCardView(replace(base.stage, variants=variants), "detail", variant)


def zero_stamina():
    """理智消耗 0 hidden, 80 written (资源副本 干员经验 五级: five variants, several enemies, stamina 80)."""
    return view("series:dung01_group_exp01", "五级")


def long_names():
    """A long stage name, boss name, series and reward names (one line, ellipsis)."""
    base = mockup()
    boss = replace(_boss(base), name="“碾骨之拳”罗丹·第七实验区深层封存库守卫者原型机")
    items = tuple(replace(item, name=f"{item.name}·超长物品名称用于检验省略号") for item in base.selected_variant.rewards)
    variant = replace(base.selected_variant, enemies=(boss,), rewards=items,
                      reward_sets=replace(base.selected_variant.reward_sets,
                                          groups=(models.StageRewardGroup("首通", items),)))
    variants = tuple(variant if item.id == variant.id else item for item in base.stage.variants)
    parsed = replace(base.stage, name="罗丹与他的碾骨之拳：极度危险的协议空间", variants=variants,
                     facts=(models.StageFact("关卡系列", "危境再现·罗丹与他的碾骨之拳特别篇"),))
    return models.StageCardView(parsed, "detail", variant)


def missing_icons():
    """No image could be fetched: empty portrait frames and reward plates, no header portrait."""
    return mockup()


def resist_mix():
    """Several enemies with different resistances (one weak, one resisted, one unprovided): the element table;
    their poise in the light table."""
    base = view("indie_hard026", "苦难")
    variant = base.selected_variant
    enemies = list(variant.enemies)
    rows = list(enemies[0].resistances or ())
    rows[1] = replace(rows[1], percent=120.0, scalar=1.2)
    rows[3] = replace(rows[3], percent=70.0, scalar=0.7)
    enemies[0] = replace(enemies[0], resistances=tuple(rows))
    enemies.append(replace(enemies[-1], enemy_id="extra", name="未提供抗性的增援", resistances=None, poise=None))
    variant = replace(variant, enemies=tuple(enemies))
    variants = tuple(variant if item.id == variant.id else item for item in base.stage.variants)
    return models.StageCardView(replace(base.stage, variants=variants), "detail", variant)


def fz_style():
    """An FZ-style gameplay: waves, an adapter block (facts + entries), a pick-one reward choice."""
    base = view("dung01_actmonster04")
    variant = base.selected_variant
    enemies = variant.enemies or ()
    waves = tuple(models.StageWave(index // 3 + 1, "立即" if index < 3 else "上一波清空后", 3.0 * index, enemy)
                  for index, enemy in enumerate(enemies))
    items = list(mockup().selected_variant.rewards)
    rewards = models.StageRewards((models.StageRewardGroup("突袭奖励", tuple(items[:2])),
                                   models.StageRewardGroup("稳守奖励", tuple(items[1:]))), title="结算奖励",
                                  select_count=1)
    block = models.StageBlock("tasks", "挑战任务", note="完成 3 项可领取全部奖励",
                              facts=(models.StageFact("任务数", "4"), models.StageFact("限时", "300s")),
                              entries=tuple(models.StageBlockEntry(f"任务 {index}", f"在限定时间内击败第 {index} 波敌人，"
                                                                    "且不让任何干员倒下。", meta=f"{index * 10} 分",
                                                                    badges=("限时", "无伤") if index % 2 else (),
                                                                    rewards=tuple(items[:1]))
                                            for index in range(1, 5)))
    variant = replace(variant, waves=waves, reward_sets=rewards, blocks=(block,))
    return models.StageCardView(replace(base.stage, variants=(variant,)), "detail", variant)


def real(key: str, label: str | None = None, mode: str = "detail") -> Callable[[], Any]:
    return lambda: view(key, label, mode=mode)


CASES: dict[str, tuple[str, Callable[[], Any]]] = {
    "mockup": ("定稿数据 · 罗丹 四级（after_rodin_r5 同一份 AKEData 1.6.4）", mockup),
    "poise-showcase": ("失衡节点示例 · 罗丹 1 处 / 白垩界卫 2 处 / 阮一 3 处（poise_showcase_r5）", poise_showcase),
    "overview": ("总览 · 罗丹 全部 4 个变体（定稿无总览设计，用同样部件）", real("series:dung01_group_bossrush01",
                                                                          mode="overview")),
    "overview-monument": ("总览 · 影拓丰碑 兽影生杀（两档机制、两个敌人）", real("indie_hard026", mode="overview")),
    "real-monument": ("真实分类 · 影拓丰碑 相引之骸 苦难（单首领、元素抗性有抗、机制列表）", real("indie_hard031", "苦难")),
    "real-monument-multi": ("真实分类 · 影拓丰碑 毒雾求生 苦难（5 个敌人：两列敌人卡 + 抗性 / 失衡表）",
                            real("indie_hard006", "苦难")),
    "real-endless": ("真实分类 · 影拓丰碑 毒雾求生 普通（持续刷新的牙兽：主配置 + 只有重复波次的增援配置）",
                     real("indie_hard006", "普通")),
    "real-rich-elements": ("富文本 · 影拓丰碑 indie_hard024 苦难（ba.info / ba.key / 五种元素色）",
                           real("indie_hard024", "苦难")),
    "real-rich-vup": ("富文本 · 战争回响 indie_battletower018（ba.vup 数值）", real("indie_battletower018")),
    "real-resource": ("真实分类 · 资源副本 干员经验 五级（理智消耗 80、5 个变体、多敌人、无首通奖励）", zero_stamina),
    "real-war-echo": ("真实分类 · 战争回响 战争简史 残酷（3 个变体、4 个敌人）", real("indie_battletower008", "残酷")),
    "real-crisis-1": ("真实分类 · 危机合约 重燃测试作战（活动名、12 个敌人）", real("indie_contract001")),
    "real-crisis-2": ("真实分类 · 危机合约 浸蓝测试作战（活动名、7 个敌人）", real("indie_contract002")),
    "real-guide": ("真实分类 · 谷地像差（引导）", real("dung01_wrdg001_guide")),
    "real-wuling-2": ("真实分类 · 武陵城 2（保留编号）", real("dung_wuling_02")),
    "real-challenge": ("真实分类 · 挑战活动 城堡准则（推荐等级 0 不写、11 个敌人）", real("dung01_actmonster06")),
    "real-tutorial": ("真实分类 · 干员教学·伊冯（没有敌人，首通奖励 2 项）", real("dung_yvonne_chartrain01")),
    "real-puzzle": ("真实分类 · 密境初显 乘风（没有敌人，首通奖励 6 项：4 列末行不补齐）", real("dung01_puzzle03")),
    "single-variant": ("单一变体 · 无胶囊条、无变体对比、无总览提示", single_variant),
    "many-variants": ("变体很多 · 8 个变体：胶囊两行，对比表 8 行", many_variants),
    "bare": ("空数据 · 无敌人、无掉落、无说明、理智消耗 0", bare),
    "no-poise": ("无失衡数据 · 首领档案不带失衡参数", no_poise),
    "many-knots": ("失衡节点很多 · 6 处（含 0.48 / 0.52 相邻、浮点尾数），上限 1,050", many_knots),
    "long-names": ("超长名字 · 关卡 / 首领 / 系列 / 物品名", long_names),
    "missing-icons": ("缺图 · 头像与物品图都取不到", missing_icons),
    "resist-mix": ("抗性不一 · 易伤 / 抗性 / 未提供混排的元素表与失衡表", resist_mix),
    "fz-style": ("FZ 式玩法 · 波次、适配器小节（事实 + 条目）、二选一奖励", fz_style),
}


def _png_size(content: bytes) -> tuple[int, int]:
    return int.from_bytes(content[16:20], "big"), int.from_bytes(content[20:24], "big")


def build(name: str):
    """The case's document (``poise-showcase`` is a bare page of panels, like the design)."""
    made = CASES[name][1]()
    if name == "poise-showcase":
        first, *rest = made
        return card.sc.page(*rest, header=first, title="失衡节点示例")
    art = art_for(made, missing=name == "missing-icons")
    return card.stage_document(made, art)


async def render_case(name: str, output: Path) -> dict:
    from afterglow_frame.client import _render_body

    description = CASES[name][0]
    started = perf_counter()
    document = build(name)
    built = perf_counter() - started
    body = _render_body(document, theme=card.ef.theme(), profile=card.ef.profile(card.WIDTH, card.sc.PADDING),
                        width=None, pixel_ratio=None, intent_labels=None, describe_intent=None)
    tick = perf_counter()
    png = await card.sc.render(document, width=card.WIDTH, label=f"preview {name}")
    elapsed = perf_counter() - tick
    (output / f"{name}.png").write_bytes(png)
    return {"title": description, "build_s": round(built, 3), "file": f"{name}.png", "size": list(_png_size(png)),
            "requestBytes": len(body), "pngBytes": len(png), "render_s": round(elapsed, 3)}


async def main() -> None:
    global OFFLINE
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--output-dir", type=Path, default=OUTPUT)
    parser.add_argument("--cases", nargs="*", choices=list(CASES), default=list(CASES))
    parser.add_argument("--offline", action="store_true", help="do not download missing icons")
    args = parser.parse_args()
    OFFLINE = args.offline
    args.output_dir.mkdir(parents=True, exist_ok=True)
    reports = {}
    try:
        for name in args.cases:
            reports[name] = await render_case(name, args.output_dir)
            page = reports[name]
            print(f"{name}: {page['size'][0]}x{page['size'][1]} ({page['requestBytes'] / 1024:.0f} KiB, "
                  f"{page['render_s']:.2f}s)")
    finally:
        await close_render_client()
    path = args.output_dir / "validation.json"
    previous = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    previous.update(reports)
    path.write_text(json.dumps(previous, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    asyncio.run(main())
