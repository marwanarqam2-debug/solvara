"""Round 108: structural bulk-CSV defects refuse whole, typed.

A repeated header column used to keep only its last values, a row
wider than the header silently dropped its extra fields, an
oversize field escaped as the csv module's own error (an internal
error at the CLI), and reported line numbers drifted after blank
lines and quoted newlines. Each shape is now a typed ``bad_csv``
before any row lands, and failure lines are physical lines.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from solvara.bulk import parse_csv
from solvara.errors import ValidationError
from tests.conftest import Runner, add_generation_meter, ok

HEADER = "meter,at,cumulative_kwh\n"
GOOD = "M-GEN-01,2026-01-01T00:00:00Z,100\n"


def _bad_csv(text: str) -> str:
    with pytest.raises(ValidationError) as raised:
        parse_csv(text, "readings")
    assert raised.value.code == "bad_csv"
    return str(raised.value)


def test_duplicate_header_column_refuses_instead_of_dropping_values() -> None:
    message = _bad_csv("meter,meter,at,cumulative_kwh\nM-01,M-02,2026-01-01T00:00:00Z,1\n")
    assert "meter" in message
    # Spacing does not disguise a repeat, and repeats of optional
    # columns count too.
    _bad_csv("meter,at,cumulative_kwh, note ,note\nM-01,2026-01-01T00:00:00Z,1,a,b\n")


def test_row_wider_than_header_refuses_instead_of_dropping_fields() -> None:
    message = _bad_csv(HEADER + "M-01,2026-01-01T00:00:00Z,1,EXTRA\n")
    assert "line 2" in message
    # A trailing comma's empty extra field stays tolerated.
    rows = parse_csv(HEADER + "M-01,2026-01-01T00:00:00Z,1,\n", "readings")
    assert rows[0][1]["meter"] == "M-01"


def test_oversize_field_is_bad_csv_not_a_csv_module_crash() -> None:
    _bad_csv("meter,at,cumulative_kwh,note\nM-01,2026-01-01T00:00:00Z,1," + "x" * 200_000 + "\n")
    _bad_csv("meter,at,cumulative_kwh," + "x" * 200_000 + "\nM-01,2026-01-01T00:00:00Z,1,y\n")


def test_nul_bytes_are_bad_csv() -> None:
    _bad_csv(HEADER + "M-01,2026-01-01T00:00:00Z,1\x00\n")
    _bad_csv("meter,at,cumulative_kwh,note\nM-01,2026-01-01T00:00:00Z,1,a\x00b\n")


def test_line_numbers_are_physical_after_blanks_and_quoted_newlines() -> None:
    rows = parse_csv(HEADER + "\n" + GOOD + "\nM-GEN-01,bad,2\n", "readings")
    assert [line for line, _ in rows] == [3, 5]
    quoted = parse_csv(
        "meter,at,cumulative_kwh,note\n"
        'M-GEN-01,2026-01-01T00:00:00Z,100,"first\nsecond"\n'
        "M-GEN-01,bad,2,x\n",
        "readings",
    )
    assert [line for line, _ in quoted] == [2, 4]
    assert quoted[0][1]["note"] == "first\nsecond"


def test_structural_refusal_writes_nothing_at_the_cli(seeded: Runner, tmp_path: Path) -> None:
    add_generation_meter(seeded)
    path = tmp_path / "wide.csv"
    path.write_text(HEADER + GOOD + "M-GEN-01,2026-01-02T00:00:00Z,250,EXTRA\n", encoding="utf-8")
    status, payload, _ = seeded("bulk-import", "readings", str(path))
    assert (status, payload["error"]) == (2, "bad_csv")  # type: ignore[index]
    # The good first row did not land either: parsing precedes import.
    assert ok(seeded, "status")["counts"]["readings"] == 0


def test_failure_line_points_at_the_spreadsheet_row(seeded: Runner, tmp_path: Path) -> None:
    add_generation_meter(seeded)
    path = tmp_path / "gaps.csv"
    path.write_text(HEADER + "\n" + GOOD + "\nM-GEN-01,not-a-time,250\n", encoding="utf-8")
    status, payload, _ = seeded("bulk-import", "readings", str(path))
    assert status == 1  # partial: one good row, one failure
    result = payload["bulk_import"]  # type: ignore[index]
    assert (result["imported"], result["failed"]) == (1, 1)
    assert result["failures"][0]["line"] == 5


def test_boolean_and_integer_cells_refuse_misspellings(seeded: Runner, tmp_path: Path) -> None:
    # "treu" used to read as False: the lease landed with no renewal
    # option instead of failing its row. Underscore integers and an
    # unknown kind through the direct API refuse typed too.
    path = tmp_path / "leases.csv"
    path.write_text(
        "code,site,landlord,parcel,area_m2,starts_on,ends_on,annual_rent_usd,renewal_option\n"
        "LSE-B9,SITE-01,AcmeFarms,P-B9,40000,2026-01-01,2031-01-01,9000,treu\n"
        "LSE-B8,SITE-01,AcmeFarms,P-B8,40_000,2026-01-01,2031-01-01,9000,yes\n",
        encoding="utf-8",
    )
    status, payload, _ = seeded("bulk-import", "leases", str(path))
    assert status == 1
    result = payload["bulk_import"]  # type: ignore[index]
    assert result["imported"] == 0
    assert [f["error"] for f in result["failures"]] == ["bad_boolean", "not_a_number"]
    from solvara.bulk import import_rows
    from solvara.store import Store

    with Store(tmp_path / "direct.db") as store:
        store.migrate()
        with pytest.raises(ValidationError) as raised:
            import_rows(store, "ops.lead", kind="nope", rows=[])
    assert raised.value.code == "bad_kind"
