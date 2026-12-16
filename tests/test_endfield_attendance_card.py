"""签到结果卡（Afterglow）：文档内容、各状态、里程碑轨道与素材内联。"""

from __future__ import annotations

import asyncio
import json
import unittest
from dataclasses import replace
from unittest import mock


from plugins.endfield.catalog.models import (
    AttendanceCardView,
    AttendanceMilestoneView,
    AttendanceRewardView,
    AttendanceRoleView,
)
from plugins.endfield.rendering import attendance, cards

ICON = "https://bbs.hycdn.cn/asset/endfield_attendance/8ed434a6cdb173c96ed0572115112f93.png"
INLINE = "data:image/png;base64,AAAA"
MILESTONES = [AttendanceMilestoneView(day, count, ICON) for day, count in ((4, 80), (12, 80), (20, 100))]
SUCCESS = AttendanceRoleView(
    nickname="夜岚", uid="****1024", server_name="国服", status="success", message="签到成功",
    rewards=[AttendanceRewardView("嵌晶玉", 80, ICON), AttendanceRewardView("折金票", 2000)],
    monthly_count=12, calendar_days=30, milestones=MILESTONES,
)
ALREADY = replace(SUCCESS, nickname="白鹭洲", status="already", message="今日已签到", rewards=[], monthly_count=21)
FAILED = replace(SUCCESS, nickname="旧号·晨星", status="failed", message="登录凭据已过期 & <error>",
                 rewards=[], monthly_count=None)


def document(*roles, icons=None):
    view = AttendanceCardView(roles=list(roles), generated_at="2026-11-16 08:00")
    return attendance.attendance_document(view, icons).to_dict()


def dump(*roles, icons=None) -> str:
    return json.dumps(document(*roles, icons=icons), ensure_ascii=False)


def panels(doc):
    return doc["root"]["children"][1:]


def walk(node):
    yield node
    for child in node.get("children", ()):
        yield from walk(child)


class AttendanceCardTests(unittest.TestCase):


    def test_monthly_count_only_when_known(self):
        text = dump(SUCCESS, FAILED)
        self.assertEqual(text.count("当月累签"), 1)
        self.assertNotIn("None 天", text)

    def test_milestone_track(self):
        text = dump(SUCCESS, ALREADY, FAILED, icons={ICON: INLINE})
        self.assertEqual(text.count("嵌晶玉里程碑"), 2)  # the failed row has none
        for shown in ("160", "/ 260", "下一档 第 20 天 × 100", "还需签到 8 天", "本月嵌晶玉", "已全部领取"):
            self.assertIn(shown, text)
        track = document(SUCCESS)
        cells = [node["style"] for node in walk(track["root"])
                 if node.get("style", {}).get("height") == attendance.CELL_HEIGHT]
        self.assertEqual(len(cells), 30)
        looks = [cell["background"] for cell in cells]
        self.assertEqual(looks.count("accent"), 2)  # days 4 and 12 claimed
        self.assertEqual(looks.count("fill"), 10)
        self.assertEqual([index + 1 for index, cell in enumerate(cells) if "border" in cell], [20])
        self.assertAlmostEqual(sum(cell["width"] for cell in cells) + 29 * attendance.CELL_GAP, attendance.TRACK_WIDTH)

    def test_no_track_without_gem_milestones_or_count(self):
        for role in (replace(SUCCESS, milestones=[]), replace(SUCCESS, monthly_count=None),
                     replace(SUCCESS, calendar_days=None), FAILED):
            self.assertNotIn("嵌晶玉里程碑", dump(role))

    def test_images_inline_only(self):
        text = dump(SUCCESS, icons={ICON: INLINE})
        self.assertIn(INLINE, text)
        self.assertNotIn("https://", text)
        self.assertNotIn("http://", text)
        self.assertNotIn("file:", text)
        # A missing icon falls back to the words alone.
        text = dump(SUCCESS)
        self.assertNotIn("https://", text)
        self.assertIn("嵌晶玉", text)


class RewardIconTests(unittest.TestCase):

    def test_draw_fetches_icons_once_and_renders_the_document(self):
        view = AttendanceCardView(roles=[SUCCESS], generated_at="2026-11-16 08:00")
        fetched = mock.AsyncMock(return_value={ICON: INLINE})
        render = mock.AsyncMock(return_value=b"png")
        with (mock.patch.object(cards, "_image_data_urls", fetched),
              mock.patch.object(attendance.ef, "render", render)):
            self.assertEqual(asyncio.run(cards.draw_attendance_card(view)), b"png")
        fetched.assert_awaited_once_with((ICON,))
        self.assertIn(INLINE, json.dumps(render.await_args.args[0].to_dict()))
        self.assertEqual(render.await_args.kwargs["label"], "attendance")


if __name__ == "__main__":
    unittest.main()
