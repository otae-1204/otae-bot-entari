"""Render synthetic Endfield exploration cards (/ef 探索) offline, without credentials or the account store.

Usage: .venv/bin/python scripts/render/render_endfield_exploration_preview.py [--only CASE]
``--file detail.json`` adds a case from a saved, redacted card/detail response.
Outputs PNGs (``<case>.png``, or ``<case>-<page>.png`` for paged cases) and a size report under
output/exploration-card. Needs the render-server (otae.render.url, see docs/operations/render_server.md).

"mockup" has the data of the approved design (style_audit render_b_exploration_real.py: the screenshot fixture,
13 areas in two regions, packaged official map art); "real-categories" has what production sends (card/detail
domain_N IDs with English names, a region the colour table does not know, areas short of their totals, unknown
and over-collected cells, a save time); the others are edge cases. No network: thumbnails are the packaged
official art, plus stitched local tiles for the "fallback-tiles" case.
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
PACKAGE = "endfield_exploration_preview"
package = types.ModuleType(PACKAGE)
package.__path__ = [str(ROOT / "plugins/endfield")]
sys.modules[PACKAGE] = package
models = importlib.import_module(f"{PACKAGE}.account.exploration.models")
service = importlib.import_module(f"{PACKAGE}.account.exploration.service")
thumbnails = importlib.import_module(f"{PACKAGE}.account.exploration.thumbnails")
card = importlib.import_module(f"{PACKAGE}.rendering.exploration")

from otae_bot.infrastructure.rendering.afterglow import close_render_client

FIXTURE = ROOT / "tests/fixtures/endfield/exploration/screenshot.json"
P = models.CollectionProgress


def mockup(**overrides):
    """The approved design's data (render_b_exploration_real.build_view)."""
    detail = json.loads(FIXTURE.read_text(encoding="utf-8"))["detail"]
    view = service.build_exploration_view(detail, uid="****5821", nickname="截图示例（非实时查询）",
                                          server_name="国服", version="1.2")
    return replace(view, **overrides)


def level(level_id, name, *values):
    return {"levelId": level_id, "name": name,
            **{key: value for (key, _), value in zip(models.COLLECTION_COLUMNS, values) if value is not None}}


def c(count, total):
    return {"count": count, "total": total}


def real_categories():
    """What card/detail sends: domain_N IDs with English or bare-ID names (the packaged manifest supplies the
    Chinese ones), the oldest map first, a future map the colour table does not know; short, unknown and
    over-collected cells; a save time."""
    detail = {
        "base": {"name": "塔卫二巡检员", "saveTime": 1795400640},
        "domain": [
            {"domainId": "domain_1", "name": "Valley IV", "levels": [
                level("map01_lv001", "The Hub", c(41, 52), c(18, 20), c(4, 4), c(1, 2), c(0, 0), c(3, 6)),
                level("map01_lv002", "Valley Pass", c(30, 30), c(12, 12), c(0, 0), c(0, 0), c(2, 2), c(0, 0)),
                level("map01_lv003", "Aburrey Quarry", c(22, 40), {"total": 15}, c(2, 3), c(0, 0), c(1, 2),
                      c(5, 5)),
            ]},
            {"domainId": "domain_2", "name": {"en": "Wuling"}, "levels": [
                level("map02_lv001", "map02_lv001", c(28, 28), c(0, 0), c(0, 0), c(0, 0), c(0, 0), c(7, 7)),
                level("indie_dg007", "indie_dg007", c(5, 5), c(2, 2), c(0, 0), c(0, 0), c(1, 1), c(0, 0)),
                level("map02_lv005", "Test Area", c(12, 32), c(9, 17), c(3, 2), c(1, 1), c(0, 0), c(0, 0)),
                level("map02_lv009", "Wuling City", c(150, 198), c(40, 61), c(8, 8), c(1, 1), c(6, 8), c(0, 0)),
            ]},
            {"domainId": "domain_3", "name": "Frontier", "levels": [
                level("map03_lv001", "New Level", c(0, 24), c(0, 9), c(0, 3), c(0, 0), c(0, 1), c(0, 2)),
            ]},
        ],
    }
    return service.build_exploration_view(detail, uid="****1024", server_name="1", version="1.2")


def edge_cases() -> dict:
    base = mockup()
    wuling, valley = base.regions
    zero = tuple(
        replace(region, levels=tuple(
            replace(item, collections=tuple(P(0, value.total) if value.total else value for value in item.collections))
            for item in region.levels))
        for region in base.regions
    )
    unknown = list(wuling.levels[:4])
    unknown[1] = replace(unknown[1], collections=(P(None, 39), P(13, None), P(), P(0, 0), P(2, 2), P(9, 8)))
    long_level = replace(wuling.levels[0], name="一个名字特别特别长的测试地区名称用来换行")
    many = tuple(
        replace(region, region_id=f"{region.region_id}-{index}", levels=tuple(
            replace(item, level_id=f"{item.level_id}-{copy}") for copy in range(2) for item in region.levels))
        for index, region in enumerate((wuling, valley, wuling), 1)
    )
    return {
        "mockup": base,
        "real-categories": real_categories(),
        "single": mockup(regions=(replace(valley, levels=valley.levels[:1]),)),
        "zero-progress": mockup(regions=zero),
        "missing-images": base,
        "long-names": mockup(nickname="一个很长很长很长的管理员昵称测试", regions=(
            models.ExplorationRegion("domain_9", "一个名字很长的未来大区名称测试", (long_level, *wuling.levels[1:3])),
            valley)),
        "missing-data": mockup(nickname="管理员", uid="", server_name="", version="", warnings=(
            "部分地区明细格式异常，仅展示可读取的收集记录。",), regions=(
            replace(wuling, levels=tuple(unknown)), models.ExplorationRegion("domain_1", "四号谷地", ()))),
        "empty": mockup(regions=(), saved_at="2026-11-16 10:24"),
        "fallback-tiles": mockup(regions=(replace(wuling, levels=wuling.levels[:3]),)),
        "many": mockup(regions=many),
    }


def tile_png(color) -> str:
    from PIL import Image, ImageDraw

    image = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    ImageDraw.Draw(image).rounded_rectangle((6, 6, 58, 58), radius=10, fill=color)
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return "data:image/png;base64," + base64.b64encode(buffer.getvalue()).decode("ascii")


def thumbs_for(name: str, view):
    if name == "missing-images":
        return {}
    found = thumbnails.match_official_thumbnails(view)
    if name == "fallback-tiles":
        # A 3 × 2 AKEData tile grid for the first area, the second area's art replaced by an incomplete grid.
        first, second = ((view.regions[0].region_id, view.regions[0].levels[index].level_id) for index in (0, 1))
        colors = ((150, 160, 168, 255), (120, 130, 140, 255), (180, 186, 190, 255))
        tiles = tuple(thumbnails.MapTile(tile_png(colors[(x + y) % 3]), x, y) for y in range(2) for x in range(3))
        found[first] = thumbnails.MapThumbnail(3, 2, tiles)
        found[second] = thumbnails.MapThumbnail(2, 1, (thumbnails.MapTile("https://akedata.invalid/x.png", 0, 0),
                                                         thumbnails.MapTile(tile_png(colors[0]), 1, 0)))
    return found


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--output-dir", type=Path, default=ROOT / "output/exploration-card")
    parser.add_argument("--only", help="render just this case")
    parser.add_argument("--file", type=Path,
                        help="also render a saved, redacted card/detail JSON (its 'detail' or the object itself) as "
                             "case 'file'; the nickname is replaced and the UID left out")
    args = parser.parse_args()
    args.output_dir.mkdir(parents=True, exist_ok=True)
    report = {}
    from PIL import Image

    cases = edge_cases()
    if args.file:
        payload = json.loads(args.file.read_text(encoding="utf-8"))
        detail = payload.get("data", payload).get("detail", payload)
        detail = {**detail, "base": {**detail.get("base", {}), "name": "文件样例"}}
        cases["file"] = service.build_exploration_view(detail, uid="", server_name="1")
    try:
        for name, view in cases.items():
            if args.only and name != args.only:
                continue
            art = await asyncio.to_thread(card.prepare_art, thumbs_for(name, view), {})
            pngs = await card.render_exploration_pages(view, art)
            for index, png in enumerate(pngs, 1):
                key = name if len(pngs) == 1 else f"{name}-{index}"
                path = args.output_dir / f"{key}.png"
                path.write_bytes(png)
                with Image.open(io.BytesIO(png)) as image:
                    report[key] = list(image.size)
                print(f"{path.relative_to(ROOT)} {report[key]}")
    finally:
        await close_render_client()
    if not args.only:
        (args.output_dir / "sizes.json").write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n",
                                                    encoding="utf-8")


if __name__ == "__main__":
    asyncio.run(main())
