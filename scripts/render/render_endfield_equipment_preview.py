"""Render the Endfield 装备详情 card (/ef 装备 <名>) offline (style_audit ``after_equip_*_r7``).

Usage: .venv/bin/python scripts/render/render_endfield_equipment_preview.py [--cases changxi ...]

Outputs PNGs and ``validation.json`` under output/equipment-card. Needs the render-server (otae.render.url). No
credentials, no database: plugins/endfield is loaded as a stand-alone package; the views come from the real
``AkeCatalog.equipment_view`` over an ``AkeSnapshot`` preloaded with the style audit's AKEData 1.6.4 tables
(b_real, ency_real). Images: the style audit's local copies, else downloaded once into output/equipment-card/icons
(``--offline`` skips that).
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
PACKAGE = "endfield_equipment_preview"
package = types.ModuleType(PACKAGE)
package.__path__ = [str(ROOT / "plugins/endfield")]
sys.modules[PACKAGE] = package
akedata = importlib.import_module(f"{PACKAGE}.catalog.akedata")
repository = importlib.import_module(f"{PACKAGE}.providers.repository")
card = importlib.import_module(f"{PACKAGE}.rendering.equipment")
cc = importlib.import_module(f"{PACKAGE}.rendering.challenge_common")

from otae_bot.infrastructure.rendering.afterglow import close_render_client

AK = Path("/home/otae/style_audit/akedata")
FOLDERS = (AK / "b_real", AK / "ency_real", AK)
LOCAL = (AK / "equip_real", AK / "b_real/icons", AK / "ency_real/icons")
OUTPUT = ROOT / "output/equipment-card"
ICON_CACHE = OUTPUT / "icons"
REVISION = "1.6.4@11775769-12"
OFFLINE = False
CASES = {
    "changxi": ("长息护手·壹型（after_equip_changxi_hand_r7：17 件套、术语图标）", "item_equip_t4_suit_usp02_hand_02"),
    "tuohuang": ("拓荒纤维手套（after_equip_tuohuang_hand_r7：复合属性双图标、副能力）", "item_equip_t4_suit_atb01_hand_02"),
    "jicheng": ("集成实训供能栓（after_equip_jicheng_edc_r7：主能力 + 副能力、18 件套）", "item_equip_t4_parts_wuling00_edc_05"),
    "sheyuan": ("涉渊手甲（after_equip_sheyuan_solo_r7：独立散件，无套组）", "item_equip_t4_parts_wuling02_hand_04"),
}


def snapshot():
    tables = {}
    for folder in FOLDERS:
        for path in folder.glob("*.json"):
            if path.stem not in tables and path.stem != "manifest":
                tables[path.stem] = json.loads(path.read_text(encoding="utf-8"))
    return repository.AkeSnapshot(REVISION, "offline", "", tables)


SNAPSHOT = None


def art_for(view):
    contents: dict[str, bytes] = {}
    for url in card.image_urls(view):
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
            except httpx.HTTPError as exc:
                print(f"image unavailable {name}: {exc}")
                continue
            ICON_CACHE.mkdir(parents=True, exist_ok=True)
            cached.write_bytes(response.content)
            contents[url] = response.content
    return cc.ChallengeArt(contents)


def _png_size(png: bytes) -> tuple[int, int]:
    return int.from_bytes(png[16:20], "big"), int.from_bytes(png[20:24], "big")


async def render_case(name: str, output: Path) -> dict:
    global SNAPSHOT
    SNAPSHOT = SNAPSHOT or snapshot()
    title, key = CASES[name]
    started = perf_counter()
    view = await akedata.AkeCatalog(SNAPSHOT).equipment_view(key)
    document = card.equipment_document(view, art_for(view))
    built = perf_counter() - started
    tick = perf_counter()
    png = await card.sc.render(document, width=card.WIDTH, label=f"preview {name}")
    (output / f"{name}.png").write_bytes(png)
    return {"title": title, "build_s": round(built, 3), "file": f"{name}.png", "size": list(_png_size(png)),
            "pngBytes": len(png), "render_s": round(perf_counter() - tick, 3)}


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
        for name in args.cases:
            reports[name] = report = await render_case(name, args.output_dir)
            print(f"{name}: {report['size'][0]}x{report['size'][1]} ({report['render_s']:.2f}s) {report['title']}")
    finally:
        await close_render_client()
    path = args.output_dir / "validation.json"
    previous = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    previous.update(reports)
    path.write_text(json.dumps(previous, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    asyncio.run(main())
