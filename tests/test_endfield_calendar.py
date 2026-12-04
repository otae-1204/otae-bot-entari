from __future__ import annotations

import unittest
from datetime import date
from unittest import mock

from arclet.letoderea.exceptions import ExitState

import plugins.endfield.account.binding as account_binding
import plugins.endfield.account.handlers as account_handlers
import plugins.endfield.handlers as endfield
from plugins.endfield.catalog import commands as commands_module


class EndfieldCalendarCommandTests(unittest.IsolatedAsyncioTestCase):
    async def test_calendar_finish_stop_is_propagated_without_failure_reply(self):
        session = mock.AsyncMock()
        session.send.side_effect = ExitState.stop
        command = commands_module.parse_command("日历")

        with mock.patch.object(
            endfield,
            "_render_current_version_calendar",
            new=mock.AsyncMock(return_value=b"\x89PNG\r\n\x1a\n"),
        ):
            with self.assertRaises(ExitState):
                await endfield._handle_command(session, None, command)

        session.send.assert_awaited_once()


class EndfieldCurrencyLogCommandTests(unittest.IsolatedAsyncioTestCase):
    async def test_currency_finish_stop_is_propagated_without_fallback_error(self):
        session = mock.AsyncMock()
        session.send.side_effect = ExitState.stop
        role = mock.Mock(masked_uid="****1234", nickname="测试角色", role_id="role")
        command = commands_module.ParsedEndfieldCommand("currency_log")
        empty_logs = {1: (), 2: (), 3: ()}

        with (
            mock.patch.object(endfield.account_store, "decrypt_token", return_value="token"),
            mock.patch.object(account_handlers, "decode_account_credential", return_value=(account_binding.ACCOUNT_PROVIDER_CN, "raw")),
            mock.patch.object(account_handlers, "is_asia_role", return_value=False),
            mock.patch.object(account_handlers, "resolve_query_dates", return_value=(date(2026, 8, 1), date(2026, 8, 12))),
            mock.patch.object(endfield.official_client, "currency_logs", new=mock.AsyncMock(return_value=empty_logs)),
            mock.patch.object(endfield.account_store, "upsert_currency_logs", return_value=0),
            mock.patch.object(endfield.account_store, "list_currency_logs", return_value=empty_logs),
            mock.patch.object(account_handlers, "draw_currency_log_cards", new=mock.AsyncMock(return_value=(b"png",))),
        ):
            with self.assertRaises(ExitState):
                await account_handlers._render_account_currency(
                    session,
                    role,
                    command,
                    mock.Mock(),
                    group=True,
                )

        session.send.assert_awaited_once()


class VersionCalendarEntryPaletteTests(unittest.TestCase):
    def test_every_manifest_entry_title_contrasts_with_its_own_shade(self):
        from plugins.endfield.calendar import draw
        from plugins.endfield.calendar.akedata import load_calendar_manifest

        for entry in load_calendar_manifest().entries:
            palette = draw.entry_palette(entry.style)
            with self.subTest(title=entry.title, style=entry.style):
                # 标题压在遮罩上，遮罩用的就是首个色标，所以两者的对比度即标题可读性。
                self.assertGreaterEqual(draw.contrast_ratio(palette.ink, palette.lead), 4.5)

    def test_dark_backgrounds_get_light_ink_and_dark_shade(self):
        from plugins.endfield.calendar import draw

        for style in ("dark yellow", "event black", "event dark red", "event story violet",
                      "event gold thin", "event supply", "event puzzle", "gameplay black", "hero teal"):
            palette = draw.entry_palette(style)
            with self.subTest(style=style):
                self.assertEqual(palette.ink, draw.LIGHT_INK)
                self.assertLess(max(palette.lead), 64)
        for style in ("steel", "region slate", "event yellow", "gameplay orange pale", "standard"):
            with self.subTest(style=style):
                self.assertEqual(draw.entry_palette(style).ink, draw.DARK_INK)

    def test_rendered_shade_follows_entry_background_not_fixed_white(self):
        from plugins.endfield.calendar import draw
        from plugins.endfield.calendar.akedata import load_calendar_manifest

        rendered = draw.render_version_calendar_html(load_calendar_manifest())
        self.assertNotIn("rgba(255,255,255,.97) 8%", rendered)
        self.assertIn("--entry-ink:#ffffff;", rendered)
        self.assertIn("--shade:19,23,25", rendered)  # dark 底色 #131719


class VersionCalendarWeaponPoolTimeTests(unittest.TestCase):
    def test_weapon_pool_entries_use_open_window_not_top_banner_window(self):
        from plugins.endfield.calendar import akedata

        calendar = akedata.load_calendar_manifest()
        weapon_entries = [entry for entry in calendar.entries if entry.source_kind == "weapon_pool"]
        self.assertTrue(weapon_entries)
        for entry in weapon_entries:
            with self.subTest(title=entry.title):
                # 不给 time_id 就会落到 clientTopTimeId（置顶期），旧版本的池会缩成细缝。
                self.assertTrue(entry.source_time_id)

        # 与线上 TableCfg 同形：置顶期只到 1.3 结束，开放期延续到 1.4 末。
        times = {
            "time_special_1_3_2": {"timeRangeList": [
                {"openTime": "2026/6/26 12:00:00", "closeTime": "2026/7/16 6:00:00"},
            ]},
            "time_weaponbox_1_3_2": {"timeRangeList": [
                {"openTime": "2026/6/26 12:00:00", "closeTime": "2026/9/2 6:00:00"},
            ]},
        }
        weapon_pools = {
            "weponbox_1_3_2": {
                "name": {"id": "pool-name"},
                "clientTopTimeId": "time_special_1_3_2",
                "upWeaponIds": ["wpn_lance_0015"],
            }
        }
        version = akedata.AkeDataVersion("1.4-test", "public/test/TableCfg", "")
        hydrated = akedata.hydrate_calendar_from_akedata(
            calendar, version, {}, times, {}, weapon_pools, {"pool-name": "染赤申领"},
        )
        entry = next(entry for entry in hydrated.entries if entry.source_id == "weponbox_1_3_2")
        self.assertEqual(entry.title, "染赤申领")
        self.assertEqual(entry.end_at, "2026-09-02T06:00:00+08:00")
        self.assertEqual(entry.start_at, "2026-06-26T12:00:00+08:00")
