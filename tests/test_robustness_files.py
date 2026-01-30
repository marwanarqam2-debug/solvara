"""Robustness of file exchange: bulk CSV, export/import, backup.

Files arrive from spreadsheets, other tools and other machines, so
they arrive with CRLF endings, quoted commas, blank lines, stray
columns, truncation and outright corruption. These suites prove
the tolerant shapes import exactly, the corrupt shapes refuse
cleanly with a typed error and write nothing, the bulk row cap is
enforced before any row lands, and a backup taken at feed scale
restores to a database that answers with the same counts.
"""

from __future__ import annotations

import json
import time
from pathlib import Path

from solvara.bulk import parse_csv
from solvara.errors import ValidationError
from solvara.schema import SCHEMA_VERSION
from solvara.store import Store
from tests.conftest import Runner, add_generation_meter, ok


def counts(run: Runner) -> dict:  # type: ignore[type-arg]
    return ok(run, "status")["counts"]


def test_bulk_csv_tolerant_shapes_import_exactly(seeded: Runner, tmp_path: Path) -> None:
    add_generation_meter(seeded)
    # CRLF endings, spaces around headers and values, a quoted note
    # containing commas and quotes, blank lines between rows, and a
    # trailing extra column the importer does not know.
    path = tmp_path / "messy.csv"
    path.write_bytes(
        b" meter , at , cumulative_kwh , note , spreadsheet_junk \r\n"
        b'M-GEN-01,2026-01-01T00:00:00Z,100,"start, ""quoted""",x\r\n'
        b"\r\n"
        b" M-GEN-01 , 2026-01-02T00:00:00Z , 250 , plain , y \r\n"
        b",,,,\r\n"
        b"M-GEN-01,2026-01-03T00:00:00Z,400,,z\r\n"
    )
    status, payload, _ = seeded("bulk-import", "readings", str(path))
    assert status == 0, payload
    result = payload["bulk_import"]  # type: ignore[index]
    assert result["rows"] == 3 and result["imported"] == 3 and result["failed"] == 0
    listed = ok(seeded, "reading list M-GEN-01")
    assert [row["cumulative_wh"] for row in listed["readings"]] == [
        100_000,
        250_000,
        400_000,
    ]
    assert listed["readings"][0]["note"] == 'start, "quoted"'


def test_bulk_csv_row_cap_refuses_before_writing(seeded: Runner, tmp_path: Path) -> None:
    add_generation_meter(seeded)
    path = tmp_path / "huge.csv"
    lines = ["meter,at,cumulative_kwh"]
    lines += ["M-GEN-01,2026-01-01T00:00:00Z,1"] * 10_001
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    before = counts(seeded)
    status, payload, _ = seeded("bulk-import", "readings", str(path))
    assert (status, payload["error"]) == (2, "too_many_rows")  # type: ignore[index]
    assert counts(seeded)["readings"] == before["readings"] == 0
    # Exactly at the cap parses; one over refuses at the seam too.
    at_cap = "meter,at,cumulative_kwh\n" + "M,2026-01-01T00:00:00Z,1\n" * 10_000
    assert len(parse_csv(at_cap, "readings")) == 10_000
    try:
        parse_csv(at_cap + "M,2026-01-01T00:00:00Z,1\n", "readings")
    except ValidationError as exc:
        assert exc.code == "too_many_rows"
    else:  # pragma: no cover - the cap must refuse
        raise AssertionError("10,001 rows parsed without refusal")


def test_corrupt_export_files_refuse_and_write_nothing(seeded: Runner, tmp_path: Path) -> None:
    before = counts(seeded)
    shapes = {
        "empty.json": b"",
        "truncated.json": f'{{"schema_version": {SCHEMA_VERSION}, "tables": {{"sites": ['.encode(),
        "list.json": b"[1, 2, 3]",
        "scalar.json": b'"just a string"',
        "binary.json": b"\xff\xfe\x00\x01not json at all",
        "unknown-table.json": json.dumps(
            {"schema_version": SCHEMA_VERSION, "tables": {"nope": []}, "checksum": "x"}
        ).encode(),
        "wrong-schema.json": json.dumps(
            {"schema_version": 999, "tables": {}, "checksum": "x"}
        ).encode(),
    }
    for name, data in shapes.items():
        path = tmp_path / name
        path.write_bytes(data)
        for command in ("verify", "import"):
            status, payload, _ = seeded(command, str(path))
            assert status == 2, (name, command, payload)
            # Even the binary shape is a typed refusal now; an
            # internal_error here would be a crash, not an answer.
            assert payload["error"] in {  # type: ignore[index]
                "bad_export",
                "schema_mismatch",
            }, (name, command, payload)
    after = counts(seeded)
    assert after["sites"] == before["sites"] == 1
    assert after["assets"] == before["assets"] == 2
    assert after["audit_log"] == before["audit_log"]


def test_corrupt_bulk_and_backup_files_refuse(seeded: Runner, tmp_path: Path) -> None:
    add_generation_meter(seeded)
    before = counts(seeded)
    binary_csv = tmp_path / "binary.csv"
    binary_csv.write_bytes(b"meter,at,cumulative_kwh\nM-GEN-01,\xff\xfe,1\n")
    status, payload, _ = seeded("bulk-import", "readings", str(binary_csv))
    assert (status, payload["error"]) == (2, "bad_csv")  # type: ignore[index]
    header_only = tmp_path / "header.csv"
    header_only.write_text("meter,at,cumulative_kwh\n", encoding="utf-8")
    status, payload, _ = seeded("bulk-import", "readings", str(header_only))
    assert status == 0
    assert payload["bulk_import"]["rows"] == 0  # type: ignore[index]
    assert payload["bulk_import"]["imported"] == 0  # type: ignore[index]
    assert counts(seeded)["readings"] == before["readings"] == 0

    junk = tmp_path / "junk.db"
    junk.write_bytes(b"this is not a sqlite database" * 64)
    target = tmp_path / "restored.db"
    status, payload, _ = seeded("restore", str(junk), "--to", str(target))
    assert status == 2
    assert payload["error"] == "environment_error"  # type: ignore[index]
    assert not target.exists()
    status, payload, _ = seeded("restore", str(tmp_path / "missing.db"), "--to", str(target))
    assert status == 2 and not target.exists()


def test_backup_restore_and_export_at_feed_scale(seeded: Runner, tmp_path: Path) -> None:
    add_generation_meter(seeded)
    lines = ["meter,at,cumulative_kwh"]
    for hour in range(300):
        day, hour_of_day = divmod(hour, 24)
        lines.append(f"M-GEN-01,2026-01-{day + 1:02d}T{hour_of_day:02d}:00:00Z,{hour * 10}")
    path = tmp_path / "readings.csv"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    status, payload, _ = seeded("bulk-import", "readings", str(path))
    assert status == 0 and payload["bulk_import"]["imported"] == 300  # type: ignore[index]
    before = counts(seeded)
    assert before["readings"] == 300

    started = time.perf_counter()
    export_path = tmp_path / "export.json"
    status, payload, _ = seeded("export", str(export_path))
    assert status == 0 and payload["export"]["checksum"]  # type: ignore[index]
    status, payload, _ = seeded("verify", str(export_path))
    assert status == 0 and payload["verify"]["valid"] is True  # type: ignore[index]
    assert payload["verify"]["counts"]["readings"] == 300  # type: ignore[index]
    assert time.perf_counter() - started < 30.0

    backup_path = tmp_path / "backup.db"
    status, payload, _ = seeded("backup", str(backup_path))
    assert status == 0 and payload["backup"]["bytes"] > 0  # type: ignore[index]
    restored = tmp_path / "restored.db"
    status, payload, _ = seeded("restore", str(backup_path), "--to", str(restored))
    assert status == 0
    # Restoring over an existing target refuses without --force and
    # leaves the first restore untouched.
    status, payload, _ = seeded("restore", str(backup_path), "--to", str(restored))
    assert (status, payload["error"]) == (2, "target_exists")  # type: ignore[index]
    # The restored database answers as the original did: same row
    # counts, readable through a fresh store connection.
    assert restored.stat().st_size == backup_path.stat().st_size
    assert restored.read_bytes()[:16] == b"SQLite format 3\x00"
    with Store(restored) as store:
        assert store.schema_version() == SCHEMA_VERSION
        assert store.count_rows("readings") == before["readings"]
        assert store.count_rows("sites") == before["sites"]
        assert store.count_rows("audit_log") == before["audit_log"]
