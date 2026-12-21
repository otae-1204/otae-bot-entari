"""Group participants observed in incoming messages, independent of command matching."""

from __future__ import annotations

import asyncio
import sqlite3
import threading
from pathlib import Path

from arclet.entari import Account, MessageCreatedEvent
from loguru import logger

from otae_bot.accounts.runtime import account_id, get_bots
from otae_bot.command_usage import usage_recorder
from otae_bot.config.settings import core_settings
from otae_bot.identity import identity_key, resolve_user_ids
from otae_bot.messaging.inbound import event_user_id, get_group_id


_MAX_SEEN_CACHE = 65_536


class SeenMemberStore:
    def __init__(self, path: Path = Path("data/groups/seen_members.sqlite3")):
        self.path = path
        self._lock = threading.Lock()
        self._db: sqlite3.Connection | None = None
        self._seen: set[tuple[str, str, str, str]] = set()

    def _connection(self) -> sqlite3.Connection:
        if self._db is None:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            db = sqlite3.connect(self.path, check_same_thread=False)
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("PRAGMA synchronous=NORMAL")
            db.execute("PRAGMA busy_timeout=5000")
            db.execute("PRAGMA temp_store=MEMORY")
            db.execute("""
                CREATE TABLE IF NOT EXISTS seen_members(
                    platform TEXT NOT NULL, scope_id TEXT NOT NULL,
                    group_id TEXT NOT NULL, user_id TEXT NOT NULL,
                    PRIMARY KEY(platform, scope_id, group_id, user_id)
                ) WITHOUT ROWID
            """)
            self._db = db
        return self._db

    def has_recorded(self, platform: str, scope_id: str, group_id: str, user_id: str) -> bool:
        return (platform, scope_id, group_id, user_id) in self._seen

    def record(self, platform: str, scope_id: str, group_id: str, user_id: str) -> None:
        entry = (platform, scope_id, group_id, user_id)
        if entry in self._seen:
            return
        with self._lock:
            if entry in self._seen:
                return
            with self._connection() as db:
                db.execute("INSERT OR IGNORE INTO seen_members VALUES(?,?,?,?)", entry)
            if len(self._seen) >= _MAX_SEEN_CACHE:
                self._seen = {entry}
            else:
                self._seen.add(entry)

    def members(self, platform: str, scope_id: str, group_id: str) -> set[str]:
        with self._lock:
            rows = self._connection().execute(
                "SELECT user_id FROM seen_members WHERE platform=? AND scope_id=? AND group_id=?",
                (platform, scope_id, group_id),
            )
            return {row[0] for row in rows}

    def close(self) -> None:
        with self._lock:
            self._seen = set()
            if self._db is not None:
                self._db.close()
                self._db = None


seen_members = SeenMemberStore()


async def record_group_member(account: Account, event: MessageCreatedEvent) -> None:
    group_id = get_group_id(event)
    user_id = event_user_id(event)
    if not group_id or not user_id or user_id == account_id(account):
        return
    key = identity_key(account, user_id)
    if seen_members.has_recorded(key.platform, key.scope_id, group_id, user_id):
        return
    try:
        await asyncio.to_thread(seen_members.record, key.platform, key.scope_id, group_id, user_id)
    except (sqlite3.Error, OSError) as exc:
        logger.warning("[groups] member recording failed: {}", type(exc).__name__)


def _legacy_scope_is_unique(platform: str, scope_id: str) -> bool:
    # Old calls identify only the platform and group. Never attribute them to
    # several independent accounts on the same platform.
    scopes = {scope_id}
    for account in get_bots():
        key = identity_key(account, "")
        if key.platform == platform:
            scopes.add(key.scope_id)
    for profile in core_settings().accounts:
        prefix, separator, bot_id = profile.id.partition(":")
        if separator and prefix != platform:
            continue
        scopes.add((bot_id if separator else profile.id) if profile.user_id_scope == "account" else "")
    return len(scopes) == 1


async def seen_group_member_ids(account: Account, group_id: str) -> set[str]:
    if not group_id:
        return set()
    platform, scope_id, _ = identity_key(account, "")
    members, history = await asyncio.gather(
        asyncio.to_thread(seen_members.members, platform, scope_id, group_id),
        asyncio.to_thread(usage_recorder.store.group_member_ids, platform, scope_id, group_id,
                          include_legacy=_legacy_scope_is_unique(platform, scope_id)),
    )
    members.update(history)
    members.discard(account_id(account))
    return await resolve_user_ids(account, members)


async def close_seen_members() -> None:
    # Every write commits on the worker thread before its event handler finishes.
    await asyncio.to_thread(seen_members.close)
