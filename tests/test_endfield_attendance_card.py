"""签到结果卡（Afterglow）：文档内容、各状态、里程碑轨道与素材内联。"""

from __future__ import annotations

import asyncio
import base64
import io
import json
import unittest
from dataclasses import replace
from unittest import mock

from PIL import Image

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
    def test_header_and_success_row(self):
        text = dump(SUCCESS, icons={ICON: INLINE})
        for shown in ("签到结果", "ENDFIELD / SKLAND", "2026-11-16 08:00", "夜岚", "国服 · ****1024", "签到成功",
                      "嵌晶玉", "× 80", "折金票", "× 2000", "当月累签", "12 天"):
            self.assertIn(shown, text)
        self.assertNotIn("无奖励明细", text)

    def test_missing_time_leaves_the_header_side_empty(self):
        view = AttendanceCardView(roles=[SUCCESS], generated_at="")
        self.assertIn("签到结果", json.dumps(attendance.attendance_document(view).to_dict(), ensure_ascii=False))

    def test_status_copy_and_colours(self):
        doc = document(SUCCESS, ALREADY, FAILED, replace(SUCCESS, nickname="空奖励", rewards=[]))
        text = json.dumps(doc, ensure_ascii=False)
        self.assertIn("今日已签到，无需重复签到", text)
        self.assertIn("登录凭据已过期 & <error>", text)
        self.assertEqual(text.count("无奖励明细"), 1)
        heads = {node["content"]: node["style"]["color"] for node in walk(doc["root"])
                 if node.get("content") in ("签到成功", "今日已签到", "签到失败")}
        self.assertEqual(heads, {"签到成功": "text", "今日已签到": "text2", "签到失败": "bad"})
        # Every panel has the same --fill left bar, whatever its state.
        self.assertEqual({panel["style"]["border"]["left"]["color"] for panel in panels(doc)}, {"fill"})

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

    def test_empty_view_and_minimum_height(self):
        doc = document()
        self.assertIn("没有可签到的角色", json.dumps(doc, ensure_ascii=False))
        self.assertEqual(doc["root"]["style"]["minHeight"], attendance.CARD_MIN_HEIGHT - 2 * attendance.PAGE_PADDING)

    def test_header_is_the_slim_variant(self):
        head = document(SUCCESS)["root"]["children"][0]
        self.assertEqual(head["style"]["border"], {"bottom": {"width": 7, "color": "accent"}})
        self.assertEqual(head["style"]["padding"], [24, 32, 22, 32])
        self.assertTrue(head["background"][0]["src"].startswith("data:image/png;base64,"))


class RewardIconTests(unittest.TestCase):
    def test_icons_are_trimmed_centred_and_scaled(self):
        art = Image.new("RGBA", (254, 254), (0, 0, 0, 0))
        art.paste((200, 30, 30, 255), (20, 10, 220, 110))  # wide art riding high on its canvas
        buffer = io.BytesIO()
        art.save(buffer, "PNG")
        source = "data:image/png;base64," + base64.b64encode(buffer.getvalue()).decode("ascii")
        fitted = attendance._fitted_icon(source)
        with Image.open(io.BytesIO(base64.b64decode(fitted.partition(",")[2]))) as image:
            self.assertEqual(image.size, (attendance.ICON_PIXELS, attendance.ICON_PIXELS))
            top, bottom = image.getchannel("A").getbbox()[1::2]
            self.assertAlmostEqual((top + bottom) / 2, attendance.ICON_PIXELS / 2, delta=1)
        self.assertEqual(attendance._fitted_icon("data:image/png;base64,AAAA"), "data:image/png;base64,AAAA")
        self.assertEqual(attendance._fitted_icon("not a data uri"), "not a data uri")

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
