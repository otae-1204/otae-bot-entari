"""SQLite persistence for Tibo posts, reset events, source health, and subscriptions."""

from __future__ import annotations

import json
import sqlite3
import statistics
import threading
from datetime import datetime, timedelta, timezone
from functools import wraps
from pathlib import Path
from typing import Any, Callable, Iterable, TypeVar
from zoneinfo import ZoneInfo

from .models import (
    COMPLETED_EVENT_KINDS,
    EVENT_CONFIRMED,
    EVENT_OBSERVED,
    RELEVANCE_RANK,
    SENSITIVITY_ALL,
    SOURCE_CODEX_RESET,
    SOURCE_CODEXRADAR,
    ResetEvent,
    SourceState,
    TiboPost,
    TiboSubscription,
    iso_or_empty,
    normalize_sensitivity,
    parse_datetime,
)


DATA_DIR = Path("data") / "tibo_radar"
DB_PATH = DATA_DIR / "tibo_radar.db"

_EVENT_TIME_EXPR = "COALESCE(NULLIF(effective_at,''),NULLIF(announced_at,''),NULLIF(first_seen_at,''))"
_POST_DISPLAY_TIME_EXPR = "COALESCE(NULLIF(source_time,''),NULLIF(last_seen_at,''),NULLIF(first_seen_at,''))"
_POST_CURSOR_TIME_EXPR = "COALESCE(NULLIF(first_seen_at,''),NULLIF(last_seen_at,''),NULLIF(source_time,''))"


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _ts(value: datetime | None) -> str:
    return iso_or_empty(value)


def _dt(value: object) -> datetime | None:
    return parse_datetime(value)


def _json(value: Any) -> str:
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    if isinstance(value, Iterable) and not isinstance(value, (str, bytes)):
        return json.dumps(list(value), ensure_ascii=False, separators=(",", ":"))
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _tuple(value: object) -> tuple[str, ...]:
    if not value:
        return ()
    try:
        loaded = json.loads(str(value))
    except (TypeError, ValueError):
        return ()
    return tuple(str(item) for item in loaded if item)


def _union(left: Iterable[str], right: Iterable[str]) -> tuple[str, ...]:
    return tuple(dict.fromkeys([*(str(item) for item in left if item), *(str(item) for item in right if item)]))


def _timezone(name: str):
    """Use stdlib zoneinfo, with the project's existing pytz fallback."""

    try:
        return ZoneInfo(name)
    except Exception:
        try:
            import pytz

            return pytz.timezone(name)
        except Exception:
            return timezone.utc


_Method = TypeVar("_Method", bound=Callable[..., Any])


def _locked(method: _Method) -> _Method:
    """Serialise access to the shared connection; handlers call the store via asyncio.to_thread."""

    @wraps(method)
    def wrapper(self: "TiboStore", *args: Any, **kwargs: Any) -> Any:
        with self._lock:
            return method(self, *args, **kwargs)

    return wrapper  # type: ignore[return-value]


class TiboStore:
    def __init__(self, db_path: str | Path = DB_PATH):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self.conn = sqlite3.connect(self.db_path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute("PRAGMA synchronous=NORMAL")
        self.conn.execute("PRAGMA busy_timeout=5000")
        self.conn.execute("PRAGMA temp_store=MEMORY")
        self.init_schema()

    @_locked
    def close(self) -> None:
        connection = self.conn
        self.conn = None
        if connection is not None:
            connection.close()

    @_locked
    def init_schema(self) -> None:
        # A legacy database already has subscriptions and events, but no event cursor.
        initialize_marks = self.conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='tibo_subscription_event_marks'"
        ).fetchone() is None
        self.conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS tibo_posts (
                post_id TEXT PRIMARY KEY,
                text TEXT NOT NULL,
                url TEXT NOT NULL,
                source_time TEXT NOT NULL DEFAULT '',
                translation TEXT NOT NULL DEFAULT '',
                analysis TEXT NOT NULL DEFAULT '',
                relevance TEXT NOT NULL DEFAULT 'none',
                phrases TEXT NOT NULL DEFAULT '',
                page_updated_at TEXT NOT NULL DEFAULT '',
                content_fingerprint TEXT NOT NULL DEFAULT '',
                first_seen_at TEXT NOT NULL,
                last_seen_at TEXT NOT NULL,
                source_names TEXT NOT NULL DEFAULT '[]',
                updated_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_tibo_posts_time ON tibo_posts(source_time DESC);
            CREATE INDEX IF NOT EXISTS idx_tibo_posts_relevance ON tibo_posts(relevance, source_time DESC);

            CREATE TABLE IF NOT EXISTS tibo_events (
                event_id TEXT PRIMARY KEY,
                summary TEXT NOT NULL,
                localized_summary TEXT NOT NULL DEFAULT '',
                url TEXT NOT NULL,
                announced_at TEXT NOT NULL DEFAULT '',
                effective_at TEXT NOT NULL DEFAULT '',
                window_start TEXT NOT NULL DEFAULT '',
                window_end TEXT NOT NULL DEFAULT '',
                window_label TEXT NOT NULL DEFAULT '',
                window_timezone TEXT NOT NULL DEFAULT '',
                preview INTEGER NOT NULL DEFAULT 0,
                scope TEXT NOT NULL DEFAULT '',
                confidence TEXT NOT NULL DEFAULT '',
                source TEXT NOT NULL DEFAULT '',
                source_label TEXT NOT NULL DEFAULT '',
                reset_kind TEXT NOT NULL DEFAULT '',
                event_type TEXT NOT NULL DEFAULT '',
                event_group TEXT NOT NULL DEFAULT '',
                audience TEXT NOT NULL DEFAULT '[]',
                reason_tags TEXT NOT NULL DEFAULT '[]',
                announcement_state TEXT NOT NULL DEFAULT '',
                observation_result TEXT NOT NULL DEFAULT '',
                reset_verification_status TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL DEFAULT 'unconfirmed',
                content_fingerprint TEXT NOT NULL DEFAULT '',
                metadata TEXT NOT NULL DEFAULT '{}',
                first_seen_at TEXT NOT NULL,
                last_seen_at TEXT NOT NULL,
                source_names TEXT NOT NULL DEFAULT '[]',
                updated_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_tibo_events_time ON tibo_events(announced_at DESC);
            CREATE INDEX IF NOT EXISTS idx_tibo_events_status ON tibo_events(status, announced_at DESC);

            CREATE TABLE IF NOT EXISTS tibo_source_state (
                source_name TEXT PRIMARY KEY,
                last_success_at TEXT NOT NULL DEFAULT '',
                last_attempt_at TEXT NOT NULL DEFAULT '',
                upstream_updated_at TEXT NOT NULL DEFAULT '',
                fingerprint TEXT NOT NULL DEFAULT '',
                stale INTEGER NOT NULL DEFAULT 0,
                last_error TEXT NOT NULL DEFAULT '',
                consecutive_failures INTEGER NOT NULL DEFAULT 0,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS tibo_subscriptions (
                group_id TEXT PRIMARY KEY,
                channel_id TEXT NOT NULL DEFAULT '',
                enabled INTEGER NOT NULL DEFAULT 1,
                last_notified_at TEXT NOT NULL DEFAULT '',
                last_notified_post_id TEXT NOT NULL DEFAULT '',
                subscribed_at TEXT NOT NULL,
                baseline_pending INTEGER NOT NULL DEFAULT 0,
                updated_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_tibo_subscriptions_enabled
                ON tibo_subscriptions(enabled, group_id);

            BEGIN IMMEDIATE;
            CREATE TABLE IF NOT EXISTS tibo_subscription_event_marks (
                group_id TEXT NOT NULL,
                event_id TEXT NOT NULL,
                status TEXT NOT NULL,
                notified_at TEXT NOT NULL,
                PRIMARY KEY (group_id, event_id)
            );
            CREATE INDEX IF NOT EXISTS idx_tibo_sub_event_marks_group
                ON tibo_subscription_event_marks(group_id);

            CREATE TABLE IF NOT EXISTS tibo_radar_meta (
                key TEXT PRIMARY KEY,
                value_json TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            """
        )
        if initialize_marks:
            self.conn.execute(
                """
                INSERT OR IGNORE INTO tibo_subscription_event_marks(group_id,event_id,status,notified_at)
                SELECT s.group_id,e.event_id,e.status,?
                FROM tibo_subscriptions s CROSS JOIN tibo_events e
                WHERE s.enabled=1
                """,
                (_ts(_now()),),
            )
        post_columns = {
            str(row[1])
            for row in self.conn.execute("PRAGMA table_info(tibo_posts)").fetchall()
        }
        if "llm_analyzed_at" not in post_columns:
            self.conn.execute("ALTER TABLE tibo_posts ADD COLUMN llm_analyzed_at TEXT NOT NULL DEFAULT ''")

        subscription_columns = {
            str(row[1])
            for row in self.conn.execute("PRAGMA table_info(tibo_subscriptions)").fetchall()
        }
        for name, definition in {
            "baseline_pending": "INTEGER NOT NULL DEFAULT 0",
            "delivery_failures": "INTEGER NOT NULL DEFAULT 0",
            "retry_after": "TEXT NOT NULL DEFAULT ''",
            "last_delivery_error": "TEXT NOT NULL DEFAULT ''",
            "last_delivery_mode": "TEXT NOT NULL DEFAULT ''",
            "account_key": "TEXT NOT NULL DEFAULT ''",
            "sensitivity": f"TEXT NOT NULL DEFAULT '{SENSITIVITY_ALL}'",
        }.items():
            if name not in subscription_columns:
                self.conn.execute(f"ALTER TABLE tibo_subscriptions ADD COLUMN {name} {definition}")
        self.conn.commit()

    @_locked
    def upsert_post(self, post: TiboPost) -> bool:
        """Persist a post and return ``True`` only when it is first seen."""

        now = _now()
        existing = self.conn.execute("SELECT * FROM tibo_posts WHERE post_id = ?", (post.post_id,)).fetchone()
        if existing is None:
            first_seen = post.first_seen_at or post.last_seen_at or now
            values = self._post_values(post, first_seen, post.last_seen_at or now, post.source_names, now)
            self.conn.execute(
                """
                INSERT INTO tibo_posts(
                    post_id,text,url,source_time,translation,analysis,relevance,phrases,
                    page_updated_at,content_fingerprint,first_seen_at,last_seen_at,source_names,updated_at
                ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                """,
                values,
            )
            self.conn.commit()
            return True

        current_sources = _tuple(existing["source_names"])
        incoming_sources = _union(current_sources, post.source_names)
        from_codexradar = SOURCE_CODEXRADAR in post.source_names
        had_codexradar = SOURCE_CODEXRADAR in current_sources
        from_codex_reset = SOURCE_CODEX_RESET in post.source_names

        # Priority: codexradar (curated Chinese analysis) > codex-reset (API translation) > x-rss (raw fallback).
        prefer_rich = from_codexradar or (from_codex_reset and not had_codexradar)
        text = post.text if (prefer_rich and post.text) or not existing["text"] else str(existing["text"])
        url = post.url if (prefer_rich and post.url) or not existing["url"] else str(existing["url"])
        source_time = _ts(post.source_time) or str(existing["source_time"])
        translation = (
            post.translation
            if (prefer_rich and post.translation) or not existing["translation"]
            else str(existing["translation"])
        )
        analysis = (
            post.analysis
            if (from_codexradar and post.analysis) or not existing["analysis"]
            else str(existing["analysis"])
        )
        phrases = (
            post.phrases
            if (from_codexradar and post.phrases) or not existing["phrases"]
            else str(existing["phrases"])
        )
        existing_rel = str(existing["relevance"] or "none")
        had_llm = bool(str(existing["llm_analyzed_at"] or "").strip())
        if from_codexradar:
            relevance = post.relevance
        elif had_codexradar or had_llm:
            relevance = existing_rel
        elif RELEVANCE_RANK.get(post.relevance, 0) > RELEVANCE_RANK.get(existing_rel, 0):
            relevance = post.relevance
        else:
            relevance = existing_rel
        page_updated_at = _ts(post.page_updated_at) or str(existing["page_updated_at"])
        fingerprint = (
            post.content_fingerprint
            if (from_codexradar and post.content_fingerprint) or not existing["content_fingerprint"]
            else str(existing["content_fingerprint"])
        )
        last_seen = post.last_seen_at or now
        self.conn.execute(
            """
            UPDATE tibo_posts SET text=?,url=?,source_time=?,translation=?,analysis=?,relevance=?,phrases=?,
                page_updated_at=?,content_fingerprint=?,last_seen_at=?,source_names=?,updated_at=?
            WHERE post_id=?
            """,
            (
                text,
                url,
                source_time,
                translation,
                analysis,
                relevance,
                phrases,
                page_updated_at,
                fingerprint,
                _ts(last_seen),
                _json(incoming_sources),
                _ts(now),
                post.post_id,
            ),
        )
        self.conn.commit()
        return False

    @_locked
    def posts_needing_llm(self, *, limit: int = 6, max_age_days: int = 14) -> list[TiboPost]:
        """Return newest posts missing translation or analysis that have not been analyzed by LLM."""

        limit = max(1, min(int(limit), 30))
        cutoff = _ts(_now() - timedelta(days=max(1, int(max_age_days))))
        rows = self.conn.execute(
            f"""
            SELECT * FROM tibo_posts
            WHERE llm_analyzed_at = ''
              AND (translation = '' OR analysis = '')
              AND {_POST_DISPLAY_TIME_EXPR} >= ?
            ORDER BY {_POST_DISPLAY_TIME_EXPR} DESC, post_id DESC
            LIMIT ?
            """,
            (cutoff, limit),
        ).fetchall()
        return [self._post_from_row(row) for row in rows]

    @_locked
    def apply_llm_enrichment(
        self,
        post_id: str,
        *,
        translation: str = "",
        analysis: str = "",
        relevance: str = "",
        phrases: str = "",
    ) -> bool:
        """Persist LLM translation/analysis/relevance once per post without clobbering CodexRadar."""

        existing = self.conn.execute("SELECT * FROM tibo_posts WHERE post_id = ?", (str(post_id).strip(),)).fetchone()
        if existing is None:
            return False
        current_sources = _tuple(existing["source_names"])
        had_codexradar = SOURCE_CODEXRADAR in current_sources
        new_translation = str(existing["translation"] or "")
        if not new_translation and translation:
            new_translation = translation
        new_analysis = str(existing["analysis"] or "")
        if not new_analysis and analysis:
            new_analysis = analysis
        new_phrases = str(existing["phrases"] or "")
        if not new_phrases and phrases:
            new_phrases = phrases
        new_relevance = str(existing["relevance"] or "none")
        if not had_codexradar and relevance in RELEVANCE_RANK:
            new_relevance = relevance
        now_ts = _ts(_now())
        self.conn.execute(
            """
            UPDATE tibo_posts
            SET translation=?, analysis=?, relevance=?, phrases=?, llm_analyzed_at=?, updated_at=?
            WHERE post_id=?
            """,
            (new_translation, new_analysis, new_relevance, new_phrases, now_ts, now_ts, str(post_id).strip()),
        )
        self.conn.commit()
        return True

    @staticmethod
    def _post_values(
        post: TiboPost,
        first_seen: datetime,
        last_seen: datetime,
        source_names: Iterable[str],
        now: datetime,
    ) -> tuple:
        return (
            post.post_id,
            post.text,
            post.url,
            _ts(post.source_time),
            post.translation,
            post.analysis,
            post.relevance,
            post.phrases,
            _ts(post.page_updated_at),
            post.content_fingerprint,
            _ts(first_seen),
            _ts(last_seen),
            _json(source_names),
            _ts(now),
        )

    @_locked
    def upsert_event(self, event: ResetEvent) -> None:
        now = _now()
        existing = self.conn.execute("SELECT * FROM tibo_events WHERE event_id = ?", (event.event_id,)).fetchone()
        if existing is None:
            first_seen = event.first_seen_at or event.last_seen_at or now
            self.conn.execute(
                """
                INSERT INTO tibo_events(
                    event_id,summary,localized_summary,url,announced_at,effective_at,window_start,window_end,
                    window_label,window_timezone,preview,scope,confidence,source,source_label,reset_kind,
                    event_type,event_group,audience,reason_tags,announcement_state,observation_result,
                    reset_verification_status,status,content_fingerprint,metadata,first_seen_at,last_seen_at,
                    source_names,updated_at
                ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                """,
                self._event_values(event, first_seen, event.last_seen_at or now, event.source_names, now),
            )
        else:
            sources = _union(_tuple(existing["source_names"]), event.source_names)
            self.conn.execute(
                """
                UPDATE tibo_events SET summary=?,localized_summary=?,url=?,announced_at=?,effective_at=?,
                    window_start=?,window_end=?,window_label=?,window_timezone=?,preview=?,scope=?,confidence=?,
                    source=?,source_label=?,reset_kind=?,event_type=?,event_group=?,audience=?,reason_tags=?,
                    announcement_state=?,observation_result=?,reset_verification_status=?,status=?,
                    content_fingerprint=?,metadata=?,last_seen_at=?,source_names=?,updated_at=?
                WHERE event_id=?
                """,
                self._event_update_values(event, existing, sources, now),
            )
        self.conn.commit()

    @staticmethod
    def _event_values(
        event: ResetEvent,
        first_seen: datetime,
        last_seen: datetime,
        source_names: Iterable[str],
        now: datetime,
    ) -> tuple:
        return (
            event.event_id,
            event.summary,
            event.localized_summary,
            event.url,
            _ts(event.announced_at),
            _ts(event.effective_at),
            _ts(event.window_start),
            _ts(event.window_end),
            event.window_label,
            event.window_timezone,
            int(event.preview),
            event.scope,
            event.confidence,
            event.source,
            event.source_label,
            event.reset_kind,
            event.event_type,
            event.group,
            _json(event.audience),
            _json(event.reason_tags),
            event.announcement_state,
            event.observation_result,
            event.reset_verification_status,
            event.status,
            event.content_fingerprint,
            _json(dict(event.metadata)),
            _ts(first_seen),
            _ts(last_seen),
            _json(source_names),
            _ts(now),
        )

    @staticmethod
    def _event_update_values(
        event: ResetEvent,
        existing: sqlite3.Row,
        sources: Iterable[str],
        now: datetime,
    ) -> tuple:
        def prefer(incoming: str, key: str) -> str:
            return incoming or str(existing[key] or "")

        return (
            prefer(event.summary, "summary"),
            prefer(event.localized_summary, "localized_summary"),
            prefer(event.url, "url"),
            _ts(event.announced_at) or str(existing["announced_at"]),
            _ts(event.effective_at) or str(existing["effective_at"]),
            _ts(event.window_start) or str(existing["window_start"]),
            _ts(event.window_end) or str(existing["window_end"]),
            prefer(event.window_label, "window_label"),
            prefer(event.window_timezone, "window_timezone"),
            int(event.preview),
            prefer(event.scope, "scope"),
            prefer(event.confidence, "confidence"),
            prefer(event.source, "source"),
            prefer(event.source_label, "source_label"),
            prefer(event.reset_kind, "reset_kind"),
            prefer(event.event_type, "event_type"),
            prefer(event.group, "event_group"),
            _json(event.audience or _tuple(existing["audience"])),
            _json(event.reason_tags or _tuple(existing["reason_tags"])),
            prefer(event.announcement_state, "announcement_state"),
            prefer(event.observation_result, "observation_result"),
            prefer(event.reset_verification_status, "reset_verification_status"),
            event.status or str(existing["status"]),
            event.content_fingerprint or str(existing["content_fingerprint"]),
            _json(dict(event.metadata) if event.metadata else json.loads(str(existing["metadata"] or "{}"))),
            _ts(event.last_seen_at or now),
            _json(sources),
            _ts(now),
            event.event_id,
        )

    @_locked
    def upsert_source_state(self, state: SourceState) -> None:
        now = _now()
        existing = self.conn.execute(
            "SELECT * FROM tibo_source_state WHERE source_name = ?",
            (state.source_name,),
        ).fetchone()
        if existing is None:
            self.conn.execute(
                """
                INSERT INTO tibo_source_state(source_name,last_success_at,last_attempt_at,upstream_updated_at,
                    fingerprint,stale,last_error,consecutive_failures,updated_at) VALUES(?,?,?,?,?,?,?,?,?)
                """,
                (
                    state.source_name,
                    _ts(state.last_success_at),
                    _ts(state.last_attempt_at),
                    _ts(state.upstream_updated_at),
                    state.fingerprint,
                    int(state.stale),
                    state.last_error,
                    state.consecutive_failures,
                    _ts(now),
                ),
            )
        else:
            success = state.last_success_at is not None
            last_success = _ts(state.last_success_at) if success else str(existing["last_success_at"] or "")
            failures = 0 if success else int(existing["consecutive_failures"] or 0) + max(1, state.consecutive_failures)
            self.conn.execute(
                """
                UPDATE tibo_source_state SET last_success_at=?,last_attempt_at=?,upstream_updated_at=?,fingerprint=?,
                    stale=?,last_error=?,consecutive_failures=?,updated_at=? WHERE source_name=?
                """,
                (
                    last_success,
                    _ts(state.last_attempt_at) or str(existing["last_attempt_at"] or ""),
                    _ts(state.upstream_updated_at) or str(existing["upstream_updated_at"] or ""),
                    state.fingerprint or str(existing["fingerprint"] or ""),
                    int(state.stale),
                    state.last_error,
                    failures,
                    _ts(now),
                    state.source_name,
                ),
            )
        self.conn.commit()

    @_locked
    def set_meta(self, key: str, value: Any) -> None:
        self.conn.execute(
            """
            INSERT INTO tibo_radar_meta(key, value_json, updated_at) VALUES(?,?,?)
            ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json, updated_at=excluded.updated_at
            """,
            (str(key), _json(value), _ts(_now())),
        )
        self.conn.commit()

    @_locked
    def get_meta(self, key: str, default: Any = None) -> Any:
        row = self.conn.execute("SELECT value_json FROM tibo_radar_meta WHERE key = ?", (str(key),)).fetchone()
        if not row:
            return default
        try:
            return json.loads(str(row["value_json"]))
        except ValueError:
            return default

    @_locked
    def posts(
        self,
        *,
        relevant_only: bool = False,
        relevances: Iterable[str] | None = None,
        limit: int = 6,
    ) -> list[TiboPost]:
        limit = max(1, min(int(limit), 100))
        params: list[object] = []
        if relevances is not None:
            values = [str(v) for v in relevances if v]
            if not values:
                return []
            placeholders = ",".join("?" for _ in values)
            where = f"WHERE relevance IN ({placeholders})"
            params.extend(values)
        elif relevant_only:
            where = "WHERE relevance != 'none'"
        else:
            where = ""
        params.append(limit)
        rows = self.conn.execute(
            f"SELECT * FROM tibo_posts {where} ORDER BY {_POST_DISPLAY_TIME_EXPR} DESC, post_id DESC LIMIT ?",
            tuple(params),
        ).fetchall()
        return [self._post_from_row(row) for row in rows]

    @_locked
    def post_by_id(self, post_id: str) -> TiboPost | None:
        row = self.conn.execute("SELECT * FROM tibo_posts WHERE post_id = ?", (str(post_id).strip(),)).fetchone()
        return self._post_from_row(row) if row else None

    @_locked
    def posts_by_ids(self, post_ids: Iterable[str]) -> dict[str, TiboPost]:
        ids = [str(pid).strip() for pid in post_ids if str(pid or "").strip()]
        if not ids:
            return {}
        placeholders = ",".join("?" for _ in ids)
        rows = self.conn.execute(
            f"SELECT * FROM tibo_posts WHERE post_id IN ({placeholders})",
            tuple(ids),
        ).fetchall()
        return {str(row["post_id"]): self._post_from_row(row) for row in rows}

    @_locked
    def events_by_ids(self, event_ids: Iterable[str]) -> dict[str, ResetEvent]:
        ids = [str(eid).strip() for eid in event_ids if str(eid or "").strip()]
        if not ids:
            return {}
        placeholders = ",".join("?" for _ in ids)
        rows = self.conn.execute(
            f"SELECT * FROM tibo_events WHERE event_id IN ({placeholders})",
            tuple(ids),
        ).fetchall()
        return {str(row["event_id"]): self._event_from_row(row) for row in rows}

    @_locked
    def latest_post_cursor(self) -> tuple[str, str]:
        """Return the newest persisted post cursor, or now for an empty store."""

        row = self.conn.execute(
            f"SELECT post_id, {_POST_CURSOR_TIME_EXPR} AS cursor_at FROM tibo_posts "
            "ORDER BY cursor_at DESC, post_id DESC LIMIT 1"
        ).fetchone()
        if row and row["cursor_at"]:
            return str(row["cursor_at"]), str(row["post_id"])
        return _ts(_now()), ""

    @_locked
    def posts_after(
        self,
        cursor_at: str = "",
        cursor_post_id: str = "",
        *,
        limit: int = 100,
        relevances: Iterable[str] | None = None,
    ) -> list[TiboPost]:
        """Read posts strictly after a subscription cursor, oldest first."""

        limit = max(1, min(int(limit), 500))
        clauses: list[str] = []
        params: list[object] = []
        if cursor_at:
            clauses.append(f"({_POST_CURSOR_TIME_EXPR} > ? OR ({_POST_CURSOR_TIME_EXPR} = ? AND post_id > ?))")
            params.extend((cursor_at, cursor_at, cursor_post_id))
        if relevances is not None:
            values = [str(v) for v in relevances if v]
            if not values:
                return []
            placeholders = ",".join("?" for _ in values)
            clauses.append(f"relevance IN ({placeholders})")
            params.extend(values)
        where = "WHERE " + " AND ".join(clauses) if clauses else ""
        params.append(limit)
        rows = self.conn.execute(
            f"SELECT * FROM tibo_posts {where} ORDER BY {_POST_CURSOR_TIME_EXPR} ASC, post_id ASC LIMIT ?",
            tuple(params),
        ).fetchall()
        return [self._post_from_row(row) for row in rows]

    def _snapshot_event_marks_locked(self, group_id: str, now: datetime) -> None:
        rows = self.conn.execute("SELECT event_id, status FROM tibo_events").fetchall()
        if not rows:
            return
        stamp = _ts(now)
        self.conn.executemany(
            """
            INSERT INTO tibo_subscription_event_marks(group_id, event_id, status, notified_at)
            VALUES(?,?,?,?)
            ON CONFLICT(group_id, event_id) DO UPDATE SET
                status=excluded.status,
                notified_at=excluded.notified_at
            """,
            [(group_id, str(row["event_id"]), str(row["status"]), stamp) for row in rows],
        )

    @_locked
    def subscribe(
        self,
        group_id: str | int,
        channel_id: str | int = "",
        *,
        account_key: str = "",
        sensitivity: str | None = None,
    ) -> tuple[bool, TiboSubscription]:
        """Enable a group subscription and start at the current newest post/event baseline."""

        gid = str(group_id).strip()
        if not gid:
            raise ValueError("group_id is required")
        target = str(channel_id or gid).strip()
        now = _now()
        cursor_at, cursor_post_id = self.latest_post_cursor()
        has_events = bool(self.conn.execute("SELECT 1 FROM tibo_events LIMIT 1").fetchone())
        baseline_pending = not bool(cursor_post_id) and not has_events
        existing = self.conn.execute(
            "SELECT enabled, account_key, sensitivity FROM tibo_subscriptions WHERE group_id = ?",
            (gid,),
        ).fetchone()
        resolved_sensitivity = (
            normalize_sensitivity(sensitivity)
            if sensitivity is not None
            else (normalize_sensitivity(existing["sensitivity"]) if existing else SENSITIVITY_ALL)
        )
        if existing and existing["enabled"]:
            self.conn.execute(
                """
                UPDATE tibo_subscriptions
                SET channel_id=?, updated_at=?, account_key=COALESCE(NULLIF(?,''),account_key), sensitivity=?
                WHERE group_id=?
                """,
                (target, _ts(now), account_key, resolved_sensitivity, gid),
            )
            if account_key and account_key != existing["account_key"]:
                self.conn.execute(
                    "UPDATE tibo_subscriptions SET delivery_failures=0,retry_after='',last_delivery_error='' WHERE group_id=?",
                    (gid,),
                )
            self.conn.commit()
            subscription = self.subscription(gid)
            if subscription is None:  # pragma: no cover
                raise RuntimeError("failed to load Tibo subscription")
            return True, subscription

        self.conn.execute(
            """
            INSERT INTO tibo_subscriptions(
                group_id,channel_id,enabled,last_notified_at,last_notified_post_id,subscribed_at,
                baseline_pending,updated_at,account_key,sensitivity
            ) VALUES(?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(group_id) DO UPDATE SET
                channel_id=excluded.channel_id,
                enabled=1,
                last_notified_at=excluded.last_notified_at,
                last_notified_post_id=excluded.last_notified_post_id,
                subscribed_at=excluded.subscribed_at,
                baseline_pending=excluded.baseline_pending,
                delivery_failures=0,retry_after='',last_delivery_error='',last_delivery_mode='',
                account_key=excluded.account_key,
                sensitivity=excluded.sensitivity,
                updated_at=excluded.updated_at
            """,
            (
                gid,
                target,
                1,
                cursor_at,
                cursor_post_id,
                _ts(now),
                int(baseline_pending),
                _ts(now),
                account_key,
                resolved_sensitivity,
            ),
        )
        self._snapshot_event_marks_locked(gid, now)
        self.conn.commit()
        subscription = self.subscription(gid)
        if subscription is None:  # pragma: no cover
            raise RuntimeError("failed to persist Tibo subscription")
        return bool(existing and existing["enabled"]), subscription

    @_locked
    def set_subscription_sensitivity(self, group_id: str | int, sensitivity: str) -> TiboSubscription | None:
        gid = str(group_id).strip()
        if not gid:
            return None
        resolved = normalize_sensitivity(sensitivity)
        updated = self.conn.execute(
            "UPDATE tibo_subscriptions SET sensitivity=?, updated_at=? WHERE group_id=? AND enabled=1",
            (resolved, _ts(_now()), gid),
        )
        self.conn.commit()
        if updated.rowcount <= 0:
            return None
        return self.subscription(gid)

    @_locked
    def unsubscribe(self, group_id: str | int) -> bool:
        gid = str(group_id).strip()
        if not gid:
            return False
        updated = self.conn.execute(
            "UPDATE tibo_subscriptions SET enabled=0, updated_at=? WHERE group_id=? AND enabled=1",
            (_ts(_now()), gid),
        )
        self.conn.commit()
        return updated.rowcount > 0

    @_locked
    def subscription(self, group_id: str | int) -> TiboSubscription | None:
        row = self.conn.execute(
            "SELECT * FROM tibo_subscriptions WHERE group_id = ?",
            (str(group_id).strip(),),
        ).fetchone()
        return self._subscription_from_row(row) if row else None

    @_locked
    def subscriptions(self) -> list[TiboSubscription]:
        rows = self.conn.execute(
            "SELECT * FROM tibo_subscriptions WHERE enabled=1 ORDER BY group_id"
        ).fetchall()
        return [self._subscription_from_row(row) for row in rows]

    @_locked
    def mark_subscription_delivered(
        self,
        group_id: str | int,
        cursor_at: str,
        post_id: str,
        *,
        mode: str = "image",
        account_key: str = "",
        events: Iterable[ResetEvent] = (),
    ) -> None:
        gid = str(group_id).strip()
        now = _now()
        if cursor_at or post_id:
            self.conn.execute(
                """
                UPDATE tibo_subscriptions
                SET last_notified_at=?, last_notified_post_id=?, baseline_pending=0, updated_at=?,
                    delivery_failures=0,retry_after='',last_delivery_error='',last_delivery_mode=?,
                    account_key=COALESCE(NULLIF(account_key,''),?)
                WHERE group_id=? AND enabled=1
                    AND (last_notified_at < ? OR (last_notified_at = ? AND last_notified_post_id <= ?))
                """,
                (
                    str(cursor_at or ""),
                    str(post_id or ""),
                    _ts(now),
                    mode,
                    account_key,
                    gid,
                    str(cursor_at or ""),
                    str(cursor_at or ""),
                    str(post_id or ""),
                ),
            )
        else:
            self.conn.execute(
                """
                UPDATE tibo_subscriptions
                SET baseline_pending=0, updated_at=?,
                    delivery_failures=0,retry_after='',last_delivery_error='',last_delivery_mode=?,
                    account_key=COALESCE(NULLIF(account_key,''),?)
                WHERE group_id=? AND enabled=1
                """,
                (_ts(now), mode, account_key, gid),
            )
        event_rows = [(gid, event.event_id, event.status, _ts(now)) for event in events if event.event_id]
        if event_rows:
            self.conn.executemany(
                """
                INSERT INTO tibo_subscription_event_marks(group_id, event_id, status, notified_at)
                VALUES(?,?,?,?)
                ON CONFLICT(group_id, event_id) DO UPDATE SET
                    status=excluded.status,
                    notified_at=excluded.notified_at
                """,
                event_rows,
            )
        self.conn.commit()

    @_locked
    def pending_events_for_subscription(
        self,
        group_id: str | int,
        statuses: Iterable[str],
        *,
        since: datetime | None = None,
        limit: int = 20,
    ) -> list[ResetEvent]:
        """Return new or status-changed reset events eligible for a group, oldest first."""

        gid = str(group_id).strip()
        allowed = [str(s) for s in statuses if s]
        if not gid or not allowed:
            return []
        placeholders = ",".join("?" for _ in allowed)
        cutoff = _ts(since) if since is not None else ""
        params: list[object] = [gid, *allowed]
        cutoff_clause = ""
        if cutoff:
            cutoff_clause = f"AND (m.event_id IS NOT NULL OR {_EVENT_TIME_EXPR} >= ?)"
            params.append(cutoff)
        params.append(max(1, min(int(limit), 100)))
        rows = self.conn.execute(
            f"""
            SELECT e.*
            FROM tibo_events e
            LEFT JOIN tibo_subscription_event_marks m
                ON m.group_id = ? AND m.event_id = e.event_id
            WHERE e.status IN ({placeholders})
                AND (m.event_id IS NULL OR m.status != e.status)
                {cutoff_clause}
            ORDER BY {_EVENT_TIME_EXPR} ASC, e.event_id ASC
            LIMIT ?
            """,
            tuple(params),
        ).fetchall()
        return [self._event_from_row(row) for row in rows]

    @_locked
    def mark_subscription_failed(self, group_id: str | int, error_type: str, *, now: datetime | None = None) -> None:
        """Keep the delivery cursor and persist backoff, including across restarts."""
        current = self.subscription(group_id)
        if current is None or not current.enabled:
            return
        now = now or _now()
        failures = current.delivery_failures + 1
        delay = min(3600, 60 * (2 ** min(failures - 1, 6)))
        self.conn.execute(
            "UPDATE tibo_subscriptions SET delivery_failures=?,retry_after=?,last_delivery_error=?,updated_at=? "
            "WHERE group_id=? AND enabled=1",
            (failures, _ts(now + timedelta(seconds=delay)), str(error_type)[:80], _ts(now), current.group_id),
        )
        self.conn.commit()

    @_locked
    def mark_subscription_initialized(self, group_id: str | int) -> None:
        """Discard the initial snapshot without sending it to a new subscriber."""

        gid = str(group_id).strip()
        now = _now()
        cursor_at, post_id = self.latest_post_cursor()
        self.conn.execute(
            """
            UPDATE tibo_subscriptions
            SET last_notified_at=?, last_notified_post_id=?, baseline_pending=0, updated_at=?
            WHERE group_id=? AND enabled=1
            """,
            (cursor_at, post_id, _ts(now), gid),
        )
        self._snapshot_event_marks_locked(gid, now)
        self.conn.commit()

    @_locked
    def events(self, *, limit: int = 20, include_rejected: bool = True) -> list[ResetEvent]:
        limit = max(1, min(int(limit), 200))
        where = "" if include_rejected else "WHERE status != 'rejected'"
        rows = self.conn.execute(
            f"SELECT * FROM tibo_events {where} ORDER BY {_EVENT_TIME_EXPR} DESC, event_id DESC LIMIT ?",
            (limit,),
        ).fetchall()
        return [self._event_from_row(row) for row in rows]

    @_locked
    def latest_confirmed(self) -> ResetEvent | None:
        row = self.conn.execute(
            f"SELECT * FROM tibo_events WHERE status = ? ORDER BY {_EVENT_TIME_EXPR} DESC, event_id DESC LIMIT 1",
            (EVENT_CONFIRMED,),
        ).fetchone()
        return self._event_from_row(row) if row else None

    @_locked
    def latest_completed(self) -> ResetEvent | None:
        """Return the newest completed reset (official confirmed or operator observed)."""

        placeholders = ",".join("?" for _ in COMPLETED_EVENT_KINDS)
        row = self.conn.execute(
            f"SELECT * FROM tibo_events WHERE status IN ({placeholders}) "
            f"ORDER BY {_EVENT_TIME_EXPR} DESC, event_id DESC LIMIT 1",
            COMPLETED_EVENT_KINDS,
        ).fetchone()
        return self._event_from_row(row) if row else None

    @_locked
    def source_states(self) -> list[SourceState]:
        rows = self.conn.execute("SELECT * FROM tibo_source_state ORDER BY source_name").fetchall()
        return [
            SourceState(
                source_name=str(row["source_name"]),
                last_success_at=_dt(row["last_success_at"]),
                last_attempt_at=_dt(row["last_attempt_at"]),
                upstream_updated_at=_dt(row["upstream_updated_at"]),
                fingerprint=str(row["fingerprint"] or ""),
                stale=bool(row["stale"]),
                last_error=str(row["last_error"] or ""),
                consecutive_failures=int(row["consecutive_failures"] or 0),
            )
            for row in rows
        ]

    @_locked
    def reset_stats(self, *, now: datetime | None = None) -> dict[str, Any]:
        now = now or _now()
        events = self.events(limit=200, include_rejected=False)
        completed = [event for event in events if event.status in COMPLETED_EVENT_KINDS]
        completed.sort(
            key=lambda event: event.effective_at or event.announced_at or datetime.min.replace(tzinfo=timezone.utc)
        )
        times = [event.effective_at or event.announced_at for event in completed]
        times = [value for value in times if value]
        intervals_hours = [round((right - left).total_seconds() / 3600, 2) for left, right in zip(times, times[1:])]

        bjt = _timezone("Asia/Shanghai")
        now_bjt = now.astimezone(bjt)
        hour_counts: dict[int, int] = {}
        day_buckets: dict[str, dict[str, Any]] = {}
        for event in completed:
            value = event.effective_at or event.announced_at
            if not value:
                continue
            local = value.astimezone(bjt)
            hour_counts[local.hour] = hour_counts.get(local.hour, 0) + 1
            day_key = local.strftime("%Y-%m-%d")
            bucket = day_buckets.setdefault(day_key, {"count": 0, "confirmed": 0, "observed": 0})
            bucket["count"] += 1
            if event.status == EVENT_CONFIRMED:
                bucket["confirmed"] += 1
            elif event.status == EVENT_OBSERVED:
                bucket["observed"] += 1

        daily_28d: list[dict[str, Any]] = []
        today = now_bjt.date()
        for offset in range(27, -1, -1):
            day = today - timedelta(days=offset)
            key = day.isoformat()
            bucket = day_buckets.get(key) or {"count": 0, "confirmed": 0, "observed": 0}
            daily_28d.append({"date": key, **bucket})

        cutoff_7d = now - timedelta(days=7)
        cutoff_30d = now - timedelta(days=30)
        recent_intervals = [val for val in intervals_hours[-12:] if val > 0]
        return {
            "sample_count": len(times),
            "confirmed_count": sum(1 for e in completed if e.status == EVENT_CONFIRMED),
            "observed_count": sum(1 for e in completed if e.status == EVENT_OBSERVED),
            "count_7d": sum(1 for t in times if t >= cutoff_7d),
            "count_30d": sum(1 for t in times if t >= cutoff_30d),
            "intervals_hours": intervals_hours[-6:],
            "beijing_hour_counts": dict(sorted(hour_counts.items())),
            "latest_interval_hours": intervals_hours[-1] if intervals_hours else None,
            "avg_interval_hours": round(sum(recent_intervals) / len(recent_intervals), 1) if recent_intervals else None,
            "median_interval_hours": round(statistics.median(recent_intervals), 1) if recent_intervals else None,
            "daily_28d": daily_28d,
        }

    @staticmethod
    def _post_from_row(row: sqlite3.Row) -> TiboPost:
        return TiboPost(
            post_id=str(row["post_id"]),
            text=str(row["text"] or ""),
            url=str(row["url"] or ""),
            source_time=_dt(row["source_time"]),
            translation=str(row["translation"] or ""),
            analysis=str(row["analysis"] or ""),
            relevance=str(row["relevance"] or "none"),
            phrases=str(row["phrases"] or ""),
            page_updated_at=_dt(row["page_updated_at"]),
            content_fingerprint=str(row["content_fingerprint"] or ""),
            first_seen_at=_dt(row["first_seen_at"]),
            last_seen_at=_dt(row["last_seen_at"]),
            source_names=_tuple(row["source_names"]),
        )

    @staticmethod
    def _subscription_from_row(row: sqlite3.Row) -> TiboSubscription:
        keys = set(row.keys())
        return TiboSubscription(
            group_id=str(row["group_id"]),
            channel_id=str(row["channel_id"] or ""),
            enabled=bool(row["enabled"]),
            last_notified_at=_dt(row["last_notified_at"]),
            last_notified_post_id=str(row["last_notified_post_id"] or ""),
            subscribed_at=_dt(row["subscribed_at"]),
            baseline_pending=bool(row["baseline_pending"]),
            delivery_failures=int(row["delivery_failures"]),
            retry_after=_dt(row["retry_after"]),
            last_delivery_error=str(row["last_delivery_error"] or ""),
            last_delivery_mode=str(row["last_delivery_mode"] or ""),
            account_key=str(row["account_key"] or ""),
            sensitivity=str(row["sensitivity"] or SENSITIVITY_ALL) if "sensitivity" in keys else SENSITIVITY_ALL,
        )

    @staticmethod
    def _event_from_row(row: sqlite3.Row) -> ResetEvent:
        try:
            metadata = json.loads(str(row["metadata"] or "{}"))
        except ValueError:
            metadata = {}
        return ResetEvent(
            event_id=str(row["event_id"]),
            summary=str(row["summary"] or ""),
            localized_summary=str(row["localized_summary"] or ""),
            url=str(row["url"] or ""),
            announced_at=_dt(row["announced_at"]),
            effective_at=_dt(row["effective_at"]),
            window_start=_dt(row["window_start"]),
            window_end=_dt(row["window_end"]),
            window_label=str(row["window_label"] or ""),
            window_timezone=str(row["window_timezone"] or ""),
            preview=bool(row["preview"]),
            scope=str(row["scope"] or ""),
            confidence=str(row["confidence"] or ""),
            source=str(row["source"] or ""),
            source_label=str(row["source_label"] or ""),
            reset_kind=str(row["reset_kind"] or ""),
            event_type=str(row["event_type"] or ""),
            group=str(row["event_group"] or ""),
            audience=_tuple(row["audience"]),
            reason_tags=_tuple(row["reason_tags"]),
            announcement_state=str(row["announcement_state"] or ""),
            observation_result=str(row["observation_result"] or ""),
            reset_verification_status=str(row["reset_verification_status"] or ""),
            status=str(row["status"] or "unconfirmed"),
            content_fingerprint=str(row["content_fingerprint"] or ""),
            first_seen_at=_dt(row["first_seen_at"]),
            last_seen_at=_dt(row["last_seen_at"]),
            source_names=_tuple(row["source_names"]),
            metadata=metadata,
        )
