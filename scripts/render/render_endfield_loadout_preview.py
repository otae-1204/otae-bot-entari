"""Render the Endfield 配装 card (/ef 配装) offline (style_audit ``after_loadout_*_r4``).

Usage: .venv/bin/python scripts/render/render_endfield_loadout_preview.py [--cases pelica laevat]

Outputs PNGs and ``validation.json`` under output/loadout-card. Needs the render-server (otae.render.url) and the
public AKEData tables (the current snapshot, cached on disk; the local 1.6.4 copy lacks the weapon breakthrough
table). No credentials, no database: plugins/endfield is loaded as a stand-alone package and the views come from
the real ``AkeCatalog.loadout``. Images: the style audit's local copies, else downloaded once into
output/loadout-card/icons (``--offline`` skips that).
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
PACKAGE = "endfield_loadout_preview"
package = types.ModuleType(PACKAGE)
package.__path__ = [str(ROOT / "plugins/endfield")]
sys.modules[PACKAGE] = package
akedata = importlib.import_module(f"{PACKAGE}.catalog.akedata")
repository = importlib.import_module(f"{PACKAGE}.providers.repository")
card = importlib.import_module(f"{PACKAGE}.rendering.loadout")
cc = importlib.import_module(f"{PACKAGE}.rendering.challenge_common")

from otae_bot.infrastructure.http.client import close_http_client
from otae_bot.infrastructure.rendering.afterglow import close_render_client

AK = Path("/home/otae/style_audit/akedata")
LOCAL = (AK / "b_real/icons", AK / "weapon_real", AK / "equip_real", AK / "operator_real/icons",
         AK / "ency_real/icons")
OUTPUT = ROOT / "output/loadout-card"
ICON_CACHE = OUTPUT / "icons"
OFFLINE = False
#: name → (title, operator, weapon, [(equipment, enhance, forge overrides)], options)
CASES = {
    "pelica": (
        "佩丽卡 + 爆破单元 + 脉冲式 4 件（after_loadout_pelica_elec_r4：导电普通 4 阶 + 强制 1 阶）",
        "chr_0004_pelica", "wpn_funnel_0008",
        [("item_equip_t4_suit_pulse_cryst01_body_01", 3, ()), ("item_equip_t4_suit_pulse_cryst01_hand_01", 3, ()),
         ("item_equip_t4_suit_pulse_cryst01_edc_01", 3, ()), ("item_equip_t4_suit_pulse_cryst01_edc_02", 3, ())],
    ),
    "laevat": (
        "莱万汀 + 熔铸火焰 + 动火用 3 件 + 集成实训排障刀（after_loadout_laevat_fire_r4：无异常效果、3锻 / 2锻）",
        "chr_0016_laevat", "wpn_sword_0006",
        [("item_equip_t4_suit_fire_natr01_body_02", 3, ()), ("item_equip_t4_suit_fire_natr01_hand_02", 3, ()),
         ("item_equip_t4_suit_fire_natr01_edc_02", 3, ((2, 2),)), ("item_equip_t4_parts_wuling00_edc_01", 3, ())],
    ),
    "bare": (
        "管理员 + 黯色火炬，无装备、Lv.40、0 潜（边界：四槽全空、无异常效果）",
        "chr_0003_endminf", "wpn_sword_0010", [],
    ),
    "partial": (
        "莱万汀 + 熔铸火焰，只穿护甲与一件配件（边界：空槽「未装备」、套装未生效）",
        "chr_0016_laevat", "wpn_sword_0006",
        [("item_equip_t4_suit_fire_natr01_body_02", 3, ()), ("item_equip_t4_parts_wuling00_edc_01", 3, ())],
    ),
}
OPTIONS = {"bare": dict(operator_level=40, operator_potential=0, weapon_level=40, weapon_potential=0)}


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


async def render_case(catalog, name: str, output: Path) -> dict:
    title, operator, weapon, gears = CASES[name]
    options = OPTIONS.get(name, dict(operator_level=90, operator_potential=5, weapon_level=90, weapon_potential=5))
    started = perf_counter()
    view = await catalog.loadout(operator, weapon, gears, **options)
    art = art_for(view)
    document = card.loadout_document(view, art)
    built = perf_counter() - started
    tick = perf_counter()
    png = await card.ef.render(document, width=card.WIDTH, padding=card.PADDING, label=f"preview {name}")
    (output / f"{name}.png").write_bytes(png)
    return {"title": title, "revision": view.source_version, "build_s": round(built, 3), "file": f"{name}.png",
            "size": list(_png_size(png)), "pngBytes": len(png), "render_s": round(perf_counter() - tick, 3),
            "complete": card.complete(view, art)}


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
