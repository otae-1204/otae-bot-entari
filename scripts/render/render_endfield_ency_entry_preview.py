"""Render the Endfield 图鉴条目 cards (/ef 物品｜道具｜敌人｜词条 <名称>, 随机图鉴, 档案条目) offline.

Usage: .venv/bin/python scripts/render/render_endfield_ency_entry_preview.py [--cases enemy item ...]

Outputs PNGs and ``validation.json`` under output/ency-entry-card. Needs the render-server (otae.render.url, see
docs/operations/render_server.md). No credentials, no database: plugins/endfield is loaded as a stand-alone package
(its __init__ would open the account store); the views come from the style audit's AKEData 1.6.4 tables through the
real ``encyclopedia`` builders, like style_audit's render_c_ency_random.py; the tables it lacks
(DisplayEnemyTypeTable, the Wiki tables) are read from the gitignored output/ency-akedata-extra/. Icons: the style
audit's local copies, else downloaded once into output/ency-entry-card/icons (``--offline`` skips that).
"""

from __future__ import annotations

import argparse
import asyncio
import importlib
import json
import sys
import types
from collections.abc import Callable
from pathlib import Path
from time import perf_counter
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
PACKAGE = "endfield_ency_entry_preview"
package = types.ModuleType(PACKAGE)
package.__path__ = [str(ROOT / "plugins/endfield")]
sys.modules[PACKAGE] = package
ency_items = importlib.import_module(f"{PACKAGE}.encyclopedia.items")
ency_props = importlib.import_module(f"{PACKAGE}.encyclopedia.props")
ency_terms = importlib.import_module(f"{PACKAGE}.encyclopedia.terms")
ency_enemies = importlib.import_module(f"{PACKAGE}.encyclopedia.enemies")
ency_archives = importlib.import_module(f"{PACKAGE}.encyclopedia.archives")
models = importlib.import_module(f"{PACKAGE}.encyclopedia.models")
models_catalog = importlib.import_module(f"{PACKAGE}.catalog.models")
card = importlib.import_module(f"{PACKAGE}.rendering.ency_entry")
cc = importlib.import_module(f"{PACKAGE}.rendering.challenge_common")

from otae_bot.infrastructure.rendering.afterglow import close_render_client

AK = Path("/home/otae/style_audit/akedata")
FOLDERS = (AK / "stages_real", AK / "ency_real", AK, ROOT / "output/ency-akedata-extra")
LOCAL_ICONS = (AK / "ency_real/icons", AK / "stages_real/icons")
OUTPUT = ROOT / "output/ency-entry-card"
ICON_CACHE = OUTPUT / "icons"
REVISION = "1.6.4@11775769-12"
OFFLINE = False


class Snapshot:
    revision = REVISION

    def __init__(self, folders: tuple[Path, ...] = FOLDERS) -> None:
        self._tables: dict[str, Any] = {}
        self.folders = folders

    async def table(self, name: str) -> Any:
        if name not in self._tables:
            path = next((folder / f"{name}.json" for folder in self.folders if (folder / f"{name}.json").is_file()),
                        None)
            self._tables[name] = json.loads(path.read_text(encoding="utf-8")) if path else {}
        return self._tables[name]

    async def tables(self, *names: str) -> list[Any]:
        return [await self.table(name) for name in names]


SNAPSHOT = Snapshot()
#: The archive body tables (PrtsAllItem, RichContentTable and their I18nTextTable_CN) of one later version,
#: fetched once into output/ency-akedata-extra/1.7.2/.
ARCHIVE_SNAPSHOT = Snapshot((ROOT / "output/ency-akedata-extra/1.7.2", *FOLDERS))


def art_for(view, *, missing: bool = False):
    contents: dict[str, bytes] = {}
    if missing:
        return cc.ChallengeArt(contents)
    for url in card.image_urls(view):
        name = url.rsplit("/", 1)[-1]
        local = next((folder / name for folder in LOCAL_ICONS if (folder / name).is_file()), None)
        cached = ICON_CACHE / name
        if local is not None:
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


def built(builder, key: str, *, missing: bool = False) -> Callable[[], Any]:
    async def build():
        view = await builder(SNAPSHOT, key)
        return view, art_for(view, missing=missing)
    return build


def prop() -> Callable[[], Any]:
    async def build():
        styles = {"ba.heal": models_catalog.TermStyleView("ba.heal", "#7ad65c", "")}
        view = models.PropView(
            item_id="item_agrange_1_lbshamman_bottled_1", name="简易镇痛药膏", type_name="药剂", rarity=3,
            icon_url="https://data.akedata.wiki/public/images/assets/beyond/dynamicassets/gameplay/ui/sprites/"
                     "itemiconbig/item_agrange_1_lbshamman_bottled_1.png",
            effect_lines=("立即为全队<@ba.heal>恢复 120 点生命值</>。",
                          "之后 10 秒内每秒额外<@ba.heal>恢复 12 点生命值</>。"),
            duration=10, cooldown=30, cast_time=0.5, charge_count=3, term_styles=styles, revision=REVISION)
        return view, art_for(view)
    return build


def archive(item_id: str = "", name: str = "终末地物资", page: str = "中枢档案", category: str = "调查报告",
            group: str = "萨米维格") -> Callable[[], Any]:
    async def build():
        view = models.ArchiveEntryView(item_id=item_id or "nar_1", name=name, page_name=page, category_name=category,
                                       group_name=group, version="1.7")
        if item_id:
            view = await ency_archives.with_content(ARCHIVE_SNAPSHOT, view)
        return view, art_for(view)
    return build


CASES: dict[str, tuple[str, Callable[[], Any]]] = {
    "enemy": ("敌人 · “碾骨之拳”罗丹（after_enemy_r1：等级成长、元素抗性、两条无名能力）",
              built(ency_enemies.build_enemy_view, "eny_0051_rodin")),
    "item": ("物品 · 一百三十香（after_item_r1：无配方，获取途径两条）", built(ency_items.build_item_view,
                                                                         "item_Ingredient_spices_1")),
    "term": ("词条 · 法术异常 - 冻结（after_term_r1：效果数值、关联词条；（灼热/电磁/自然））",
             built(ency_terms.build_term_view, "ba.frozen")),
    "xiranite": ("物品 · 息壤（after_xiranite_r1：3 条配方、11 项下游用途）",
                 built(ency_items.build_item_view, "item_xiranite_powder")),
    "battery": ("物品 · 高容谷地电池（after_battery_r1：1 条配方；加供电参数）", built(ency_items.build_item_view,
                                                                    "item_proc_battery_3")),
    "machine": ("物品 · 精炼炉（设备参数：耗电、占地、可加工配方；无定稿）", built(ency_items.build_item_view,
                                                                         "item_port_furnance_1")),
    "prop": ("道具 · 使用效果与施放参数（无定稿，用同一外壳；数据手写：道具数值表不在本地）", prop()),
    "archive": ("档案条目（无定稿：没有正文时只有目录信息）", archive()),
    "archive-document": ("档案条目 · 枢纽区基地（插图 + 三段正文）",
                         archive("nar_document_v0d8_10_1", "枢纽区基地", "中枢档案", "中枢档案", "枢纽区基地")),
    "archive-diary": ("档案条目 · 阿吉的日记（涂黑、删除线）",
                      archive("nar_paper_map01_58_1", "阿吉的日记", "见闻辑录", "纸质记录", "四号谷地")),
    "archive-quote": ("档案条目 · 情绪激动的留言（引用）",
                      archive("nar_paper_map01_37_1", "情绪激动的留言", "见闻辑录", "纸质记录", "四号谷地")),
    "archive-poem": ("档案条目 · 石碑上的铭文（居中）",
                     archive("nar_digital_map02_13002_1", "石碑上的铭文", "见闻辑录", "电子档案", "武陵")),
    "missing-icons": ("物品 · 息壤，图标全部取不到：深底空框", built(ency_items.build_item_view, "item_xiranite_powder",
                                                                missing=True)),
}


def _png_size(png: bytes) -> tuple[int, int]:
    return int.from_bytes(png[16:20], "big"), int.from_bytes(png[20:24], "big")


async def render_case(name: str, output: Path) -> dict:
    from afterglow_frame.client import _render_body

    started = perf_counter()
    view, art = await CASES[name][1]()
    document = card.entry_document(view, art)
    build_s = perf_counter() - started
    body = _render_body(document, theme=card.ef.theme(), profile=card.ef.profile(card.WIDTH, card.sc.PADDING),
                        width=None, pixel_ratio=None, intent_labels=None, describe_intent=None)
    tick = perf_counter()
    png = await card.sc.render(document, width=card.WIDTH, label=f"preview {name}")
    (output / f"{name}.png").write_bytes(png)
    return {"title": CASES[name][0], "build_s": round(build_s, 3), "file": f"{name}.png",
            "size": list(_png_size(png)), "requestBytes": len(body), "pngBytes": len(png),
            "render_s": round(perf_counter() - tick, 3)}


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
            reports[name] = report = await render_case(name, args.output_dir)
            print(f"{name}: {report['size'][0]}x{report['size'][1]} ({report['requestBytes'] / 1024:.0f} KiB, "
                  f"{report['render_s']:.2f}s)")
    finally:
        await close_render_client()
    path = args.output_dir / "validation.json"
    previous = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    previous.update(reports)
    path.write_text(json.dumps(previous, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    asyncio.run(main())
