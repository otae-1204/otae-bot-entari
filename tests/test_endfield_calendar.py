from __future__ import annotations

import unittest
from datetime import date
from types import SimpleNamespace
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



class OfficialOnlyVersionCalendarTests(unittest.IsolatedAsyncioTestCase):
    async def test_render_goes_straight_to_official_source(self):
        import plugins.endfield.calendar.handlers as calendar_handlers

        official = SimpleNamespace(revision="official-only-test-revision")
        draw = mock.AsyncMock(return_value=b"\x89PNG\r\n\x1a\nofficial")
        with (
            mock.patch.object(
                calendar_handlers.official_calendar_source,
                "current",
                new=mock.AsyncMock(return_value=official),
            ) as current,
            mock.patch.object(calendar_handlers, "draw_official_version_calendar", new=draw),
        ):
            png = await calendar_handlers._render_current_version_calendar()

        self.assertEqual(png, b"\x89PNG\r\n\x1a\nofficial")
        current.assert_awaited_once_with()
        draw.assert_awaited_once_with(official)
        self.assertFalse(hasattr(calendar_handlers, "calendar_source"))

    async def test_official_failure_replies_data_unavailable(self):
        from plugins.endfield.calendar.official import OfficialCalendarDiscoveryError
        from plugins.endfield.state import official_calendar_source

        session = mock.AsyncMock()
        command = commands_module.parse_command("日历")
        with mock.patch.object(
            official_calendar_source,
            "current",
            new=mock.AsyncMock(side_effect=OfficialCalendarDiscoveryError("官网首页未暴露 layout 构建文件")),
        ):
            await endfield._handle_command(session, None, command)

        session.send.assert_awaited_once_with("版本日历数据暂不可用，请稍后再试。")

    async def test_official_page_fetch_failure_is_a_discovery_error(self):
        import httpx

        from plugins.endfield.calendar import official

        for failure in (httpx.ConnectTimeout("timeout"), ValueError("HTTP resource is empty")):
            with self.subTest(failure=type(failure).__name__):
                with mock.patch.object(official, "fetch_bytes", new=mock.AsyncMock(side_effect=failure)):
                    with self.assertRaises(official.OfficialCalendarDiscoveryError):
                        await official.OfficialVersionCalendarSource().current()
