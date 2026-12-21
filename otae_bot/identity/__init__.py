"""Scoped personal identities. Permissions always use the original event sender."""

from __future__ import annotations

import asyncio
from collections.abc import Iterable

from otae_bot.accounts.runtime import account_key, account_profile

from .registry import IdentityParticipant, registry
from .store import IdentityKey, IdentityStore, Link

store = IdentityStore()


def identity_key(account, user_id: str) -> IdentityKey:
    platform, self_id = account_key(account)
    scope_id = self_id if account_profile(account).user_id_scope == "account" else ""
    return IdentityKey(platform, scope_id, str(user_id))


def current_link(account, user_id: str) -> Link:
    key = identity_key(account, user_id)
    return Link(key, account_profile(account).name or key.platform)


def _cached_identity(key: IdentityKey) -> str | None:
    return store.resolve_cached(key)


def _cached_identities(platform: str, scope_id: str, ids: list[str]) -> set[str] | None:
    result: set[str] = set()
    for uid in ids:
        cached = store.resolve_cached(IdentityKey(platform, scope_id, uid))
        if cached is None:
            return None
        result.add(cached)
    return result


async def resolve_user_id(account, user_id: str) -> str:
    key = identity_key(account, user_id)
    cached = _cached_identity(key)
    if cached is not None:
        return cached
    return await asyncio.to_thread(store.resolve, key)


async def resolve_user_ids(account, user_ids: Iterable[str]) -> set[str]:
    platform, scope_id, _ = identity_key(account, "")
    ids = list(dict.fromkeys(user_ids))
    cached = _cached_identities(platform, scope_id, ids)
    if cached is not None:
        return cached
    return await asyncio.to_thread(store.resolve_many, platform, scope_id, ids)


async def close_identity() -> None:
    await asyncio.to_thread(store.close)


__all__ = [
    "IdentityKey", "IdentityParticipant", "IdentityStore", "Link", "close_identity",
    "current_link", "identity_key", "registry", "resolve_user_id", "resolve_user_ids",
]
