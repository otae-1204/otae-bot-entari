"""Render the Endfield 图鉴目录 card (/ef 物品｜道具｜敌人｜词条 [分组]) offline from AKEData tables.

Usage: .venv/bin/python scripts/render/render_endfield_ency_catalog_preview.py [--cases item-group ...]

Outputs PNGs (``<case>.png``, ``<case>-2.png`` … for a paginated case) and ``validation.json`` under
output/ency-catalog-card. Needs the render-server (otae.render.url, see docs/operations/render_server.md). No
credentials, no database: plugins/endfield is loaded as a stand-alone package (its __init__ would open the account
store); the indexes come from the style audit's AKEData 1.6.4 tables through the real
``encyclopedia.items / terms / enemies / props`` builders, like style_audit's render_c_ency_catalog.py. Icons come
from /home/otae/style_audit/akedata/ency_real/icons, the rest are downloaded once from data.akedata.wiki into
output/ency-catalog-card/icons (``--offline`` skips that; a missing icon draws the name's first character).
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
# Load plugins/endfield as a stand-alone package: its __init__ opens the account store.
PACKAGE = "endfield_ency_catalog_preview"
package = types.ModuleType(PACKAGE)
package.__path__ = [str(ROOT / "plugins/endfield")]
sys.modules[PACKAGE] = package
ency_items = importlib.import_module(f"{PACKAGE}.encyclopedia.items")
ency_terms = importlib.import_module(f"{PACKAGE}.encyclopedia.terms")
ency_enemies = importlib.import_module(f"{PACKAGE}.encyclopedia.enemies")
ency_service = importlib.import_module(f"{PACKAGE}.encyclopedia.service")
card = importlib.import_module(f"{PACKAGE}.rendering.ency_catalog")
cc = importlib.import_module(f"{PACKAGE}.rendering.challenge_common")

from otae_bot.infrastructure.rendering.afterglow import close_render_client

AK = Path("/home/otae/style_audit/akedata")
STAGES = AK / "stages_real"
ENCY = AK / "ency_real"
LOCAL_ICONS = ENCY / "icons"
#: Tables the style audit did not keep (DisplayEnemyTypeTable, WikiGroupTable, WikiEntryDataTable), fetched once
#: from AKEData; gitignored.
EXTRA = ROOT / "output/ency-akedata-extra"
OUTPUT = ROOT / "output/ency-catalog-card"
ICON_CACHE = OUTPUT / "icons"
REVISION = "1.6.4@11775769-12"
OFFLINE = False


class Snapshot:
    """The tables the index builders ask for, from the style audit's copies."""

    revision = REVISION

    def __init__(self) -> None:
        self._tables: dict[str, Any] = {}

    async def table(self, name: str) -> Any:
        if name not in self._tables:
            for folder in (STAGES, ENCY, AK, EXTRA):
                path = folder / f"{name}.json"
                if path.is_file():
                    self._tables[name] = json.loads(path.read_text(encoding="utf-8"))
                    break
            else:
                self._tables[name] = {}
        return self._tables[name]


SNAPSHOT = Snapshot()
_indexes: dict[str, Any] = {}


async def index(kind: str):
    if kind not in _indexes:
        builder = {"item": ency_items.build_item_index, "term": ency_terms.build_term_index,
                   "enemy": ency_enemies.build_enemy_index}[kind]
        _indexes[kind] = await builder(SNAPSHOT)
    return _indexes[kind]


def art_for(view, *, missing: bool = False):
    contents: dict[str, bytes] = {}
    if missing:
        return cc.ChallengeArt(contents)
    for url in card.image_urls(view):
        name = url.rsplit("/", 1)[-1]
        local, cached = LOCAL_ICONS / name, ICON_CACHE / name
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


def catalog(kind: str, group: str = "", *, missing: bool = False) -> Callable[[], Any]:
    async def build():
        view = ency_service.build_catalog_from_index(await index(kind), group)
        return view, art_for(view, missing=missing)
    return build


CASES: dict[str, tuple[str, Callable[[], Any]]] = {
    "item-group": ("物品 · 功能设备（after_item_group_r1 同一份数据：39 条、真图标、按稀有度降序、其他 8 组 4×2）",
                   catalog("item", "54")),
    "item-overview": ("物品 · 总览（after_item_overview_r1：9 组 3×3、「<1%」）", catalog("item")),
    "term-group": ("词条 · 关键词（after_term_group_r1：无图标的文字格、紫色强调、其他 7 组）", catalog("term", "ba.key")),
    "item-materials": ("物品 · 材料（315 条：分页，续页标题加「（续）」，其他分组在最后一张）", catalog("item", "8")),
    "enemy-overview": ("敌人 · 总览（DisplayEnemyTypeTable 的普通 / 进阶 / 精英 / 头目 / 领袖敌人）", catalog("enemy")),
    "enemy-group": ("敌人 · 精英敌人（按阵营分小节，其他强度 + 按阵营两块）", catalog("enemy", "1")),
    "enemy-faction": ("敌人 · 天使阵营（按强度分小节）", catalog("enemy", "wiki_group_monster_angel")),
    "missing-icons": ("物品 · 功能设备，图标全部取不到：整组改用文字格（只缺个别图标时深底框里写名字首字）", catalog("item", "54", missing=True)),
}


def _png_size(png: bytes) -> tuple[int, int]:
    return int.from_bytes(png[16:20], "big"), int.from_bytes(png[20:24], "big")


async def render_case(name: str, output: Path) -> dict:
    from afterglow_frame.client import _render_body

    description = CASES[name][0]
    started = perf_counter()
    view, art = await CASES[name][1]()
    documents = card.catalog_documents(view, art)
    built = perf_counter() - started
    pages = []
    for number, document in enumerate(documents, start=1):
        profile = card.ef.profile(card.WIDTH, card.sc.PADDING, card.PIXEL_RATIO)
        body = _render_body(document, theme=card.ef.theme(), profile=profile,
                            width=None, pixel_ratio=None, intent_labels=None, describe_intent=None)
        tick = perf_counter()
        png = await card.sc.render(document, width=card.WIDTH, pixel_ratio=card.PIXEL_RATIO, label=f"preview {name}")
        file = f"{name}.png" if number == 1 else f"{name}-{number}.png"
        (output / file).write_bytes(png)
        pages.append({"file": file, "size": list(_png_size(png)), "requestBytes": len(body), "pngBytes": len(png),
                      "render_s": round(perf_counter() - tick, 3)})
    return {"title": description, "build_s": round(built, 3), "pages": pages}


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
            for page in reports[name]["pages"]:
                print(f"{page['file']}: {page['size'][0]}x{page['size'][1]} "
                      f"({page['requestBytes'] / 1024:.0f} KiB, {page['render_s']:.2f}s)")
    finally:
        await close_render_client()
    path = args.output_dir / "validation.json"
    previous = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    previous.update(reports)
    path.write_text(json.dumps(previous, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    asyncio.run(main())
