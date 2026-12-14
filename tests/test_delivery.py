from __future__ import annotations

import asyncio
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from arclet.entari import MessageChain, Text
from arclet.letoderea import ExitState, Subscriber
from satori import ChannelType

from otae_bot.accounts import runtime
from otae_bot.config import settings
from otae_bot.delivery import send as delivery_send
from otae_bot.pipeline import feature_gate
from otae_bot.delivery import FAILED, NO_ACCOUNT, SENT, SUPPRESSED, Target, deliver, is_not_in_group
from otae_bot.groups.features import GroupFeatureStore, GroupScope


def account(self_id, groups=(), *, platform="qq", send=None):
    listings = []

    async def pages():
        listings.append(self_id)
        for group in bot.groups:
            yield SimpleNamespace(id=group)

    bot = SimpleNamespace(
        self_id=self_id, platform=platform, groups=list(groups), listings=listings,
        protocol=SimpleNamespace(
            guild_list=pages,
            send_message=AsyncMock(return_value=[SimpleNamespace(id=f"m-{self_id}")]) if send is None else send,
            send_private_message=AsyncMock(return_value=[SimpleNamespace(id=f"p-{self_id}")]),
        ),
    )
    return bot


class TargetTests(unittest.TestCase):
    def test_constructors_keep_ids_as_strings(self):
        group = Target.group("100", channel_id="101", self_id="9", platform="qq")
        self.assertEqual(group, Target("qq", "9", "100", "101", ""))
        self.assertFalse(group.is_private)
        private = Target.private("200", self_id="9")
        self.assertEqual((private.user_id, private.guild_id, private.is_private), ("200", "", True))
        self.assertEqual(Target.group(None).guild_id, "")
        with self.assertRaises(AttributeError):
            group.guild_id = "x"  # frozen

    def test_from_event(self):
        bot = SimpleNamespace(self_id="9", platform="qq")
        user = SimpleNamespace(id="200")
        in_group = SimpleNamespace(guild=SimpleNamespace(id="100"), user=user,
                                   channel=SimpleNamespace(id="101", type=ChannelType.TEXT))
        self.assertEqual(Target.from_event(bot, in_group), Target("qq", "9", "100", "101", ""))
        channel_only = SimpleNamespace(guild=None, user=user, channel=SimpleNamespace(id="101", type=ChannelType.TEXT))
        self.assertEqual(Target.from_event(bot, channel_only).guild_id, "101")
        direct = SimpleNamespace(guild=None, user=user, channel=SimpleNamespace(id="private:200", type=ChannelType.DIRECT))
        self.assertEqual(Target.from_event(bot, direct), Target("qq", "9", "", "", "200"))


class DeliveryTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        runtime.clear_account()
        self.addCleanup(runtime.clear_account)
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.store = GroupFeatureStore(Path(directory.name) / "switches.json")
        self.enterContext(patch.object(feature_gate, "feature_store", self.store))
        feature_gate._suppressed_logged.clear()
        delivery_send._proactive_logged.clear()

    async def online(self, *bots):
        for bot in bots:
            runtime.set_account(bot)
        await runtime.refresh_guilds()

    # Account resolution

    async def test_explicit_account_is_used_even_if_not_listed_in_the_group(self):
        default, other = account("1", ["100"]), account("2")
        await self.online(other, default)
        result = await deliver(Target.group("100"), "hi", account=other)
        self.assertEqual((result.status, result.account), (SENT, other))
        other.protocol.send_message.assert_awaited_once_with("100", MessageChain([Text("hi")]))
        self.assertEqual(result.messages[0].id, "m-2")

    async def test_group_prefers_the_named_account_when_it_is_in_the_group(self):
        default, named = account("1", ["100"]), account("2", ["100"])
        await self.online(named, default)
        self.assertIs((await deliver(Target.group("100", self_id="2"), "x")).account, named)
        # Unknown/offline self_id or another platform falls back to the default member.
        self.assertIs((await deliver(Target.group("100", self_id="3"), "x")).account, default)
        self.assertIs((await deliver(Target.group("100", self_id="2", platform="other"), "x")).account, default)

    async def test_group_skips_accounts_not_in_it(self):
        default, member = account("1", ["200"]), account("2", ["100"])
        await self.online(member, default)
        # The named account is online but not in the group: use one that is.
        result = await deliver(Target.group("100", self_id="1"), "x")
        self.assertIs(result.account, member)
        default.protocol.send_message.assert_not_awaited()

    async def test_stale_listing_is_refreshed_before_giving_up(self):
        bot = account("1", ["200"])
        await self.online(bot)
        bot.groups.append("100")  # Invited since the last listing.
        runtime._guilds_at[("qq", "1")] -= runtime.GUILD_RETRY_REFRESH_SECONDS + 1
        result = await deliver(Target.group("100"), "x")
        self.assertEqual((result.status, result.account), (SENT, bot))
        self.assertEqual(len(bot.listings), 2)

    async def test_no_account_in_the_group(self):
        bot = account("1", ["200"])
        await self.online(bot)
        result = await deliver(Target.group("100"), "x")
        self.assertEqual((result.status, result.account, result.messages), (NO_ACCOUNT, None, []))
        bot.protocol.send_message.assert_not_awaited()
        runtime.clear_account()
        self.assertEqual((await deliver(Target.private("200"), "x")).status, NO_ACCOUNT)

    async def test_private_uses_named_online_account_else_default(self):
        default, named = account("1"), account("2")
        await self.online(named, default)
        result = await deliver(Target.private("200", self_id="2"), "x")
        self.assertIs(result.account, named)
        named.protocol.send_private_message.assert_awaited_once_with("200", MessageChain([Text("x")]))
        self.assertIs((await deliver(Target.private("200"), "x")).account, default)
        self.assertIs((await deliver(Target.private("200", self_id="3"), "x")).account, default)

    async def test_channel_id_is_the_send_destination_when_known(self):
        bot = account("1")
        await deliver(Target.group("100", channel_id="101"), "x", account=bot)
        bot.protocol.send_message.assert_awaited_once_with("101", MessageChain([Text("x")]))

    # Per-group feature switch

    async def test_switched_off_group_is_suppressed_for_that_plugin_only(self):
        bot = account("9")
        self.store.set_enabled(GroupScope("qq", "9", "100"), "hyw", False)
        with patch.object(feature_gate.logger, "warning") as warning:
            for _ in range(2):
                result = await deliver(Target.group("100"), "x", account=bot, plugin="hyw")
                self.assertEqual((result.status, result.account), (SUPPRESSED, bot))
        warning.assert_called_once()  # Once per interval.
        bot.protocol.send_message.assert_not_awaited()
        self.assertEqual((await deliver(Target.group("101"), "x", account=bot, plugin="hyw")).status, SENT)
        self.assertEqual((await deliver(Target.group("100"), "x", account=bot, plugin="endfield")).status, SENT)
        self.assertEqual((await deliver(Target.private("100"), "x", account=bot, plugin="hyw")).status, SENT)

    async def test_plugin_defaults_to_the_running_subscriber(self):
        bot = account("9")
        self.store.set_enabled(GroupScope("qq", "9", "100"), "hyw", False)

        async def notify():
            return (await asyncio.create_task(deliver(Target.group("100"), "x", account=bot))).status

        notify.__module__ = "plugins.hyw.handlers"
        self.assertEqual(await Subscriber(notify).handle({}), SUPPRESSED)

    # Accounts that take no proactive messages (otae.accounts[].proactive: false)

    async def test_subscription_can_only_switch_accounts_for_a_shared_group(self):
        current, sender = account("restricted", ["100", "200"]), account("online", ["100"])
        await self.online(current, sender)
        with settings.override({"otae": {"accounts": [{"id": "qq:restricted", "proactive": False}]}}):
            reason = delivery_send.subscription_block_reason
            self.assertIsNone(await reason(current, Target.group("100"), shared_group=True))
            self.assertIsNotNone(await reason(current, Target.group("200"), shared_group=True))
            self.assertIsNotNone(await reason(current, Target.group("100")))
            self.assertIsNotNone(await reason(current, Target.private("user"), shared_group=True))
            self.assertIsNone(await reason(sender, Target.private("user")))

    async def test_other_groups_restricted_bot_does_not_turn_an_offline_group_into_a_skip(self):
        restricted, other = account("restricted", ["100"]), account("sender", ["200"])
        await self.online(restricted, other)
        with settings.override({"otae": {"accounts": [{"id": "restricted", "proactive": False}]}}):
            self.assertEqual((await deliver(Target.group("100"), "x")).status, SUPPRESSED)
            self.assertEqual((await deliver(Target.group("200"), "x")).status, SENT)
            self.assertEqual((await deliver(Target.group("300"), "x")).status, NO_ACCOUNT)

    async def test_excluded_account_never_sends_and_reports_once_per_interval(self):
        bot = account("1", ["100"])
        await self.online(bot)
        with settings.override({"otae": {"accounts": [{"id": "qq:1", "proactive": False}]}}):
            with patch.object(delivery_send.logger, "warning") as warning:
                for _ in range(2):
                    result = await deliver(Target.group("100"), "x", account=bot)
                    self.assertEqual((result.status, result.account, result.no_proactive), (SUPPRESSED, bot, True))
            warning.assert_called_once()
        bot.protocol.send_message.assert_not_awaited()
        self.assertIsNone(result.exception)
        self.assertIs(result.raise_for_failure(), result)

    async def test_excluded_account_is_left_out_of_the_group_and_private_candidates(self):
        official, normal = account("1", ["100"]), account("2", ["100"])
        await self.online(official, normal)
        with settings.override({"otae": {"accounts": [{"id": "1", "proactive": False}]}}):  # self_id alone
            self.assertIs((await deliver(Target.group("100"), "x")).account, normal)
            self.assertIs((await deliver(Target.group("100", self_id="1"), "x")).account, normal)
            self.assertIs((await deliver(Target.private("200"), "x")).account, normal)
            self.assertEqual(runtime.proactive_bots(), [normal])
            self.assertEqual(runtime.get_bots_for_guild("100"), [normal])
            self.assertEqual(runtime.get_bots(), [normal, official])
        official.protocol.send_message.assert_not_awaited()
        official.protocol.send_private_message.assert_not_awaited()

    async def test_group_or_user_served_only_by_an_excluded_account_is_suppressed(self):
        official = account("1", ["100"])
        await self.online(official)
        with settings.override({"otae": {"accounts": [{"id": "qq:1", "proactive": False}]}}):
            with patch.object(delivery_send.logger, "warning") as warning:
                for target in (Target.group("100"), Target.private("200", self_id="1"), Target.private("200")):
                    result = await deliver(target, "x")
                    self.assertEqual((result.status, result.account, result.no_proactive), (SUPPRESSED, official, True))
            warning.assert_called_once()  # Per account and interval, whatever the target.
        official.protocol.send_message.assert_not_awaited()

    async def test_account_profile_prefers_platform_qualified_id_over_bare_id(self):
        official = account("1", platform="qq")
        llbot = account("1", platform="qq-client")
        with settings.override(
            {
                "otae": {
                    "accounts": [
                        {"id": "1", "links": "rewrite"},
                        {"id": "qq:1", "proactive": False, "files": False},
                    ]
                }
            }
        ):
            self.assertFalse(runtime.account_profile(official).proactive)
            self.assertFalse(runtime.account_profile(official).files)
            self.assertEqual(runtime.account_profile(official).links, "allow")
            self.assertTrue(runtime.account_profile(llbot).proactive)
            self.assertEqual(runtime.account_profile(llbot).links, "rewrite")

    async def test_refresh_guilds_caches_unsupported_guild_list(self):
        from satori.exception import NotFoundException

        calls = 0

        async def unsupported():
            nonlocal calls
            calls += 1
            raise NotFoundException("guild.list unsupported")
            yield  # pragma: no cover

        bot = account("1")
        bot.protocol.guild_list = unsupported
        await self.online(bot)
        await runtime.refresh_guilds(bot)  # Second call should skip cleanly without retrying.
        self.assertEqual(calls, 1)
        self.assertEqual(runtime.known_guilds(bot), frozenset())

    async def test_old_guild_unsupported_response_cannot_poison_reconnected_account(self):
        from satori.exception import NotFoundException

        started, finish = asyncio.Event(), asyncio.Event()
        old = account("1")

        async def unsupported():
            started.set()
            await finish.wait()
            raise NotFoundException("unsupported")
            yield  # pragma: no cover

        old.protocol.guild_list = unsupported
        runtime.set_account(old)
        old_refresh = asyncio.create_task(runtime.refresh_guilds(old))
        await started.wait()
        new = account("1", ["200"])
        runtime.set_account(new)
        finish.set()
        await old_refresh
        await runtime.refresh_guilds(new)
        self.assertEqual(runtime.known_guilds(new), frozenset({"200"}))

    async def test_switched_off_group_is_not_reported_as_no_proactive(self):
        bot = account("9")
        self.store.set_enabled(GroupScope("qq", "9", "100"), "hyw", False)
        result = await deliver(Target.group("100"), "x", account=bot, plugin="hyw")
        self.assertEqual((result.status, result.no_proactive), (SUPPRESSED, False))

    # Failures

    async def test_not_in_group_failure_forgets_the_group_and_relists(self):
        bot = account("1", ["100"], send=AsyncMock(side_effect=RuntimeError("getGroupImageUploadInfo msgInfo undefined")))
        await self.online(bot)
        with patch.object(runtime, "schedule_guild_refresh") as relist:
            result = await deliver(Target.group("100"), "x")
        self.assertEqual((result.status, result.account), (FAILED, bot))
        self.assertTrue(result.not_in_group)
        self.assertNotIn("100", runtime.known_guilds(bot))
        relist.assert_called_once_with(bot)
        with self.assertRaises(RuntimeError):
            result.raise_for_failure()

    async def test_other_failures_keep_the_listing(self):
        bot = account("1", ["100"], send=AsyncMock(side_effect=RuntimeError("timeout")))
        await self.online(bot)
        with patch.object(runtime, "schedule_guild_refresh") as relist:
            result = await deliver(Target.group("100"), "x")
        self.assertEqual(result.status, FAILED)
        self.assertFalse(result.not_in_group)
        self.assertIn("100", runtime.known_guilds(bot))
        relist.assert_not_called()

    def test_not_in_group_classification(self):
        for text in ("msgInfo undefined", "账号不在该群", "bot is not a member", "not in this group"):
            self.assertTrue(is_not_in_group(RuntimeError(text)), text)
        for text in ("timeout", "rate limited"):
            self.assertFalse(is_not_in_group(RuntimeError(text)), text)

    async def test_stop_signal_and_cancellation_propagate(self):
        for exc in (ExitState.stop, asyncio.CancelledError()):
            bot = account("1", send=AsyncMock(side_effect=exc))
            with self.assertRaises(type(exc)):
                await deliver(Target.group("100"), "x", account=bot)


if __name__ == "__main__":
    unittest.main()
