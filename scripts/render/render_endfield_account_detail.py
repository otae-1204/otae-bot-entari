"""Render the Endfield account detail card (/ef 账号) from a saved, redacted Skland card/detail response.

Usage: .venv/bin/python scripts/render/render_endfield_account_detail.py [--detail response.json]
Images are fetched through the bot's asset lane; the card goes through the render-server (otae.render.url).
For synthetic data and edge cases without a saved response, see render_endfield_account_detail_preview.py.
"""

from __future__ import annotations

import argparse
import asyncio
import importlib
import json
import sys
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
# Load plugins/endfield as a stand-alone package: its __init__ opens the account store.
PACKAGE = "endfield_account_detail_render"
package = types.ModuleType(PACKAGE)
package.__path__ = [str(ROOT / "plugins/endfield")]
sys.modules[PACKAGE] = package
service = importlib.import_module(f"{PACKAGE}.account.detail.service")
card = importlib.import_module(f"{PACKAGE}.rendering.account_detail")

from otae_bot.infrastructure.http.client import close_http_client
from otae_bot.infrastructure.rendering.afterglow import close_render_client

RESPONSE_DIR = ROOT / ".runtime" / "skland_reverse" / "responses"


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--detail", type=Path, default=RESPONSE_DIR / "redacted_public_current_self_20260720_detail.json")
    parser.add_argument("--uid", default="****1234")
    parser.add_argument("--server-name", default="China")
    parser.add_argument("--output-dir", type=Path, default=ROOT / ".runtime" / "endfield_account_detail")
    return parser.parse_args()


async def render(args: argparse.Namespace) -> list[str]:
    payload = json.loads(args.detail.read_text(encoding="utf-8"))
    detail = (payload.get("data") or {}).get("detail") or {}
    view = service.build_account_detail_view(detail, uid=args.uid, server_name=args.server_name)
    args.output_dir.mkdir(parents=True, exist_ok=True)
    pages = await card.draw_account_detail_cards(view)
    outputs = []
    for index, png in enumerate(pages, 1):
        path = args.output_dir / (f"endfield_account_detail_p{index}.png" if len(pages) > 1
                                  else "endfield_account_detail.png")
        path.write_bytes(png)
        outputs.append(str(path.resolve()))
    return outputs


async def async_main() -> None:
    args = parse_args()
    try:
        outputs = await render(args)
        print(json.dumps({"ok": True, "outputs": outputs}, ensure_ascii=False, indent=2))
    finally:
        await close_http_client()
        await close_render_client()


if __name__ == "__main__":
    asyncio.run(async_main())
