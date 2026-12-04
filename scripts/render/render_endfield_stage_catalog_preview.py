"""Render the Endfield 关卡资料目录 card (/ef 副本) offline from AKEData tables and synthetic catalogs.

Usage: .venv/bin/python scripts/render/render_endfield_stage_catalog_preview.py [--cases mockup ...]

Outputs PNGs (``<case>.png`` or ``<case>-<page>.png``) and ``validation.json`` (sizes, predicted heights, request
bytes, render time) under output/stage-catalog-card. Needs the render-server (otae.render.url, see
docs/operations/render_server.md). No credentials, no network, no database: plugins/endfield is loaded as a
stand-alone package (its __init__ would open the account store), and the AKEData cases go through the real
``parse_akedata_catalog`` → ``rendering.stage_catalog`` path.

"mockup" is the approved design's data (style_audit render_c_stage_catalog.py: the AKEData 1.6.4@11775769-12 tables
under /home/otae/style_audit/akedata, names as they were before same-named stages were told apart); "real-categories"
is the same tables through today's parser (activity names for the two 危机合约, 「谷地像差（引导）」, 武陵城 numbered,
no Lv.0); the others are edge cases.

The style_audit copy lacks the activity tables (``ACTIVITY_TABLES``); they are read from the gitignored
``output/stage-akedata-extra/`` (downloaded once from data.akedata.wiki for 1.6.4@11775769-12). Without them the
two 危机合约 fall back to 「危机合约 1 / 2」.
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
PACKAGE = "endfield_stage_catalog_preview"
package = types.ModuleType(PACKAGE)
package.__path__ = [str(ROOT / "plugins/endfield")]
sys.modules[PACKAGE] = package
akedata = importlib.import_module(f"{PACKAGE}.stages.akedata")
models = importlib.import_module(f"{PACKAGE}.stages.models")
card = importlib.import_module(f"{PACKAGE}.rendering.stage_catalog")

from otae_bot.infrastructure.rendering.afterglow import close_render_client

AK = Path("/home/otae/style_audit/akedata")
TABLES = AK / "stages_real"
EXTRA = ROOT / "output/stage-akedata-extra"


def activity_names(texts: dict) -> dict[str, str]:
    """Dungeon id → activity name from the downloaded activity tables (empty when they are not there)."""
    paths = [EXTRA / f"{name}.json" for name in akedata.ACTIVITY_TABLES]
    if not all(path.is_file() for path in paths):
        print(f"note: {EXTRA} lacks the activity tables; same-named contracts fall back to numbers")
        return {}
    return akedata.akedata_activity_names(*(json.loads(path.read_text(encoding="utf-8")) for path in paths), texts)


def _tables() -> tuple[Any, ...]:
    manifest = json.loads((AK / "manifest.json").read_text(encoding="utf-8"))
    series = json.loads((TABLES / "DungeonSeriesTable.json").read_text(encoding="utf-8"))
    dungeons = json.loads((TABLES / "DungeonTable.json").read_text(encoding="utf-8"))
    texts = json.loads((AK / "I18nTextTable_CN.json").read_text(encoding="utf-8"))
    return akedata.parse_akedata_version(manifest), series, dungeons, texts


def real_catalog():
    version, series, dungeons, texts = _tables()
    return akedata.parse_akedata_catalog(version, series, dungeons, texts, activity_names=activity_names(texts))


def design_catalog():
    """The design's data: same tables, same-named stages not told apart yet."""
    view = real_catalog()
    groups = tuple(replace(group, items=tuple(replace(item, name=_unnumbered(item.name)) for item in group.items))
                   for group in view.groups)
    return replace(view, groups=groups)


def _unnumbered(name: str) -> str:
    for base in ("危机合约", "武陵城", "谷地像差"):
        if name.startswith(base):
            return base
    return name


def _item(title: str, name: str, family: str, family_name: str, **fields):
    return models.StageCatalogItem(title, name, family, family_name, "1.6.4@11775769-12",
                                   "2026-11-14T10:02:38+08:00", source="akedata", **fields)


def _view(groups, **fields):
    return models.StageCatalogView(tuple(groups), "AkeData", "1.6.4@11775769-12", "2026-11-14T10:02:38+08:00",
                                   **fields)


def _group(view, key: str):
    return next(group for group in view.groups if group.key == key)


def edge_levels():
    """Mixed levels in one family (each tile writes its own, Lv.0 never), a family all without a level, a family
    with one shared level (written in the count only)."""
    mixed = [_item(f"lv{index}", name, "resource", "资源副本", recommended_level=level)
             for index, (name, level) in enumerate([("干员经验", 85), ("干员进阶", 70), ("技能提升", None),
                                                    ("武器经验", 0), ("武器进阶", 85), ("钱币收集", 40),
                                                    ("材料补给", None)])]
    none = [_item(f"ch{index}", name, "challenge_activity", "挑战活动")
            for index, name in enumerate(["城堡准则", "多向爆破", "恶邻", "最终考核", "爆破练习"])]
    shared = [_item(f"bt{index:03d}", name, "war_echo", "战争回响", recommended_level=90)
              for index, name in enumerate(["白刃穿水", "野性旧事", "弓弩表象"], 1)]
    return _view([models.StageCatalogGroup("resource", "资源副本", tuple(mixed)),
                  models.StageCatalogGroup("war_echo", "战争回响", tuple(shared)),
                  models.StageCatalogGroup("challenge_activity", "挑战活动", tuple(none))])


def edge_pending():
    """Stages whose data is incomplete: dashed tiles with 「待完善」, counted in the section and the header."""
    view = real_catalog()
    groups = []
    for group in view.groups[:4]:
        items = tuple(replace(item, queryable=False) if index % 3 == 1 else item
                      for index, item in enumerate(group.items))
        groups.append(replace(group, items=items))
    return replace(view, groups=tuple(groups))


def edge_many():
    """A series with many stages (60 operator tutorials: ten rows) and a flat family of 40."""
    view = real_catalog()
    other = _group(view, "other")
    tutorial = [item for item in other.items if item.category == "dungeon_chartutorial"]
    extra = tuple(replace(item, title=f"{item.title}_{copy}", name=f"{item.name}{'·二' if copy else ''}")
                  for copy in range(2) for item in tutorial)
    rest = tuple(item for item in other.items if item.category != "dungeon_chartutorial")
    echoes = _group(view, "war_echo")
    more = tuple(replace(item, title=f"indie_battletower{index + 21:03d}", name=f"{item.name}·复刻")
                 for index, item in enumerate(echoes.items))
    groups = [replace(_group(view, "war_echo"), items=echoes.items + more),
              replace(other, items=rest + extra)]
    return replace(view, groups=tuple(groups))


def edge_missing_series():
    """No series information (an older parser, another source): 影拓丰碑 falls back to its region or 「其他主题」,
    everything in 「其他玩法」 to 「活动与剧情」."""
    view = real_catalog()
    monument = _group(view, "monument")
    stripped = tuple(replace(item, series_id="", series_name="", region="" if index % 2 else item.region)
                     for index, item in enumerate(monument.items))
    other = _group(view, "other")
    other_items = tuple(replace(item, series_id="", series_name="", category="") for item in other.items[:20])
    return replace(view, groups=(replace(monument, items=stripped), replace(other, items=other_items)))


def edge_long_names():
    """Long stage and series names: one line, cut with an ellipsis; a long level beside a long name."""
    names = ["高危材料研究所第七实验区深层封存库", "干员教学·提弗洛斯与艾维文娜的联合演习", "什么！还有动物！还有更多动物！",
             "协议空间·高阶培养", "短", "长耳兽的邀请与长耳兽的回礼"]
    items = [_item(f"long{index}", name, "other", "其他玩法", recommended_level=80 if index % 2 else None,
                   series_id="dung_group_long", series_name="协议空间·超长系列名称用于检验左侧标签截断",
                   category="dungeon_ss") for index, name in enumerate(names)]
    flat = [_item(f"flat{index}", name, "boss_rush", "危境再现", recommended_level=90 - index)
            for index, name in enumerate(names)]
    return _view([models.StageCatalogGroup("boss_rush", "危境再现", tuple(flat)),
                  models.StageCatalogGroup("other", "其他玩法", tuple(items))])


def edge_paginated():
    """A catalog far over one image (every family ×6): computed pages, families continued with 「（续）」,
    whole-catalog counts on every page, 「1 / n」 in the footer."""
    view = real_catalog()
    groups = []
    for group in view.groups:
        items = tuple(replace(item, title=f"{item.title}#{copy}", series_id=f"{item.series_id}{copy}"
                              if group.key == "monument" else item.series_id)
                      for copy in range(6) for item in group.items)
        groups.append(replace(group, items=items))
    return replace(view, groups=tuple(groups))


def edge_empty():
    return _view([])


def edge_single():
    """Only core families (no 「其他玩法」 panel)."""
    view = real_catalog()
    return replace(view, groups=tuple(group for group in view.groups if group.key != "other"))


CASES: dict[str, tuple[str, Callable[[], Any]]] = {
    "mockup": ("定稿数据 · after_catalog_r2 同一份 AKEData 1.6.4（同名条目未编号）", design_catalog),
    "real-categories": ("真实分类 · 当前 AKEData 全部 8 个玩法（危机合约用活动名、谷地像差（引导）、武陵城编号；不写 Lv.0；"
                        "按期 / 按系列分行）", real_catalog),
    "levels": ("推荐等级 · 同族等级不一时逐格写，Lv.0 与无等级不写；整族同级只写在计数里", edge_levels),
    "pending": ("资料待完善 · 虚线格「待完善」，小节计数与表头并列灰色待完善数", edge_pending),
    "many": ("条目很多 · 干员教学 58 关（十行）、战争回响 40 关", edge_many),
    "missing-series": ("缺系列信息 · 影拓丰碑回退到地区名 /「其他主题」，其他玩法全进「活动与剧情」", edge_missing_series),
    "long-names": ("超长关卡名 / 系列名 · 单行省略", edge_long_names),
    "paginated": ("超出一张图 · 每个玩法 ×6，按算出的高度分页，续页标题加「（续）」，页脚「1 / n」", edge_paginated),
    "core-only": ("只有核心玩法 · 没有「其他玩法」面板", edge_single),
    "empty": ("空目录 · 数据源没有关卡", edge_empty),
}


def _png_size(content: bytes) -> tuple[int, int]:
    return int.from_bytes(content[16:20], "big"), int.from_bytes(content[20:24], "big")


async def render_case(name: str, output: Path) -> dict:
    from afterglow_frame.client import _render_body

    description, factory = CASES[name]
    started = perf_counter()
    view = factory()
    pages = card.paginate(card.build_sections(view))
    documents = [card.catalog_document(view, sections, page=index, page_count=len(pages))
                 for index, sections in enumerate(pages, 1)]
    built = perf_counter() - started
    for stale in [*output.glob(f"{name}.png"), *output.glob(f"{name}-[0-9]*.png")]:
        stale.unlink()
    report: dict = {"title": description, "build_s": round(built, 3), "pages": []}
    for index, (document, sections) in enumerate(zip(documents, pages), 1):
        profile = card.ef.profile(card.WIDTH, card.sc.PADDING, card.PIXEL_RATIO)
        body = _render_body(document, theme=card.ef.theme(), profile=profile,
                            width=None, pixel_ratio=None, intent_labels=None, describe_intent=None)
        tick = perf_counter()
        png = await card.sc.render(document, width=card.WIDTH, pixel_ratio=card.PIXEL_RATIO,
                                   label=f"preview {name} {index}")
        elapsed = perf_counter() - tick
        stem = name if len(documents) == 1 else f"{name}-{index}"
        (output / f"{stem}.png").write_bytes(png)
        report["pages"].append({"file": f"{stem}.png", "size": list(_png_size(png)),
                                "predictedHeight": card.page_height(sections), "requestBytes": len(body),
                                "pngBytes": len(png), "render_s": round(elapsed, 3)})
    return report


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--output-dir", type=Path, default=ROOT / "output/stage-catalog-card")
    parser.add_argument("--cases", nargs="*", choices=list(CASES), default=list(CASES))
    args = parser.parse_args()
    args.output_dir.mkdir(parents=True, exist_ok=True)
    reports = {}
    try:
        for name in args.cases:
            reports[name] = await render_case(name, args.output_dir)
            print(f"{name}: " + ", ".join(
                f"{page['size'][0]}x{page['size'][1]} (predicted {page['predictedHeight'] * 2:.1f}, "
                f"{page['requestBytes'] / 1024:.0f} KiB, {page['render_s']:.2f}s)" for page in reports[name]["pages"]))
    finally:
        await close_render_client()
    path = args.output_dir / "validation.json"
    previous = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    previous.update(reports)
    path.write_text(json.dumps(previous, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    asyncio.run(main())
