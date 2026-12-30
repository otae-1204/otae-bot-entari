from __future__ import annotations

import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from loguru import logger
from satori import ChannelType

import plugins.endfield.account.binding as account_binding
import plugins.endfield.gacha.handlers as gacha_handlers
import plugins.endfield.handlers as endfield
from otae_bot.config import settings
from otae_bot.hypergryph import auto_signin as auto_signin_module, captcha as hypergryph_captcha
from otae_bot.pipeline import message_log
from plugins.endfield.account.client import ACCOUNT_PROVIDER_CN, QrLoginStatus, QrLoginTicket
from plugins.endfield.account.store import EndfieldRole, RoleCandidate
from plugins.endfield.catalog import commands as commands_module

USER = "239539748"
PHONE, CODE, TOKEN = "13812345678", "654321", "sms-account-token-secret"
GT, CHALLENGE = "c9c4facd1a6feeb80802222a1a0b6a5e", "1d8c0f9a2b3c4d5e6f7a8b9c0d1e2f3a"
CAPTCHA_RESULT = {
    "geetest_challenge": CHALLENGE + "k3",
    "geetest_validate": "5f0e3c2b1a09d8e7f6a5b4c3d2e1f0a9",
    "geetest_seccode": "5f0e3c2b1a09d8e7f6a5b4c3d2e1f0a9|jordan",
}
CAPTCHA_PASTE = json.dumps(CAPTCHA_RESULT, separators=(",", ":"))
CAPTCHA_LINK = "https://0x0.st/Hgcaptcha.html"
ROLES = [
    RoleCandidate("b1", "1095714689", "1", "甲", "China"),
    RoleCandidate("b2", "1770431888", "1", "乙", "China"),
    RoleCandidate("b3", "1770431999", "2", "丙", "Asia"),
]


def reply(text):
    return SimpleNamespace(extract_plain_text=lambda: text)


class SelectionParsingTests(unittest.TestCase):
    def test_numbers_and_listed_uids_mix_with_any_separator(self):
        parse = account_binding.parse_binding_selection
        self.assertEqual(parse("1095714689", ROLES), ROLES[:1])  # The reply that used to cancel binding.
        self.assertEqual(parse("1、1770431888", ROLES), ROLES[:2])
        self.assertEqual(parse("3, 1095714689", ROLES), [ROLES[0], ROLES[2]])
        self.assertEqual(parse("1 2，3", ROLES), ROLES)
        self.assertEqual(parse("UID 1770431999", ROLES), ROLES[2:])
        self.assertEqual(parse("uid:1770431888；1号", ROLES), ROLES[:2])
        self.assertEqual(parse("２", ROLES), ROLES[1:2])  # Full-width digits from IME.
        self.assertEqual(parse("全部", ROLES), ROLES)
        self.assertEqual(parse("2 2", ROLES), ROLES[1:2])

    def test_anything_not_in_the_list_is_invalid(self):
        for answer in ("4", "0", "1095714680", "甲", "1 x", "", "、", "1.5"):
            with self.subTest(answer=answer):
                self.assertIsNone(account_binding.parse_binding_selection(answer, ROLES))


class BindingFlowTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        auto_tmp = tempfile.TemporaryDirectory()
        self.addCleanup(auto_tmp.cleanup)
        self.addAsyncCleanup(auto_signin_module.close_auto_signin)
        self.enterContext(
            settings.override(
                {"otae": {"auto_signin": {"db_path": str(Path(auto_tmp.name) / "auto_signin.sqlite3")}}}
            )
        )
        self.logs = []
        sink = logger.add(lambda message: self.logs.append(message.record["message"]), format="{message}")
        self.addCleanup(logger.remove, sink)
        self.store = mock.Mock()
        self.store.list_roles.return_value = []
        self.store.bind_roles.side_effect = lambda _user, _token, selected, _cipher: list(selected)
        self.client = mock.Mock(
            send_phone_code=mock.AsyncMock(), token_by_phone_code=mock.AsyncMock(return_value=TOKEN),
            discover_roles=mock.AsyncMock(return_value=list(ROLES)),
        )
        self.session = mock.Mock(send=mock.AsyncMock())
        self.session.account = SimpleNamespace(self_id="bot", platform="qq", self_info=SimpleNamespace(features=[]))
        self.session.event.channel.type = ChannelType.DIRECT
        self.prompts = []
        self.upload = mock.AsyncMock(return_value=CAPTCHA_LINK)
        for target in (
            mock.patch.object(endfield, "account_store", self.store),
            mock.patch.object(account_binding, "account_store", self.store),
            mock.patch.object(gacha_handlers, "account_store", self.store),
            mock.patch.object(endfield, "official_client", self.client),
            mock.patch.object(account_binding, "official_client", self.client),
            mock.patch.object(endfield.ownership_stats_service, "refresh_roles", mock.AsyncMock()),
            mock.patch.object(account_binding, "upload_captcha_page", self.upload),
        ):
            self.enterContext(target)

    async def run_binding(self, *answers):
        answers = list(answers)

        async def prompt(session, message, timeout):
            self.assertIs(session, self.session)
            self.prompts.append((message, message_log.is_sensitive(USER)))
            answer = answers.pop(0)
            return None if answer is None else reply(answer)

        event = SimpleNamespace()
        command = commands_module.ParsedEndfieldCommand("bind")
        with mock.patch.object(account_binding, "prompt", prompt), mock.patch.object(endfield, "is_group", return_value=False), \
             mock.patch.object(endfield, "event_user_id", return_value=USER), \
             mock.patch.object(endfield.CredentialCipher, "from_settings", return_value=mock.Mock()):
            await endfield._handle_personal_command(self.session, event, command)
        self.assertEqual(answers, [])
        self.assertFalse(message_log.is_sensitive(USER))
        return self.session.send.await_args.args[0]

    def binding_logs(self):
        return [line for line in self.logs if line.startswith("[endfield-bind]")]

    async def test_qr_requires_both_transport_support_and_account_permission(self):
        self.client.create_qr_login = mock.AsyncMock()
        for enabled, policy, method in ((False, "allow", "扫码"), (True, "deny", "二维码"), (False, "auto", "3")):
            self.session.account.self_info.features = ["otae.qr-login"] if enabled else []
            with self.subTest(policy=policy), settings.override(
                {"otae": {"accounts": [{"id": "qq:bot", "qr_login": policy}]}}
            ):
                finished = await self.run_binding("1", method)
                self.assertNotIn("扫码", "".join(msg for msg, _ in self.prompts))
                self.assertIn("Token 或短信验证", finished)
        self.session.account.self_info.features = ["otae.qr-login"]
        self.assertIn("国际服仅支持 SKPORT Token", await self.run_binding("2", "3"))
        self.client.create_qr_login.assert_not_awaited()
        self.client.discover_roles.assert_not_awaited()

    async def test_unconfirmed_qr_never_binds_or_discloses_the_ticket(self):
        self.session.account.self_info.features = ["otae.qr-login"]
        ticket = QrLoginTicket("example-scan-id", "https://example.invalid/scan")
        self.client.create_qr_login = mock.AsyncMock(return_value=ticket)
        self.client.token_by_scan_code = mock.AsyncMock()

        async def stalled(_scan_id):
            await asyncio.Event().wait()

        for check, expected, timeout in (
            (mock.AsyncMock(return_value=QrLoginStatus("expired")), "二维码已过期", 5),
            (mock.AsyncMock(side_effect=stalled), "等待扫码确认超时", 0.5),
            (mock.AsyncMock(side_effect=RuntimeError(ticket.scan_url)), "扫码绑定失败", 5),
        ):
            self.client.check_qr_login = check
            with self.subTest(expected=expected), settings.override(
                {"otae": {"accounts": [{"id": "qq:bot", "qr_login": "allow"}]}}
            ), mock.patch.object(account_binding, "QR_TIMEOUT_SECONDS", timeout):
                finished = await self.run_binding("国服", "扫码")
                self.assertIn(expected, finished)
                check.assert_awaited_once_with(ticket.scan_id)
                self.assertNotIn(ticket.scan_url, finished)
        self.client.token_by_scan_code.assert_not_awaited()
        self.client.discover_roles.assert_not_awaited()
        self.store.bind_roles.assert_not_called()
        for line in self.logs:
            self.assertNotIn(ticket.scan_url, line)
            self.assertNotIn(ticket.scan_id, line)

    async def test_sms_binding_accepts_a_uid_and_logs_each_step_without_credentials(self):
        finished = await self.run_binding("1", "2", PHONE, CODE, "1095714689")
        self.assertIn("国服", finished)
        self.assertIn("新增 1 个账号", finished)
        self.assertIn("UID 1095714689", finished)
        self.store.bind_roles.assert_called_once()
        self.assertEqual(self.store.bind_roles.call_args.args[2], ROLES[:1])
        self.client.send_phone_code.assert_awaited_once_with(PHONE, captcha=None)
        self.client.token_by_phone_code.assert_awaited_once_with(PHONE, CODE)
        # Every reply, including the phone number and code, was typed in a masked dialog.
        self.assertTrue(all(sensitive for _, sensitive in self.prompts))
        steps = [line.split(" step=", 1)[1].split(" ", 1)[0] for line in self.binding_logs()]
        self.assertEqual(steps, ["start", "region", "method", "send_code", "code_sent", "verify", "verified",
                                 "roles", "select", "done"])
        self.assertIn(f"[endfield-bind] user={USER} step=select selected=1 total=3 attempt=1", self.logs)
        for line in self.logs:
            for secret in (PHONE, CODE, TOKEN, PHONE[3:7]):
                self.assertNotIn(secret, line)

    async def test_skport_binds_both_international_servers_and_excludes_cn(self):
        asia = [RoleCandidate("a", "201", "2", "甲", "亞洲"), RoleCandidate("b", "202", "2", "乙")]
        west = RoleCandidate("c", "201", "3", "丙", "Americas / Europe")
        self.client.discover_roles.return_value = [ROLES[0], *asia, west]
        finished = await self.run_binding("2", json.dumps({"data": {"content": TOKEN}}), "全部")
        self.assertIn("国际服角色绑定成功", finished)
        self.assertIn("甲 · 亚服", finished)
        self.assertIn("丙 · 欧美服", finished)
        self.assertEqual(self.store.bind_roles.call_args.args[2], [*asia, west])
        self.assertEqual(
            self.store.bind_roles.call_args.args[1],
            account_binding.encode_account_credential(TOKEN, account_binding.ACCOUNT_PROVIDER_SKPORT),
        )
        self.assertTrue(all(TOKEN not in line for line in self.logs))

    async def test_named_server_shortcuts_never_select_the_other_server(self):
        asia = RoleCandidate("owner", "201", "2", "亚服角色")
        west = RoleCandidate("owner", "301", "3", "欧美角色")
        self.client.discover_roles.return_value = [west, asia]
        for alias, expected in [("亚服", asia), ("日服", asia), ("美服", west), ("欧服", west)]:
            await self.run_binding(alias, TOKEN)
            self.assertEqual(self.store.bind_roles.call_args.args[2], [expected])
        self.client.discover_roles.return_value = [asia]
        self.store.bind_roles.reset_mock()
        self.assertIn("未找到欧美服角色", await self.run_binding("美服", TOKEN))
        self.store.bind_roles.assert_not_called()

    async def test_shared_uid_requires_a_server_specific_selection(self):
        asia = RoleCandidate("a", "22001234", "2", "同名", "アジア")
        west = RoleCandidate("b", "22001234", "3", "同名")
        self.client.discover_roles.return_value = [asia, west]
        finished = await self.run_binding("2", TOKEN, "22001234", "2")
        self.assertIn("欧美服角色绑定成功", finished)
        self.assertEqual(self.store.bind_roles.call_args.args[2], [west])
        self.assertIn("UID 重复", self.prompts[-1][0])

    async def test_skport_outage_requires_a_verified_gryphline_role_and_explains_partial_service(self):
        self.client.discover_roles.side_effect = account_binding.EndfieldAPIError("获取社区凭据", "404")
        self.client.get_gacha_roles = mock.AsyncMock(return_value=ROLES[2:])
        message = await self.run_binding("2", TOKEN)
        self.assertIn("SKPORT 连接异常", message)
        self.assertIn("抽卡", message)
        self.assertEqual(self.store.bind_roles.call_args.args[2], ROLES[2:])
        west = RoleCandidate("b", "302", "3", "乙")
        self.client.get_gacha_roles.return_value = [west]
        message = await self.run_binding("2", TOKEN)
        self.assertIn("欧美服角色绑定成功", message)
        self.assertIn("SKPORT 连接异常", message)
        self.assertEqual(self.store.bind_roles.call_args.args[2], [west])
        self.store.bind_roles.reset_mock()
        self.client.get_gacha_roles.return_value = []
        await self.run_binding("2", TOKEN)
        self.store.bind_roles.assert_not_called()

    def test_auto_signin_uses_distinct_role_keys_and_shared_skport_cooldown(self):
        self.store.list_roles.return_value = [
            EndfieldRole(i, 7, USER, "owner", "shared", server, "同名", "", False)
            for i, server in enumerate(("2", "3"), 1)
        ]
        self.store.credential_fingerprints.return_value = {7: "one-account"}
        roles = endfield._auto_roles(USER)
        self.assertEqual([(r.role_key, r.server_label) for r in roles], [("2:shared", "亚服"), ("3:shared", "欧美服")])
        self.assertEqual({r.path_domain for r in roles}, {endfield.SKPORT_DOMAIN_WEB_V1})

    async def test_skport_login_error_is_not_a_token(self):
        finished = await self.run_binding("2", '{"message":"Unauthorized"}')
        self.assertIn("登录", finished)
        self.client.discover_roles.assert_not_awaited()
        self.store.bind_roles.assert_not_called()

    async def test_invalid_selection_asks_again_and_numbers_still_work(self):
        finished = await self.run_binding("1", "2", PHONE, CODE, "9", "UID 1770431888、3")
        self.assertIn("新增 2 个账号", finished)
        self.assertEqual(self.store.bind_roles.call_args.args[2], ROLES[1:])
        retry = self.prompts[-1][0]
        self.assertTrue(retry.startswith("编号无效，请回复列表前面的序号"))
        self.assertIn("1. 甲", retry)
        self.assertIn(f"[endfield-bind] user={USER} step=select_invalid attempt=1 limit=3", self.logs)

    async def test_repeated_invalid_selection_gives_up_after_three_prompts(self):
        finished = await self.run_binding("1", "2", PHONE, CODE, "9", "甲", "1095714680")
        self.assertEqual(finished, "连续 3 次未选中有效角色，绑定已取消；需要时请重新发送 /ef 绑定。")
        self.store.bind_roles.assert_not_called()
        self.assertEqual(sum(message.startswith("编号无效") for message, _ in self.prompts), 2)
        self.assertIn(f"[endfield-bind] user={USER} step=invalid at=select", self.logs)

    async def test_cancel_and_timeout_are_told_apart(self):
        cases = [
            (("取消",), "已取消绑定。", "step=cancel at=region"),
            ((None,), "等待回复超时，绑定已取消；需要时请重新发送 /ef 绑定。", "step=timeout at=region"),
            (("1", "2", PHONE, "cancel"), "已取消绑定。", "step=cancel at=code"),
            (("1", "2", PHONE, None), "等待回复超时，绑定已取消；需要时请重新发送 /ef 绑定。", "step=timeout at=code"),
            (("1", "2", PHONE, CODE, "取消"), "已取消绑定。", "step=cancel at=select"),
            (("1", "2", PHONE, CODE, None), "等待回复超时，绑定已取消；需要时请重新发送 /ef 绑定。", "step=timeout at=select"),
            (("2", None), "等待回复超时，绑定已取消；需要时请重新发送 /ef 绑定。", "step=timeout at=token"),
        ]
        for answers, message, logged in cases:
            with self.subTest(answers=answers):
                self.logs.clear()
                self.assertEqual(await self.run_binding(*answers), message)
                self.assertIn(f"[endfield-bind] user={USER} {logged}", self.logs)
        self.store.bind_roles.assert_not_called()

    async def test_token_binding_and_api_failure_are_logged_without_the_token(self):
        finished = await self.run_binding("1", "1", json.dumps({"data": {"content": TOKEN}}), "全部")
        self.assertIn("新增 3 个账号", finished)
        self.assertEqual(self.client.discover_roles.await_args.args[0],
                         account_binding.encode_account_credential(TOKEN, ACCOUNT_PROVIDER_CN))
        self.assertIn(f"[endfield-bind] user={USER} step=token_received provider={ACCOUNT_PROVIDER_CN}", self.logs)
        self.logs.clear()
        error = endfield.EndfieldAPIError("send_phone_code", "1", "短信发送失败")
        self.client.send_phone_code.side_effect = error
        finished = await self.run_binding("1", "2", PHONE)
        self.assertEqual(finished, str(error))
        self.assertIn(f"[endfield-bind] user={USER} step=failed operation=send_phone_code code=1", self.logs)
        self.assertFalse(any(PHONE in line for line in self.logs))

    @staticmethod
    def captcha_required():
        challenge = hypergryph_captcha.CaptchaChallenge(
            GT, CHALLENGE, True, {"gt": GT, "challenge": CHALLENGE, "success": 1, "new_captcha": True}
        )
        return account_binding.HypergryphCaptchaRequired("发送验证码", "1", "需要人机验证", challenge)

    def steps(self):
        return [line.split(" step=", 1)[1].split(" ", 1)[0] for line in self.binding_logs()]

    async def test_sms_captcha_is_solved_in_a_browser_and_the_code_is_resent_with_its_result(self):
        self.client.send_phone_code.side_effect = [self.captcha_required(), None]
        finished = await self.run_binding("1", "2", PHONE, CAPTCHA_PASTE, CODE, "1095714689")
        self.assertIn("新增 1 个账号", finished)
        self.assertEqual(
            self.client.send_phone_code.await_args_list,
            [mock.call(PHONE, captcha=None), mock.call(PHONE, captcha=CAPTCHA_RESULT)],
        )
        self.client.token_by_phone_code.assert_awaited_once_with(PHONE, CODE)
        page = self.upload.await_args.args[0]
        self.assertIn(GT, page)
        self.assertIn(CHALLENGE, page)
        self.assertNotIn(PHONE, page)
        self.assertIn(mock.call(f"{hypergryph_captcha.CAPTCHA_GUIDE}\n{CAPTCHA_LINK}"), self.session.send.await_args_list)
        self.assertTrue(all(sensitive for _, sensitive in self.prompts))
        self.assertEqual(self.steps(), ["start", "region", "method", "send_code", "captcha_required",
                                        "captcha_page_sent", "captcha_received", "code_sent", "verify",
                                        "verified", "roles", "select", "done"])
        self.assertIn(f"[endfield-bind] user={USER} step=captcha_required attempt=1", self.logs)
        for line in self.logs:
            for secret in (PHONE, PHONE[3:7], CODE, TOKEN, CAPTCHA_LINK, *CAPTCHA_RESULT.values()):
                self.assertNotIn(secret, line)

    async def test_a_second_captcha_round_is_allowed_then_binding_gives_up(self):
        self.client.send_phone_code.side_effect = [self.captcha_required() for _ in range(3)]
        finished = await self.run_binding("1", "2", PHONE, CAPTCHA_PASTE, CAPTCHA_PASTE)
        self.assertEqual(finished, hypergryph_captcha.CAPTCHA_GIVE_UP)
        self.assertEqual(self.client.send_phone_code.await_count, 3)
        self.assertEqual(self.upload.await_count, 2)
        self.client.token_by_phone_code.assert_not_awaited()
        self.assertIn(f"[endfield-bind] user={USER} step=abort at=captcha reason=rounds", self.logs)

    async def test_captcha_page_upload_failure_ends_binding_without_pretending_to_send(self):
        self.client.send_phone_code.side_effect = [self.captcha_required()]
        self.upload.side_effect = hypergryph_captcha.CaptchaPageUploadError("0x0.st:http_503")
        finished = await self.run_binding("1", "2", PHONE)
        self.assertEqual(finished, hypergryph_captcha.CAPTCHA_UPLOAD_FAILED)
        self.assertIn("Token 绑定", finished)
        self.client.send_phone_code.assert_awaited_once()
        self.assertEqual(self.session.send.await_args_list, [mock.call(hypergryph_captcha.CAPTCHA_UPLOAD_FAILED)])
        self.assertNotIn("code_sent", self.steps())
        self.assertIn(f"[endfield-bind] user={USER} step=abort at=captcha reason=upload", self.logs)

    async def test_an_unreadable_captcha_paste_or_a_timeout_ends_binding(self):
        self.client.send_phone_code.side_effect = [self.captcha_required()]
        finished = await self.run_binding("1", "2", PHONE, '{"geetest_challenge":"abc"}')
        self.assertIn("缺少 geetest_validate、geetest_seccode", finished)
        self.assertTrue(finished.endswith("绑定流程已终止。"))
        self.assertIn(f"[endfield-bind] user={USER} step=abort at=captcha reason=format", self.logs)

        self.client.send_phone_code.side_effect = [self.captcha_required()]
        finished = await self.run_binding("1", "2", PHONE, None)
        self.assertEqual(finished, "等待回复超时，绑定已取消；需要时请重新发送 /ef 绑定。")
        self.assertIn(f"[endfield-bind] user={USER} step=timeout at=captcha", self.logs)
        self.client.token_by_phone_code.assert_not_awaited()


    async def test_a_single_role_needs_no_selection(self):
        self.client.discover_roles.return_value = ROLES[:1]
        finished = await self.run_binding("1", "1", TOKEN)
        self.assertIn("新增 1 个账号", finished)
        self.assertIn(f"[endfield-bind] user={USER} step=select selected=1 total=1", self.logs)


if __name__ == "__main__":
    unittest.main()
