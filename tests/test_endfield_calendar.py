from __future__ import annotations

import unittest
from datetime import UTC, date, datetime
from unittest import mock

from arclet.letoderea.exceptions import ExitState

import plugins.endfield.account.handlers as account_handlers
import plugins.endfield.handlers as endfield
from plugins.endfield.account.client import CurrencyLogItem
from plugins.endfield.account.store import EndfieldRole, EndfieldStore
from plugins.endfield.catalog import commands as commands_module


class EndfieldCalendarCommandTests(unittest.IsolatedAsyncioTestCase):
    async def test_americas_daily_currency_uses_server_midnight_even_in_summer(self):
        role = EndfieldRole(1, 1, "qq", "owner", "12345678", "3", "测试角色", "Asia", True)
        command = commands_module.ParsedEndfieldCommand(
            "currency_log", start_date="2026-07-01", end_date="2026-07-01",
        )
        session = mock.AsyncMock()
        with (
            mock.patch.object(account_handlers.account_store, "decrypt_token", return_value="test"),
            mock.patch.object(account_handlers.official_client, "currency_logs", new=mock.AsyncMock(return_value={2: ()})),
            mock.patch.object(account_handlers.account_store, "upsert_currency_logs", return_value=0),
            mock.patch.object(account_handlers.account_store, "list_currency_logs", return_value={2: ()}) as load,
            mock.patch.object(account_handlers, "draw_currency_log_cards", new=mock.AsyncMock(return_value=(b"png",))) as draw,
            mock.patch.object(account_handlers, "_finish_pngs", new=mock.AsyncMock()),
        ):
            await account_handlers._render_account_currency(session, role, command, mock.Mock(), group=True)
        start = int(datetime(2026, 7, 1, 5, tzinfo=UTC).timestamp())
        self.assertEqual((load.call_args.kwargs["start_ts"], load.call_args.kwargs["end_ts"]), (start, start + 86399))
        self.assertIn("欧美服", draw.await_args.kwargs["role_label"])
        self.assertIn("UTC-5", draw.await_args.kwargs["period_label"])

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
        role = mock.Mock(masked_uid="****1234", nickname="测试角色", role_id="role", server_name="Asia")
        command = commands_module.ParsedEndfieldCommand("currency_log", currency_types=(2,))
        empty_logs = {1: (), 2: (), 3: ()}

        with (
            mock.patch.object(endfield.account_store, "decrypt_token", return_value="token"),
            mock.patch.object(account_handlers, "resolve_query_dates", return_value=(date(2026, 8, 1), date(2026, 8, 12))),
            mock.patch.object(endfield.official_client, "currency_logs", new=mock.AsyncMock(return_value=empty_logs)) as fetch,
            mock.patch.object(endfield.account_store, "upsert_currency_logs", return_value=0),
            mock.patch.object(endfield.account_store, "list_currency_logs", return_value=empty_logs),
            mock.patch.object(account_handlers, "draw_currency_log_cards", new=mock.AsyncMock(return_value=(b"png",))) as draw,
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
        self.assertEqual(fetch.await_args.kwargs["currency_types"], (1, 2, 3))
        self.assertEqual([summary.currency_type for summary in draw.await_args.args[0]], [2])
        self.assertEqual(draw.await_args.kwargs["role_label"], "测试角色 · 亚服 · UID ****1234")


    async def test_currency_query_backs_up_other_resources_even_when_selected_resource_fails(self):
        session = mock.AsyncMock()
        role = EndfieldRole(1, 1, "qq", "owner", "1700001234", "1", "甲", "国服", True)
        store = EndfieldStore(":memory:")
        self.addCleanup(store.close)
        command = commands_module.parse_command("流水 --资源 嵌晶玉")
        fetched = {k: (CurrencyLogItem(k, 1, "13", 5, 30, 1234, 1),) for k in (1, 3)}
        with (
            mock.patch.object(account_handlers, "account_store", store),
            mock.patch.object(store, "decrypt_token", return_value="token"),
            mock.patch.object(account_handlers.official_client, "currency_logs", mock.AsyncMock(return_value=fetched)),
        ):
            await account_handlers._render_account_currency(session, role, command, mock.Mock(), group=True)

        logs = store.list_currency_logs(role, (1, 2, 3))
        self.assertEqual([len(logs[k]) for k in (1, 2, 3)], [1, 0, 1])
        self.assertIn("嵌晶玉", session.send.await_args.args[0])


class OfficialOnlyVersionCalendarTests(unittest.IsolatedAsyncioTestCase):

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
