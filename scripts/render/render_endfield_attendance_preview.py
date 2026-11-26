"""Render synthetic Endfield sign-in cards offline, without signing in or reading accounts.

Usage: .venv/bin/python scripts/render/render_endfield_attendance_preview.py [--stress] [--all-rewards]
Outputs PNGs and a size report under output/attendance-card. Needs the render-server
(otae.render.url, see docs/operations/render_server.md). The "mockup" case has the accounts of the
approved design (style_audit A_attendance_r4) for a side-by-side check.

Reward icons are the original Skland PNGs, read from --icon-dir by file name (default
output/attendance-real-icons; the URLs are in docs/features/endfield_attendance_card.md). A missing
file shows the text-only fallback. --all-rewards also renders every reward of the public fixture.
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
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
# Load plugins/endfield as a stand-alone package: its __init__ opens the account store.
PACKAGE = "endfield_attendance_preview"
package = types.ModuleType(PACKAGE)
package.__path__ = [str(ROOT / "plugins/endfield")]
sys.modules[PACKAGE] = package
models = importlib.import_module(f"{PACKAGE}.catalog.models")
attendance = importlib.import_module(f"{PACKAGE}.rendering.attendance")

from otae_bot.infrastructure.rendering.afterglow import close_render_client, data_uri

SKLAND = "https://bbs.hycdn.cn/asset/endfield_attendance/"
DIAMOND = SKLAND + "8ed434a6cdb173c96ed0572115112f93.png"
GOLD = SKLAND + "2a58a0e85f39092433842ccd62324785.png"
RECORD = SKLAND + "921A397E2765462C009B939E0CD92606.png"


def sample_roles() -> list:
    reward = models.AttendanceRewardView
    success = models.AttendanceRoleView(
        nickname="夜岚", uid="****1024", server_name="国服", status="success", message="签到成功",
        monthly_count=12, rewards=[reward("嵌晶玉", 80, DIAMOND), reward("折金票", 2000, GOLD),
                                   reward("中级作战记录", 3, RECORD)],
        # Gem steps of the 2026-09 Skland calendar ladder.
        calendar_days=30,
        milestones=[models.AttendanceMilestoneView(day, count, DIAMOND) for day, count in ((4, 80), (12, 80), (20, 100))],
    )
    return [
        success,
        replace(success, nickname="白鹭洲", uid="****2048", status="already", message="今日已签到",
                rewards=[], monthly_count=21),
        replace(success, nickname="旧号·晨星", uid="****4096", status="failed",
                message="登录凭据已过期，请重新绑定后重试。", rewards=[], monthly_count=None),
    ]


def load_icons(urls, icon_dir: Path) -> dict[str, str]:
    files = {url: icon_dir / Path(urlsplit(url).path).name for url in urls}
    found = {url: data_uri(path.read_bytes(), "image/png") for url, path in files.items() if path.is_file()}
    return attendance._fitted_icons(found)


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, default=ROOT / "output/attendance-card")
    parser.add_argument("--icon-dir", type=Path, default=ROOT / "output/attendance-real-icons")
    parser.add_argument("--stress", action="store_true")
    parser.add_argument("--all-rewards", action="store_true",
                        help="Every reward of the public Skland fixture; needs its original PNGs in --icon-dir")
    args = parser.parse_args()
    args.output_dir.mkdir(parents=True, exist_ok=True)
    roles = sample_roles()
    cases = {"mockup": roles, "single": roles[:1], "already": roles[1:2], "failed": roles[2:], "empty": []}
    cases["boundaries"] = [
        replace(roles[0], nickname="超长角色昵称" + "LONG_NICKNAME_" * 9, monthly_count=0,
                server_name="用于测试换行的超长服务器名称" * 4,
                rewards=[models.AttendanceRewardView("超长奖励名称" + "LONG_REWARD_" * 10, 123456789),
                         *roles[0].rewards] * 2),
        replace(roles[0], nickname='<测试> & "特殊字符"', rewards=[], monthly_count=None),
        replace(roles[1], nickname="首尾与相邻里程碑", monthly_count=31, milestones=[
            models.AttendanceMilestoneView(day, count, DIAMOND) for day, count in ((1, 120), (2, 90), (3, 90), (30, 100))]),
        replace(roles[1], nickname="二月 28 天 · 第一档前", monthly_count=2, calendar_days=28),
        replace(roles[1], nickname="无嵌晶玉里程碑", milestones=[]),
        replace(roles[0], nickname="图标取不到", rewards=[models.AttendanceRewardView("折金票", 2000, "missing://")],
                milestones=[replace(item, icon_url="missing://") for item in roles[0].milestones]),
        replace(roles[2], message='网络错误 <error> & "detail" ' + "NETWORK_ERROR_" * 20),
    ]
    if args.stress:
        cases["stress-15"] = [replace(roles[i % 3], nickname=f"管理员 {i + 1:02d}") for i in range(15)]
    if args.all_rewards:
        client = importlib.import_module(f"{PACKAGE}.account.client")
        fixture = json.loads((ROOT / "tests/fixtures/endfield_attendance_rewards.json").read_text(encoding="utf-8"))
        resources = fixture["resourceInfoMap"]
        rewards = client._attendance_rewards(client._attendance_award_entries(list(resources)), [resources])
        unique = list({reward.name: reward for reward in rewards}.values())
        cases["all-rewards"] = [replace(roles[0], nickname="奖励显示预览", rewards=unique)]
        cases["all-22-variants"] = [replace(roles[0], nickname="全部奖励配置预览", rewards=list(rewards))]

    from PIL import Image

    reports = {}
    try:
        for name, rows in cases.items():
            at = "2026-11-16 08:00" if name == "mockup" else "2026-09-21 09:30"
            view = models.AttendanceCardView(rows, at)
            icons = load_icons(attendance._icon_urls(view), args.icon_dir)
            png = await attendance.ef.render(attendance.attendance_document(view, icons),
                                             label=f"attendance-preview {name}")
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
