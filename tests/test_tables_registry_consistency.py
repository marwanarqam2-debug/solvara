"""Table registry consistency against the migrated schema.

``tables_uncoded`` is the one registry module with no tests, and
its set is load-bearing: ``CODED_TABLES = TABLE_ORDER -
UNCODED_TABLES`` gates every code-keyed lookup, while
``TABLE_ORDER`` is the foreign-key-safe insertion order export
and import rely on. A table registered in the wrong set (or not
at all, or after a table it references) would only surface as a
broken import. These tests hold the registry against the real
schema: same tables, coded tables really carry a ``code`` column,
uncoded tables really do not, and every foreign key points at a
table inserted earlier.
"""

from __future__ import annotations

from pathlib import Path

from solvara import tables
from solvara.schema import SCHEMA_VERSION
from solvara.store import Store
from solvara.tables_uncoded import UNCODED_TABLES


def _migrated(tmp_path: Path) -> Store:
    store = Store(tmp_path / "registry.db")
    assert store.migrate() == SCHEMA_VERSION == 88
    return store


def test_registry_covers_exactly_the_schema(tmp_path: Path) -> None:
    with _migrated(tmp_path) as store:
        in_db = {
            str(row[0])
            for row in store.conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
                " AND name NOT LIKE 'sqlite_%'"
            )
        }
    assert set(tables.TABLE_ORDER) == in_db
    assert len(tables.TABLE_ORDER) == len(set(tables.TABLE_ORDER))


def test_coded_and_uncoded_partition_by_code_column(tmp_path: Path) -> None:
    assert tables.CODED_TABLES.isdisjoint(UNCODED_TABLES)
    assert tables.CODED_TABLES | UNCODED_TABLES == set(tables.TABLE_ORDER)
    with _migrated(tmp_path) as store:
        for table in tables.TABLE_ORDER:
            columns = {
                str(row[1]) for row in store.conn.execute(f"PRAGMA table_info({table})")
            }
            if table in tables.CODED_TABLES:
                assert "code" in columns, table
            else:
                assert "code" not in columns, table


def test_table_order_is_foreign_key_safe(tmp_path: Path) -> None:
    position = {table: index for index, table in enumerate(tables.TABLE_ORDER)}
    with _migrated(tmp_path) as store:
        for table in tables.TABLE_ORDER:
            for fk in store.conn.execute(f"PRAGMA foreign_key_list({table})"):
                referenced = str(fk[2])
                assert referenced in position, (table, referenced)
                if referenced != table:
                    assert position[referenced] < position[table], (table, referenced)
