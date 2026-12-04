"""日常数据卡（Afterglow）：文档内容、提醒态与素材来源。"""

from __future__ import annotations

import json
import unittest
from dataclasses import replace

from plugins.endfield.catalog.models import DailyAccountView, DailyDashboardView
from plugins.endfield.rendering import daily, shell

NORMAL = DailyAccountView(
    nickname="夜岚", uid="****1024", server_name="国服", account_level=60, avatar_url="https://cdn.example/a.png",
    stamina_current=146, stamina_max=360, stamina_recover_text="25 小时 40 分回满",
    daily_current=100, daily_max=100, weekly_current=8, weekly_max=10, bp_level=45, bp_max=60,
)


def document(*accounts, avatars=None):
    view = DailyDashboardView(accounts=list(accounts), generated_at="2026-11-16 11:06")
    return daily.daily_document(view, avatars).to_dict()


def left_bars(doc):
    panels = doc["root"]["children"][1:-1]
    return [panel["style"]["border"]["left"]["color"] for panel in panels]


class DailyCardTests(unittest.TestCase):
    def test_header_and_account_words(self):
        text = json.dumps(document(NORMAL), ensure_ascii=False)
        for shown in ("日常数据", "ENDFIELD / SKLAND", "数据更新 2026-11-16 11:06", "01 个账号", "夜岚",
                      "国服 · UID ****1024", "Lv 60", "146", "/ 360", "25 小时 40 分回满", "活跃度", "已满",
                      "每周事务", "进行中", "通行证等级", "数据来源 · 森空岛"):
            self.assertIn(shown, text)

    def test_only_a_full_sanity_panel_is_highlighted(self):
        full = replace(NORMAL, nickname="满了", stamina_current=360, stamina_recover_text="已回满")
        self.assertEqual(left_bars(document(NORMAL, full)), ["fill", "accent"])
        self.assertIn("理智状态", json.dumps(document(full), ensure_ascii=False))

    def test_failed_account_shows_its_error(self):
        failed = DailyAccountView(nickname="失效 <x>", uid="****6666", server_name="国服", status="failed",
                                  message="登录凭据已过期 & <error>")
        text = json.dumps(document(failed), ensure_ascii=False)
        self.assertIn("查询失败", text)
        self.assertIn("登录凭据已过期 & <error>", text)

    def test_missing_values_and_empty_view(self):
        partial = replace(NORMAL, stamina_max=None, daily_current=None, bp_max=0)
        text = json.dumps(document(partial), ensure_ascii=False)
        self.assertIn("/ --", text)
        self.assertIn("数据不全", text)
        self.assertIn("没有可展示的角色", json.dumps(document(), ensure_ascii=False))

    def test_images_are_inline_and_avatar_falls_back_to_initial(self):
        text = json.dumps(document(NORMAL), ensure_ascii=False)
        self.assertNotIn("https://", text)
        self.assertNotIn("file:", text)
        self.assertIn('"content": "夜"', text)
        avatar = "data:image/png;base64,AAAA"
        self.assertIn(avatar, json.dumps(document(NORMAL, avatars={NORMAL.avatar_url: avatar})))

    def test_header_uses_a_real_bottom_border_and_the_watermark(self):
        head = document(NORMAL)["root"]["children"][0]
        self.assertEqual(head["style"]["border"], {"bottom": {"width": 7, "color": "accent"}})
        self.assertEqual(len(head["background"]), 1)
        self.assertTrue(head["background"][0]["src"].startswith("data:image/png;base64,"))

    def test_baked_icons_are_png(self):
        for name in ("activity", "weekly", "pass", "sanity"):
            self.assertTrue(daily._icon(name).startswith("data:image/png;base64,"))
        self.assertEqual(shell.profile()["pixelRatio"], 2)


if __name__ == "__main__":
    unittest.main()
