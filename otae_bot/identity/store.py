"""Account links and short-lived, single-use confirmation codes."""

from __future__ import annotations

import hashlib
import secrets
import sqlite3
import threading
import time
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import NamedTuple

from .registry import IdentityRegistry, registry
from .transaction import merge_transaction

CODE_ALPHABET = "23456789ABCDEFGHJKMNPQRSTUVWXYZ"
CODE_TTL = 300
MAX_FAILURES = 5
COOLDOWN = 300


class IdentityKey(NamedTuple):
    platform: str
    scope_id: str
    external_id: str


@dataclass(frozen=True)
class Link:
    key: IdentityKey
    label: str
    created_at: int = 0


@dataclass(frozen=True)
class Identity:
    primary: Link
    aliases: tuple[Link, ...]
    summaries: tuple[str, ...]

    @property
    def canonical_id(self) -> str:
        return self.primary.key.external_id


@dataclass(frozen=True)
class LinkPlan:
    code_hash: str
    applicant: Link
    source: Identity
    target: Identity
    expires_at: int
    participants: tuple[str, ...]


class LinkError(ValueError):
    """A user-facing reason to stop an account-link operation."""


_INVALID = "关联口令无效或已过期，请在另一端重新生成。"
_LOCKED = "口令连续输错 5 次，请 5 分钟后再试。"
_STALE = "关联信息已变化，请重新生成口令并确认。"


class IdentityStore:
    def __init__(self, path: str | Path = "data/identity/identity.sqlite3", *,
                 participants: IdentityRegistry = registry, clock=time.time):
        self.path = Path(path)
        self.registry = participants
        self.clock = clock
        self._lock = threading.RLock()
        self._db: sqlite3.Connection | None = None
        self._cache: dict[IdentityKey, str] = {}

    def _connection(self) -> sqlite3.Connection:
        if self._db is not None:
            return self._db
        self.path.parent.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(self.path, check_same_thread=False)
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("PRAGMA synchronous=NORMAL")
        db.execute("PRAGMA busy_timeout=5000")
        db.execute("PRAGMA temp_store=MEMORY")
        db.executescript("""
            CREATE TABLE IF NOT EXISTS identity_links(
                platform TEXT NOT NULL, scope_id TEXT NOT NULL, external_id TEXT NOT NULL,
                canonical_id TEXT NOT NULL, label TEXT NOT NULL, created_at INTEGER NOT NULL,
                PRIMARY KEY(platform, scope_id, external_id)
            );
            CREATE INDEX IF NOT EXISTS idx_identity_canonical ON identity_links(canonical_id);
            CREATE TABLE IF NOT EXISTS link_codes(
                code_hash TEXT PRIMARY KEY, platform TEXT NOT NULL, scope_id TEXT NOT NULL,
                external_id TEXT NOT NULL, canonical_id TEXT NOT NULL, label TEXT NOT NULL,
                created_at INTEGER NOT NULL, expires_at INTEGER NOT NULL,
                UNIQUE(platform, scope_id, external_id)
            );
            CREATE TABLE IF NOT EXISTS link_attempts(
                platform TEXT NOT NULL, scope_id TEXT NOT NULL, external_id TEXT NOT NULL,
                failures INTEGER NOT NULL, locked_until INTEGER NOT NULL,
                PRIMARY KEY(platform, scope_id, external_id)
            );
        """)
        self._db = db
        return db

    def close(self) -> None:
        with self._lock:
            self._cache = {}
            if self._db is not None:
                self._db.close()
                self._db = None

    def resolve_cached(self, key: IdentityKey) -> str | None:
        return self._cache.get(key)

    def _cache_put(self, key: IdentityKey, canonical: str) -> None:
        if len(self._cache) >= 16_384:
            self._cache = {key: canonical}
        else:
            self._cache[key] = canonical

    @staticmethod
    def _lookup(db: sqlite3.Connection, key: IdentityKey) -> str:
        row = db.execute(
            "SELECT canonical_id FROM identity_links WHERE platform=? AND scope_id=? AND external_id=?", key
        ).fetchone()
        return row[0] if row else key.external_id

    def resolve(self, key: IdentityKey) -> str:
        cached = self._cache.get(key)
        if cached is not None:
            return cached
        with self._lock:
            cached = self._cache.get(key)
            if cached is not None:
                return cached
            canonical = self._lookup(self._connection(), key)
            self._cache_put(key, canonical)
            return canonical

    def resolve_many(self, platform: str, scope_id: str, users: Iterable[str]) -> set[str]:
        ids = list(dict.fromkeys(users))
        result: set[str] = set()
        missing: list[str] = []
        cache = self._cache
        for uid in ids:
            cached = cache.get(IdentityKey(platform, scope_id, uid))
            if cached is not None:
                result.add(cached)
            else:
                missing.append(uid)
        if not missing:
            return result
        with self._lock:
            db = self._connection()
            for start in range(0, len(missing), 500):
                batch = missing[start:start + 500]
                placeholders = ",".join("?" for _ in batch)
                mapped = dict(db.execute(
                    f"SELECT external_id, canonical_id FROM identity_links WHERE platform=? "
                    f"AND scope_id=? AND external_id IN ({placeholders})", (platform, scope_id, *batch)
                ))
                for uid in batch:
                    canonical = mapped.get(uid, uid)
                    self._cache_put(IdentityKey(platform, scope_id, uid), canonical)
                    result.add(canonical)
        return result

    def _identity(self, db: sqlite3.Connection, current: Link) -> Identity:
        canonical = self._lookup(db, current.key)
        rows = db.execute(
            "SELECT platform,scope_id,external_id,label,created_at FROM identity_links "
            "WHERE canonical_id=? ORDER BY created_at,rowid", (canonical,)
        )
        links = [Link(IdentityKey(*row[:3]), row[3], row[4]) for row in rows]
        if links and all(item.key != current.key for item in links):
            raise LinkError("当前账号标识与已有主账号冲突，请联系管理员核对。")
        primary = next((item for item in links if item.key.external_id == canonical), current)
        aliases = tuple(item for item in links if item.key != primary.key)
        summaries = tuple(
            f"{item.label} {summary}" for item in self.registry.participants()
            if (summary := item.summarize(canonical))
        )
        return Identity(primary, aliases, summaries)

    def status(self, current: Link) -> Identity:
        with self._lock:
            return self._identity(self._connection(), current)

    def generate(self, current: Link) -> str:
        with self._lock, self._connection() as db:
            db.execute("BEGIN IMMEDIATE")
            now = int(self.clock())
            db.execute("DELETE FROM link_codes WHERE expires_at<=?", (now,))
            db.execute("DELETE FROM link_codes WHERE platform=? AND scope_id=? AND external_id=?", current.key)
            canonical = self._lookup(db, current.key)
            while True:
                code = "".join(secrets.choice(CODE_ALPHABET) for _ in range(8))
                digest = hashlib.sha256(code.encode()).hexdigest()
                inserted = db.execute(
                    "INSERT OR IGNORE INTO link_codes VALUES(?,?,?,?,?,?,?,?)",
                    (digest, *current.key, canonical, current.label, now, now + CODE_TTL),
                )
                if inserted.rowcount:
                    return code

    def _plan(self, db: sqlite3.Connection, applicant: Link, digest: str, now: int) -> LinkPlan | None:
        row = db.execute(
            "SELECT platform,scope_id,external_id,canonical_id,label,expires_at FROM link_codes "
            "WHERE code_hash=? AND expires_at>?", (digest, now)
        ).fetchone()
        if not row:
            return None
        issuer = Link(IdentityKey(*row[:3]), row[4])
        if self._lookup(db, issuer.key) != row[3]:
            raise LinkError(_STALE)
        if self._lookup(db, applicant.key) == row[3]:
            raise LinkError("这两个账号已经属于同一主账号。")
        target = self._identity(db, issuer)
        source = self._identity(db, applicant)
        if (bool(source.aliases), bool(source.summaries)) > (bool(target.aliases), bool(target.summaries)):
            target, source = source, target
        names = tuple(item.name for item in self.registry.participants())
        return LinkPlan(digest, applicant, source, target, row[5], names)

    def preview(self, applicant: Link, code: str) -> LinkPlan:
        digest = hashlib.sha256(code.strip().upper().encode()).hexdigest()
        with self._lock, self._connection() as db:
            db.execute("BEGIN IMMEDIATE")
            now = int(self.clock())
            row = db.execute(
                "SELECT failures,locked_until FROM link_attempts WHERE platform=? AND scope_id=? AND external_id=?",
                applicant.key,
            ).fetchone()
            if row and row[1] > now:
                raise LinkError(_LOCKED)
            failures = row[0] if row and not row[1] else 0
            plan = self._plan(db, applicant, digest, now)
            if plan is not None:
                db.execute("DELETE FROM link_attempts WHERE platform=? AND scope_id=? AND external_id=?", applicant.key)
                return plan
            failures += 1
            locked_until = now + COOLDOWN if failures >= MAX_FAILURES else 0
            db.execute("INSERT OR REPLACE INTO link_attempts VALUES(?,?,?,?,?)",
                       (*applicant.key, failures, locked_until))
        # Commit the failed attempt before reporting it to the caller.
        raise LinkError(_LOCKED if locked_until else _INVALID)

    def confirm(self, plan: LinkPlan) -> None:
        with self._lock:
            db = self._connection()
            with merge_transaction(db):
                now = int(self.clock())
                current = self._plan(db, plan.applicant, plan.code_hash, now)
                if current is None:
                    raise LinkError(_INVALID)
                if current != plan:
                    raise LinkError(_STALE)
                source, target = plan.source.canonical_id, plan.target.canonical_id
                for participant in self.registry.participants():
                    participant.merge(source, target)
                db.execute("UPDATE identity_links SET canonical_id=? WHERE canonical_id=?", (target, source))
                for primary in (plan.target.primary, plan.source.primary):
                    db.execute(
                        "INSERT OR IGNORE INTO identity_links VALUES(?,?,?,?,?,?)",
                        (*primary.key, target, primary.label, now),
                    )
                db.execute("DELETE FROM link_codes WHERE canonical_id IN (?,?)", (source, target))
            self._cache = {}

    def unlink(self, current: Link, number: int | None = None) -> Link:
        with self._lock, self._connection() as db:
            db.execute("BEGIN IMMEDIATE")
            identity = self._identity(db, current)
            if not identity.aliases:
                raise LinkError("当前账号尚未关联其他账号。")
            if current.key == identity.primary.key:
                if number is None or not 1 <= number <= len(identity.aliases):
                    raise LinkError("请按「/账号关联 状态」中的编号选择要解除的账号。")
                removed = identity.aliases[number - 1]
            else:
                if number is not None:
                    raise LinkError("当前为副账号，发送「/账号关联 解除」即可解除本账号的关联。")
                removed = current
            db.execute("DELETE FROM identity_links WHERE platform=? AND scope_id=? AND external_id=?", removed.key)
            if len(identity.aliases) == 1:
                db.execute("DELETE FROM identity_links WHERE canonical_id=?", (identity.canonical_id,))
            db.execute("DELETE FROM link_codes WHERE canonical_id=?", (identity.canonical_id,))
            self._cache = {}
            return removed
