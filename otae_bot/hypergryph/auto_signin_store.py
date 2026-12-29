"""SQLite storage for unified Skland auto-signin subscriptions, per-account health, and daily runs.

All methods are synchronous and thread-safe; async callers must invoke them via
``await asyncio.to_thread(...)`` (repository guard A1).
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

NOTIFY_SUMMARY = "summary"
NOTIFY_FAILURE_ONLY = "failure_only"
NOTIFY_CARD = "card"
NOTIFY_SILENT = "silent"
VALID_NOTIFY_MODES = frozenset({
    NOTIFY_SUMMARY,
    NOTIFY_FAILURE_ONLY,
    NOTIFY_CARD,
    NOTIFY_SILENT,
})

RUN_DONE = "done"
RUN_ALREADY = "already"
RUN_RETRY = "retry"
RUN_AUTH_FAILED = "auth_failed"
RUN_FAILED = "failed"
TERMINAL_RUN_STATUSES = frozenset({RUN_DONE, RUN_ALREADY, RUN_AUTH_FAILED, RUN_FAILED})

NOTIFY_STATUS_SENT = "sent"
NOTIFY_STATUS_SUPPRESSED = "suppressed"
NOTIFY_STATUS_RETRY = "retry"
NOTIFY_STATUS_FAILED = "failed"
TERMINAL_NOTIFY_STATUSES = frozenset({
    NOTIFY_STATUS_SENT,
    NOTIFY_STATUS_SUPPRESSED,
    NOTIFY_STATUS_FAILED,
})


@dataclass(frozen=True, slots=True)
class AutoSigninSubscription:
    user_id: str
    enabled: bool
    notify_mode: str
    target_platform: str
    target_self_id: str
    target_user_id: str
    updated_at: int


@dataclass(frozen=True, slots=True)
class AutoSigninAccountState:
    user_id: str
    account_group: str
    consecutive_auth_failures: int
    last_auth_failure_date: str
    paused_reason: str
    updated_at: int

    @property
    def is_paused(self) -> bool:
        return bool(self.paused_reason)


@dataclass(frozen=True, slots=True)
class AutoSigninRun:
    run_date: str
    user_id: str
    game: str
    role_key: str
    status: str
    attempts: int
    next_attempt_at: int
    last_error_kind: str
    summary_text: str
    nickname: str
    server_label: str
    masked_uid: str
    account_group: str
    card_json: str
    updated_at: int

    def card_payload(self) -> dict[str, Any]:
        if not self.card_json:
            return {}
        try:
            data = json.loads(self.card_json)
            return data if isinstance(data, dict) else {}
        except ValueError:
            return {}


@dataclass(frozen=True, slots=True)
class AutoSigninNotification:
    run_date: str
    user_id: str
    kind: str
    status: str
    attempts: int
    next_attempt_at: int
    sent_at: int


class AutoSigninStore:
    """Persistent subscriptions, per-account pause state, daily role runs, and receipts."""

    def __init__(self, db_path: str | Path) -> None:
        self._path = Path(db_path)
        self._lock = threading.RLock()
        self._conn: sqlite3.Connection | None = None

    @property
    def path(self) -> Path:
        return self._path

    def _connect(self) -> sqlite3.Connection:
        if self._conn is not None:
            return self._conn
        self._path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self._path), check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA busy_timeout=5000")
        conn.execute("PRAGMA synchronous=NORMAL")
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS auto_signin_subscriptions (
                user_id TEXT PRIMARY KEY,
                enabled INTEGER NOT NULL DEFAULT 0,
                notify_mode TEXT NOT NULL DEFAULT 'summary',
                target_platform TEXT NOT NULL DEFAULT '',
                target_self_id TEXT NOT NULL DEFAULT '',
                target_user_id TEXT NOT NULL DEFAULT '',
                updated_at INTEGER NOT NULL DEFAULT 0
            );
            CREATE TABLE IF NOT EXISTS auto_signin_account_states (
                user_id TEXT NOT NULL,
                account_group TEXT NOT NULL,
                consecutive_auth_failures INTEGER NOT NULL DEFAULT 0,
                last_auth_failure_date TEXT NOT NULL DEFAULT '',
                paused_reason TEXT NOT NULL DEFAULT '',
                updated_at INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY (user_id, account_group)
            );
            CREATE TABLE IF NOT EXISTS auto_signin_runs (
                run_date TEXT NOT NULL,
                user_id TEXT NOT NULL,
                game TEXT NOT NULL,
                role_key TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'retry',
                attempts INTEGER NOT NULL DEFAULT 0,
                next_attempt_at INTEGER NOT NULL DEFAULT 0,
                last_error_kind TEXT NOT NULL DEFAULT '',
                summary_text TEXT NOT NULL DEFAULT '',
                nickname TEXT NOT NULL DEFAULT '',
                server_label TEXT NOT NULL DEFAULT '',
                masked_uid TEXT NOT NULL DEFAULT '',
                account_group TEXT NOT NULL DEFAULT '',
                card_json TEXT NOT NULL DEFAULT '',
                updated_at INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY (run_date, user_id, game, role_key)
            );
            CREATE INDEX IF NOT EXISTS idx_auto_signin_runs_date_user
                ON auto_signin_runs (run_date, user_id);
            CREATE TABLE IF NOT EXISTS auto_signin_notifications (
                run_date TEXT NOT NULL,
                user_id TEXT NOT NULL,
                kind TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'sent',
                attempts INTEGER NOT NULL DEFAULT 1,
                next_attempt_at INTEGER NOT NULL DEFAULT 0,
                sent_at INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY (run_date, user_id, kind)
            );
            """
        )
        conn.commit()
        self._conn = conn
        return conn

    def close(self) -> None:
        with self._lock:
            if self._conn is not None:
                self._conn.close()
                self._conn = None

    @staticmethod
    def _row_to_subscription(row: sqlite3.Row) -> AutoSigninSubscription:
        return AutoSigninSubscription(
            user_id=str(row["user_id"]),
            enabled=bool(row["enabled"]),
            notify_mode=str(row["notify_mode"] or NOTIFY_SUMMARY),
            target_platform=str(row["target_platform"] or ""),
            target_self_id=str(row["target_self_id"] or ""),
            target_user_id=str(row["target_user_id"] or ""),
            updated_at=int(row["updated_at"] or 0),
        )

    @staticmethod
    def _row_to_account_state(row: sqlite3.Row) -> AutoSigninAccountState:
        return AutoSigninAccountState(
            user_id=str(row["user_id"]),
            account_group=str(row["account_group"]),
            consecutive_auth_failures=int(row["consecutive_auth_failures"] or 0),
            last_auth_failure_date=str(row["last_auth_failure_date"] or ""),
            paused_reason=str(row["paused_reason"] or ""),
            updated_at=int(row["updated_at"] or 0),
        )

    @staticmethod
    def _row_to_run(row: sqlite3.Row) -> AutoSigninRun:
        return AutoSigninRun(
            run_date=str(row["run_date"]),
            user_id=str(row["user_id"]),
            game=str(row["game"]),
            role_key=str(row["role_key"]),
            status=str(row["status"]),
            attempts=int(row["attempts"] or 0),
            next_attempt_at=int(row["next_attempt_at"] or 0),
            last_error_kind=str(row["last_error_kind"] or ""),
            summary_text=str(row["summary_text"] or ""),
            nickname=str(row["nickname"] or ""),
            server_label=str(row["server_label"] or ""),
            masked_uid=str(row["masked_uid"] or ""),
            account_group=str(row["account_group"] or ""),
            card_json=str(row["card_json"] or ""),
            updated_at=int(row["updated_at"] or 0),
        )

    @staticmethod
    def _row_to_notification(row: sqlite3.Row) -> AutoSigninNotification:
        return AutoSigninNotification(
            run_date=str(row["run_date"]),
            user_id=str(row["user_id"]),
            kind=str(row["kind"]),
            status=str(row["status"] or NOTIFY_STATUS_SENT),
            attempts=int(row["attempts"] or 0),
            next_attempt_at=int(row["next_attempt_at"] or 0),
            sent_at=int(row["sent_at"] or 0),
        )

    def get_subscription(self, user_id: str) -> AutoSigninSubscription | None:
        uid = str(user_id or "").strip()
        if not uid:
            return None
        with self._lock:
            row = self._connect().execute(
                "SELECT * FROM auto_signin_subscriptions WHERE user_id = ?",
                (uid,),
            ).fetchone()
            return self._row_to_subscription(row) if row is not None else None

    def upsert_subscription(
        self,
        user_id: str,
        *,
        enabled: bool | None = None,
        notify_mode: str | None = None,
        default_notify_mode: str = NOTIFY_SUMMARY,
        target_platform: str | None = None,
        target_self_id: str | None = None,
        target_user_id: str | None = None,
        clear_pause: bool = False,
        now: int | None = None,
    ) -> AutoSigninSubscription:
        uid = str(user_id or "").strip()
        if not uid:
            raise ValueError("user_id is required")
        ts = int(time.time() if now is None else now)
        with self._lock:
            conn = self._connect()
            existing = self.get_subscription(uid)
            new_enabled = (
                bool(enabled)
                if enabled is not None
                else (existing.enabled if existing is not None else False)
            )
            chosen_mode = notify_mode if notify_mode in VALID_NOTIFY_MODES else None
            if chosen_mode is None:
                chosen_mode = (
                    existing.notify_mode
                    if existing is not None and existing.notify_mode in VALID_NOTIFY_MODES
                    else (
                        default_notify_mode
                        if default_notify_mode in VALID_NOTIFY_MODES
                        else NOTIFY_SUMMARY
                    )
                )
            new_platform = (
                str(target_platform)
                if target_platform is not None
                else (existing.target_platform if existing is not None else "")
            )
            new_self_id = (
                str(target_self_id)
                if target_self_id is not None
                else (existing.target_self_id if existing is not None else "")
            )
            new_target_user = (
                str(target_user_id)
                if target_user_id is not None
                else (existing.target_user_id if existing is not None else "")
            )

            conn.execute(
                """
                INSERT INTO auto_signin_subscriptions (
                    user_id, enabled, notify_mode, target_platform, target_self_id,
                    target_user_id, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(user_id) DO UPDATE SET
                    enabled = excluded.enabled,
                    notify_mode = excluded.notify_mode,
                    target_platform = excluded.target_platform,
                    target_self_id = excluded.target_self_id,
                    target_user_id = excluded.target_user_id,
                    updated_at = excluded.updated_at
                """,
                (
                    uid,
                    1 if new_enabled else 0,
                    chosen_mode,
                    new_platform,
                    new_self_id,
                    new_target_user,
                    ts,
                ),
            )
            if clear_pause:
                conn.execute(
                    """
                    UPDATE auto_signin_account_states
                    SET consecutive_auth_failures = 0,
                        last_auth_failure_date = '',
                        paused_reason = '',
                        updated_at = ?
                    WHERE user_id = ?
                    """,
                    (ts, uid),
                )
            conn.commit()
            result = self.get_subscription(uid)
            assert result is not None
            return result

    def list_active_subscriptions(self) -> list[AutoSigninSubscription]:
        with self._lock:
            rows = self._connect().execute(
                """
                SELECT * FROM auto_signin_subscriptions
                WHERE enabled = 1
                ORDER BY user_id ASC
                """
            ).fetchall()
            return [self._row_to_subscription(row) for row in rows]

    # ---------------------------------------------------- per-account health

    def get_account_state(
        self, user_id: str, account_group: str
    ) -> AutoSigninAccountState | None:
        with self._lock:
            row = self._connect().execute(
                """
                SELECT * FROM auto_signin_account_states
                WHERE user_id = ? AND account_group = ?
                """,
                (str(user_id), str(account_group)),
            ).fetchone()
            return self._row_to_account_state(row) if row is not None else None

    def list_account_states(self, user_id: str) -> list[AutoSigninAccountState]:
        with self._lock:
            rows = self._connect().execute(
                """
                SELECT * FROM auto_signin_account_states
                WHERE user_id = ?
                ORDER BY account_group ASC
                """,
                (str(user_id),),
            ).fetchall()
            return [self._row_to_account_state(row) for row in rows]

    def record_account_auth_failure_day(
        self,
        user_id: str,
        account_group: str,
        run_date: str,
        *,
        pause_after_days: int = 3,
        now: int | None = None,
    ) -> tuple[int, bool]:
        """Increment consecutive auth-failure days for one account at most once per day."""
        ts = int(time.time() if now is None else now)
        threshold = max(1, int(pause_after_days))
        uid, group = str(user_id), str(account_group)
        with self._lock:
            conn = self._connect()
            existing = self.get_account_state(uid, group)
            if existing is not None and existing.last_auth_failure_date == run_date:
                return existing.consecutive_auth_failures, False
            count = (existing.consecutive_auth_failures if existing is not None else 0) + 1
            prev_paused = existing.paused_reason if existing is not None else ""
            just_paused = False
            paused_reason = prev_paused
            if count >= threshold and not paused_reason:
                paused_reason = f"凭据连续 {count} 天失效，已自动暂停"
                just_paused = True
            conn.execute(
                """
                INSERT INTO auto_signin_account_states (
                    user_id, account_group, consecutive_auth_failures,
                    last_auth_failure_date, paused_reason, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(user_id, account_group) DO UPDATE SET
                    consecutive_auth_failures = excluded.consecutive_auth_failures,
                    last_auth_failure_date = excluded.last_auth_failure_date,
                    paused_reason = excluded.paused_reason,
                    updated_at = excluded.updated_at
                """,
                (uid, group, count, str(run_date), paused_reason, ts),
            )
            conn.commit()
            return count, just_paused

    def reset_account_auth_failures(
        self,
        user_id: str,
        account_group: str,
        *,
        clear_pause: bool = False,
        now: int | None = None,
    ) -> None:
        if not account_group:
            return
        ts = int(time.time() if now is None else now)
        with self._lock:
            conn = self._connect()
            if clear_pause:
                conn.execute(
                    """
                    UPDATE auto_signin_account_states
                    SET consecutive_auth_failures = 0,
                        last_auth_failure_date = '',
                        paused_reason = '',
                        updated_at = ?
                    WHERE user_id = ? AND account_group = ?
                    """,
                    (ts, str(user_id), str(account_group)),
                )
            else:
                conn.execute(
                    """
                    UPDATE auto_signin_account_states
                    SET consecutive_auth_failures = 0,
                        last_auth_failure_date = '',
                        updated_at = ?
                    WHERE user_id = ? AND account_group = ?
                      AND (consecutive_auth_failures != 0 OR last_auth_failure_date != '')
                    """,
                    (ts, str(user_id), str(account_group)),
                )
            conn.commit()

    def reconcile_account_states(
        self,
        user_id: str,
        active_groups: set[str] | None,
        *,
        clear_groups: set[str] | None = None,
        now: int | None = None,
    ) -> int:
        """Prune orphaned account states and reset pause state for rebound accounts."""
        uid = str(user_id or "").strip()
        if not uid:
            return 0
        ts = int(time.time() if now is None else now)
        changed = 0
        with self._lock:
            conn = self._connect()
            if active_groups is not None:
                active = sorted(str(g) for g in active_groups if g)
                if not active:
                    cur = conn.execute(
                        "DELETE FROM auto_signin_account_states WHERE user_id = ?",
                        (uid,),
                    )
                    changed += max(0, cur.rowcount)
                else:
                    placeholders = ",".join("?" for _ in active)
                    cur = conn.execute(
                        f"DELETE FROM auto_signin_account_states "
                        f"WHERE user_id = ? AND account_group NOT IN ({placeholders})",
                        (uid, *active),
                    )
                    changed += max(0, cur.rowcount)
            if clear_groups:
                targets = sorted(str(g) for g in clear_groups if g)
                if targets:
                    placeholders = ",".join("?" for _ in targets)
                    cur = conn.execute(
                        f"""
                        UPDATE auto_signin_account_states
                        SET consecutive_auth_failures = 0,
                            last_auth_failure_date = '',
                            paused_reason = '',
                            updated_at = ?
                        WHERE user_id = ? AND account_group IN ({placeholders})
                        """,
                        (ts, uid, *targets),
                    )
                    changed += max(0, cur.rowcount)
            if changed:
                conn.commit()
        return changed

    # ------------------------------------------------------------ daily runs

    def list_runs(self, run_date: str, user_id: str | None = None) -> list[AutoSigninRun]:
        with self._lock:
            conn = self._connect()
            if user_id is not None:
                rows = conn.execute(
                    """
                    SELECT * FROM auto_signin_runs
                    WHERE run_date = ? AND user_id = ?
                    ORDER BY game ASC, role_key ASC
                    """,
                    (str(run_date), str(user_id)),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT * FROM auto_signin_runs
                    WHERE run_date = ?
                    ORDER BY user_id ASC, game ASC, role_key ASC
                    """,
                    (str(run_date),),
                ).fetchall()
            return [self._row_to_run(row) for row in rows]

    def get_run(
        self, run_date: str, user_id: str, game: str, role_key: str
    ) -> AutoSigninRun | None:
        with self._lock:
            row = self._connect().execute(
                """
                SELECT * FROM auto_signin_runs
                WHERE run_date = ? AND user_id = ? AND game = ? AND role_key = ?
                """,
                (str(run_date), str(user_id), str(game), str(role_key)),
            ).fetchone()
            return self._row_to_run(row) if row is not None else None

    def upsert_run(
        self,
        run_date: str,
        user_id: str,
        game: str,
        role_key: str,
        *,
        status: str,
        attempts: int,
        next_attempt_at: int = 0,
        last_error_kind: str = "",
        summary_text: str = "",
        nickname: str = "",
        server_label: str = "",
        masked_uid: str = "",
        account_group: str = "",
        card_data: dict[str, Any] | None = None,
        now: int | None = None,
    ) -> AutoSigninRun:
        ts = int(time.time() if now is None else now)
        card_json = (
            json.dumps(card_data, ensure_ascii=False, separators=(",", ":"))
            if card_data
            else ""
        )
        with self._lock:
            conn = self._connect()
            conn.execute(
                """
                INSERT INTO auto_signin_runs (
                    run_date, user_id, game, role_key, status, attempts,
                    next_attempt_at, last_error_kind, summary_text,
                    nickname, server_label, masked_uid, account_group, card_json, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(run_date, user_id, game, role_key) DO UPDATE SET
                    status = excluded.status,
                    attempts = excluded.attempts,
                    next_attempt_at = excluded.next_attempt_at,
                    last_error_kind = excluded.last_error_kind,
                    summary_text = excluded.summary_text,
                    nickname = CASE WHEN excluded.nickname != '' THEN excluded.nickname ELSE auto_signin_runs.nickname END,
                    server_label = CASE WHEN excluded.server_label != '' THEN excluded.server_label ELSE auto_signin_runs.server_label END,
                    masked_uid = CASE WHEN excluded.masked_uid != '' THEN excluded.masked_uid ELSE auto_signin_runs.masked_uid END,
                    account_group = CASE WHEN excluded.account_group != '' THEN excluded.account_group ELSE auto_signin_runs.account_group END,
                    card_json = CASE WHEN excluded.card_json != '' THEN excluded.card_json ELSE auto_signin_runs.card_json END,
                    updated_at = excluded.updated_at
                """,
                (
                    str(run_date),
                    str(user_id),
                    str(game),
                    str(role_key),
                    str(status),
                    max(0, int(attempts)),
                    max(0, int(next_attempt_at)),
                    str(last_error_kind or ""),
                    str(summary_text or ""),
                    str(nickname or ""),
                    str(server_label or ""),
                    str(masked_uid or ""),
                    str(account_group or ""),
                    card_json,
                    ts,
                ),
            )
            conn.commit()
            result = self.get_run(run_date, user_id, game, role_key)
            assert result is not None
            return result

    def clear_failed_runs(
        self,
        run_date: str,
        user_id: str,
        *,
        game: str | None = None,
        role_keys: Sequence[str] | None = None,
        statuses: Sequence[str] = (RUN_AUTH_FAILED,),
    ) -> int:
        """Delete today's failed runs (e.g. after rebinding or re-enabling) so they can rerun."""
        status_list = [str(s) for s in statuses if s]
        if not status_list:
            return 0
        clauses = [
            "run_date = ?",
            "user_id = ?",
            f"status IN ({','.join('?' for _ in status_list)})",
        ]
        params: list[Any] = [str(run_date), str(user_id), *status_list]
        if game is not None:
            clauses.append("game = ?")
            params.append(str(game))
        if role_keys is not None:
            keys = [str(k) for k in role_keys if k]
            if not keys:
                return 0
            clauses.append(f"role_key IN ({','.join('?' for _ in keys)})")
            params.extend(keys)
        with self._lock:
            conn = self._connect()
            cur = conn.execute(
                f"DELETE FROM auto_signin_runs WHERE {' AND '.join(clauses)}",
                params,
            )
            deleted = max(0, cur.rowcount)
            if deleted:
                conn.commit()
            return deleted

    def mark_manual_done(
        self,
        run_date: str,
        user_id: str,
        game: str,
        role_key: str,
        *,
        status: str = RUN_DONE,
        summary_text: str = "",
        nickname: str = "",
        server_label: str = "",
        masked_uid: str = "",
        account_group: str = "",
        card_data: dict[str, Any] | None = None,
        now: int | None = None,
    ) -> bool:
        """Record a manual sign-in success if this user has an auto-signin subscription."""
        with self._lock:
            sub = self.get_subscription(user_id)
            if sub is None or not sub.enabled:
                return False
            existing = self.get_run(run_date, user_id, game, role_key)
            attempts = existing.attempts if existing is not None else 0
            self.upsert_run(
                run_date,
                user_id,
                game,
                role_key,
                status=status if status in {RUN_DONE, RUN_ALREADY} else RUN_DONE,
                attempts=attempts,
                next_attempt_at=0,
                last_error_kind="",
                summary_text=summary_text,
                nickname=nickname,
                server_label=server_label,
                masked_uid=masked_uid,
                account_group=account_group,
                card_data=card_data,
                now=now,
            )
            if account_group:
                self.reset_account_auth_failures(
                    user_id, account_group, clear_pause=True, now=now
                )
            return True

    # --------------------------------------------------------- notifications

    def get_notification(
        self, run_date: str, user_id: str, kind: str
    ) -> AutoSigninNotification | None:
        with self._lock:
            row = self._connect().execute(
                """
                SELECT * FROM auto_signin_notifications
                WHERE run_date = ? AND user_id = ? AND kind = ?
                """,
                (str(run_date), str(user_id), str(kind)),
            ).fetchone()
            return self._row_to_notification(row) if row is not None else None

    def was_notified(self, run_date: str, user_id: str, kind: str) -> bool:
        record = self.get_notification(run_date, user_id, kind)
        return record is not None and record.status in {
            NOTIFY_STATUS_SENT,
            NOTIFY_STATUS_SUPPRESSED,
        }

    def record_notification_attempt(
        self,
        run_date: str,
        user_id: str,
        kind: str,
        *,
        status: str,
        attempts: int,
        next_attempt_at: int = 0,
        sent_at: int = 0,
    ) -> AutoSigninNotification:
        with self._lock:
            conn = self._connect()
            conn.execute(
                """
                INSERT INTO auto_signin_notifications (
                    run_date, user_id, kind, status, attempts, next_attempt_at, sent_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(run_date, user_id, kind) DO UPDATE SET
                    status = excluded.status,
                    attempts = excluded.attempts,
                    next_attempt_at = excluded.next_attempt_at,
                    sent_at = excluded.sent_at
                """,
                (
                    str(run_date),
                    str(user_id),
                    str(kind),
                    str(status),
                    max(0, int(attempts)),
                    max(0, int(next_attempt_at)),
                    max(0, int(sent_at)),
                ),
            )
            conn.commit()
            result = self.get_notification(run_date, user_id, kind)
            assert result is not None
            return result

    def mark_notified(
        self, run_date: str, user_id: str, kind: str, *, now: int | None = None
    ) -> None:
        ts = int(time.time() if now is None else now)
        self.record_notification_attempt(
            run_date,
            user_id,
            kind,
            status=NOTIFY_STATUS_SENT,
            attempts=1,
            next_attempt_at=0,
            sent_at=ts,
        )

    def clear_notifications(
        self,
        run_date: str,
        user_id: str,
        *,
        kinds: Sequence[str] | None = None,
        kind_prefix: str | None = None,
    ) -> int:
        deleted = 0
        with self._lock:
            conn = self._connect()
            if kinds:
                keys = [str(k) for k in kinds if k]
                if keys:
                    cur = conn.execute(
                        f"DELETE FROM auto_signin_notifications "
                        f"WHERE run_date = ? AND user_id = ? AND kind IN ({','.join('?' for _ in keys)})",
                        (str(run_date), str(user_id), *keys),
                    )
                    deleted += max(0, cur.rowcount)
            if kind_prefix:
                cur = conn.execute(
                    "DELETE FROM auto_signin_notifications "
                    "WHERE run_date = ? AND user_id = ? AND kind LIKE ?",
                    (str(run_date), str(user_id), f"{kind_prefix}%"),
                )
                deleted += max(0, cur.rowcount)
            if deleted:
                conn.commit()
        return deleted

    def merge_user(self, source: str, target: str) -> None:
        """Move or merge auto-signin data when two platform identities are linked."""
        src = str(source or "").strip()
        dst = str(target or "").strip()
        if not src or not dst or src == dst:
            return
        with self._lock:
            conn = self._connect()
            src_sub = self.get_subscription(src)
            dst_sub = self.get_subscription(dst)
            if src_sub is not None:
                if dst_sub is None:
                    conn.execute(
                        "UPDATE auto_signin_subscriptions SET user_id = ? WHERE user_id = ?",
                        (dst, src),
                    )
                else:
                    merged_enabled = 1 if (src_sub.enabled or dst_sub.enabled) else 0
                    chosen = dst_sub if dst_sub.updated_at >= src_sub.updated_at else src_sub
                    conn.execute(
                        """
                        UPDATE auto_signin_subscriptions
                        SET enabled = ?, notify_mode = ?,
                            target_platform = ?, target_self_id = ?, target_user_id = ?,
                            updated_at = ?
                        WHERE user_id = ?
                        """,
                        (
                            merged_enabled,
                            chosen.notify_mode,
                            chosen.target_platform or dst_sub.target_platform or src_sub.target_platform,
                            chosen.target_self_id or dst_sub.target_self_id or src_sub.target_self_id,
                            chosen.target_user_id or dst_sub.target_user_id or src_sub.target_user_id,
                            max(src_sub.updated_at, dst_sub.updated_at),
                            dst,
                        ),
                    )
                    conn.execute(
                        "DELETE FROM auto_signin_subscriptions WHERE user_id = ?",
                        (src,),
                    )
            conn.execute(
                """
                INSERT OR IGNORE INTO auto_signin_account_states (
                    user_id, account_group, consecutive_auth_failures,
                    last_auth_failure_date, paused_reason, updated_at
                )
                SELECT ?, account_group, consecutive_auth_failures,
                       last_auth_failure_date, paused_reason, updated_at
                FROM auto_signin_account_states WHERE user_id = ?
                """,
                (dst, src),
            )
            conn.execute(
                "DELETE FROM auto_signin_account_states WHERE user_id = ?",
                (src,),
            )
            conn.execute(
                """
                INSERT OR IGNORE INTO auto_signin_runs (
                    run_date, user_id, game, role_key, status, attempts,
                    next_attempt_at, last_error_kind, summary_text,
                    nickname, server_label, masked_uid, account_group, card_json, updated_at
                )
                SELECT run_date, ?, game, role_key, status, attempts,
                       next_attempt_at, last_error_kind, summary_text,
                       nickname, server_label, masked_uid, account_group, card_json, updated_at
                FROM auto_signin_runs WHERE user_id = ?
                """,
                (dst, src),
            )
            conn.execute("DELETE FROM auto_signin_runs WHERE user_id = ?", (src,))
            conn.execute(
                """
                INSERT OR IGNORE INTO auto_signin_notifications (
                    run_date, user_id, kind, status, attempts, next_attempt_at, sent_at
                )
                SELECT run_date, ?, kind, status, attempts, next_attempt_at, sent_at
                FROM auto_signin_notifications WHERE user_id = ?
                """,
                (dst, src),
            )
            conn.execute("DELETE FROM auto_signin_notifications WHERE user_id = ?", (src,))
            conn.commit()

    def daily_summary_stats(self, run_date: str) -> dict[str, int]:
        with self._lock:
            conn = self._connect()
            subs = conn.execute(
                "SELECT COUNT(*) AS active FROM auto_signin_subscriptions WHERE enabled = 1"
            ).fetchone()
            paused = conn.execute(
                """
                SELECT COUNT(*) AS paused
                FROM auto_signin_account_states a
                JOIN auto_signin_subscriptions s ON s.user_id = a.user_id
                WHERE s.enabled = 1 AND a.paused_reason != ''
                """
            ).fetchone()
            runs = conn.execute(
                """
                SELECT
                    SUM(CASE WHEN status IN ('done', 'already') THEN 1 ELSE 0 END) AS ok,
                    SUM(CASE WHEN status = 'retry' THEN 1 ELSE 0 END) AS retry,
                    SUM(CASE WHEN status IN ('auth_failed', 'failed') THEN 1 ELSE 0 END) AS failed
                FROM auto_signin_runs
                WHERE run_date = ?
                """,
                (str(run_date),),
            ).fetchone()
            return {
                "active_subscriptions": int((subs["active"] if subs else 0) or 0),
                "paused_accounts": int((paused["paused"] if paused else 0) or 0),
                "today_ok": int((runs["ok"] if runs else 0) or 0),
                "today_retry": int((runs["retry"] if runs else 0) or 0),
                "today_failed": int((runs["failed"] if runs else 0) or 0),
            }


__all__ = [
    "AutoSigninAccountState",
    "AutoSigninNotification",
    "AutoSigninRun",
    "AutoSigninStore",
    "AutoSigninSubscription",
    "NOTIFY_CARD",
    "NOTIFY_FAILURE_ONLY",
    "NOTIFY_SILENT",
    "NOTIFY_STATUS_FAILED",
    "NOTIFY_STATUS_RETRY",
    "NOTIFY_STATUS_SENT",
    "NOTIFY_STATUS_SUPPRESSED",
    "NOTIFY_SUMMARY",
    "RUN_ALREADY",
    "RUN_AUTH_FAILED",
    "RUN_DONE",
    "RUN_FAILED",
    "RUN_RETRY",
    "TERMINAL_NOTIFY_STATUSES",
    "TERMINAL_RUN_STATUSES",
    "VALID_NOTIFY_MODES",
]
