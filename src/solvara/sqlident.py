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
    if len(set(columns)) != len(columns):
        raise ValidationError("duplicate columns supplied", code="unknown_column")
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
    clauses.append(f"status IN ({placeholders(status_count)})")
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
    statuses: Sequence[str] = (),
    *,
    status_column: str = "status",
    allowed_fk: Iterable[str] | None = None,
    allowed_tables: Iterable[str] | None = None,
    negate_status: bool = False,
    null_column: str | None = None,
    equals: Sequence[str] = (),
) -> str:
    """First child code for a parent id, optionally status-filtered.

    Parameters are (parent id, *equals values, *statuses). With no
    ``statuses`` the status predicate is omitted; ``negate_status``
    turns it into NOT IN (open = not yet in a terminal state);
    ``null_column`` adds ``<column> IS NULL`` (open-ended rows);
    ``equals`` names extra columns bound to equality parameters.
    Every identifier is validated here; statuses and values are
    always bound, never interpolated as literals.
    """
    clauses = [f"{require_column(fk_column, allowed_fk)} = ?"]
    clauses.extend(f"{require_column(column)} = ?" for column in equals)
    if statuses:
        marks = ", ".join("?" for _ in statuses)
        verb = "NOT IN" if negate_status else "IN"
        clauses.append(f"{require_column(status_column)} {verb} ({marks})")
    if null_column is not None:
        clauses.append(f"{require_column(null_column)} IS NULL")
    return (
        f"SELECT code FROM {require_table(table, allowed_tables)}"  # noqa: S608 - identifiers validated by this module
        f" WHERE {' AND '.join(clauses)} ORDER BY code LIMIT 1"
    )


def placeholders(count: int) -> str:
    """Bound-parameter placeholders for an IN list of ``count`` values.

    The count is the only thing interpolated, and it is rendered as
    that many ``?`` marks, never as a number, so no caller value can
    reach the statement text through an IN list.
    """
    if isinstance(count, bool) or not isinstance(count, int) or count < 1:
        raise ValidationError("empty IN list", code="unknown_column")
    return ", ".join("?" for _ in range(count))


_PRAGMAS = frozenset(
    {
        "integrity_check",
        "foreign_key_check",
        "user_version",
        "page_count",
        "page_size",
        "freelist_count",
        "journal_mode",
        "foreign_keys",
        "synchronous",
        "busy_timeout",
        "encoding",
    }
)


def pragma_sql(name: str) -> str:
    """PRAGMA read for one allowlisted pragma name."""
    if name not in _PRAGMAS:
        raise ValidationError(f"unknown pragma: {name}", code="unknown_table")
    return f"PRAGMA {name}"


def user_version_sql(version: int) -> str:
    """PRAGMA user_version write; the version must be a plain int.

    SQLite cannot bind a pragma value, so the integer is range-checked
    and rendered in decimal here, the one place that may do so.
    """
    if isinstance(version, bool) or not isinstance(version, int) or not 0 <= version <= 10_000:
        raise ValidationError(f"bad schema version: {version!r}", code="unknown_table")
    return f"PRAGMA user_version = {version:d}"


def _literal_fragment(fragment: str, what: str) -> str:
    """Refuse a caller-literal SQL fragment carrying statement breaks."""
    if ";" in fragment or "--" in fragment or "/*" in fragment:
        raise ValidationError(f"bad {what} fragment", code="unknown_column")
    return fragment


def joined_select_sql(
    table: str,
    allowed_tables: Iterable[str],
    extra_columns: str,
    joins: str,
) -> str:
    """``SELECT table.*, <extra> FROM table <joins>`` for one register.

    ``extra_columns`` and ``joins`` are fixed literals in the calling
    module; ``{table}`` inside ``joins`` is the only substitution and
    it is filled with the allowlist-validated table name, so a caller
    cannot smuggle an identifier past the registry through either
    fragment (statement breaks are refused outright).
    """
    name = require_table(table, allowed_tables)
    _literal_fragment(extra_columns, "column")
    _literal_fragment(joins, "join")
    rendered = joins.replace("{table}", name)
    if "{" in rendered or "}" in rendered:
        raise ValidationError("bad join fragment", code="unknown_column")
    return f"SELECT {name}.*, {extra_columns} FROM {name}{rendered}"  # noqa: S608 - identifiers validated by this module


def in_clause_sql(select: str, column: str, count: int, tail: str = "") -> str:
    """Caller-literal SELECT filtered to ``column IN (?, ...)``.

    The batched-report shape: one query for many parent ids instead
    of one query per parent. ``column`` is a qualified identifier
    checked against the table registry; ``select`` and ``tail`` are
    fixed literals in the calling module (extra predicates, ORDER
    BY), refused if they carry statement breaks. Values stay bound.
    """
    _literal_fragment(select, "select")
    _literal_fragment(tail, "tail")
    return f"{select} WHERE {require_qualified(column)} IN ({placeholders(count)}){tail}"


def overlap_code_sql(
    table: str,
    fk_column: str,
    statuses: Sequence[str],
    *,
    allowed_tables: Iterable[str] | None = None,
    allowed_fk: Iterable[str] | None = None,
    start_column: str = "starts_on",
    end_column: str = "ends_on",
    open_end: bool = False,
) -> str:
    """First live child whose [start, end) window overlaps the probe.

    Parameters are (parent id, *statuses, probe end, probe start).
    With ``open_end`` a NULL end (stored or probed) reads as the
    far future, for open-ended assignments; otherwise both bounds
    are required columns compared directly.
    """
    name = require_table(table, allowed_tables)
    fk = require_column(fk_column, allowed_fk)
    start = require_column(start_column)
    end = require_column(end_column)
    if open_end:
        window = f"{start} < COALESCE(?, '9999-12-31') AND ? < COALESCE({end}, '9999-12-31')"
    else:
        window = f"{start} < ? AND ? < {end}"
    return (
        f"SELECT code FROM {name} WHERE {fk} = ?"  # noqa: S608 - identifiers validated by this module
        f" AND status IN ({placeholders(len(statuses))})"
        f" AND {window} ORDER BY code LIMIT 1"
    )


def first_code_union_sql(
    parts: Sequence[tuple[str, str, Sequence[str]]],
    *,
    allowed_fk: Iterable[str] | None = None,
) -> str:
    """First live child code across several tables sharing one FK.

    Each part is (table, fk column, live statuses); parameters are
    (parent id, *statuses) per part, in order. The UNION keeps the
    single-statement shape callers used to hand-roll per table.
    """
    if not parts:
        raise ValidationError("no union parts", code="unknown_table")
    selects = []
    for table, fk_column, statuses in parts:
        selects.append(
            f"SELECT code FROM {require_table(table)}"  # noqa: S608 - identifiers validated by this module
            f" WHERE {require_column(fk_column, allowed_fk)} = ?"
            f" AND status IN ({placeholders(len(statuses))})"
        )
    return " UNION ALL ".join(selects) + " ORDER BY code LIMIT 1"


def where_column_sql(select: str, column: str, allowed_columns: Iterable[str]) -> str:
    """Caller-literal SELECT plus ``WHERE <allowlisted column> = ?``."""
    _literal_fragment(select, "select")
    return f"{select} WHERE {require_column(column, allowed_columns)} = ?"


def in_list_sql(prefix: str, count: int, tail: str = "") -> str:
    """Caller-literal prefix ending in a column, plus ``IN (?, ...)``.

    For predicates like ``direction IN (...)`` inside an otherwise
    fixed statement: the fragments are literals in the calling
    module, refused if they carry statement breaks, and the values
    themselves stay bound parameters.
    """
    _literal_fragment(prefix, "select")
    _literal_fragment(tail, "tail")
    return f"{prefix} IN ({placeholders(count)}){tail}"


def status_count_sql(table: str) -> str:
    """Row counts grouped by the table's ``status`` column."""
    return f"SELECT status, COUNT(*) AS n FROM {require_table(table)} GROUP BY status"  # noqa: S608 - identifiers validated by this module


def covering_window_sql(
    table: str,
    fk_column: str,
    start_column: str,
    end_column: str,
    result_count: int,
) -> str:
    """Latest verified child whose [start, end] window covers a day.

    Parameters are (parent id, *results, day, day). The result
    values stay bound; only validated identifiers are interpolated.
    """
    name = require_table(table)
    fk = require_column(fk_column)
    start = require_column(start_column)
    end = require_column(end_column)
    return (
        f"SELECT code, {end} AS until_on FROM {name}"  # noqa: S608 - identifiers validated by this module
        f" WHERE {fk} = ? AND status = 'verified'"
        f" AND result IN ({placeholders(result_count)}) AND {start} <= ? AND {end} >= ?"
        f" ORDER BY {end} DESC LIMIT 1"
    )


def child_code_by_status_sql(table: str, fk_column: str, status: str) -> str:
    """First child code in one status, bound to the parent id only.

    The retire-blocker shape: ``entity.require_no_blockers`` binds
    exactly one parameter (the parent id) per query, so the status
    cannot be a bound value here. It is therefore validated as a
    plain lowercase identifier — the only shape a status literal
    in this codebase has — before being rendered quoted, in this
    module only. Anything else is refused, never escaped-and-hoped.
    """
    if not _IDENT_RE.match(status):
        raise ValidationError(f"unknown status: {status}", code="unknown_column")
    name = require_table(table)
    fk = require_column(fk_column)
    return (
        f"SELECT code FROM {name} WHERE {fk} = ?"  # noqa: S608 - identifiers validated by this module
        f" AND status = '{status}' ORDER BY code LIMIT 1"
    )
