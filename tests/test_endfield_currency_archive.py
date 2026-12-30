"""分区流水归档、查询时间边界与抽卡同步隔离。"""
from __future__ import annotations

import asyncio
from datetime import date
from unittest.mock import AsyncMock, patch

import pytest

from plugins.endfield.account.client import (
    ACCOUNT_PROVIDER_SKPORT,
    CurrencyLogItem,
    EndfieldAPIError,
    EndfieldOfficialClient,
    encode_account_credential,
)
from plugins.endfield.account.crypto import CredentialCipher
from plugins.endfield.account.currency.archive import archive_due
from plugins.endfield.account.currency.service import date_bounds, version_dates
from plugins.endfield.account.i18n import server_timezone
from plugins.endfield.account.store import EndfieldStore, RoleCandidate
from plugins.endfield.catalog.commands import parse_command
from plugins.endfield.gacha.service import EndfieldGachaService

NOW = 1_800_000_000
HOUR = 3600


@pytest.fixture
def accounts(tmp_path):
    store = EndfieldStore(tmp_path / "roles.db")
    cipher = CredentialCipher(bytes(32))
    role, = store.bind_roles("user", "sample", [RoleCandidate("a", "10001", "1", "主账号", "China")], cipher)
    try:
        yield store, cipher, role
    finally:
        store.close()


def entry(kind, seq, stamp=NOW):
    return CurrencyLogItem(kind, 1, "13", 50, 300, stamp, seq)


def test_first_archive_then_incremental_overlap_is_idempotent_and_not_gacha(accounts):
    store, cipher, role = accounts
    client = AsyncMock(spec=EndfieldOfficialClient)
    calls = []

    async def fetch(token, target, *, currency_types, start_ts, **filters):
        kind, = currency_types
        calls.append((kind, start_ts))
        return {kind: (entry(kind, 1),)}

    client.currency_logs.side_effect = fetch
    asyncio.run(archive_due(store, client, cipher, now=NOW))
    assert calls == [(1, None), (2, None), (3, None)]
    # 手动刷新过的币种单独推迟到期，不重复拉取。
    store.record_currency_sync(role, 2, started_at=NOW + 6 * HOUR, items=(entry(2, 2),))
    calls.clear()
    asyncio.run(archive_due(store, client, cipher, now=NOW + 72 * HOUR - 1))
    assert not calls
    asyncio.run(archive_due(store, client, cipher, now=NOW + 72 * HOUR))
    assert {kind for kind, _ in calls} == {1, 3}
    assert all(0 < start <= NOW for _, start in calls)
    assert {kind: len(rows) for kind, rows in store.list_currency_logs(role, (1, 2, 3)).items()} == {1: 1, 2: 2, 3: 1}
    report = EndfieldGachaService(store, client, cipher).analysis(role)
    assert not report.complete and report.last_sync_at == 0 and not report.errors


def test_failed_stream_keeps_success_and_retries_silently_with_capped_backoff(accounts):
    store, cipher, role = accounts
    client = AsyncMock(spec=EndfieldOfficialClient)
    store.record_currency_sync(role, 2, started_at=NOW - 80 * HOUR, items=(entry(2, 12),))

    async def fetch(token, target, *, currency_types, **filters):
        kind, = currency_types
        if kind == 2:
            raise EndfieldAPIError("查询资源流水", "429", "上游错误正文")
        return {kind: ()}

    client.currency_logs.side_effect = fetch
    when = NOW
    for delay in (6, 12, 24, 48, 96, 168, 168):
        asyncio.run(archive_due(store, client, cipher, now=when))
        failed = store.get_sync_state(role, "currency:2")
        assert failed.last_sync_at == NOW - 80 * HOUR and failed.newest_seq_id == "12"
        assert failed.last_error and "上游错误正文" not in failed.last_error
        assert store.get_sync_state(role, "currency:3").last_sync_at == 0
        assert not EndfieldGachaService(store, client, cipher).analysis(role).errors
        when += delay * HOUR
        client.currency_logs.reset_mock()
        asyncio.run(archive_due(store, client, cipher, now=when - 1))
        assert all(call.kwargs["currency_types"] == (1,) for call in client.currency_logs.await_args_list)
    client.currency_logs.side_effect = None
    client.currency_logs.return_value = {1: (), 2: (entry(2, 13),), 3: ()}
    asyncio.run(archive_due(store, client, cipher, now=when))
    recovered = store.get_sync_state(role, "currency:2")
    assert recovered.last_sync_at == when and not recovered.last_error and recovered.newest_seq_id == "13"
    assert store.get_sync_state(role, "currency:3").last_sync_at == when


def test_archive_skips_incompatible_credentials_and_continues_after_a_role_fails(accounts):
    store, cipher, role = accounts
    store.bind_roles("other", "sample-other", [RoleCandidate("b", "20002", "1", "国服", "China")], cipher)
    store.bind_roles("asia", "sample-asia", [RoleCandidate("c", "30003", "2", "亚服", "Asia")], cipher)
    store.bind_roles("global", encode_account_credential("sample-global", ACCOUNT_PROVIDER_SKPORT),
                     [RoleCandidate("d", "40004", "1", "海外", "")], cipher)
    seen = []
    client = AsyncMock(spec=EndfieldOfficialClient)

    async def fetch(token, target, *, currency_types, **filters):
        seen.append(target.role_id)
        if target.role_id == "20002":
            raise TimeoutError
        return {currency_types[0]: ()}

    client.currency_logs.side_effect = fetch
    with patch("plugins.endfield.account.currency.archive.asyncio.sleep", new_callable=AsyncMock) as pause:
        asyncio.run(archive_due(store, client, cipher, now=NOW))
    assert seen == ["20002", "10001", "10001", "10001"]
    pause.assert_awaited_once()
    assert 1.5 <= pause.await_args.args[0] <= 3
    assert store.get_sync_state(role, "currency:2").last_sync_at == NOW


def test_archive_isolates_equal_role_and_transaction_ids_across_servers(accounts):
    store, cipher, mainland = accounts
    credential = encode_account_credential("sample-global", ACCOUNT_PROVIDER_SKPORT)
    roles = store.bind_roles("user", credential, [
        RoleCandidate("shared", mainland.role_id, "2", "同名", "Asia"),
        RoleCandidate("shared", mainland.role_id, "3", "同名", "Americas / Europe"),
    ], cipher)
    client = AsyncMock(spec=EndfieldOfficialClient)
    amounts = {"1": 10, "2": 20, "3": 30}

    async def fetch(token, target, *, currency_types, **filters):
        assert token == ("sample" if target.server_id == "1" else credential)
        kind, = currency_types
        return {kind: (CurrencyLogItem(kind, 1, "13", amounts[target.server_id], 100, NOW, 1),)}

    client.currency_logs.side_effect = fetch
    with patch("plugins.endfield.account.currency.archive.asyncio.sleep", new_callable=AsyncMock):
        asyncio.run(archive_due(store, client, cipher, now=NOW))
    for role in (mainland, *roles):
        logs = store.list_currency_logs(role, (1, 2, 3))
        for kind in (1, 2, 3):
            assert [item.change_num for item in logs[kind]] == [amounts[role.server_id]]
            assert store.get_sync_state(role, f"currency:{kind}").last_sync_at == NOW


def test_version_currency_command_keeps_role_and_filters_and_clips_to_available_dates():
    command = parse_command("资源流水 1.7")
    assert command.currency_version == "1.7" and not command.account_selector
    command = parse_command("流水 2 1.6 --类型 获取 --资源 嵌晶玉")
    assert (command.account_selector, command.currency_version, command.currency_types, command.change_type) == (
        "2", "1.6", (2,), 1,
    )
    for extra in ("1.6", "昨天", "-a", "--天数 8", "--开始 2026-11-30"):
        assert parse_command("流水 1.7 " + extra).error
    start, next_start, today = date(2026, 10, 15), date(2026, 11, 25), date(2026, 12, 29)
    first = version_dates(start, next_start, today=today)
    second = version_dates(next_start, date(2027, 1, 7), today=today)
    assert first == (start, date(2026, 11, 24)) and second == (next_start, today)
    assert date_bounds(*first)[1] + 1 == date_bounds(*second)[0]
    # 同步维护在欧美服是前一天。相邻版本各自覆盖连续的当地自然日。
    west = server_timezone("3")
    first = version_dates(start, next_start, today=today, tz=west)
    second = version_dates(next_start, date(2027, 1, 7), today=today, tz=west)
    assert first[1] == date(2026, 11, 23) and second == (date(2026, 11, 24), today)
    assert date_bounds(*first, tz=west)[1] + 1 == date_bounds(*second, tz=west)[0]
