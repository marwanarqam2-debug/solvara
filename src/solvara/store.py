"""SQLite persistence: one transaction boundary per multi-row write.

Check-then-write rules re-read inside ``BEGIN IMMEDIATE``; nested
transaction blocks join the outer transaction. Values are always bound
parameters. The database file is created with 0600 permissions.
"""

from __future__ import annotations

import os
import sqlite3
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path
from types import TracebackType
from typing import Any

from solvara import sqlident
from solvara.errors import EnvironmentError_, ValidationError
from solvara.observability import log_event
from solvara.schema import MIGRATIONS, SCHEMA_VERSION
from solvara.timeutil import now_stamp
from solvara.validate import require_actor

Row = dict[str, Any]


class Store:
    def __init__(self, path: Path) -> None:
        self.path = path
        self._depth = 0
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            existed = path.exists()
            self.conn = sqlite3.connect(str(path), isolation_level=None)
            if not existed:
                os.chmod(path, 0o600)
        except (OSError, sqlite3.Error) as exc:
            raise EnvironmentError_(f"cannot open database {path}: {exc}") from exc
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON")
        self.conn.execute("PRAGMA busy_timeout = 5000")

    def __enter__(self) -> Store:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.close()

    def close(self) -> None:
        self.conn.close()

    @contextmanager
    def transaction(self) -> Iterator[None]:
        if self._depth > 0:
            self._depth += 1
            try:
                yield
            finally:
                self._depth -= 1
            return
        self.conn.execute("BEGIN IMMEDIATE")
        self._depth = 1
        try:
            yield
        except BaseException:
            self.conn.execute("ROLLBACK")
            raise
        else:
            try:
                self.conn.execute("COMMIT")
            except BaseException:
                # A failed COMMIT (deferred constraint, I/O) leaves
                # the connection inside the transaction; roll back
                # so the store stays usable instead of every later
                # BEGIN failing as nested, then surface the failure.
                if self.conn.in_transaction:
                    self.conn.execute("ROLLBACK")
                raise
        finally:
            self._depth = 0

    def migrate(self) -> int:
        """Apply pending migrations atomically; return the schema version."""
        versions = [version for version, _ in MIGRATIONS]
        # Strictly increasing from 1; gaps are tolerated so parallel
        # rounds can reserve schema numbers before they merge in order.
        if not versions or versions[0] != 1 or versions != sorted(set(versions)):
            raise EnvironmentError_("schema migrations are not increasing from 1")
        current = int(self.conn.execute("PRAGMA user_version").fetchone()[0])
        if current > SCHEMA_VERSION:
            raise EnvironmentError_(
                f"database schema {current} is newer than this tool ({SCHEMA_VERSION})"
            )
        if current == SCHEMA_VERSION:
            return current
        with self.transaction():
            for version, statements in MIGRATIONS:
                if version <= current:
                    continue
                for statement in statements:
                    self.conn.execute(statement)
                self.conn.execute(sqlident.user_version_sql(version))
        # After the commit: a migration that rolled back must not
        # leave a log record claiming the schema moved.
        log_event(
            "schema_migrated",
            component="store",
            from_version=current,
            to_version=SCHEMA_VERSION,
        )
        return SCHEMA_VERSION

    def schema_version(self) -> int:
        return int(self.conn.execute("PRAGMA user_version").fetchone()[0])

    def fetch_all(self, sql: str, params: Sequence[Any] = ()) -> list[Row]:
        return [dict(row) for row in self.conn.execute(sql, params).fetchall()]

    def fetch_one(self, sql: str, params: Sequence[Any] = ()) -> Row | None:
        row = self.conn.execute(sql, params).fetchone()
        return dict(row) if row is not None else None

    def execute(self, sql: str, params: Sequence[Any] = ()) -> int:
        cursor = self.conn.execute(sql, params)
        return int(cursor.lastrowid or 0)

    def audit(self, actor: str, action: str, entity: str, code: str, detail: str = "") -> None:
        """Record a mutation. Must be called inside the write transaction."""
        if self._depth == 0:
            raise ValidationError("audit writes require a transaction", code="audit_outside_tx")
        self.execute(
            "INSERT INTO audit_log(at, actor, action, entity, entity_code, detail)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (now_stamp(), require_actor(actor), action, entity, code, detail),
        )

    def count_rows(self, table: str) -> int:
        """Row count for a table named by sqlite_master, never by a user."""
        if table not in self.table_names():
            raise ValidationError(f"unknown table: {table}", code="unknown_table")
        row = self.fetch_one(sqlident.count_sql(table))
        return int(row["n"]) if row else 0

    def table_names(self) -> list[str]:
        rows = self.fetch_all(
            "SELECT name FROM sqlite_master WHERE type = 'table'"
            " AND name NOT LIKE 'sqlite_%' ORDER BY name"
        )
        return [str(row["name"]) for row in rows]
