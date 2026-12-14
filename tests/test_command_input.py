from __future__ import annotations

import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from arclet.entari import MessageChain, command
from arclet.entari.command import EntariCommands
from arclet.entari.command.provider import _remove_config_prefix
from arclet.entari.config import EntariConfig
from arclet.entari.const import ITEM_MESSAGE_CONTENT, ITEM_MESSAGE_REPLY
from arclet.entari.message import Reply
from arclet.letoderea import Scope, Subscriber
from satori import At, Author, ChannelType, Image, MessageObject, Quote, Text, User

from otae_bot.pipeline import command_input, framework_hooks
from otae_bot.pipeline.command_input import strip_reply_mentions
from otae_bot.pipeline.quote_fallback import UnavailableMessage


def quoted(author="other"):
    return Reply(Quote("quoted"), MessageObject("quoted", "引用正文", user=User(author) if author else None))


class QuotedCommandInputTests(unittest.TestCase):
    def test_automatic_author_mention_and_whitespace_are_removed(self):
        for alias in ("q", "hyw", "何意味"):
            with self.subTest(alias=alias):
                body = Text("/" + alias + " 解释一下")
                message = MessageChain([Text(" \n"), At("other"), Text("\u2005\n"), body])
                original = str(message)
                result = strip_reply_mentions(message, quoted(), "bot")
                self.assertEqual(result, MessageChain([body]))
                self.assertEqual(str(message), original)

    def test_bot_and_quote_author_mentions_can_both_precede_command(self):
        for mentions in ([At("bot"), At("other")], [At("other"), Text(" "), At("bot")]):
            message = MessageChain([*mentions, Text(" /q 解释")])
            self.assertEqual(str(strip_reply_mentions(message, quoted(), "bot")), "/q 解释")

    def test_preserves_images_body_mentions_and_quote_content(self):
        reply = quoted()
        reply.origin.message = [Text("引用正文"), Image(src="https://example.com/quoted.png")]
        body = MessageChain([Text("/q 解释 "), At("someone"), Image(src="https://example.com/current.png")])
        result = strip_reply_mentions(MessageChain([At("other"), *body]), reply, "bot")
        self.assertEqual(result, body)
        self.assertEqual(reply.origin.content, '引用正文<img src="https://example.com/quoted.png"/>')

    def test_inline_quote_author_is_supported_without_message_user(self):
        reply = Reply(Quote("quoted", content=[Author("other"), Text("引用正文")]),
                      MessageObject("quoted", "引用正文"))
        self.assertEqual(str(strip_reply_mentions(MessageChain([At("other"), Text("/q 解释")]), reply, "bot")), "/q 解释")

    def test_unrelated_mentions_missing_quote_and_plain_commands_are_not_rewritten(self):
        for message, reply in (
            (MessageChain([At("other"), Text(" /q 解释")]), None),
            (MessageChain([At("other"), Text(" /q 解释")]), SimpleNamespace(origin=None)),
            (MessageChain([At("other"), Text(" /q 解释")]), quoted(author=None)),
            (MessageChain([At("someone"), Text(" /q 解释")]), quoted()),
            (MessageChain([Text("/q 解释"), At("other")]), quoted()),
            (MessageChain([Text("/q 解释")]), quoted()),
            (MessageChain([At(type="all"), Text(" /q 解释")]), quoted()),
        ):
            with self.subTest(message=message):
                self.assertIsNone(strip_reply_mentions(message, reply, "bot"))

    def test_additional_recipient_still_blocks_prefix_matching(self):
        message = MessageChain([At("other"), Text(" "), At("someone"), Text(" /q 解释")])
        result = strip_reply_mentions(message, quoted(), "bot")
        self.assertIsInstance(result[0], At)
        self.assertEqual(result[0].id, "someone")


class CommandSpaceTests(unittest.TestCase):
    def test_nbsp_and_ideographic_spaces_become_ascii_spaces(self):
        image = Image(src="https://example.com/current.png")
        for text in ("/zmd 回响 错视赛季", "/ef　回响　错视赛季", "/zmd 回响 错视赛季"):
            with self.subTest(text=text):
                message = MessageChain([Text(text), image])
                updates = command_input.normalize_command_spaces(message)
                normalized = updates[ITEM_MESSAGE_CONTENT]
                self.assertEqual(normalized[0].text, text.replace(" ", " ").replace("　", " "))
                self.assertIs(normalized[1], image)
                # The event content and other subscribers keep the original text.
                self.assertEqual(message[0].text, text)

    def test_only_text_elements_are_rewritten(self):
        mention, image = At("other"), Image(src="https://example.com/current.png")
        message = MessageChain([mention, Text("　/q 解释"), image, Text(" 第二段　")])
        normalized = command_input.normalize_command_spaces(message)[ITEM_MESSAGE_CONTENT]
        self.assertIs(normalized[0], mention)
        self.assertIs(normalized[2], image)
        self.assertEqual([normalized[1].text, normalized[3].text], [" /q 解释", " 第二段 "])

    def test_ascii_messages_are_left_alone(self):
        for message in (MessageChain("/zmd 回响 错视赛季"), MessageChain([At("other"), Image(src="https://example.com/a.png")]),
                        MessageChain([Text("/q 解释 说明")])):
            with self.subTest(message=message):
                self.assertIsNone(command_input.normalize_command_spaces(message))

    def test_installs_each_normalizer_once_on_the_command_dispatcher_now_and_after_reload(self):
        async def other_handler():
            return None

        loaded = Subscriber(command._commands.execute)
        other = Subscriber(other_handler)
        with patch.object(framework_hooks, "get_all_subscribers", return_value=[loaded, other]):
            self.addCleanup(command_input.install_command_input_normalizers())
            self.addCleanup(command_input.install_command_input_normalizers())
        # A reloaded .commands registers its dispatcher again, in a new plugin scope.
        scope = Scope("test-command-input-reload")
        self.addCleanup(scope.dispose)
        reloaded = scope.register(EntariCommands().execute)
        kinds = (command_input.QuotedCommandMentions, command_input.CommandSpaces)
        for dispatcher in (loaded, reloaded):
            for kind in kinds:
                self.assertIsInstance(dispatcher.get_propagator(kind), kind)
            steps = [(sub.callable_target, sub.priority) for sub in dispatcher._propagates]
            self.assertEqual(sorted(steps, key=lambda step: step[1]), [
                (command_input.normalize_quoted_command, 50), (command_input.normalize_command_spaces, 55),
                (command_input.normalize_group_mention, 56),
            ])
        for kind in kinds:
            with self.assertRaises(ValueError):
                other.get_propagator(kind)


class CommandPrefixTests(unittest.TestCase):
    def check(self, prefix, nickname, cases):
        config = SimpleNamespace(basic=SimpleNamespace(prefix=prefix, nickname=nickname))
        with patch.object(EntariConfig, "instance", config, create=True):
            for message, allow_skip, expected in cases:
                with self.subTest(prefix=prefix, nickname=nickname, message=message, allow_skip=allow_skip):
                    self.assertIs(command_input.looks_like_command(message, allow_skip), expected)
                    # Same decision as Entari's own prefix check.
                    self.assertIs(bool(_remove_config_prefix(MessageChain(list(message)), allow_skip)), expected)

    def test_matches_entari_prefix_rules(self):
        image = Image(src="https://example.com/a.png")
        cases = [
            (MessageChain("/q 解释"), False, True),
            (MessageChain("  /q 解释"), False, True),
            (MessageChain("q 解释"), False, False),
            (MessageChain("q 解释"), True, True),
            (MessageChain([image, Text("/q")]), False, False),
            (MessageChain([image, Text("/q")]), True, False),
            (MessageChain(), True, False),
        ]
        self.check(["/"], None, cases)
        self.check(["/", "!"], "小O", cases + [
            (MessageChain("小O，解释"), False, True), (MessageChain("@小O 解释"), False, True),
            (MessageChain("!q"), False, True), (MessageChain("小O解释"), False, False),
        ])
        self.check(["", "/"], None, [(MessageChain("q 解释"), False, True)])
        self.check([], "小O", [(MessageChain("q 解释"), False, True), (MessageChain([image]), False, False)])
        self.check([], None, [(MessageChain("q 解释"), False, True), (MessageChain(), False, False)])


class InlineQuoteAuthorTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.enterContext(patch.object(EntariConfig, "instance", SimpleNamespace(basic=SimpleNamespace(prefix=["/"], nickname=None)), create=True))
        quote = Quote("quoted", content=[Text("原引用正文"), Image(src="https://example.com/inline.png")])
        self.reply = Reply(quote, MessageObject.from_elements(quote.id, quote.children))
        self.lookup = AsyncMock(return_value=MessageObject("quoted", "另一个时间读取的内容", user=User("other")))
        self.session = SimpleNamespace(reply=self.reply, account=SimpleNamespace(self_id="bot", protocol=SimpleNamespace(message_get=self.lookup)),
                                       channel=SimpleNamespace(id="100", type=ChannelType.TEXT))
        self.message = MessageChain([At("other"), Text(" /q 解释"), Image(src="https://example.com/input.png")])

    async def test_missing_inline_author_is_fetched_without_replacing_quoted_content(self):
        before = str(self.message)
        updates = await command_input.normalize_quoted_command(self.message, self.session)
        self.lookup.assert_awaited_once_with("100", "quoted")
        self.assertEqual(str(updates[ITEM_MESSAGE_CONTENT]), '/q 解释<img src="https://example.com/input.png"/>')
        self.assertIs(updates[ITEM_MESSAGE_CONTENT][1], self.message[2])
        self.assertIs(updates[ITEM_MESSAGE_REPLY], self.session.reply)
        self.assertEqual(self.session.reply.origin.user.id, "other")
        self.assertEqual(self.session.reply.origin.content, self.reply.origin.content)
        self.assertIn("inline.png", self.session.reply.origin.content)
        self.assertNotIn("另一个时间", self.session.reply.origin.content)
        self.assertIsNone(self.reply.origin.user)
        self.assertEqual(str(self.message), before)
        self.assertFalse(updates["is_reply_me"])
        self.assertNotIn("is_notice_me", updates)

    async def test_verified_author_mismatch_preserves_intentional_recipient(self):
        self.lookup.return_value = MessageObject("quoted", "", user=User("someone-else"))
        updates = await command_input.normalize_quoted_command(self.message, self.session)
        self.assertNotIn(ITEM_MESSAGE_CONTENT, updates)
        self.assertEqual(self.message[0].id, "other")

    async def test_quoting_bot_restores_reply_flag_without_fabricating_notice(self):
        self.lookup.return_value = MessageObject("quoted", "", user=User("bot"))
        updates = await command_input.normalize_quoted_command(MessageChain("/q 追问"), self.session)
        self.assertTrue(updates["is_reply_me"])
        self.assertNotIn("is_notice_me", updates)

    async def test_complete_authors_no_quote_and_noncommands_do_not_fetch(self):
        for reply, message in (
            (None, self.message),
            (quoted(), self.message),
            (Reply(Quote("quoted", content=[Author("other")]), self.reply.origin), self.message),
            (self.reply, MessageChain([At("other"), Text(" 普通群聊")])),
            (self.reply, MessageChain([At(type="all"), Text(" /q 解释")]))
        ):
            self.session.reply = reply
            await command_input.normalize_quoted_command(message, self.session)
        self.lookup.assert_not_awaited()

    async def test_mismatched_id_or_missing_user_never_authorizes_stripping(self):
        for origin in (MessageObject("wrong-id", "", user=User("other")), MessageObject("quoted", ""), None):
            self.lookup.return_value = origin
            self.assertIsNone(await command_input.normalize_quoted_command(self.message, self.session))
            self.assertIs(self.session.reply, self.reply)

    async def test_lookup_failure_is_redacted_and_preserves_the_original_input(self):
        self.lookup.side_effect = RuntimeError("secret-token raw-message-body")
        with patch.object(command_input.logger, "warning") as warning:
            self.assertIsNone(await command_input.normalize_quoted_command(self.message, self.session))
        self.assertNotIn("secret-token", str(warning.call_args))
        self.assertNotIn("raw-message-body", str(warning.call_args))
        self.assertIn("RuntimeError", str(warning.call_args))
        self.assertIs(self.session.reply, self.reply)

    async def test_unavailable_placeholder_from_the_quote_hook_is_a_quiet_failure(self):
        # quote_fallback.guard_message_get answers a failed message.get with a placeholder and logs it.
        self.lookup.return_value = UnavailableMessage.from_elements("quoted", [])
        with patch.object(command_input.logger, "warning") as warning:
            self.assertIsNone(await command_input.normalize_quoted_command(self.message, self.session))
        warning.assert_not_called()
        self.assertIs(self.session.reply, self.reply)

    async def test_author_lookup_timeout_cancels_the_adapter_request(self):
        stopped = asyncio.Event()

        async def wait(*_):
            try:
                await asyncio.Event().wait()
            finally:
                stopped.set()

        self.lookup.side_effect = wait
        with patch.object(command_input, "QUOTE_AUTHOR_TIMEOUT", .01):
            self.assertIsNone(await command_input.normalize_quoted_command(self.message, self.session))
        self.assertTrue(stopped.is_set())

    async def test_cancellation_is_not_swallowed(self):
        self.lookup.side_effect = asyncio.CancelledError
        with self.assertRaises(asyncio.CancelledError):
            await command_input.normalize_quoted_command(self.message, self.session)


def test_group_mentions_and_qq_quotes_through_entari_dispatch():
    from tests.support.dispatch import run_scenarios

    result = run_scenarios(r"""
from unittest.mock import AsyncMock, patch
from arclet.entari import MessageCreatedEvent, Session, listen
from satori import At, Author, Quote, Text
from satori.adapters.qq.events import event_handlers
from satori.adapters.qq.utils import Opcode, Payload
from tests.test_boundary_qqbot import BOT_ID, GROUP_ID, USER_ID, make_adapter

help_plugin = plugin('plugins.help_plugin.handlers')
endfield = plugin('plugins.endfield.handlers')
account = make_account(self_id=BOT_ID)
adapter, _ = make_adapter()
notices = []

@listen(MessageCreatedEvent)
async def observe(session: Session, is_notice_me: bool):
    notices.append((session.event.content.extract_plain_text(), is_notice_me))

async def qq_group(text, *, quoted=False, explicit=False):
    ext = ['msg_idx=REFIDX_incoming']
    if quoted:
        ext.append('ref_msg_idx=REFIDX_menu')
    payload = Payload(op=Opcode.DISPATCH, t='GROUP_AT_MESSAGE_CREATE', d={
        'id': 'ROBOT1.0_incoming_' + str(next(_ids)),
        'group_openid': GROUP_ID, 'content': ' ' + text, 'message_type': 0,
        'timestamp': '2026-12-13T23:57:49+08:00',
        'author': {'id': USER_ID, 'member_openid': USER_ID, 'member_role': 'owner'},
        'message_scene': {'source': 'default', 'ext': ext},
        'mentions': [{'id': BOT_ID, 'is_you': True}] if explicit else [],
    })
    event = await event_handlers[payload.type](adapter._qq_login, adapter._guild_login, adapter, payload)
    adapter.normalize_inbound_message(event, payload)
    adapter.record_inbound_event(event, payload)
    before = len(account.protocol.sent)
    await app.handle_event(account, event)
    return [item for _, item in account.protocol.sent[before:]]

async def main():
    await adapter.refresh_login({'id': BOT_ID, 'username': 'otae'})
    adapter.record_sent_message(sent_id='menu', ref_idx='REFIDX_menu', channel_id=GROUP_ID,
                                content='choose', login=adapter._qq_login, referrer={})
    with patch.object(help_plugin, 'cached_help_image', AsyncMock(return_value=None)),          patch.object(endfield, '_handle_personal_command', AsyncMock()) as personal:
        expected = await say('/帮助')
        assert len(expected) == 1
        assert await say('帮助') == []
        assert await say([At('other'), Text(' 帮助')]) == []
        assert await say([At(default_account.self_id), Text(' 帮助')]) == expected
        assert await say([At(default_account.self_id), Text(' /帮助')]) == expected
        assert await say('帮助', private=True) == expected
        quote = Quote('previous', content=[Author(default_account.self_id), Text('choose')])
        assert await say([quote, Text('帮助')]) == []
        assert await qq_group('帮助') == expected
        assert notices[-1] == ('帮助', True), notices
        assert await qq_group('帮助', quoted=True) == []
        assert notices[-1] == ('帮助', False), notices
        assert await qq_group('/帮助', quoted=True) == expected
        assert await qq_group('帮助', quoted=True, explicit=True) == expected
        await qq_group('ef　签到')
        personal.assert_awaited_once()
        assert personal.await_args.args[2].action == 'attendance'
        EntariConfig.instance.basic.prefix = ['!', '/']
        EntariConfig.instance.basic.nickname = '小助手'
        for text in ('帮助', '!帮助', '/帮助', '小助手，帮助'):
            assert await say([At(default_account.self_id), Text(text)]) == expected, text
        assert await say('帮助') == []

run(main())
print('ALL-OK')
""", timeout=45)
    assert result.returncode == 0 and "ALL-OK" in result.stdout, (result.stdout + result.stderr)[-4000:]
