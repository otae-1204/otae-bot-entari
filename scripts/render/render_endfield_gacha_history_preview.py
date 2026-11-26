"""Render synthetic Endfield gacha history cards (/ef 抽卡记录) offline, without accounts or records.

Usage: .venv/bin/python scripts/render/render_endfield_gacha_history_preview.py
Outputs PNGs and a size report under output/gacha-history-card. Needs the render-server
(otae.render.url, see docs/operations/render_server.md). The "mockup" case has the records of the
approved design (style_audit A_gacha_history_r3) for a side-by-side check.

Icons are the AKEData originals the asset lane caches (charremoteicon for operators, itemiconbig for
weapons), read from --icon-dir as <item id>.png (default output/gacha-history-real-icons). A missing
file shows the text fallback (the rarity in the frame).
"""

from __future__ import annotations

import argparse
import asyncio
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
PACKAGE = "endfield_gacha_history_preview"
package = types.ModuleType(PACKAGE)
package.__path__ = [str(ROOT / "plugins/endfield")]
sys.modules[PACKAGE] = package
models = importlib.import_module(f"{PACKAGE}.catalog.models")
history = importlib.import_module(f"{PACKAGE}.rendering.gacha_history")

from otae_bot.infrastructure.rendering.afterglow import close_render_client

CHAR_POOL, WEAPON_POOL = "特许寻访·熔火灼痕", "武库申领·熔铸"
#: name -> (item id, type, detail); the rarities below are the mockup's, not the game's.
ITEMS = {
    "埃特拉": ("chr_0021_whiten", "角色", ""), "陈千语": ("chr_0005_chen", "角色", ""),
    "莱万汀": ("chr_0016_laevat", "角色", ""), "佩丽卡": ("chr_0004_pelica", "角色", ""),
    "秋栗": ("chr_0019_karin", "角色", ""), "赛希": ("chr_0011_seraph", "角色", ""),
    "昼雪": ("chr_0014_aurora", "角色", ""),
    "坚城铸造者": ("wpn_sword_0007", "武器", "单手剑"), "呼啸守卫": ("wpn_pistol_0002", "武器", "施术单元"),
    "寻路者道标": ("wpn_lance_0003", "武器", "长柄武器"), "熔铸火焰": ("wpn_sword_0006", "武器", "单手剑"),
}
MOCKUP = (
    ("2026-11-15 21:00", "埃特拉", 4), ("2026-11-15 20:07", "陈千语", 5), ("2026-11-15 19:14", "坚城铸造者", 4),
    ("2026-11-15 18:21", "莱万汀", 6), ("2026-11-15 17:28", "呼啸守卫", 4), ("2026-11-15 16:35", "佩丽卡", 5),
    ("2026-11-14 21:42", "秋栗", 4), ("2026-11-14 20:49", "寻路者道标", 4), ("2026-11-14 19:56", "秋栗", 4),
    ("2026-11-14 18:03", "赛希", 5), ("2026-11-14 17:10", "寻路者道标", 4), ("2026-11-14 16:17", "秋栗", 4),
    ("2026-11-13 21:24", "寻路者道标", 4), ("2026-11-13 20:31", "陈千语", 5), ("2026-11-13 19:38", "熔铸火焰", 6),
    ("2026-11-13 18:45", "秋栗", 4), ("2026-11-13 17:52", "秋栗", 4), ("2026-11-13 16:59", "昼雪", 5),
    ("2026-11-12 21:06", "坚城铸造者", 4), ("2026-11-12 20:13", "秋栗", 4),
)


def mockup_items(icon_dir: Path) -> list:
    items = []
    for time, name, rarity in MOCKUP:
        item_id, item_type, detail = ITEMS[name]
        icon = icon_dir / f"{item_id}.png"
        items.append(models.GachaHistoryItemView(
            time=time, pool_name=CHAR_POOL if item_type == "角色" else WEAPON_POOL, item_name=name,
            rarity=rarity, item_type=item_type, detail=detail, icon_path=str(icon) if icon.is_file() else "",
        ))
    return items


def view(items: list, **changes):
    base = models.GachaHistoryView(nickname="夜岚", uid="****1024", server_name="国服", page=1, total_pages=12,
                                   total=236, items=items)
    return replace(base, **changes)


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, default=ROOT / "output/gacha-history-card")
    parser.add_argument("--icon-dir", type=Path, default=ROOT / "output/gacha-history-real-icons")
    args = parser.parse_args()
    args.output_dir.mkdir(parents=True, exist_ok=True)
    items = mockup_items(args.icon_dir)
    rarities = [replace(items[0], item_name=f"{rarity} 星示例", rarity=rarity) for rarity in (6, 5, 4, 3)]
    cases = {
        "mockup": view(items),
        "single": view(items[3:4], page=1, total_pages=1, total=1),
        "last-page": view(items[:7], page=12, total_pages=12, total=227, pool_filter="特许寻访"),
        "empty": view([], page=1, total_pages=1, total=0),
        "rarities": view(rarities + [replace(item, icon_path="") for item in rarities], total=8, total_pages=1),
        "long": view([
            replace(items[3], item_name="超长干员名称用于测试换行" * 3, pool_name="超长卡池名称·" * 5,
                    detail="超长武器类型名称" * 6),
            replace(items[2], item_name="LONG_WEAPON_NAME_" * 6, time="2026-11-15 19:14:59"),
            *items[4:8],
        ], nickname="很长的终末地角色昵称用于布局测试" * 2, total=123456, page=999, total_pages=6173,
           pool_filter="超长卡池过滤条件名称" * 3),
    }

    from PIL import Image

    reports = {}
    try:
        for name, card in cases.items():
            icons = history.history_icons(card)
            png = await history.ef.render(history.gacha_history_document(card, icons),
                                          label=f"gacha-history-preview {name}")
            (args.output_dir / f"{name}.png").write_bytes(png)
            with Image.open(io.BytesIO(png)) as image:
                reports[name] = {"size": list(image.size), "pngBytes": len(png), "icons": len(icons)}
            print(f"{name}: {json.dumps(reports[name], ensure_ascii=False)}")
    finally:
        await close_render_client()
    (args.output_dir / "validation.json").write_text(
        json.dumps(reports, ensure_ascii=False, indent=2) + "\n", encoding="utf-8",
    )


if __name__ == "__main__":
    asyncio.run(main())
