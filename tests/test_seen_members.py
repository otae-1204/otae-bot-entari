"""Fallback populations and group statistics through the message entry points."""

import asyncio
import sqlite3
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from otae_bot import identity
from otae_bot.command_usage.store import CallRecord, UsageStore
from otae_bot.config import settings
from otae_bot.groups import seen_members as seen
from otae_bot.identity.registry import IdentityRegistry
from tests.support.dispatch import run_scenarios


def test_old_and_new_command_records_respect_scope_and_resolve_aliases(tmp_path, monkeypatch):
    history = tmp_path / "usage.db"
    with sqlite3.connect(history) as db:
        db.execute("""CREATE TABLE calls (
            id INTEGER PRIMARY KEY, ts REAL, day TEXT, hour INTEGER, weekday INTEGER, platform TEXT,
            group_id TEXT, user_id TEXT, plugin TEXT, command TEXT, sub TEXT, elapsed_ms INTEGER, ok INTEGER
        )""")
        db.execute("INSERT INTO calls(ts, platform,group_id,user_id) VALUES(1,'chat','g','historical')")
    usage = UsageStore(history)
    members = seen.SeenMemberStore(tmp_path / "seen.db")
    links = identity.IdentityStore(tmp_path / "links.db", participants=IdentityRegistry())
    monkeypatch.setattr(seen, "seen_members", members)
    monkeypatch.setattr(seen.usage_recorder, "store", usage)
    monkeypatch.setattr(identity, "store", links)
    monkeypatch.setattr(seen, "get_bots", lambda: [])
    bot = SimpleNamespace(platform="chat", self_id="one")
    profiles = [{"id": "chat:one", "user_id_scope": "account"}]
    try:
        with settings.override({"otae": {"accounts": profiles}}):
            issuer = identity.Link(identity.IdentityKey("different", "", "primary"), "main")
            alias = identity.current_link(bot, "alias")
            links.confirm(links.preview(alias, links.generate(issuer)))
            members.record("chat", "one", "g", "alias")
            members.record("chat", "other", "g", "unrelated")
            members.record("different", "one", "g", "outside")
            members.record("chat", "one", "other-group", "outsider")
            members.close()
            usage.insert_many([
                CallRecord(1, "chat", "g", user, "help", "/help", "", 0, True, scope_id=scope)
                for user, scope in (("tracked", "one"), ("one", "one"), ("unknown", "other"), ("alias", "one"))
            ])
            assert asyncio.run(seen.seen_group_member_ids(bot, "g")) == {"primary", "historical", "tracked"}
        profiles.append({"id": "chat:other", "user_id_scope": "account"})
        with settings.override({"otae": {"accounts": profiles}}):
            assert asyncio.run(seen.seen_group_member_ids(bot, "g")) == {"primary", "tracked"}
    finally:
        members.close()
        usage.close()
        links.close()


def test_observed_members_come_from_ordinary_events_and_exclude_self_and_private():
    result = run_scenarios(r"""
from otae_bot.groups.seen_members import close_seen_members, seen_group_member_ids
from otae_bot.config import settings
other = make_account(self_id='second')
async def scenario():
    await say('hello', user='member')
    await say('hello', user='member')
    await say('private', private=True, user='in-private')
    await say('self', user=default_account.self_id)
    await say('elsewhere', group='200', user='other-group')
    await say('other bot', account=other, user='other-account')
    await close_seen_members()
    assert await seen_group_member_ids(default_account, '100') == {'member'}
    assert await seen_group_member_ids(other, '100') == {'other-account'}

with settings.override({'otae': {'accounts': [{'id': 'qq:second', 'user_id_scope': 'account'}]}}):
    run(scenario())
print('ALL-OK')
""", timeout=45)
    assert result.returncode == 0 and "ALL-OK" in result.stdout, (result.stdout + result.stderr)[-2200:]


@pytest.mark.parametrize("command,expected", [
    ("持有率", "持有率"),
    ("影拓 使用率", "影拓 使用率"),
    ("回响 使用率 历史", "回响 使用率"),
])
def test_fallback_cards_append_one_note_to_the_last_image(command, expected, monkeypatch):
    from satori import Image, Text
    from plugins.endfield.catalog.commands import parse_command
    from plugins.endfield.ownership import handlers as ownership
    from plugins.endfield.ownership import service
    from plugins.endfield.usage import handlers as usage

    bot = SimpleNamespace(platform="chat", self_id="bot", self_info=SimpleNamespace(features=["message.create"]))
    event = SimpleNamespace(user=SimpleNamespace(id="requester"), guild=SimpleNamespace(id="group"))
    session = SimpleNamespace(account=bot, send=AsyncMock())
    monkeypatch.setattr(service, "seen_group_member_ids", AsyncMock(return_value={"bound"}))

    def lookup(ids):
        assert ids == {"bound"}
        return [object()]

    monkeypatch.setattr(ownership.account_store, "list_all_roles", lookup)
    monkeypatch.setattr(ownership.ownership_stats_service, "build_report", lambda *a, **k: object())
    monkeypatch.setattr(ownership, "render_ownership_stats", AsyncMock(return_value=b"one"))
    monkeypatch.setattr(usage, "notice_default_ake_public", AsyncMock())
    monkeypatch.setattr(usage, "_usage_challenge_locale", AsyncMock(return_value=None))
    for build in ("build_history_report", "build_report"):
        monkeypatch.setattr(usage.usage_stats_service, build, lambda *a, **k: object())
    for render in ("draw_usage_overview", "draw_usage_history"):
        monkeypatch.setattr(usage, render, AsyncMock(return_value=(b"one", b"two")))
    handler = ownership._handle_ownership_stats if command == "持有率" else usage._handle_usage_stats
    asyncio.run(handler(session, event, parse_command(command), bot=bot))
    session.send.assert_awaited_once()
    elements = list(session.send.await_args.args[0])
    assert len(elements) == (2 if command == "持有率" else 3)
    assert all(isinstance(item, Image) for item in elements[:-1])
    assert isinstance(elements[-1], Text)
    assert elements[-1].text == (
        f"注：当前机器人无法获取完整群成员列表，本图仅统计本群内曾互动过的成员；发送「/ef {expected} 全局」查看全局统计。"
    )


@pytest.mark.parametrize("command", ["持有率 刷新 本群", "使用率 刷新 本群"])
def test_refresh_uses_only_observed_members_and_never_falls_back_on_timeout(command, monkeypatch):
    from satori import Member, Role, User
    from plugins.endfield.catalog.commands import parse_command
    from plugins.endfield.ownership import handlers as ownership
    from plugins.endfield.ownership import service
    from plugins.endfield.usage import handlers as usage

    owner = User("owner")
    event = SimpleNamespace(user=owner, member=Member(owner, roles=[Role("owner")]), guild=SimpleNamespace(id="g"))
    bot = SimpleNamespace(platform="chat", self_id="bot", self_info=SimpleNamespace(features=["message.create"]))
    session = SimpleNamespace(account=bot, send=AsyncMock())
    observed = AsyncMock(return_value={"active"})
    monkeypatch.setattr(service, "seen_group_member_ids", observed)
    monkeypatch.setattr(ownership.CredentialCipher, "from_settings", lambda: object())
    roles = []
    monkeypatch.setattr(ownership.account_store, "list_all_roles", lambda ids: roles if ids == {"active"} else None)
    if command.startswith("持有率"):
        handler = ownership._handle_ownership_stats
        stats = ownership.ownership_stats_service
        result = service.OwnershipRefreshResult(1, 1, 0, 0, False, 0, 1)
    else:
        handler = usage._handle_usage_stats
        stats = usage.usage_stats_service
        result = usage.UsageStatsRefreshResult(succeeded=1)
    refresh = AsyncMock(return_value=result)
    monkeypatch.setattr(stats, "refresh_roles", refresh)

    async def run():
        await handler(session, event, parse_command(command), bot=bot)
        assert "本群暂未找到曾互动且已绑定终末地账号的成员，无法刷新" in session.send.await_args.args[0]
        refresh.assert_not_awaited()
        roles.append(object())
        await handler(session, event, parse_command(command), bot=bot)
        assert refresh.await_args.args[0] == roles
        assert session.send.await_args.args[0].endswith("注：当前机器人无法获取完整群成员列表，本次仅刷新本群内曾互动过的成员。")
        observed.reset_mock()
        bot.self_info.features.append("guild.member.list")
        bot.guild_member_list = AsyncMock(side_effect=TimeoutError)
        await handler(session, event, parse_command(command), bot=bot)
        observed.assert_not_awaited()
        assert "获取本群成员列表失败" in session.send.await_args.args[0]
        refresh.assert_awaited_once()

    asyncio.run(run())


def test_record_group_member_deduplicates_in_memory_and_clears_on_close(tmp_path, monkeypatch):
    members = seen.SeenMemberStore(tmp_path / "seen.db")
    monkeypatch.setattr(seen, "seen_members", members)
    bot = SimpleNamespace(platform="chat", self_id="bot")
    event = SimpleNamespace(user=SimpleNamespace(id="u1"), guild=SimpleNamespace(id="g1"))
    calls: list[tuple] = []
    real_to_thread = asyncio.to_thread

    async def counting_to_thread(fn, *args, **kwargs):
        calls.append(args)
        return await real_to_thread(fn, *args, **kwargs)

    monkeypatch.setattr(seen.asyncio, "to_thread", counting_to_thread)
    try:
        async def run():
            await seen.record_group_member(bot, event)
            await seen.record_group_member(bot, event)
            await seen.record_group_member(bot, event)
            assert len(calls) == 1
            assert members.has_recorded("chat", "", "g1", "u1")
            members.close()
            assert not members.has_recorded("chat", "", "g1", "u1")
            await seen.record_group_member(bot, event)
            assert len(calls) == 2

        asyncio.run(run())
    finally:
        members.close()
