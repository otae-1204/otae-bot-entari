"""Move game bindings without decrypting or copying credentials."""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any, Literal

from otae_bot.identity.transaction import current_merge

RoleKey = Literal["role_id,server_id", "uid,game_id"]


def merge_game_user(conn: sqlite3.Connection, path: Path, lock: Any, source: str, target: str,
                    role_key: RoleKey) -> None:
    if source == target:
        return
    transaction = current_merge.get()
    if transaction is not None:
        schema = transaction.attach(path, lock)
        _merge(transaction.db, schema, source, target, role_key)
        return
    with lock, conn:
        conn.execute("BEGIN IMMEDIATE")
        _merge(conn, "main", source, target, role_key)


def _merge(db: sqlite3.Connection, schema: str, source: str, target: str, role_key: RoleKey) -> None:
    roles = f"{schema}.roles"
    credentials = f"{schema}.credentials"
    # A target character keeps its row, credential and primary selection.
    db.execute(
        f"DELETE FROM {roles} WHERE qq_user_id=? AND ({role_key}) IN "
        f"(SELECT {role_key} FROM {roles} WHERE qq_user_id=?)", (source, target),
    )
    db.execute(
        f"UPDATE {roles} SET is_primary=0 WHERE qq_user_id=? AND EXISTS "
        f"(SELECT 1 FROM {roles} WHERE qq_user_id=? AND is_primary=1)", (source, target),
    )
    # Resolve duplicates before changing owners, to respect the per-user unique index.
    db.execute(
        f"""UPDATE {roles} AS r SET credential_id=COALESCE((
                SELECT dst.id FROM {credentials} AS src
                JOIN {credentials} AS dst ON dst.token_fingerprint=src.token_fingerprint
                WHERE src.id=r.credential_id AND dst.qq_user_id=?
            ), r.credential_id), qq_user_id=? WHERE r.qq_user_id=?""",
        (target, target, source),
    )
    db.execute(
        f"DELETE FROM {credentials} AS c WHERE qq_user_id=? AND NOT EXISTS "
        f"(SELECT 1 FROM {roles} AS r WHERE r.credential_id=c.id)", (source,),
    )
    db.execute(f"UPDATE {credentials} SET qq_user_id=? WHERE qq_user_id=?", (target, source))
    db.execute(
        f"UPDATE {roles} SET is_primary=1 WHERE id=(SELECT MIN(id) FROM {roles} WHERE qq_user_id=?) "
        f"AND NOT EXISTS (SELECT 1 FROM {roles} WHERE qq_user_id=? AND is_primary=1)", (target, target),
    )
