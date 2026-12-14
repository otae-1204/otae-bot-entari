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


async def resolve_user_id(account, user_id: str) -> str:
    return await asyncio.to_thread(store.resolve, identity_key(account, user_id))


async def resolve_user_ids(account, user_ids: Iterable[str]) -> set[str]:
    platform, scope_id, _ = identity_key(account, "")
    return await asyncio.to_thread(store.resolve_many, platform, scope_id, user_ids)


async def close_identity() -> None:
    await asyncio.to_thread(store.close)


__all__ = [
    "IdentityKey", "IdentityParticipant", "IdentityStore", "Link", "close_identity",
    "current_link", "identity_key", "registry", "resolve_user_id", "resolve_user_ids",
]
