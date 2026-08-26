"""Direct pins for plain-decimal spelling and commit rollback.

Bulk integer cells already refused ``1_000`` and non-ASCII digits
(``int()`` would read both as numbers), but decimal cells and CLI
amounts went through ``Decimal``, which reads the same spellings
-- so one spreadsheet could have its integer column refused and
its money column silently accepted in a spelling no other column
allows. ``units._parse_decimal`` now refuses underscore and
non-ASCII spellings with the same ``not_a_number`` code, for every
scaled parser. Separately, a failed ``COMMIT`` (deferred
constraint, I/O) left the store connection inside its transaction,
so every later ``BEGIN IMMEDIATE`` failed as nested; the
transaction boundary now rolls back before surfacing the failure,
and the store stays usable.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from solvara import bulk
from solvara.errors import ValidationError
from solvara.store import Store
from solvara.units import (
    parse_energy_wh,
    parse_mass_grams,
    parse_milliunits,
    parse_money_cents,
    parse_optional_money_cents,
    parse_percent_bp,
    parse_power_w,
    parse_price_cents_per_kwh,
    parse_tenths,
    parse_tonnes_grams,
)

# (parser, plain spelling, exact scaled value)
PARSERS = [
    (parse_money_cents, "12.34", 1234),
    (parse_energy_wh, "1.250", 1250),
    (parse_power_w, "499.5", 499_500),
    (parse_price_cents_per_kwh, "0.125", 12_500_000),
    (parse_percent_bp, "87.5", 8750),
    (parse_milliunits, "3.125", 3125),
    (parse_tenths, "43.5", 435),
    (parse_mass_grams, "1250.500", 1_250_500),
    (parse_tonnes_grams, "1.250500", 1_250_500),
]

UNDERSCORE_SPELLINGS = [
    "1_000",
    "1_000.00",
    "_100",
    "100_",
    "1__000",
    "1_.5",
    "1._5",
    "+1_0",
    "-1_0",
    "1e1_0",
]

NON_ASCII_SPELLINGS = [
    "\u0661\u0662.\u0663\u0664",  # Arabic-Indic digits
    "\uff11\uff12.\uff13\uff14",  # fullwidth digits
    "\u0967\u0968.\u0969\u096a",  # Devanagari digits
    "\u221212.34",  # unicode minus
    "12\uff0e34",  # fullwidth full stop
    "1\u0662",
]


@pytest.mark.parametrize(("parser", "plain", "expected"), PARSERS)
def test_plain_decimal_spelling_still_parses_exactly(parser, plain, expected) -> None:  # type: ignore[no-untyped-def]
    assert parser(plain, "amount") == expected
    assert parser(f"  {plain}  ", "amount") == expected
    assert parser(f"+{plain}", "amount") == expected


@pytest.mark.parametrize(("parser", "plain", "expected"), PARSERS)
@pytest.mark.parametrize("spelling", UNDERSCORE_SPELLINGS)
def test_underscore_spelling_refused_by_every_parser(
    parser, plain, expected, spelling
) -> None:  # type: ignore[no-untyped-def]
    with pytest.raises(ValidationError) as exc:
        parser(spelling, "amount")
    assert exc.value.code == "not_a_number"
    assert "amount" in str(exc.value)


@pytest.mark.parametrize(("parser", "plain", "expected"), PARSERS)
@pytest.mark.parametrize("spelling", NON_ASCII_SPELLINGS)
def test_non_ascii_spelling_refused_by_every_parser(
    parser, plain, expected, spelling
) -> None:  # type: ignore[no-untyped-def]
    with pytest.raises(ValidationError) as exc:
        parser(spelling, "amount")
    assert exc.value.code == "not_a_number"


@pytest.mark.parametrize(
    ("spelling", "code"),
    [
        ("", "blank_value"),
        ("   ", "blank_value"),
        ("abc", "not_a_number"),
        ("12,34", "not_a_number"),
        ("0x10", "not_a_number"),
        ("--1", "not_a_number"),
        ("1.2.3", "not_a_number"),
        ("NaN", "not_finite"),
        ("Infinity", "not_finite"),
        ("-Infinity", "not_finite"),
        ("inf", "not_finite"),
    ],
)
def test_other_refusals_keep_their_codes(spelling, code) -> None:  # type: ignore[no-untyped-def]
    with pytest.raises(ValidationError) as exc:
        parse_money_cents(spelling, "amount")
    assert exc.value.code == code


@pytest.mark.parametrize(
    ("spelling", "expected"),
    [
        (".5", 50),
        ("5.", 500),
        ("1e2", 10_000),
        ("1E2", 10_000),
        ("-0.01", -1),
        ("0", 0),
        ("0.00", 0),
        ("00012.340", 1234),
    ],
)
def test_plain_variants_that_were_always_accepted(spelling, expected) -> None:  # type: ignore[no-untyped-def]
    assert parse_money_cents(spelling, "amount") == expected


def test_optional_money_shares_the_spelling_rule() -> None:
    assert parse_optional_money_cents(None, "deductible") is None
    assert parse_optional_money_cents("", "deductible") is None
    assert parse_optional_money_cents("12.34", "deductible") == 1234
    for spelling in ("1_000.00", "\u0661\u0662.\u0663\u0664"):
        with pytest.raises(ValidationError) as exc:
            parse_optional_money_cents(spelling, "deductible")
        assert exc.value.code == "not_a_number"
        assert "deductible" in str(exc.value)


def test_bulk_decimal_cell_refused_like_integer_cell() -> None:
    # The integer wind-direction cell and the decimal metric cells
    # of one weather row now refuse the same spellings.
    header = "code,station,at,wind_dir_deg,wind_speed_ms\n"
    for spelling in ("1_0", "\u0661\u0660"):
        rows = bulk.parse_csv(
            header + f"W-01,ST-01,2027-01-01T00:00:00Z,{spelling},1.5\n",
            "weather",
        )
        assert rows[0][1]["wind_dir_deg"] == spelling
    # parse_csv itself only shapes rows; the typed refusal lands
    # when the row is imported, itemised by line (see bulk tests
    # for the full import path). The parsers behind both cells:
    with pytest.raises(ValidationError) as exc:
        parse_milliunits("1_5", "wind_speed_ms")
    assert exc.value.code == "not_a_number"


def _deferred_store(tmp_path: Path) -> Store:
    store = Store(tmp_path / "commit.db")
    store.execute("CREATE TABLE parent (id INTEGER PRIMARY KEY)")
    store.execute(
        "CREATE TABLE child ("
        "parent_id INTEGER REFERENCES parent(id)"
        " DEFERRABLE INITIALLY DEFERRED)"
    )
    return store


def test_failed_commit_rolls_back_and_store_stays_usable(tmp_path: Path) -> None:
    store = _deferred_store(tmp_path)
    try:
        with pytest.raises(sqlite3.IntegrityError), store.transaction():
            store.execute("INSERT INTO child VALUES (99)")
        assert not store.conn.in_transaction
        assert store.fetch_all("SELECT * FROM child") == []
        # The next transaction begins cleanly instead of failing
        # as nested inside the uncommitted one.
        with store.transaction():
            store.execute("INSERT INTO parent VALUES (1)")
            store.execute("INSERT INTO child VALUES (1)")
        assert store.fetch_all("SELECT * FROM parent") == [{"id": 1}]
        assert store.fetch_all("SELECT * FROM child") == [{"parent_id": 1}]
    finally:
        store.close()


def test_failed_commit_after_good_rows_rolls_back_whole_unit(
    tmp_path: Path,
) -> None:
    store = _deferred_store(tmp_path)
    try:
        with pytest.raises(sqlite3.IntegrityError), store.transaction():
            store.execute("INSERT INTO parent VALUES (1)")
            store.execute("INSERT INTO child VALUES (1)")
            store.execute("INSERT INTO child VALUES (99)")
        # Atomicity: the good rows of the same unit are gone too.
        assert store.fetch_all("SELECT * FROM parent") == []
        assert store.fetch_all("SELECT * FROM child") == []
        assert not store.conn.in_transaction
    finally:
        store.close()


def test_body_failure_still_rolls_back_and_store_stays_usable(
    tmp_path: Path,
) -> None:
    store = _deferred_store(tmp_path)
    try:
        with pytest.raises(RuntimeError), store.transaction():
            store.execute("INSERT INTO parent VALUES (1)")
            raise RuntimeError("boom")
        assert store.fetch_all("SELECT * FROM parent") == []
        assert not store.conn.in_transaction
        with store.transaction():
            store.execute("INSERT INTO parent VALUES (2)")
        assert store.fetch_all("SELECT * FROM parent") == [{"id": 2}]
    finally:
        store.close()


def test_nested_transaction_joins_outer_and_commits_once(
    tmp_path: Path,
) -> None:
    store = _deferred_store(tmp_path)
    try:
        with store.transaction():
            store.execute("INSERT INTO parent VALUES (1)")
            with store.transaction():
                store.execute("INSERT INTO child VALUES (1)")
            assert store.conn.in_transaction
        assert not store.conn.in_transaction
        assert store.fetch_all("SELECT * FROM child") == [{"parent_id": 1}]
    finally:
        store.close()


def test_audit_outside_transaction_is_refused(tmp_path: Path) -> None:
    store = Store(tmp_path / "audit.db")
    try:
        with pytest.raises(ValidationError) as exc:
            store.audit("ops.lead", "thing.add", "thing", "T-01")
        assert exc.value.code == "audit_outside_tx"
    finally:
        store.close()
