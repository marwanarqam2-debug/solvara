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
