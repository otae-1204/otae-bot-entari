"""Enlist the games' SQLite stores and reversible file updates in a single link operation."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from contextvars import ContextVar
from pathlib import Path
from typing import Any


class MergeTransaction:
    def __init__(self, db: sqlite3.Connection):
        self.db = db
        self.resources = ExitStack()
        self.rollback = ExitStack()
        self._schemas: dict[Path, str] = {}

    def attach(self, path: Path, lock: Any) -> str:
        if path not in self._schemas:
            self.resources.enter_context(lock)
            schema = f"participant_{len(self._schemas)}"
            self.db.execute(f"ATTACH DATABASE ? AS {schema}", (str(path),))
            self.resources.callback(self.db.execute, f"DETACH DATABASE {schema}")
            self._schemas[path] = schema
        return self._schemas[path]


current_merge: ContextVar[MergeTransaction | None] = ContextVar("current_merge", default=None)


@contextmanager
def merge_transaction(db: sqlite3.Connection) -> Iterator[None]:
    transaction = MergeTransaction(db)
    with transaction.resources, transaction.rollback:
        token = current_merge.set(transaction)
        try:
            with db:
                db.execute("BEGIN IMMEDIATE")
                yield
            transaction.rollback.pop_all()
        finally:
            current_merge.reset(token)
