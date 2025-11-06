"""Table registry contract: TABLE_ORDER is the schema, in FK order.

One list in ``tables.py`` serves export/import ordering and the
coded-table allowlist, so a table registered wrongly breaks three
things at once: backups restore out of foreign-key order, the
allowlist admits a table with no code (or refuses a real register),
and transfer silently skips a table the schema created. Each domain
suite checks its own tables are present; these tests hold the whole
registry against a freshly migrated database.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from pathlib import Path

import pytest

from solvara.schema import MIGRATIONS, SCHEMA_VERSION
from solvara.store import Store
from solvara.tables import CODED_TABLES, TABLE_ORDER, UNCODED_TABLES


@pytest.fixture(scope="module")
def conn(tmp_path_factory: pytest.TempPathFactory) -> Iterator[sqlite3.Connection]:
    path = tmp_path_factory.mktemp("registry") / "registry.db"
    store = Store(path)
    try:
        assert store.migrate() == SCHEMA_VERSION
        yield store.conn
    finally:
        store.close()


def _columns(conn: sqlite3.Connection, table: str) -> dict[str, sqlite3.Row]:
    return {row[1]: row for row in conn.execute(f"PRAGMA table_info({table})")}


def _unique_column_sets(conn: sqlite3.Connection, table: str) -> list[list[str]]:
    sets: list[list[str]] = []
    for index in conn.execute(f"PRAGMA index_list({table})"):
        if index[2]:  # unique
            sets.append([row[2] for row in conn.execute(f"PRAGMA index_info({index[1]})")])
    return sets


def test_table_order_has_no_duplicates() -> None:
    assert len(TABLE_ORDER) == len(set(TABLE_ORDER))


def test_table_order_is_exactly_the_migrated_schema(conn: sqlite3.Connection) -> None:
    tables = {
        row[0]
        for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table'" " AND name NOT LIKE 'sqlite_%'"
        )
    }
    assert tables == set(TABLE_ORDER), (
        f"in schema not registry: {sorted(tables - set(TABLE_ORDER))}; "
        f"in registry not schema: {sorted(set(TABLE_ORDER) - tables)}"
    )


def test_table_order_is_foreign_key_safe(conn: sqlite3.Connection) -> None:
    """Import inserts in TABLE_ORDER; parents must precede children."""
    position = {table: index for index, table in enumerate(TABLE_ORDER)}
    violations: list[tuple[str, str]] = []
    for table in TABLE_ORDER:
        for fk in conn.execute(f"PRAGMA foreign_key_list({table})"):
            parent = fk[2]
            if parent not in position or position[parent] > position[table]:
                violations.append((table, parent))
    assert violations == []


def test_foreign_keys_reference_id(conn: sqlite3.Connection) -> None:
    for table in TABLE_ORDER:
        for fk in conn.execute(f"PRAGMA foreign_key_list({table})"):
            assert fk[4] in (None, "id"), f"{table} -> {fk[2]}({fk[4]})"


def test_every_table_has_an_id_primary_key(conn: sqlite3.Connection) -> None:
    for table in TABLE_ORDER:
        columns = _columns(conn, table)
        assert "id" in columns, table
        assert columns["id"][5] == 1, f"{table}.id is not the primary key"


def test_coded_tables_carry_a_unique_not_null_code(conn: sqlite3.Connection) -> None:
    # Documents are versioned: code is unique per revision, not alone.
    versioned = {"documents"}
    for table in sorted(CODED_TABLES):
        columns = _columns(conn, table)
        assert "code" in columns, f"{table} is coded but has no code column"
        assert columns["code"][3] == 1, f"{table}.code is nullable"
        unique = _unique_column_sets(conn, table)
        if table in versioned:
            assert ["code", "revision"] in unique, f"{table}: {unique}"
        else:
            assert ["code"] in unique, f"{table}.code is not unique: {unique}"


def test_uncoded_tables_have_no_code(conn: sqlite3.Connection) -> None:
    for table in sorted(UNCODED_TABLES):
        assert "code" not in _columns(
            conn, table
        ), f"{table} is uncoded but carries a code; register it as coded"


def test_coded_and_uncoded_partition_the_registry() -> None:
    assert CODED_TABLES.isdisjoint(UNCODED_TABLES)
    assert set(TABLE_ORDER) == CODED_TABLES | UNCODED_TABLES
    assert set(TABLE_ORDER) >= UNCODED_TABLES


def test_coded_tables_carry_created_at(conn: sqlite3.Connection) -> None:
    for table in sorted(CODED_TABLES):
        assert "created_at" in _columns(conn, table), table


def test_audit_and_users_close_the_registry() -> None:
    """Audit rows reference everything; they restore last."""
    assert TABLE_ORDER[-2:] == ("users", "audit_log")


def test_index_names_are_unique_and_suffixed(conn: sqlite3.Connection) -> None:
    indexes = [
        row[0]
        for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'index'" " AND name NOT LIKE 'sqlite_%'"
        )
    ]
    assert len(indexes) == len(set(indexes))
    assert all(name.endswith("_idx") for name in indexes), [
        name for name in indexes if not name.endswith("_idx")
    ]


def test_migrations_are_strictly_increasing_from_one() -> None:
    versions = [version for version, _ in MIGRATIONS]
    assert versions[0] == 1
    assert versions == sorted(set(versions)), versions
    assert versions[-1] == SCHEMA_VERSION


def test_every_migration_has_statements() -> None:
    for version, statements in MIGRATIONS:
        assert statements, f"migration {version} is empty"
        for statement in statements:
            assert statement.strip(), f"migration {version} has a blank statement"


def test_migration_statements_are_ddl_only() -> None:
    """Append-only schema: migrations create/alter, never seed data."""
    allowed = ("CREATE TABLE", "CREATE INDEX", "CREATE UNIQUE INDEX", "ALTER TABLE")
    offenders: list[tuple[int, str]] = []
    for version, statements in MIGRATIONS:
        for statement in statements:
            head = " ".join(statement.strip().upper().split())[:32]
            if not head.startswith(allowed):
                offenders.append((version, head))
    assert offenders == []


def test_migrate_is_idempotent(tmp_path: Path) -> None:
    store = Store(tmp_path / "twice.db")
    try:
        assert store.migrate() == SCHEMA_VERSION
        assert store.migrate() == SCHEMA_VERSION
        assert store.schema_version() == SCHEMA_VERSION
    finally:
        store.close()


def test_foreign_keys_are_enforced(tmp_path: Path) -> None:
    store = Store(tmp_path / "fk.db")
    try:
        store.migrate()
        with pytest.raises(sqlite3.IntegrityError):
            store.conn.execute(
                "INSERT INTO assets (code, site_id, kind, name, status,"
                " rated_power_w, created_at, updated_at) VALUES"
                " ('PV-99', 999, 'solar_array', 'Orphan', 'planned', 1000,"
                " '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z')"
            )
    finally:
        store.close()
