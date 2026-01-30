"""File exchange refuses undecodable files with typed errors.

Round 105: a binary export or bulk CSV used to escape as
``internal_error`` (an uncaught UnicodeDecodeError at the CLI
crash boundary), and a UTF-8 byte-order mark glued itself to the
first CSV header name so spreadsheet exports read as missing
that column. Both shapes now answer through the real entry
point with the typed code, exit 2, and nothing written; BOM
exports and BOM CSVs import exactly.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from solvara.bulk import parse_csv
from solvara.errors import ValidationError
from tests.conftest import Runner, add_generation_meter, ok

BINARY = b"\xff\xfe\x00\x01\x89PNG\r\n\x1a\nnot text at all"


def _counts(run: Runner) -> dict:  # type: ignore[type-arg]
    return ok(run, "status")["counts"]


def _error(run: Runner, *argv: str) -> tuple[int, str]:
    status, payload, _ = run(*argv)
    return status, payload["error"]  # type: ignore[index,return-value]


@pytest.mark.parametrize("command", ["verify", "import"])
def test_binary_export_is_bad_export_not_a_crash(
    seeded: Runner, tmp_path: Path, command: str
) -> None:
    before = _counts(seeded)
    path = tmp_path / "binary.json"
    path.write_bytes(BINARY)
    assert _error(seeded, command, str(path)) == (2, "bad_export")
    assert _counts(seeded) == before


def test_binary_export_dry_run_is_also_typed(seeded: Runner, tmp_path: Path) -> None:
    path = tmp_path / "binary.json"
    path.write_bytes(BINARY)
    assert _error(seeded, "import", str(path), "--dry-run") == (2, "bad_export")


def test_truncated_utf8_export_is_bad_export(seeded: Runner, tmp_path: Path) -> None:
    # A multi-byte character cut in half by truncation.
    path = tmp_path / "cut.json"
    path.write_bytes('{"schema_version": 82, "note": "caf'.encode() + b"\xc3")
    assert _error(seeded, "verify", str(path)) == (2, "bad_export")


@pytest.mark.parametrize("command", ["verify", "import"])
def test_missing_and_directory_exports_are_bad_export(
    seeded: Runner, tmp_path: Path, command: str
) -> None:
    assert _error(seeded, command, str(tmp_path / "nope.json")) == (2, "bad_export")
    assert _error(seeded, command, str(tmp_path)) == (2, "bad_export")


def test_bom_export_verifies_and_dry_run_imports(seeded: Runner, tmp_path: Path) -> None:
    exported = tmp_path / "export.json"
    ok(seeded, f"export {exported}")
    bom = tmp_path / "export-bom.json"
    bom.write_bytes(b"\xef\xbb\xbf" + exported.read_bytes())
    status, payload, _ = seeded("verify", str(bom))
    assert status == 0, payload
    assert payload["verify"]["valid"] is True  # type: ignore[index]
    assert payload["verify"]["checksum"] == "match"  # type: ignore[index]
    status, payload, _ = seeded("import", str(bom), "--dry-run")
    # Rows already exist, so the dry run reports partial (exit 1)
    # rather than refusing the document itself.
    assert status == 1, payload
    assert payload["import"]["dry_run"] is True  # type: ignore[index]


def test_binary_csv_is_bad_csv_not_a_crash(seeded: Runner, tmp_path: Path) -> None:
    add_generation_meter(seeded)
    before = _counts(seeded)
    path = tmp_path / "binary.csv"
    path.write_bytes(BINARY)
    assert _error(seeded, "bulk-import", "readings", str(path)) == (2, "bad_csv")
    assert _counts(seeded) == before


def test_csv_with_binary_row_is_bad_csv_and_writes_nothing(
    seeded: Runner, tmp_path: Path
) -> None:
    add_generation_meter(seeded)
    path = tmp_path / "mixed.csv"
    path.write_bytes(
        b"meter,at,cumulative_kwh\n"
        b"M-GEN-01,2026-01-01T00:00:00Z,100\n"
        b"M-GEN-01,\xff\xfe,200\n"
    )
    assert _error(seeded, "bulk-import", "readings", str(path)) == (2, "bad_csv")
    assert _counts(seeded)["readings"] == 0


def test_missing_and_directory_csv_are_not_found(seeded: Runner, tmp_path: Path) -> None:
    assert _error(seeded, "bulk-import", "readings", str(tmp_path / "nope.csv")) == (
        2,
        "not_found",
    )
    assert _error(seeded, "bulk-import", "readings", str(tmp_path)) == (2, "not_found")


def test_bom_csv_imports_exactly(seeded: Runner, tmp_path: Path) -> None:
    add_generation_meter(seeded)
    path = tmp_path / "bom.csv"
    path.write_bytes(
        b"\xef\xbb\xbfmeter,at,cumulative_kwh\r\n"
        b"M-GEN-01,2026-01-01T00:00:00Z,100\r\n"
        b"M-GEN-01,2026-01-02T00:00:00Z,250\r\n"
    )
    status, payload, _ = seeded("bulk-import", "readings", str(path))
    assert status == 0, payload
    result = payload["bulk_import"]  # type: ignore[index]
    assert (result["rows"], result["imported"], result["failed"]) == (2, 2, 0)
    listed = ok(seeded, "reading list M-GEN-01")
    assert [row["cumulative_wh"] for row in listed["readings"]] == [100_000, 250_000]


def test_bom_csv_first_column_is_not_missing_at_the_seam() -> None:
    rows = parse_csv(
        "\ufeffmeter,at,cumulative_kwh\nM-01,2026-01-01T00:00:00Z,10\n",
        "readings",
    )
    assert rows == [(2, {"meter": "M-01", "at": "2026-01-01T00:00:00Z", "cumulative_kwh": "10"})]


def test_bom_only_csv_has_no_header() -> None:
    with pytest.raises(ValidationError) as raised:
        parse_csv("\ufeff", "readings")
    assert raised.value.code == "bad_csv"


def test_bom_json_document_at_the_seam(seeded: Runner, tmp_path: Path) -> None:
    # A BOM in front of an otherwise valid empty-tables document
    # reaches schema checking instead of failing to decode.
    path = tmp_path / "bom.json"
    document = {"schema_version": 999, "tables": {}, "checksum": "x"}
    path.write_bytes(b"\xef\xbb\xbf" + json.dumps(document).encode())
    assert _error(seeded, "verify", str(path)) == (2, "schema_mismatch")
