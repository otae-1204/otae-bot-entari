"""Render operator detail cards offline from local AKEData tables, without starting the bot.

Usage: .venv/bin/python scripts/render/render_endfield_operator_preview.py [slug ...]
       slugs: jue minghe laevat pograni liino endminf (default: all)
Tables, icons and portraits come from --akedata (the style audit's AKEData 1.6.4 download: b_real/,
operator_real/, ency_real/, gacha_real/portraits/). The view is built by the production AkeCatalog;
images that the bot would fetch from the AKEData CDN are read from the same folders by file name.
Outputs PNGs under output/after/operator. Needs the render-server (otae.render.url, see
docs/operations/render_server.md).
"""

from __future__ import annotations

import argparse
import asyncio
import importlib
import io
import json
import sys
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
# Load plugins/endfield as a stand-alone package: its __init__ opens the account store.
PACKAGE = "endfield_operator_preview"
package = types.ModuleType(PACKAGE)
package.__path__ = [str(ROOT / "plugins/endfield")]
sys.modules[PACKAGE] = package
akedata = importlib.import_module(f"{PACKAGE}.catalog.akedata")
operator = importlib.import_module(f"{PACKAGE}.rendering.operator")

from otae_bot.infrastructure.rendering.afterglow import close_render_client  # noqa: E402

TARGETS = {
    "jue": ("诀", "operator_real/chr_0032_lizhiyan.png"),
    "minghe": ("明河", "gacha_real/portraits/chr_0037_minghe.png"),
    "laevat": ("莱万汀", "operator_real/chr_0016_laevat.png"),
    "pograni": ("骏卫", "operator_real/chr_0029_pograni.png"),
    "liino": ("梨诺", "operator_real/chr_0035_liino.png"),
    "endminf": ("chr_0003_endminf", "operator_real/chr_0003_endminf.png"),
}
TABLES = {
    "CharacterTable": "b_real", "CharGrowthTable": "b_real", "ItemTable": "b_real", "SkillPatchTable": "b_real",
    "CharProfessionTable": "b_real", "CharTypeTable": "b_real", "RichTextStyleTable": "ency_real",
    "HyperlinkTextTable": "ency_real", "I18nTextTable_CN": ".", "CharacterPotentialTable": "operator_real",
    "PotentialTalentEffectTable": "operator_real", "CharBattleTagTable": "operator_real",
}


class OfflineSnapshot:
    def __init__(self, folder: Path, version: str):
        self.folder = folder
        self.version = self.revision = version
        self._tables: dict[str, dict] = {}

    async def table(self, name: str) -> dict:
        if name not in self._tables:
            path = self.folder / TABLES[name] / f"{name}.json"
            self._tables[name] = await asyncio.to_thread(lambda: json.loads(path.read_text(encoding="utf-8")))
        return self._tables[name]

    async def tables(self, *names: str) -> list[dict]:
        return [await self.table(name) for name in names]


def local_images(folder: Path) -> dict[str, Path]:
    files: dict[str, Path] = {}
    for sub in ("operator_real/icons", "b_real/icons"):
        for path in (folder / sub).glob("*.png"):
            files.setdefault(path.name, path)
    for path in (folder / "b_real/icons").glob("icon_profession_*"):
        files[path.name] = path
    return files


def load_art(view, folder: Path, portrait: Path):
    detail = view.detail
    styles = operator.term_styles(view)
    groups = operator.image_groups(view, detail, styles, operator.used_terms(operator.card_texts(view, detail), styles))
    files = local_images(folder)
    contents: dict[str, bytes] = {}
    missing = []
    for key, urls in groups.items():
        path = next((files[url.rsplit("/", 1)[-1]] for url in urls if url.rsplit("/", 1)[-1] in files), None)
        if path is None:
            missing.append(key)
            continue
        contents[key] = path.read_bytes()
    return operator.prepare_art(contents, portrait.read_bytes() if portrait.exists() else None), missing


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("slugs", nargs="*", default=list(TARGETS))
    parser.add_argument("--akedata", type=Path, default=Path("/home/otae/style_audit/akedata"))
    parser.add_argument("--output-dir", type=Path, default=ROOT / "output/after/operator")
    args = parser.parse_args()
    args.output_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = args.akedata / "manifest.json"
    manifest = json.loads(await asyncio.to_thread(manifest_path.read_text, encoding="utf-8"))
    # The footer shows the version as the bot does ("1.6.4@<build>").
    version = importlib.import_module(f"{PACKAGE}.stages.akedata").parse_akedata_version(manifest).id

    from PIL import Image

    try:
        for slug in args.slugs:
            query, portrait = TARGETS[slug]
            catalog = akedata.AkeCatalog(OfflineSnapshot(args.akedata, version))
            view = await catalog.operator_view(query)
            art, missing = await asyncio.to_thread(load_art, view, args.akedata, args.akedata / portrait)
            png = await operator.render_operator(view, art)
            path = args.output_dir / f"{slug}.png"
            path.write_bytes(png)
            with Image.open(io.BytesIO(png)) as image:
                size = image.size
            note = f" missing images: {', '.join(missing)}" if missing else ""
            print(f"{slug}: {size[0]}x{size[1]} {len(png) // 1024} KiB -> {path}{note}")
    finally:
        await close_render_client()


if __name__ == "__main__":
    asyncio.run(main())
