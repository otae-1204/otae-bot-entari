"""Render the Endfield 武器详情 card (/ef 武器 <名>) offline (style_audit ``after_weapon_*_r6``).

Usage: .venv/bin/python scripts/render/render_endfield_weapon_preview.py [--cases jue ...]

Outputs PNGs and ``validation.json`` under output/weapon-card. Needs the render-server (otae.render.url). No
credentials, no database: plugins/endfield is loaded as a stand-alone package; the views are built from the style
audit's AKEData 1.6.4 tables (b_real, ency_real) through the real ``build_warfarin_weapon_view`` and
``weapon_recommended_operators``, like ``CatalogAkeData.weapon_view``. Images: the style audit's local copies, else
downloaded once into output/weapon-card/icons (``--offline`` skips that).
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
PACKAGE = "endfield_weapon_preview"
package = types.ModuleType(PACKAGE)
package.__path__ = [str(ROOT / "plugins/endfield")]
sys.modules[PACKAGE] = package
akedata = importlib.import_module(f"{PACKAGE}.catalog.akedata")
weapons = importlib.import_module(f"{PACKAGE}.catalog.views.weapons")
repository = importlib.import_module(f"{PACKAGE}.providers.repository")
card = importlib.import_module(f"{PACKAGE}.rendering.weapon")
cc = importlib.import_module(f"{PACKAGE}.rendering.challenge_common")

from otae_bot.infrastructure.rendering.afterglow import close_render_client

AK = Path("/home/otae/style_audit/akedata")
B, EN = AK / "b_real", AK / "ency_real"
LOCAL = (AK / "weapon_real", B / "icons", EN / "icons", AK / "operator_real")
OUTPUT = ROOT / "output/weapon-card"
ICON_CACHE = OUTPUT / "icons"
REVISION = "1.6.4@11775769-12"
OFFLINE = False
CASES = {
    "jue": ("四二式·肃阵（after_weapon_jue_wpn_r6：条件分行、两张表、Lv4 / Lv9 高亮）", "wpn_funnel_0016"),
    "laevat": ("莱万汀的武器（after_weapon_laevat_wpn_r6）", ""),
    "hongyuan": ("宏愿（after_weapon_hongyuan_r6：术语图标、注释行、三位推荐干员）", "wpn_sword_0021"),
    "three-star": ("三星 达尔霍夫7（两个技能、无推荐干员 → 通用）", "wpn_claym_0010"),
}
_tables: dict[str, object] = {}


def table(path: Path):
    if path not in _tables:
        _tables[path] = json.loads(path.read_text(encoding="utf-8"))
    return _tables[path]


def laevat_weapon() -> str:
    """The weapon the 莱万汀 design shows: her first recommendation."""
    relations = table(B / "CharWpnRecommendTable.json")
    return (relations.get("chr_0016_laevat") or {}).get("weaponIds1", [""])[0]


def view_for(key: str):
    texts = table(AK / "I18nTextTable_CN.json")
    basic = table(B / "WeaponBasicTable.json")[key]
    raw = {
        "meta": {"id": key, "version": REVISION},
        "data": {
            "weaponBasicTable": repository.localize(basic, texts),
            "itemTable": repository.localize(table(B / "ItemTable.json")[key], texts),
            "weaponUpgradeTemplateTable": repository.localize(
                table(B / "WeaponUpgradeTemplateTable.json")[basic["levelTemplateId"]], texts),
            "skillPatchTable": repository.localize(
                {sid: table(B / "SkillPatchTable.json")[sid] for sid in basic["weaponSkillList"]}, texts),
        },
        "refs": {
            "weaponTypes": {str(k): v for k, v in akedata.WEAPON_TYPES.items()},
            "richTextStyleTable": repository.localize(table(EN / "RichTextStyleTable.json"), texts),
            "hyperlinkTextTable": repository.localize(table(EN / "HyperlinkTextTable.json"), texts),
        },
    }
    view = weapons.build_warfarin_weapon_view(raw)
    view.source_name = "AKEData"
    view.operators = akedata.weapon_recommended_operators(
        key, table(B / "CharWpnRecommendTable.json"), table(B / "CharGrowthTable.json"), texts)
    view.operator_names = [name for _id, name in view.operators]
    return view


def art_for(view):
    contents: dict[str, bytes] = {}
    for url in card.image_urls(view):
        name = url.rsplit("/", 1)[-1]
        stem = name.removeprefix("icon_")
        local = next((folder / candidate for folder in LOCAL for candidate in (name, stem)
                      if (folder / candidate).is_file()), None)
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
    title, key = CASES[name]
    key = key or laevat_weapon()
    started = perf_counter()
    view = view_for(key)
    document = card.weapon_document(view, art_for(view))
    built = perf_counter() - started
    tick = perf_counter()
    png = await card.sc.render(document, width=card.WIDTH, label=f"preview {name}")
    (output / f"{name}.png").write_bytes(png)
    return {"title": f"{title} · {view.name}", "build_s": round(built, 3), "file": f"{name}.png",
            "size": list(_png_size(png)), "pngBytes": len(png), "render_s": round(perf_counter() - tick, 3)}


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
