"""Render synthetic Endfield archive-progress cards (/ef 档案 收集) offline, without credentials or the snapshot store.

Usage: .venv/bin/python scripts/render/render_endfield_archive_progress_preview.py
Outputs PNGs and a size report under output/archive-progress-card. Needs the render-server
(otae.render.url, see docs/operations/render_server.md). The "mockup" case has the data of the approved
design (style_audit A_archive_progress_real_r3: AKEData 1.6.4 snapshot, synthetic docNum 472) for a
side-by-side check; the others are edge cases (0 %, 100 %, docNum over the snapshot total, no page icons,
long names, thousands).

The page icons are the AKEData originals the asset lane caches (``prts/icon_entrance_*.png``), read from
--icon-dir (default output/archive-stats-real-icons, shared with the statistics card preview).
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
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
# Load plugins/endfield as a stand-alone package: its __init__ opens the account store.
PACKAGE = "endfield_archive_progress_preview"
package = types.ModuleType(PACKAGE)
package.__path__ = [str(ROOT / "plugins/endfield")]
sys.modules[PACKAGE] = package
models = importlib.import_module(f"{PACKAGE}.catalog.models")
archive_common = importlib.import_module(f"{PACKAGE}.rendering.archive_common")
archive_progress = importlib.import_module(f"{PACKAGE}.rendering.archive_progress")

from otae_bot.infrastructure.rendering.afterglow import close_render_client

PAGE_COUNTS = {"见闻辑录": 429, "音像存档": 27, "中枢档案": 80}
CATEGORY_COUNTS = {"纸质记录": 315, "电子档案": 88, "藏品": 26, "多媒体": 27, "中枢档案": 61, "调查报告": 19}


def view(collected: int = 472, total: int = 536, **changes) -> object:
    values = {
        "nickname": "夜岚", "uid": "****1024", "server_name": "国服", "snapshot_version": "1.6",
        "collected": collected, "total_count": total, "missing": max(total - collected, 0),
        "over_total": collected > total, "page_counts": dict(PAGE_COUNTS), "category_counts": dict(CATEGORY_COUNTS),
    }
    return models.ArchiveProgressView(**{**values, **changes})


def downloaded_for(urls, icon_dir: Path) -> dict[str, str]:
    downloaded = {}
    for url in dict.fromkeys(urls):
        path = icon_dir / url.rsplit("/", 1)[1]
        if path.is_file():
            downloaded[url] = "data:image/png;base64," + base64.b64encode(path.read_bytes()).decode()
    return downloaded


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, default=ROOT / "output/archive-progress-card")
    parser.add_argument("--icon-dir", type=Path, default=ROOT / "output/archive-stats-real-icons")
    args = parser.parse_args()
    args.output_dir.mkdir(parents=True, exist_ok=True)
    thousands = {"见闻辑录": 1429, "音像存档": 127, "中枢档案": 1080}
    cases = {
        "mockup": (view(), True),
        "zero": (view(0), True),
        "complete": (view(536), True),
        "over-total": (view(540), True),
        "no-icons": (view(), False),
        "long-names": (view(nickname="一个非常非常长的终末地玩家昵称用于测试表头副标题换行", server_name="Asia",
                            uid="****1024"), True),
        "thousands": (view(1234, 2636, page_counts=thousands,
                           category_counts={"纸质记录": 1015, "电子档案": 288, "藏品": 126, "多媒体": 127,
                                            "中枢档案": 1061, "调查报告": 19}), True),
        "empty-snapshot": (view(0, 0, page_counts={}, category_counts={}, snapshot_version=""), True),
    }

    from PIL import Image

    reports = {}
    try:
        for name, (card, icons) in cases.items():
            downloaded = downloaded_for(archive_common.page_icon_urls(), args.icon_dir) if icons else {}
            document = archive_progress._build(card, downloaded)
            png = await archive_progress.ef.render(document, label=f"archive-progress-preview {name}")
            (args.output_dir / f"{name}.png").write_bytes(png)
            with Image.open(io.BytesIO(png)) as image:
                size = list(image.size)
            reports[name] = {"size": size, "collected": card.collected, "total": card.total_count,
                             "percent": archive_progress.percent(card), "images": len(downloaded)}
            print(f"{name}: {json.dumps(reports[name], ensure_ascii=False)}")
    finally:
        await close_render_client()
    (args.output_dir / "validation.json").write_text(
        json.dumps(reports, ensure_ascii=False, indent=2) + "\n", encoding="utf-8",
    )


if __name__ == "__main__":
    asyncio.run(main())
