from __future__ import annotations

import threading
import unittest
from unittest import mock

import plugins.endfield.account.handlers as account_handlers
import plugins.endfield.handlers as endfield
from plugins.endfield.catalog import commands as commands_module
from plugins.endfield.account.store import EndfieldRole


class EndfieldAccountDetailRoutingTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        await endfield._ACCOUNT_PAGE_CACHE.clear()
        await endfield._CARD_DETAIL_CACHE.clear()

    async def asyncTearDown(self):
        await endfield._ACCOUNT_PAGE_CACHE.close()

    def setUp(self):
        self.roles = [
            EndfieldRole(1, 1, "qq", "b1", "1770431209", "1", "甲", "China", True),
            EndfieldRole(2, 1, "qq", "b2", "1770431888", "1", "乙", "China", False),
        ]

    def patched(self, *, group: bool, roles):
        store = mock.Mock()
        store.list_roles.return_value = roles
        store.resolve_role.side_effect = lambda _user, selector: next(
            (role for role in roles if role.nickname == selector), None
        )
        store.decrypt_token.return_value = "token"
        return (
            mock.patch.object(account_handlers, "account_store", store),
            mock.patch.object(endfield, "is_group", return_value=group),
            mock.patch.object(endfield.CredentialCipher, "from_settings", return_value=mock.Mock()),
            mock.patch.object(
                endfield.official_client, "card_detail", mock.AsyncMock(return_value={"base": {"name": "甲"}})
            ),
            mock.patch.object(
                endfield.official_client, "currency_balances", mock.AsyncMock(return_value={1: 7, 2: 80, 3: 9})
            ),
            mock.patch.object(
                account_handlers, "draw_account_detail_cards", mock.AsyncMock(return_value=(b"png",))
            ),
            mock.patch.object(account_handlers, "_finish_png", mock.AsyncMock()),
            store,
        )

    async def run_accounts(self, *, group: bool, roles, selector: str = "", reply=None):
        store_patch, group_patch, cipher_patch, detail_patch, currency_patch, draw_patch, finish_patch, store = self.patched(
            group=group, roles=roles
        )
        command = commands_module.ParsedEndfieldCommand("accounts", account_selector=selector)
        session = mock.AsyncMock()
        prompt = mock.AsyncMock(return_value=reply)
        with store_patch, group_patch, cipher_patch, detail_patch as detail, currency_patch as currency, draw_patch as draw, finish_patch:
            # AKE 公开数据（名称表、冷启动提示）会真实联网，与路由无关。
            with mock.patch.object(account_handlers, "prompt_silently", prompt), mock.patch.object(
                account_handlers, "fetch_account_detail_name_map", mock.AsyncMock(return_value=None)
            ), mock.patch.object(account_handlers, "notice_default_ake_public", mock.AsyncMock()):
                await account_handlers._handle_accounts(
                    session, "qq", command, mock.Mock(), group=group
                )
        return session, prompt, detail, currency, draw, store

    async def test_single_account_renders_detail_without_prompting(self):
        session, prompt, detail, currency, draw, _ = await self.run_accounts(group=False, roles=self.roles[:1])
        prompt.assert_not_awaited()
        detail.assert_awaited_once()
        currency.assert_awaited_once()
        draw.assert_awaited_once()

    async def test_private_chat_reveals_uid_and_group_masks_it(self):
        _, _, _, _, draw, _ = await self.run_accounts(group=False, roles=self.roles[:1])
        self.assertEqual(draw.await_args.args[0].uid, "1770431209")
        _, _, _, _, masked_draw, _ = await self.run_accounts(group=True, roles=self.roles[:1])
        self.assertEqual(masked_draw.await_args.args[0].uid, "****1209")

    async def test_multiple_accounts_prompt_with_detail_hint(self):
        _, prompt, detail, _, _, _ = await self.run_accounts(group=False, roles=self.roles)
        prompt.assert_awaited_once()
        listing = prompt.await_args.args[1]
        self.assertIn("回复", listing)
        self.assertIn("编号", listing)
        self.assertIn("详情", listing)
        self.assertIn("1. 甲", listing)
        self.assertIn("2. 乙", listing)
        detail.assert_not_awaited()

    async def test_group_listing_hides_full_uid(self):
        _, prompt, _, _, _, _ = await self.run_accounts(group=True, roles=self.roles)
        listing = prompt.await_args.args[1]
        self.assertIn("****1209", listing)
        self.assertNotIn("1770431209", listing)

    async def test_reply_number_selects_the_matching_account(self):
        reply = mock.Mock()
        reply.extract_plain_text.return_value = "2"
        _, _, detail, _, _, _ = await self.run_accounts(group=False, roles=self.roles, reply=reply)
        self.assertEqual(detail.await_args.args[1].nickname, "乙")

    async def test_reply_nickname_falls_back_to_resolve_role(self):
        reply = mock.Mock()
        reply.extract_plain_text.return_value = "乙"
        _, _, detail, _, _, store = await self.run_accounts(group=False, roles=self.roles, reply=reply)
        store.resolve_role.assert_called_with("qq", "乙")
        self.assertEqual(detail.await_args.args[1].nickname, "乙")

    async def test_explicit_selector_skips_the_prompt(self):
        _, prompt, detail, _, _, _ = await self.run_accounts(group=False, roles=self.roles, selector="乙")
        prompt.assert_not_awaited()
        self.assertEqual(detail.await_args.args[1].nickname, "乙")

    async def test_unknown_selector_reports_guidance(self):
        session, _, detail, _, _, _ = await self.run_accounts(group=False, roles=self.roles, selector="丙")
        session.send.assert_awaited_once()
        message = session.send.await_args.args[0]
        self.assertIn("未找到", message)
        self.assertIn("/ef 账号", message)
        detail.assert_not_awaited()

    async def test_missing_binding_reports_bind_hint(self):
        session, _, detail, _, _, _ = await self.run_accounts(group=False, roles=[])
        session.send.assert_awaited_once()
        message = session.send.await_args.args[0]
        self.assertIn("尚未绑定", message)
        self.assertIn("/ef 绑定", message)
        detail.assert_not_awaited()

    async def test_cancelled_reply_stops_without_rendering(self):
        reply = mock.Mock()
        reply.extract_plain_text.return_value = "取消"
        session, _, detail, _, _, _ = await self.run_accounts(group=False, roles=self.roles, reply=reply)
        session.send.assert_awaited_once_with("已取消账号查询。")
        detail.assert_not_awaited()

    async def test_detail_fetch_claims_the_role_task_lock(self):
        with mock.patch.object(account_handlers.ROLE_TASKS, "claim") as claim:
            await self.run_accounts(group=False, roles=self.roles[:1])
        claim.assert_called_once_with(self.roles[0])


class EndfieldAccountBaseRoutingTests(unittest.IsolatedAsyncioTestCase):
    async def test_base_view_build_runs_off_event_loop(self):
        # build_account_base_view 逐个据点同步读写 SQLite 快照，不能占住事件循环。
        loop_thread = threading.get_ident()
        role = EndfieldRole(1, 1, "qq", "b1", "1770431209", "1", "甲", "China", True)
        store = mock.Mock()
        store.decrypt_token.return_value = "token"
        threads = []
        view = object()

        def build(detail, **kwargs):
            threads.append(threading.get_ident())
            self.assertIs(kwargs["store"], store)
            return view

        pages = mock.AsyncMock(return_value=(b"png",))
        with (
            mock.patch.object(account_handlers, "account_store", store),
            mock.patch.object(account_handlers, "_card_detail_with_snapshot", mock.AsyncMock(return_value={})),
            mock.patch.object(account_handlers, "fetch_account_detail_name_map", mock.AsyncMock(return_value=None)),
            mock.patch.object(account_handlers, "notice_default_ake_public", mock.AsyncMock()),
            mock.patch.object(account_handlers, "build_account_base_view", side_effect=build),
            mock.patch.object(account_handlers, "_render_account_pages", pages),
            mock.patch.object(account_handlers, "_finish_pngs", mock.AsyncMock()) as finish,
        ):
            await account_handlers._render_account_base(mock.AsyncMock(), role, mock.Mock(), group=False)
        self.assertEqual(len(threads), 1)
        self.assertNotEqual(threads[0], loop_thread)
        self.assertIs(pages.await_args.args[3], view)
        finish.assert_awaited_once()


if __name__ == "__main__":
    unittest.main()
