"""The one chokepoint for dynamic SQL identifiers.

Values are always bound parameters; the only text ever interpolated
into a statement is an identifier, and every identifier interpolated
anywhere in the package is validated here first: a table must be on
the table registry, a column must match the identifier pattern (and
an explicit allowlist when the caller has one), a qualified column's
table part must be registered, and an ORDER BY may only name such
columns with an optional direction. The statement builders below are
the sole constructors of dynamic SQL, so an identifier that did not
pass through this module cannot reach SQLite.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence

from solvara.errors import ValidationError
from solvara.tables import CODED_TABLES, TABLE_ORDER

_IDENT_RE = re.compile(r"^[a-z][a-z0-9_]*$")
_QUALIFIED_RE = re.compile(r"^([a-z][a-z0-9_]*)\.([a-z][a-z0-9_]*)$")

ALL_TABLES = frozenset(TABLE_ORDER)


def require_table(
    table: str, allowed: Iterable[str] | None = None, *, code: str = "unknown_table"
) -> str:
    """Return ``table`` when registered (and allowlisted), else refuse."""
    if table not in ALL_TABLES or (allowed is not None and table not in set(allowed)):
        raise ValidationError(f"unknown table: {table}", code=code)
    return table


def coded_table(table: str) -> str:
    """Return ``table`` when it is a coded register table."""
    if table not in CODED_TABLES:
        raise ValidationError(f"unknown coded table: {table}", code="unknown_table")
    return table


def require_column(
    column: str, allowed: Iterable[str] | None = None, *, code: str = "unknown_column"
) -> str:
    """Return ``column`` when it is a plain identifier, allowlisted if given."""
    if not _IDENT_RE.match(column) or (allowed is not None and column not in set(allowed)):
        raise ValidationError(f"unknown column: {column}", code=code)
    return column


def require_qualified(column: str, *, code: str = "unknown_column") -> str:
    """Return ``table.column`` when the table part is registered."""
    match = _QUALIFIED_RE.match(column)
    if match is None or match.group(1) not in ALL_TABLES:
        raise ValidationError(f"unknown filter column: {column}", code=code)
    return column


def require_order_by(order_by: str) -> str:
    """Validate an ORDER BY list of qualified columns and directions."""
    terms = []
    for term in order_by.split(","):
        parts = term.strip().split()
        if len(parts) == 1:
            terms.append(
                require_qualified(parts[0]) if "." in parts[0] else require_column(parts[0])
            )
        elif len(parts) == 2 and parts[1].upper() in ("ASC", "DESC"):
            head = require_qualified(parts[0]) if "." in parts[0] else require_column(parts[0])
            terms.append(f"{head} {parts[1].upper()}")
        else:
            raise ValidationError(f"unknown order term: {term}", code="unknown_column")
    if not terms:
        raise ValidationError("empty order by", code="unknown_column")
    return ", ".join(terms)


def _columns(columns: Sequence[str], allowed: Iterable[str] | None) -> list[str]:
    if not columns:
        raise ValidationError("no columns supplied", code="unknown_column")
    return [require_column(column, allowed) for column in columns]


def insert_sql(
    table: str,
    columns: Sequence[str],
    *,
    allowed_tables: Iterable[str] | None = None,
    allowed_columns: Iterable[str] | None = None,
) -> str:
    """INSERT with validated table/columns and bound placeholders."""
    names = _columns(columns, allowed_columns)
    placeholders = ", ".join("?" for _ in names)
    return (
        f"INSERT INTO {require_table(table, allowed_tables)}"  # noqa: S608 - identifiers validated by this module
        f"({', '.join(names)}) VALUES ({placeholders})"
    )


def update_by_id_sql(
    table: str,
    columns: Sequence[str],
    *,
    allowed_tables: Iterable[str] | None = None,
    allowed_columns: Iterable[str] | None = None,
) -> str:
    """UPDATE ... SET col = ? ... WHERE id = ? with validated names."""
    names = _columns(columns, allowed_columns)
    assignments = ", ".join(f"{name} = ?" for name in names)
    return f"UPDATE {require_table(table, allowed_tables)} SET {assignments} WHERE id = ?"  # noqa: S608 - identifiers validated by this module


def select_all_sql(table: str) -> str:
    return f"SELECT * FROM {require_table(table)}"  # noqa: S608 - identifiers validated by this module


def pragma_table_info_sql(table: str) -> str:
    return f"PRAGMA table_info({require_table(table)})"


def count_sql(table: str) -> str:
    return f"SELECT COUNT(*) AS n FROM {require_table(table)}"  # noqa: S608 - identifiers validated by this module


def code_exists_sql(table: str) -> str:
    return f"SELECT id FROM {coded_table(table)} WHERE code = ?"  # noqa: S608 - identifiers validated by this module


def code_lookup_sql(select: str, table: str) -> str:
    """Append the coded-row predicate to a caller-literal SELECT."""
    return f"{select} WHERE {coded_table(table)}.code = ?"


def overlap_sql(
    table: str,
    equals: Sequence[str],
    status_count: int,
    *,
    start_column: str = "starts_on",
    end_column: str = "ends_on",
) -> str:
    """Live-row overlap probe over validated equality/range columns."""
    clauses = [f"{require_column(column)} = ?" for column in equals]
    placeholders = ", ".join("?" for _ in range(status_count))
    clauses.append(f"status IN ({placeholders})")
    clauses.append(f"{require_column(start_column)} < ? AND ? < {require_column(end_column)}")
    clauses.append("id != ?")
    return f"SELECT code FROM {coded_table(table)} WHERE {' AND '.join(clauses)} LIMIT 1"  # noqa: S608 - identifiers validated by this module


def filtered_sql(select: str, filter_columns: Sequence[str], order_by: str) -> str:
    """Caller-literal SELECT plus optional-equality filters and order."""
    clauses = [f"(? IS NULL OR {require_qualified(column)} = ?)" for column in filter_columns]
    where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
    return f"{select}{where} ORDER BY {require_order_by(order_by)}"


def asset_row_sql(table: str, allowed: Iterable[str]) -> str:
    """Asset-owned coded row joined to its asset code."""
    name = require_table(table, allowed)
    return (
        f"SELECT {name}.*, assets.code AS asset_code FROM {name}"  # noqa: S608 - identifiers validated by this module
        f" JOIN assets ON assets.id = {name}.asset_id WHERE {name}.code = ?"
    )


def grouped_count_sql(table: str, dimension: str, allowed_dimensions: Iterable[str]) -> str:
    """Count rows grouped by one allowlisted dimension column."""
    column = require_column(dimension, allowed_dimensions)
    return (
        f"SELECT {column} AS name, COUNT(*) AS n FROM {require_table(table)}"  # noqa: S608 - identifiers validated by this module
        " WHERE at >= ? AND at < ? GROUP BY name ORDER BY n DESC, name"
    )


def first_child_code_sql(
    table: str,
    fk_column: str,
    statuses: Sequence[str],
    *,
    status_column: str = "status",
    allowed_fk: Iterable[str] | None = None,
) -> str:
    """First child code for a parent id in one of ``statuses``."""
    placeholders = ", ".join("?" for _ in statuses)
    return (
        f"SELECT code FROM {require_table(table)}"  # noqa: S608 - identifiers validated by this module
        f" WHERE {require_column(fk_column, allowed_fk)} = ?"
        f" AND {require_column(status_column)} IN ({placeholders})"
        " ORDER BY code LIMIT 1"
    )
