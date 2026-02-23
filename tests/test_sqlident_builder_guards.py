"""Statement-builder guards in the dynamic-SQL chokepoint.

Every identifier interpolated into a statement passes through
``sqlident``; the builders must refuse shapes that would otherwise
reach SQLite as syntax errors or silently wrong SQL. In particular
``overlap_sql`` hand-rolled its ``IN (...)`` placeholders, so a
zero status count produced ``status IN ()``; duplicate insert
columns produced a statement SQLite rejects; and ``placeholders``
accepted booleans/floats that ``range`` would crash or misread.
All of those are typed ``unknown_column`` refusals now, while the
ordinary builder output is pinned byte for byte.
"""

from __future__ import annotations

from collections.abc import Callable

import pytest

from solvara import sqlident
from solvara.errors import ValidationError


def _refused(build: Callable[[], str]) -> str:
    with pytest.raises(ValidationError) as caught:
        build()
    return caught.value.code


def test_overlap_sql_shape_and_status_count_guard() -> None:
    sql = sqlident.overlap_sql("land_leases", ["parcel_ref"], 2)
    assert sql == (
        "SELECT code FROM land_leases WHERE parcel_ref = ?"
        " AND status IN (?, ?) AND starts_on < ? AND ? < ends_on"
        " AND id != ? LIMIT 1"
    )
    # No equality filters: the status clause leads.
    assert sqlident.overlap_sql("land_leases", [], 1) == (
        "SELECT code FROM land_leases WHERE status IN (?)"
        " AND starts_on < ? AND ? < ends_on AND id != ? LIMIT 1"
    )
    # Custom range columns are honoured and validated.
    custom = sqlident.overlap_sql(
        "ev_reservations", ["connector_id"], 1, start_column="starts_at", end_column="ends_at"
    )
    assert "starts_at < ? AND ? < ends_at" in custom
    # A zero/negative/bool status count can never build ``IN ()``.
    for bad_count in (0, -1, True, False):
        assert (
            _refused(lambda count=bad_count: sqlident.overlap_sql("land_leases", [], count))
            == "unknown_column"
        )
    # Uncoded tables and bad identifiers are refused before building.
    assert _refused(lambda: sqlident.overlap_sql("audit_log", [], 1)) == "unknown_table"
    assert _refused(lambda: sqlident.overlap_sql("land_leases", ["x; DROP"], 1)) == (
        "unknown_column"
    )
    assert (
        _refused(lambda: sqlident.overlap_sql("land_leases", [], 1, start_column="a b"))
        == "unknown_column"
    )


def test_placeholders_count_guard() -> None:
    assert sqlident.placeholders(1) == "?"
    assert sqlident.placeholders(4) == "?, ?, ?, ?"
    for bad in (0, -3, True, False, 1.5, "3", None):
        assert _refused(lambda count=bad: sqlident.placeholders(count)) == "unknown_column"  # type: ignore[arg-type]


def test_duplicate_columns_are_refused() -> None:
    assert sqlident.insert_sql("sites", ["code", "name"]) == (
        "INSERT INTO sites(code, name) VALUES (?, ?)"
    )
    assert _refused(lambda: sqlident.insert_sql("sites", ["code", "code"])) == "unknown_column"
    assert _refused(lambda: sqlident.insert_sql("sites", ["code", "name", "code"])) == (
        "unknown_column"
    )
    assert sqlident.update_by_id_sql("sites", ["name", "kind"]) == (
        "UPDATE sites SET name = ?, kind = ? WHERE id = ?"
    )
    assert _refused(lambda: sqlident.update_by_id_sql("sites", ["name", "name"])) == (
        "unknown_column"
    )
    # Empty column lists keep their existing refusal.
    assert _refused(lambda: sqlident.insert_sql("sites", [])) == "unknown_column"
    assert _refused(lambda: sqlident.update_by_id_sql("sites", [])) == "unknown_column"


def test_allowlist_guards_on_builders() -> None:
    assert _refused(lambda: sqlident.insert_sql("sites", ["code"], allowed_tables=("assets",))) == (
        "unknown_table"
    )
    assert (
        _refused(lambda: sqlident.insert_sql("sites", ["secret"], allowed_columns=("code", "name")))
        == "unknown_column"
    )
    assert _refused(lambda: sqlident.select_all_sql("sites; DROP TABLE sites")) == "unknown_table"
    assert _refused(lambda: sqlident.count_sql("nope")) == "unknown_table"
    assert _refused(lambda: sqlident.code_exists_sql("audit_log")) == "unknown_table"
    assert sqlident.code_exists_sql("sites") == "SELECT id FROM sites WHERE code = ?"
    assert sqlident.code_lookup_sql("SELECT * FROM sites", "sites") == (
        "SELECT * FROM sites WHERE sites.code = ?"
    )
    assert _refused(lambda: sqlident.code_lookup_sql("SELECT * FROM x", "audit_log")) == (
        "unknown_table"
    )


def test_filtered_sql_order_and_filter_guards() -> None:
    sql = sqlident.filtered_sql(
        "SELECT * FROM sites", ["sites.kind", "sites.status"], "sites.code DESC, name"
    )
    assert sql == (
        "SELECT * FROM sites WHERE (? IS NULL OR sites.kind = ?)"
        " AND (? IS NULL OR sites.status = ?) ORDER BY sites.code DESC, name"
    )
    # No filters: no WHERE clause is emitted at all.
    assert sqlident.filtered_sql("SELECT * FROM sites", [], "code") == (
        "SELECT * FROM sites ORDER BY code"
    )
    assert _refused(
        lambda: sqlident.filtered_sql("SELECT * FROM sites", ["nope.kind"], "code")
    ) == ("unknown_column")
    assert _refused(lambda: sqlident.filtered_sql("SELECT * FROM sites", [], "code; DROP")) == (
        "unknown_column"
    )
    assert _refused(lambda: sqlident.require_order_by("")) == "unknown_column"
    assert _refused(lambda: sqlident.require_order_by("code,")) == "unknown_column"
    assert sqlident.require_order_by(" code  asc , sites.name ") == "code ASC, sites.name"


def test_in_list_and_union_guards() -> None:
    assert sqlident.in_list_sql("SELECT code FROM sites WHERE kind", 2, " ORDER BY code") == (
        "SELECT code FROM sites WHERE kind IN (?, ?) ORDER BY code"
    )
    assert _refused(lambda: sqlident.in_list_sql("SELECT code FROM sites WHERE kind", 0)) == (
        "unknown_column"
    )
    assert _refused(lambda: sqlident.in_list_sql("SELECT 1; DROP TABLE sites WHERE kind", 1)) == (
        "unknown_column"
    )
    union = sqlident.first_code_union_sql(
        [("sites", "site_id", ("active",)), ("assets", "site_id", ("operating", "installed"))]
    )
    assert union == (
        "SELECT code FROM sites WHERE site_id = ? AND status IN (?)"
        " UNION ALL SELECT code FROM assets WHERE site_id = ?"
        " AND status IN (?, ?) ORDER BY code LIMIT 1"
    )
    assert _refused(lambda: sqlident.first_code_union_sql([])) == "unknown_table"
    # A part with no live statuses can never build ``IN ()`` either.
    assert (
        _refused(lambda: sqlident.first_code_union_sql([("sites", "site_id", ())]))
        == "unknown_column"
    )


def test_pragma_and_version_guards() -> None:
    assert sqlident.pragma_sql("foreign_key_check") == "PRAGMA foreign_key_check"
    assert _refused(lambda: sqlident.pragma_sql("writable_schema")) == "unknown_table"
    assert sqlident.user_version_sql(86) == "PRAGMA user_version = 86"
    for bad in (-1, 10_001, True, 1.5, "86"):
        assert _refused(lambda version=bad: sqlident.user_version_sql(version)) == "unknown_table"  # type: ignore[arg-type]
