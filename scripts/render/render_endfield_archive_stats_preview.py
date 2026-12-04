"""Render synthetic Endfield intel-archive statistics cards (/ef 档案) offline, without the archive snapshot store.

Usage: .venv/bin/python scripts/render/render_endfield_archive_stats_preview.py
Outputs PNGs and a size report under output/archive-stats-card. Needs the render-server
(otae.render.url, see docs/operations/render_server.md). The "mockup" case has the data of the approved
design (style_audit A_archive_stats_real_r2: AKEData 1.6.4 against 1.5.3, 35 new archive entries, 23 previewed)
for a side-by-side check.

Item art and the page icons are the AKEData originals the asset lane caches (``prts/icon/<name>.png``, 256px
square; ``prts/icon_entrance_*.png``), read from --icon-dir (default output/archive-stats-real-icons). A missing
file shows the 「暂无图像」 fallback.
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
PACKAGE = "endfield_archive_stats_preview"
package = types.ModuleType(PACKAGE)
package.__path__ = [str(ROOT / "plugins/endfield")]
sys.modules[PACKAGE] = package
models = importlib.import_module(f"{PACKAGE}.catalog.models")
akedata = importlib.import_module(f"{PACKAGE}.providers.akedata")
archive_common = importlib.import_module(f"{PACKAGE}.rendering.archive_common")
archive_stats = importlib.import_module(f"{PACKAGE}.rendering.archive_stats")

from otae_bot.infrastructure.rendering.afterglow import close_render_client

PAGES = {"text": "见闻辑录", "multi_media": "音像存档", "document": "中枢档案"}
CATEGORIES = {"paper": "纸质记录", "collection": "藏品", "media": "多媒体", "document": "中枢档案", "report": "调查报告"}
#: (item id, name, page id, category id, icon): the 35 entries AKEData 1.6.4 added over 1.5.3, in snapshot order.
MOCKUP = (
    ("nar_paper_map02_16001_1", "寻觅者的留言", "text", "paper", "prts_read_note"),
    ("nar_paper_map02_16002_1", "《“浣清”二字考略》", "text", "paper", "prts_read_note"),
    ("nar_paper_map02_16003_1", "潦草的菜谱推演", "text", "paper", "prts_read_notebook"),
    ("nar_paper_map02_16004_1", "食材备忘", "text", "paper", "prts_read_note"),
    ("nar_paper_map02_16005_1", "“手不停”的猜测", "text", "paper", "prts_read_note"),
    ("nar_paper_map02_16006_1", "“跑得快”的猜测", "text", "paper", "prts_read_note"),
    ("nar_paper_map02_16007_1", "“大嗓门”的猜测", "text", "paper", "prts_read_note"),
    ("nar_paper_map02_16008_1", "写生者极度狂喜后的认真留言", "text", "paper", "prts_read_note"),
    ("nar_paper_map02_16010_1", "待整理的采访记录", "text", "paper", "prts_read_document"),
    ("nar_paper_map02_16011_1", "墨魉的留言", "text", "paper", "prts_read_note"),
    ("nar_paper_map02_16012_1", "有关烟火钱的留言", "text", "paper", "prts_read_note"),
    ("nar_paper_map02_16013_1", "误入者的留言", "text", "paper", "prts_read_note"),
    ("nar_paper_map02_16014_1", "食客的留言", "text", "paper", "prts_read_note"),
    ("nar_paper_map02_16016_1", "注视者的沉思（其一）", "text", "paper", "prts_read_notebook"),
    ("nar_paper_map02_16016_2", "注视者的沉思（其二）", "text", "paper", "prts_read_notebook"),
    ("nar_paper_map02_16016_3", "注视者的沉思（其三）", "text", "paper", "prts_read_notebook"),
    ("nar_paper_map02_16021_1", "极度简陋的墨魉", "text", "paper", "prts_read_note"),
    ("nar_paper_map02_16022_1", "观月者的留字", "text", "paper", "prts_read_note"),
    ("nar_paper_map02_research8_1_1", "温柔的奇闻集", "text", "paper", "prts_read_file"),
    ("nar_paper_map02_research8_2_1", "爽朗的奇闻集", "text", "paper", "prts_read_file"),
    ("nar_paper_map02_research8_3_1", "有力的奇闻集", "text", "paper", "prts_read_file"),
    ("nar_paper_map02_research8_4_1", "微醺的奇闻集", "text", "paper", "prts_read_file"),
    ("nar_paper_map02_research8_5_1", "火热的奇闻集", "text", "paper", "prts_read_file"),
    ("nar_paper_map02_research8_6_1", "超然的奇闻集", "text", "paper", "prts_read_file"),
    ("nar_report_map02_research8_7_1", "被妥善保存的信纸", "text", "paper", "prts_read_letter"),
    ("nar_paper_map02_research10_1_1", "给大小姐的信（草稿）", "text", "paper", "prts_read_letter"),
    ("nar_paper_map02_research10_2_1", "无奈墨魉的留字", "text", "paper", "prts_read_note"),
    ("nar_paper_map02_research10_3_1", "思考者的留言", "text", "paper", "prts_read_note"),
    ("nar_paper_map02_research10_4_1", "墨魉的欢快留言", "text", "paper", "prts_read_notebook"),
    ("nar_collection_map02_16019_1", "旧时新枝", "text", "collection", "prts_c37m3_branch"),
    ("nar_media_map02_16017_1", "写生者的探讨", "multi_media", "media", "prts_listen_record"),
    ("nar_document_v1d6_1_1", "祀的画", "document", "document", "prts_centralAchive_new"),
    ("nar_document_v1d6_2_1", "化物", "document", "document", "prts_centralAchive_new"),
    ("nar_report_map02_research8_8_1", "奇人辑录", "document", "report", "prts_centralAchive_basic"),
    ("nar_report_map02_research10_5_1", "有关化物的行为方式的调查报告", "document", "report", "prts_read_document"),
)
SNAPSHOT = {
    "version": "1.6", "total_count": 536, "group_count": 483,
    "page_counts": {"见闻辑录": 429, "音像存档": 27, "中枢档案": 80},
    "category_counts": {"纸质记录": 315, "电子档案": 88, "藏品": 26, "多媒体": 27, "中枢档案": 61, "调查报告": 19},
    "source": "akedata",
}
ICON_BASE = akedata.AKEDATA_PRTS_ICON_BASE


def mockup_items() -> list:
    return [
        models.ArchiveItemView(item_id=item_id, name=name, page_id=page, page_name=PAGES[page],
                               category_id=category, category_name=CATEGORIES[category],
                               icon_url=f"{ICON_BASE}/{icon}.png")
        for item_id, name, page, category, icon in MOCKUP
    ]


def view(items: list, *, previous: str = "1.5", **current) -> object:
    return models.ArchiveDiffView(current=models.ArchiveSnapshotView(**{**SNAPSHOT, **current}),
                                  previous_version=previous, new_items=items)


def downloaded_for(urls, icon_dir: Path) -> dict[str, str]:
    downloaded = {}
    for url in dict.fromkeys(urls):
        path = icon_dir / url.rsplit("/", 1)[1]
        if path.is_file():
            downloaded[url] = "data:image/png;base64," + base64.b64encode(path.read_bytes()).decode()
    return downloaded


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, default=ROOT / "output/archive-stats-card")
    parser.add_argument("--icon-dir", type=Path, default=ROOT / "output/archive-stats-real-icons")
    args = parser.parse_args()
    args.output_dir.mkdir(parents=True, exist_ok=True)
    items = mockup_items()
    long = [
        replace(items[7], name="写生者极度狂喜后的认真留言与一段特别特别长的补充说明用于测试换行与截断"),
        replace(items[1], icon_url="https://example.invalid/missing.png"),
        replace(items[30], page_name="", page_id=""),
        # The one AKEData name with inline markup (nar_digital_map02_13003_1), as the snapshot stores it.
        replace(items[2], name="<@nar.mark>\u200b■\u200b■\u200b■\u200b■\u200b</>文明<@nar.mark>\u200b■\u200b■\u200b■\u200b</>保护协定"),
        *items[31:35],
    ]
    many = [replace(item, item_id=f"{item.item_id}#{index}") for index in range(4) for item in items]
    cases = {
        "mockup": view(items),
        "all-shown": view(items[29:]),
        "long-names": view(long),
        "audio-wide": view([*items[30:31] * 5, *items[31:35]]),
        "no-new": view([]),
        "no-baseline": view([], previous=""),
        "many": view(many, total_count=1234, group_count=1100),
    }

    from PIL import Image

    reports = {}
    try:
        for name, card in cases.items():
            previewed = archive_stats.preview_items(card.new_items)
            urls = [item.icon_url for item in previewed if item.icon_url] + archive_common.page_icon_urls()
            downloaded = downloaded_for(urls, args.icon_dir)
            document = archive_stats._build(card, previewed, downloaded)
            png = await archive_stats.ef.render(document, pixel_ratio=archive_stats.PIXEL_RATIO,
                                                label=f"archive-stats-preview {name}")
            (args.output_dir / f"{name}.png").write_bytes(png)
            with Image.open(io.BytesIO(png)) as image:
                size = list(image.size)
            reports[name] = {"size": size, "new": len(card.new_items), "previewed": len(previewed),
                             "images": len(downloaded)}
            print(f"{name}: {json.dumps(reports[name], ensure_ascii=False)}")
    finally:
        await close_render_client()
    (args.output_dir / "validation.json").write_text(
        json.dumps(reports, ensure_ascii=False, indent=2) + "\n", encoding="utf-8",
    )


if __name__ == "__main__":
    asyncio.run(main())
