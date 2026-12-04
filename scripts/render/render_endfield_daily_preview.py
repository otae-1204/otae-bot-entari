"""Render synthetic daily dashboards offline, without starting the bot or reading accounts.

Usage: .venv/Scripts/python.exe scripts/render/render_endfield_daily_preview.py
       Add --stress to render 15 accounts; --avatar PATH to preview a local avatar.
Outputs PNGs and a size report under output/daily-dashboard. Needs the render-server
(otae.render.url, see docs/operations/render_server.md). The "mockup" case has the accounts of the
approved design (style_audit C_daily_s5) for a side-by-side check.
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
PACKAGE = "endfield_daily_preview"
package = types.ModuleType(PACKAGE)
package.__path__ = [str(ROOT / "plugins/endfield")]
sys.modules[PACKAGE] = package
models = importlib.import_module(f"{PACKAGE}.catalog.models")
daily = importlib.import_module(f"{PACKAGE}.rendering.daily")

from otae_bot.infrastructure.rendering.afterglow import close_render_client, data_uri


def sample_accounts(avatar: Path | None) -> list:
    normal = models.DailyAccountView(
        nickname="夜岚", uid="****1024", server_name="国服", account_level=60,
        avatar_url=data_uri(avatar.read_bytes()) if avatar else "",
        stamina_current=46, stamina_max=360, stamina_recover_text="37 小时 40 分回满",
        daily_current=100, daily_max=100, weekly_current=10, weekly_max=10,
        bp_level=45, bp_max=60,
    )
    return [
        normal,
        replace(normal, nickname="亚服小号", uid="****8888", server_name="亚服",
                avatar_url="", account_level=32, stamina_current=360, stamina_recover_text="已回满",
                daily_current=40, weekly_current=4, bp_level=60),
        replace(normal, nickname="今天从零开始", uid="****0000", avatar_url="",
                stamina_current=0, stamina_recover_text="45 小时 0 分回满",
                daily_current=0, weekly_current=0, bp_level=0),
        models.DailyAccountView(
            nickname="失效账号 <备用>", uid="****6666", server_name="国服",
            status="failed", message="登录凭据已过期，请重新绑定。<error> & \"detail\"",
        ),
        models.DailyAccountView(
            nickname="这是一个用于检查换行的超长账号昵称ABCDEFGHIJKLMNOPQRSTUVWXYZ管理员",
            uid="----", server_name="国服",
        ),
    ]


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, default=ROOT / "output/daily-dashboard")
    parser.add_argument("--avatar", type=Path)
    parser.add_argument("--stress", action="store_true")
    args = parser.parse_args()
    args.output_dir.mkdir(parents=True, exist_ok=True)
    accounts = sample_accounts(args.avatar)
    cases = {"single": accounts[:1], "multi": accounts, "empty": []}
    cases["boundaries"] = [
        replace(accounts[0], nickname="部分字段缺失", stamina_max=None,
                daily_current=None, weekly_max=None, bp_max=0),
        replace(accounts[0], nickname="超出上限 / 异常负值", stamina_current=420,
                stamina_recover_text="已回满", daily_current=120, weekly_current=-1, bp_level=65),
        replace(accounts[3], message="很长的错误详情 " + "NETWORK_ERROR_" * 32),
    ]
    if args.stress:
        cases["stress-15"] = [replace(accounts[0], nickname=f"管理员 {i:02d}") for i in range(1, 16)]

    cases["mockup"] = [
        replace(accounts[0], stamina_current=146, stamina_recover_text="25 小时 40 分回满", weekly_current=8),
        accounts[1],
        replace(accounts[2], stamina_current=12, stamina_recover_text="43 小时 0 分回满", bp_level=3),
        replace(accounts[3], nickname="失效账号", message="登录凭据已过期，请重新绑定。"),
    ]

    from PIL import Image

    reports = {}
    try:
        for name, rows in cases.items():
            at = "2026-11-16 11:06" if name == "mockup" else "2026-09-11 11:06"
            view = models.DailyDashboardView(accounts=rows, generated_at=at)
            avatars = {row.avatar_url: row.avatar_url for row in rows if row.avatar_url}
            png = await daily.ef.render(daily.daily_document(view, avatars), label=f"daily-preview {name}")
            (args.output_dir / f"{name}.png").write_bytes(png)
            with Image.open(io.BytesIO(png)) as image:
                reports[name] = {"size": list(image.size), "pngBytes": len(png)}
            print(f"{name}: {json.dumps(reports[name], ensure_ascii=False)}")
    finally:
        await close_render_client()
    (args.output_dir / "validation.json").write_text(
        json.dumps(reports, ensure_ascii=False, indent=2), encoding="utf-8",
    )


if __name__ == "__main__":
    asyncio.run(main())
