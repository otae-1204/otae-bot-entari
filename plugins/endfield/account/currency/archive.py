"""国服资源流水定期增量归档。每种货币独立记录成功时间，失败不推进水位。"""
from __future__ import annotations

import asyncio
import random
import time

from loguru import logger

from ..client import (
    ACCOUNT_PROVIDER_SKPORT,
    CURRENCY_TYPES,
    EndfieldAPIError,
    EndfieldOfficialClient,
    decode_account_credential,
    is_asia_role,
)
from ..crypto import CredentialCipher
from ..i18n import server_label
from ..store import EndfieldRole, EndfieldStore, SyncState

ARCHIVE_INTERVAL = 72 * 3600
INITIAL_BACKOFF = 6 * 3600
MAX_BACKOFF = 7 * 86400
# 上游入账可能晚于交易时间，重读最后一天，重复流水按 seqId 合并。
OVERLAP = 86400


def retry_state(state: SyncState) -> tuple[int, int]:
    """流水按时间增量拉取，空闲的分页游标保存连续失败次数和下次尝试时间。"""
    if state.last_error:
        count, _, retry_at = state.page_cursor.partition(":")
        if count.isdecimal() and retry_at.isdecimal():
            return int(count), int(retry_at)
    return 0, 0


def due_streams(store: EndfieldStore, role: EndfieldRole, now: int) -> dict[int, SyncState]:
    due = {}
    for kind in CURRENCY_TYPES:
        state = store.get_sync_state(role, f"currency:{kind}")
        if state.last_sync_at and now - state.last_sync_at < ARCHIVE_INTERVAL:
            continue
        if now >= retry_state(state)[1]:
            due[kind] = state
    return due


def _failure(store: EndfieldStore, role: EndfieldRole, pending: dict[int, SyncState],
             now: int, exc: Exception) -> None:
    # 不记录上游返回的正文、凭据或用户标识。
    minimum = int(exc.retry_after_seconds) if isinstance(exc, EndfieldAPIError) else 0
    for kind, state in pending.items():
        failures = retry_state(state)[0] + 1
        backoff = INITIAL_BACKOFF * 2 ** min(failures - 1, 5)
        retry_at = now + min(MAX_BACKOFF, max(backoff, minimum))
        store.record_currency_sync(
            role, kind, started_at=now, error=type(exc).__name__, retry=f"{failures}:{retry_at}",
        )


async def archive_due(store: EndfieldStore, client: EndfieldOfficialClient, cipher: CredentialCipher,
                      *, now: int | None = None) -> None:
    roles = await asyncio.to_thread(store.list_all_roles)
    seen = set()
    requested = False
    for role in roles:
        identity = role.role_id, role.server_id
        if identity in seen or is_asia_role(role) or server_label(role.server_name or role.server_id) == "亚服":
            continue
        timestamp = int(time.time()) if now is None else now
        pending = await asyncio.to_thread(due_streams, store, role, timestamp)
        if not pending:
            continue
        try:
            token = await asyncio.to_thread(store.decrypt_token, role, cipher)
            if decode_account_credential(token)[0] == ACCOUNT_PROVIDER_SKPORT:
                continue
            seen.add(identity)
            if requested:
                await asyncio.sleep(random.uniform(1.5, 3.0))
            requested = True
            for kind, state in tuple(pending.items()):
                start = max(0, state.last_sync_at - OVERLAP) if state.last_sync_at else None
                result = await client.currency_logs(
                    token, role, currency_types=(kind,), start_ts=start, end_ts=None, change_type=0,
                )
                await asyncio.to_thread(
                    store.record_currency_sync, role, kind, started_at=timestamp, items=tuple(result[kind]),
                )
                del pending[kind]
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - 未成功的币种稍后重试，继续处理其他角色。
            await asyncio.to_thread(_failure, store, role, pending, timestamp, exc)
            logger.warning("[endfield] 流水归档延后重试，币种数 {}，错误类型 {}", len(pending), type(exc).__name__)
