"""The dynamic-SQL chokepoint refuses anything off the allowlists."""

from __future__ import annotations

import pytest

from solvara import sqlident
from solvara.errors import ValidationError


def test_tables_must_be_registered() -> None:
    assert sqlident.require_table("sites") == "sites"
    assert sqlident.coded_table("sites") == "sites"
    for bad in ("sites; DROP TABLE sites", "nope", "audit_log"):
        with pytest.raises(ValidationError):
            sqlident.coded_table(bad)
    with pytest.raises(ValidationError):
        sqlident.require_table("sites", allowed=("assets",))


def test_columns_and_qualified_names() -> None:
    assert sqlident.require_column("code") == "code"
    assert sqlident.require_qualified("sites.code") == "sites.code"
    for bad in ("code;--", "Code", "1code", "code name"):
        with pytest.raises(ValidationError):
            sqlident.require_column(bad)
    with pytest.raises(ValidationError):
        sqlident.require_column("secret", allowed=("code",))
    with pytest.raises(ValidationError):
        sqlident.require_qualified("nope.code")
    with pytest.raises(ValidationError):
        sqlident.require_qualified("sites.code; DROP")


def test_order_by_terms() -> None:
    assert sqlident.require_order_by("sites.code, name DESC") == "sites.code, name DESC"
    for bad in ("code; DROP", "code SIDEWAYS", "", "sites.code,"):
        with pytest.raises(ValidationError):
            sqlident.require_order_by(bad)


def test_statement_builders() -> None:
    assert sqlident.insert_sql("sites", ["code", "name"]) == (
        "INSERT INTO sites(code, name) VALUES (?, ?)"
    )
    assert sqlident.update_by_id_sql("sites", ["name"]) == (
        "UPDATE sites SET name = ? WHERE id = ?"
    )
    assert sqlident.select_all_sql("sites") == "SELECT * FROM sites"
    assert sqlident.grouped_count_sql("audit_log", "actor", ("actor",)).startswith(
        "SELECT actor AS name"
    )
    with pytest.raises(ValidationError):
        sqlident.insert_sql("sites", ["code"], allowed_columns=("name",))
    with pytest.raises(ValidationError):
        sqlident.insert_sql("sites", [])
    with pytest.raises(ValidationError):
        sqlident.grouped_count_sql("audit_log", "detail", ("actor",))
    with pytest.raises(ValidationError):
        sqlident.first_child_code_sql(
            "thermal_dispatches", "plant_id", ("draft",), allowed_fk=("receiver_id",)
        )


def test_placeholders_and_in_lists() -> None:
    assert sqlident.placeholders(1) == "?"
    assert sqlident.placeholders(3) == "?, ?, ?"
    with pytest.raises(ValidationError):
        sqlident.placeholders(0)
    assert sqlident.in_list_sql("SELECT code FROM sites WHERE code", 2, " ORDER BY code") == (
        "SELECT code FROM sites WHERE code IN (?, ?) ORDER BY code"
    )
    with pytest.raises(ValidationError):
        sqlident.in_list_sql("SELECT code FROM sites; DROP TABLE sites WHERE code", 1)
    assert sqlident.in_clause_sql(
        "SELECT * FROM soil_records", "soil_records.plot_id", 2, " ORDER BY recorded_on"
    ) == ("SELECT * FROM soil_records WHERE soil_records.plot_id IN (?, ?)" " ORDER BY recorded_on")
    with pytest.raises(ValidationError):
        sqlident.in_clause_sql("SELECT * FROM soil_records", "nope.plot_id", 1)
    with pytest.raises(ValidationError):
        sqlident.in_clause_sql("SELECT * FROM soil_records", "soil_records.plot_id", 0)


def test_pragma_builders() -> None:
    assert sqlident.pragma_sql("integrity_check") == "PRAGMA integrity_check"
    assert sqlident.pragma_sql("user_version") == "PRAGMA user_version"
    for bad in ("writable_schema", "user_version = 99", "integrity_check; DROP"):
        with pytest.raises(ValidationError):
            sqlident.pragma_sql(bad)
    assert sqlident.user_version_sql(63) == "PRAGMA user_version = 63"
    for bad in (-1, 10_001, True):
        with pytest.raises(ValidationError):
            sqlident.user_version_sql(bad)  # type: ignore[arg-type]


def test_joined_select_sql() -> None:
    sql = sqlident.joined_select_sql(
        "soil_records",
        ("light_schedules", "soil_records"),
        "dual_use_plots.code AS plot_code",
        " JOIN dual_use_plots ON dual_use_plots.id = {table}.plot_id",
    )
    assert sql == (
        "SELECT soil_records.*, dual_use_plots.code AS plot_code FROM soil_records"
        " JOIN dual_use_plots ON dual_use_plots.id = soil_records.plot_id"
    )
    with pytest.raises(ValidationError):
        sqlident.joined_select_sql("sites", ("soil_records",), "sites.code", "")
    with pytest.raises(ValidationError):
        sqlident.joined_select_sql("soil_records", ("soil_records",), "x; DROP TABLE sites", "")
    with pytest.raises(ValidationError):
        sqlident.joined_select_sql(
            "soil_records", ("soil_records",), "sites.code", " JOIN {other} ON 1=1"
        )


def test_first_child_code_variants() -> None:
    assert sqlident.first_child_code_sql("p2p_settlements", "trade_id") == (
        "SELECT code FROM p2p_settlements WHERE trade_id = ? ORDER BY code LIMIT 1"
    )
    assert sqlident.first_child_code_sql(
        "des_trains", "plant_id", ("retired",), negate_status=True
    ) == (
        "SELECT code FROM des_trains WHERE plant_id = ?"
        " AND status NOT IN (?) ORDER BY code LIMIT 1"
    )
    assert sqlident.first_child_code_sql("outages", "asset_id", null_column="ends_at") == (
        "SELECT code FROM outages WHERE asset_id = ?" " AND ends_at IS NULL ORDER BY code LIMIT 1"
    )
    assert sqlident.first_child_code_sql(
        "sl_incidents",
        "pack_id",
        ("reported", "resolved"),
        allowed_fk=("pack_id", "deployment_id"),
        equals=("severity",),
    ) == (
        "SELECT code FROM sl_incidents WHERE pack_id = ? AND severity = ?"
        " AND status IN (?, ?) ORDER BY code LIMIT 1"
    )
    with pytest.raises(ValidationError):
        sqlident.first_child_code_sql("sites", "code", allowed_tables=("assets",))
    with pytest.raises(ValidationError):
        sqlident.first_child_code_sql("outages", "asset_id", null_column="ends_at; DROP")


def test_overlap_and_union_builders() -> None:
    assert sqlident.overlap_code_sql(
        "ev_reservations",
        "connector_id",
        ("reserved", "checked_in"),
        allowed_fk=("connector_id", "vehicle_id"),
        start_column="starts_at",
        end_column="ends_at",
    ) == (
        "SELECT code FROM ev_reservations WHERE connector_id = ?"
        " AND status IN (?, ?) AND starts_at < ? AND ? < ends_at"
        " ORDER BY code LIMIT 1"
    )
    open_sql = sqlident.overlap_code_sql(
        "ev_driver_assignments", "driver_id", ("assigned",), open_end=True
    )
    assert "COALESCE(?, '9999-12-31')" in open_sql
    assert "COALESCE(ends_on, '9999-12-31')" in open_sql
    with pytest.raises(ValidationError):
        sqlident.overlap_code_sql(
            "ldes_cycles", "unit_id", ("active",), allowed_tables=("ldes_dispatches",)
        )
    assert sqlident.first_code_union_sql(
        (
            ("charging_sessions", "charger_id", ("active",)),
            ("v2g_dispatches", "charger_id", ("scheduled", "dispatched")),
        ),
        allowed_fk=("charger_id", "vehicle_id"),
    ) == (
        "SELECT code FROM charging_sessions WHERE charger_id = ? AND status IN (?)"
        " UNION ALL SELECT code FROM v2g_dispatches WHERE charger_id = ?"
        " AND status IN (?, ?) ORDER BY code LIMIT 1"
    )
    with pytest.raises(ValidationError):
        sqlident.first_code_union_sql(())
    assert (
        sqlident.where_column_sql(
            "SELECT COUNT(*) AS n FROM charging_sessions", "charger_id", ("charger_id",)
        )
        == "SELECT COUNT(*) AS n FROM charging_sessions WHERE charger_id = ?"
    )
    with pytest.raises(ValidationError):
        sqlident.where_column_sql("SELECT 1 FROM charging_sessions", "vehicle_id", ("charger_id",))


def test_status_count_covering_and_child_status_builders() -> None:
    assert (
        sqlident.status_count_sql("sites")
        == "SELECT status, COUNT(*) AS n FROM sites GROUP BY status"
    )
    assert sqlident.covering_window_sql(
        "cspt_flux_maps", "tower_id", "mapped_on", "expires_on", 1
    ) == (
        "SELECT code, expires_on AS until_on FROM cspt_flux_maps"
        " WHERE tower_id = ? AND status = 'verified'"
        " AND result IN (?) AND mapped_on <= ? AND expires_on >= ?"
        " ORDER BY expires_on DESC LIMIT 1"
    )
    assert sqlident.child_code_by_status_sql("cspt_flux_maps", "tower_id", "recorded") == (
        "SELECT code FROM cspt_flux_maps WHERE tower_id = ?"
        " AND status = 'recorded' ORDER BY code LIMIT 1"
    )
    with pytest.raises(ValidationError):
        sqlident.child_code_by_status_sql("cspt_flux_maps", "tower_id", "x' OR '1")
    with pytest.raises(ValidationError):
        sqlident.status_count_sql("sites; DROP TABLE sites")
    with pytest.raises(ValidationError):
        sqlident.pragma_sql("journal_mode; DROP TABLE sites")
    assert sqlident.pragma_sql("journal_mode") == "PRAGMA journal_mode"
