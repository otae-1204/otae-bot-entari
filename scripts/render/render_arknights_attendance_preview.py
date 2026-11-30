"""Render synthetic Arknights attendance cards offline.

Never reads ``.env``, the account database, or any real credential: every role
below is fabricated.  Imports the plugin modules through a throwaway package so
the Entari command registration in ``handlers.py`` never runs.

Usage:
    .venv/bin/python scripts/render/render_arknights_attendance_preview.py
    ... --output-dir output/arknights-attendance --document-only

Outputs ``<case>.png`` and ``validation.json``; needs the render-server (otae.render.url).
"""

from __future__ import annotations

import argparse
import asyncio
import importlib
import json
import os
import re
import sys
import tempfile
import types
from dataclasses import replace
from io import BytesIO
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

PACKAGE = "arknights_attendance_preview"
package = types.ModuleType(PACKAGE)
package.__path__ = [str(ROOT / "plugins/arknights")]
sys.modules[PACKAGE] = package

# Shared rendering settings normally load .env relative to cwd. Import from an
# empty temporary workspace so this offline tool never reads the bot's secrets.
_runtime = tempfile.TemporaryDirectory(prefix="arknights-preview-")
_previous_cwd = Path.cwd()
try:
    os.chdir(_runtime.name)
    models = importlib.import_module(f"{PACKAGE}.models")
    attendance = importlib.import_module(f"{PACKAGE}.rendering.attendance")
    from otae_bot.infrastructure.rendering.afterglow import close_render_client
finally:
    os.chdir(_previous_cwd)



def sample_view(name: str) -> models.AttendanceCardView:
    """All amounts and milestone days are synthetic layout fixtures, not a reward schedule."""
    success = models.AttendanceRoleView(
        nickname="夜岚",
        uid="****1024",
        full_uid="10001024",
        channel_name="官服",
        status="success",
        rewards=(
            models.AttendanceRewardView("合成玉", 500),
            models.AttendanceRewardView("初级作战记录", 3),
        ),
    )
    monthly = replace(success, monthly_count=8)
    if name.startswith("milestone-"):
        # Fabricated fixture days/amounts deliberately do not encode official rules.
        stage = name.removeprefix("milestone-")
        signed = 17 if stage == "all-done" else 8
        milestones = () if stage == "missing" else tuple(
            models.AttendanceMilestoneView(
                day=day, name="合成玉", count=amount,
                done=stage == "all-done" or index == 0,
                available=stage == "available" and index == 1,
            ) for index, (day, amount) in enumerate(((4, 100), (9, 200), (17, 300)))
        )
        if stage == "dense":
            milestones = tuple(models.AttendanceMilestoneView(
                day=day, name="合成玉", count=999999 if day == 2 else 100,
                done=day <= signed,
            ) for day in (1, 2, 3, 30, 31))
        return models.AttendanceCardView(
            roles=(replace(success, monthly_count=None if stage in {"missing", "unknown"} else signed,
                           status="already" if stage == "already" else "success",
                           rewards=() if stage == "already" else success.rewards,
                           daily_progress=() if stage in {"missing", "unknown"} else tuple(day <= signed for day in range(1, 32)),
                           milestones=milestones),), generated_at="2026-10-08 11:06",
        )
    return models.AttendanceCardView(
        roles={
            "single": (success,),
            "monthly": (monthly,),
            "mixed": (
                success,
                models.AttendanceRoleView(
                    nickname="B服小号", uid="****8888", full_uid="20008888",
                    channel_name="B服", status="already",
                ),
                models.AttendanceRoleView(
                    nickname="失效账号 <备用>", uid="****6666", full_uid="30006666",
                    channel_name="官服", status="failed",
                    message="森空岛凭据已失效或登录状态异常，请重新私聊使用 /ak 绑定。",
                ),
            ),
            "boundaries": (
                models.AttendanceRoleView(
                    nickname="这是一个用于检查换行的超长昵称ABCDEFGHIJKLMNOPQRSTUVWXYZ博士",
                    uid="----", channel_name="官服", status="success",
                    rewards=(models.AttendanceRewardView("超长奖励名称_" + "REWARD" * 15, 999999),),
                ),
                models.AttendanceRoleView(
                    nickname="<script>alert(1)</script>", uid="****0001",
                    channel_name="B服", status="failed",
                    message='服务端返回 <img src="https://example.invalid/x.png"> 与超长文本 ' + "ERR_" * 40,
                ),
                models.AttendanceRoleView(nickname="无渠道", uid="****0002", status="already"),
            ),
            "empty": (),
            "all-already": tuple(models.AttendanceRoleView(
                nickname=f"博士 {index + 1}", uid=f"****{index:04}",
                channel_name="官服" if index == 0 else "B服", status="already",
            ) for index in range(2)),
            "all-failed": (models.AttendanceRoleView(
                nickname="远行的博士", uid="****1024", channel_name="官服", status="failed",
                message="森空岛凭据已失效，请重新私聊使用 /ak 绑定。",
            ),),
            "many": tuple(models.AttendanceRoleView(
                nickname=f"罗德岛博士 {index + 1:02}", uid=f"****{index:04}",
                channel_name="官服" if index % 2 == 0 else "B服",
                status=("success", "already", "failed")[index % 3],
                rewards=success.rewards if index % 3 == 0 else (),
                message="网络请求失败，请稍后重试。" if index % 3 == 2 else "",
            ) for index in range(12)),
        }[name],
        generated_at="2026-10-08 11:06",
    )


def inspect_document(view: models.AttendanceCardView) -> dict:
    """Static checks that need no render-server: no remote resource, no URL-like text."""
    document = attendance.attendance_document(view).model_dump_json(by_alias=True)
    sources = set(re.findall(r'"src":"([^"]*)"', document))
    allowed = ("data:image/png;base64,", "data:image/webp;base64,", "data:image/svg+xml")
    texts = re.findall(r'"text":"([^"]*)"', document)
    return {
        "bytes": len(document.encode("utf-8")),
        "remoteSources": sorted(src[:40] for src in sources if not src.startswith(allowed)),
        "urlText": [text for text in texts if re.search(r"(?:https?|file|blob):", text)],
        "rows": len(view.roles[:attendance.MAX_CARD_ROWS]),
    }


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, default=ROOT / "output/arknights-attendance")
    parser.add_argument("--document-only", action="store_true", help="skip the render-server")
    args = parser.parse_args()
    args.output_dir.mkdir(parents=True, exist_ok=True)

    report: dict[str, dict] = {}
    try:
        for name in ("single", "mixed", "boundaries", "empty", "all-already", "all-failed", "many", "monthly",
                     "milestone-next", "milestone-available", "milestone-all-done", "milestone-missing",
                     "milestone-unknown", "milestone-already", "milestone-dense"):
            view = sample_view(name)
            checks = inspect_document(view)
            assert not checks["remoteSources"], (name, checks)
            assert not checks["urlText"], (name, checks)
            if not args.document_only:
                png = await attendance.draw_attendance_card(view)
                assert png.startswith(b"\x89PNG"), name
                (args.output_dir / f"{name}.png").write_bytes(png)
                checks["pngBytes"] = len(png)
                with Image.open(BytesIO(png)) as image:
                    checks["width"], checks["height"] = image.size
                assert checks["width"] == attendance.cs.WIDTH * 2, (name, checks)
                assert checks["width"] / checks["height"] < 3, (name, checks)
            report[name] = checks
            print(f"{name}: {json.dumps(checks, ensure_ascii=False)}")
    finally:
        await close_render_client()
        _runtime.cleanup()

    (args.output_dir / "validation.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )


if __name__ == "__main__":
    asyncio.run(main())
