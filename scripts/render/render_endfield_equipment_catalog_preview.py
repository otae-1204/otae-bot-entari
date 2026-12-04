"""Render the Endfield 装备图鉴 cards (/ef 装备 [套组]) offline (style_audit ``after_eq_overview_r1`` / ``after_eq_single_changxi``).

Usage: .venv/bin/python scripts/render/render_endfield_equipment_catalog_preview.py [--cases overview changxi]

Outputs PNGs and ``validation.json`` under output/equipment-catalog-card. Needs the render-server (otae.render.url)
and the public AKEData tables (the current snapshot; the previous minor version's for the NEW marks). No
credentials, no database: plugins/endfield is loaded as a stand-alone package and the view comes from the real
``AkeCatalog.equipment_catalog``. Images: the style audit's local copies, else downloaded once into
output/equipment-catalog-card/icons (``--offline`` skips that).
"""

from __future__ import annotations

import argparse
import asyncio
import importlib
import json
import sys
import types
from pathlib import Path
from time import perf_counter

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
PACKAGE = "endfield_equipment_catalog_preview"
package = types.ModuleType(PACKAGE)
package.__path__ = [str(ROOT / "plugins/endfield")]
sys.modules[PACKAGE] = package
akedata = importlib.import_module(f"{PACKAGE}.catalog.akedata")
repository = importlib.import_module(f"{PACKAGE}.providers.repository")
card = importlib.import_module(f"{PACKAGE}.rendering.equipment_catalog")
cc = importlib.import_module(f"{PACKAGE}.rendering.challenge_common")
commands = importlib.import_module(f"{PACKAGE}.catalog.commands")

from otae_bot.infrastructure.http.client import close_http_client
from otae_bot.infrastructure.rendering.afterglow import close_render_client

AK = Path("/home/otae/style_audit/akedata")
LOCAL = (AK / "equip_real", AK / "b_real/icons")
OUTPUT = ROOT / "output/equipment-catalog-card"
ICON_CACHE = OUTPUT / "icons"
OFFLINE = False
#: name → (title, suit, attribute filter query)
CASES = {
    "overview": ("套组总览（after_eq_overview_r1：两列套组卡、缩略图 +n、独立装备、当期 NEW）", "", ""),
    "changxi": ("单套明细·长息（after_eq_single_changxi：5 列装备卡、词条图标）", "长息", ""),
    "loose": ("单套明细·独立装备套组（边界：无套装效果）", "独立装备套组", ""),
    "attribute": ("按词条筛选·主智识 副意志（边界：多套组明细、主 / 副标记）", "", "主智识 副意志"),
}


def art_for(urls):
    contents: dict[str, bytes] = {}
    for url in urls:
        name = url.rsplit("/", 1)[-1]
        local = next((folder / name for folder in LOCAL if (folder / name).is_file()), None)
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
            except httpx.HTTPError:
                continue
            ICON_CACHE.mkdir(parents=True, exist_ok=True)
            cached.write_bytes(response.content)
            contents[url] = response.content
    return cc.ChallengeArt(contents)


def _png_size(png: bytes) -> tuple[int, int]:
    return int.from_bytes(png[16:20], "big"), int.from_bytes(png[20:24], "big")


async def render_case(catalog, name: str, output: Path) -> dict:
    title, suit, query = CASES[name]
    filters = commands.parse_equipment_attribute_filters(query) if query else ()
    started = perf_counter()
    view = await catalog.equipment_catalog(suit, filters=filters)
    art = art_for(card.image_urls(view))
    document = card.equipment_catalog_document(view, art)
    built = perf_counter() - started
    tick = perf_counter()
    png = await card.ef.render(document, width=card.WIDTH, padding=card.PADDING, pixel_ratio=card.PIXEL_RATIO,
                               label=f"preview {name}")
    (output / f"{name}.png").write_bytes(png)
    return {"title": title, "revision": view.source_version, "build_s": round(built, 3), "file": f"{name}.png",
            "size": list(_png_size(png)), "pngBytes": len(png), "render_s": round(perf_counter() - tick, 3),
            "pieces": view.total_count}


async def main() -> None:
    global OFFLINE
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--output-dir", type=Path, default=OUTPUT)
    parser.add_argument("--cases", nargs="*", choices=list(CASES), default=list(CASES))
    parser.add_argument("--offline", action="store_true", help="do not download missing images")
    args = parser.parse_args()
    OFFLINE = args.offline
    args.output_dir.mkdir(parents=True, exist_ok=True)
    reports = {}
    try:
        catalog = akedata.AkeCatalog(await repository.snapshot())
        for name in args.cases:
            reports[name] = report = await render_case(catalog, name, args.output_dir)
            print(f"{name}: {report['size'][0]}x{report['size'][1]} ({report['render_s']:.2f}s) {report['title']}")
    finally:
        await close_render_client()
        await close_http_client()
    path = args.output_dir / "validation.json"
    previous = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    previous.update(reports)
    path.write_text(json.dumps(previous, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    asyncio.run(main())
