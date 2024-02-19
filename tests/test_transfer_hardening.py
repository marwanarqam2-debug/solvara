"""Export checksum, verify, dry-run import and row type validation."""

import json
from pathlib import Path

from solvara.schema import SCHEMA_VERSION
from solvara.transfer import tables_checksum
from tests.conftest import Runner


def _export(run: Runner, tmp_path: Path) -> tuple[Path, dict]:
    path = tmp_path / "export.json"
    status, payload, _ = run("export", str(path))
    assert status == 0
    assert payload["export"]["checksum"]  # type: ignore[index]
    return path, json.loads(path.read_text())


def test_verify_round_trip_and_tamper(seeded: Runner, tmp_path: Path) -> None:
    path, document = _export(seeded, tmp_path)
    status, payload, _ = seeded("verify", str(path))
    result = payload["verify"]  # type: ignore[index]
    assert status == 0
    assert result["valid"] is True and result["checksum"] == "match"
    assert result["counts"]["sites"] == 1
    # Tampering with a value breaks the checksum; import refuses outright.
    document["tables"]["sites"][0]["name"] = "Tampered"
    path.write_text(json.dumps(document))
    status, payload, _ = seeded("verify", str(path))
    assert status == 1
    assert payload["verify"]["checksum"] == "mismatch"  # type: ignore[index]
    status, payload, _ = seeded("import", str(path))
    assert status == 2
    assert payload["error"] == "checksum_mismatch"  # type: ignore[index]


def test_verify_catches_type_and_duplicate_problems(seeded: Runner, tmp_path: Path) -> None:
    _, document = _export(seeded, tmp_path)
    site = dict(document["tables"]["sites"][0])
    site["grid_limit_w"] = "lots"  # text in an integer column
    site["name"] = None  # null in a NOT NULL column
    document["tables"]["sites"] = [site, dict(site)]  # duplicate id and code
    document["checksum"] = tables_checksum(document["tables"])
    path = tmp_path / "bad.json"
    path.write_text(json.dumps(document))
    status, payload, _ = seeded("verify", str(path))
    result = payload["verify"]  # type: ignore[index]
    assert status == 1 and result["valid"] is False
    errors = [failure["error"] for failure in result["failures"]]
    assert any("grid_limit_w" in error for error in errors)
    assert any("null field: name" in error for error in errors)
    assert any(error.startswith("duplicate id") for error in errors)
    assert any(error.startswith("duplicate code") for error in errors)


def test_dry_run_import_writes_nothing(seeded: Runner, tmp_path: Path) -> None:
    # A second site in the document would import cleanly for real.
    _, document = _export(seeded, tmp_path)
    site = dict(document["tables"]["sites"][0])
    site.update(id=99, code="SITE-99", name="Dry Run Site")
    document["tables"] = {"sites": [site]}
    document["checksum"] = tables_checksum(document["tables"])
    path = tmp_path / "dry.json"
    path.write_text(json.dumps(document))
    status, payload, text = seeded("import", str(path), "--dry-run", as_json=False)
    assert status == 0 and "would import 1 rows" in text
    status, payload, _ = seeded("site", "list")
    assert payload["count"] == 1  # type: ignore[index]
    status, payload, _ = seeded("import", str(path))
    assert status == 0
    assert payload["import"]["dry_run"] is False  # type: ignore[index]
    status, payload, _ = seeded("site", "list")
    assert payload["count"] == 2  # type: ignore[index]


def test_import_row_type_failure_is_partial(seeded: Runner, tmp_path: Path) -> None:
    document = {
        "schema_version": SCHEMA_VERSION,
        "tables": {
            "sites": [
                {
                    "id": 50,
                    "code": "SITE-50",
                    "name": "Bad Types",
                    "kind": "solar",
                    "status": "planned",
                    "grid_limit_w": True,
                    "timezone": "UTC",
                    "commissioned_on": None,
                    "created_at": "2026-01-01T00:00:00Z",
                    "updated_at": "2026-01-01T00:00:00Z",
                    "surprise": 1,
                }
            ]
        },
    }
    path = tmp_path / "types.json"
    path.write_text(json.dumps(document))
    status, payload, _ = seeded("import", str(path))
    assert status == 1
    failures = payload["import"]["failures"]  # type: ignore[index]
    errors = [failure["error"] for failure in failures]
    assert any("unknown fields: surprise" in error for error in errors)
    status, payload, _ = seeded("site", "list")
    assert payload["count"] == 1  # nothing was imported


def _write(tmp_path: Path, name: str, document: object) -> Path:
    path = tmp_path / name
    path.write_text(json.dumps(document))
    return path


def test_malformed_export_documents(seeded: Runner, tmp_path: Path) -> None:
    # Top level is not a JSON object.
    path = _write(tmp_path, "list.json", [1, 2, 3])
    status, payload, _ = seeded("verify", str(path))
    assert status == 2 and payload["error"] == "bad_export"  # type: ignore[index]
    # Tables is not an object.
    path = _write(tmp_path, "tables.json", {"schema_version": SCHEMA_VERSION, "tables": []})
    status, payload, _ = seeded("verify", str(path))
    assert status == 2 and payload["error"] == "bad_export"  # type: ignore[index]
    # A table value is not a list, for both verify and import.
    path = _write(
        tmp_path,
        "notlist.json",
        {"schema_version": SCHEMA_VERSION, "tables": {"sites": {"code": "SITE-01"}}},
    )
    for verb in ("verify", "import"):
        status, payload, _ = seeded(verb, str(path))
        assert status == 2 and payload["error"] == "bad_export", verb  # type: ignore[index]
    # A row that is not an object is a per-row failure, not a crash:
    # verify reports it invalid and import imports nothing for it.
    path = _write(
        tmp_path,
        "row.json",
        {"schema_version": SCHEMA_VERSION, "tables": {"sites": ["SITE-01"]}},
    )
    status, payload, _ = seeded("verify", str(path))
    result = payload["verify"]  # type: ignore[index]
    assert status == 1 and result["valid"] is False
    assert result["failures"] == [{"table": "sites", "row": 0, "error": "not_an_object"}]
    status, payload, _ = seeded("import", str(path))
    result = payload["import"]  # type: ignore[index]
    assert status == 1 and result["partial"] is True
    assert result["failures"] == [{"table": "sites", "row": 0, "error": "not_an_object"}]
    assert result["imported"]["sites"] == 0


def test_unwritable_export_backup_and_restore_paths(seeded: Runner, tmp_path: Path) -> None:
    blocker = tmp_path / "blocker"
    blocker.write_text("a file, not a directory")
    for argv in (
        ("export", str(blocker / "export.json")),
        ("backup", str(blocker / "backup.db")),
    ):
        status, payload, _ = seeded(*argv)
        assert status == 2 and payload["error"] == "environment_error", argv  # type: ignore[index]
    backup_path = tmp_path / "backup.db"
    assert seeded("backup", str(backup_path))[0] == 0
    status, payload, _ = seeded("restore", str(backup_path), "--to", str(blocker / "restored.db"))
    assert status == 2 and payload["error"] == "environment_error"  # type: ignore[index]


def test_restore_refuses_newer_schema_backup(seeded: Runner, tmp_path: Path) -> None:
    import sqlite3

    future = tmp_path / "future.db"
    conn = sqlite3.connect(str(future))
    conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION + 100}")
    conn.execute("CREATE TABLE t (id INTEGER)")
    conn.commit()
    conn.close()
    status, payload, _ = seeded("restore", str(future), "--to", str(tmp_path / "out.db"))
    assert status == 2 and payload["error"] == "environment_error"  # type: ignore[index]
    assert "newer than this tool" in payload["message"]  # type: ignore[index]
    assert not (tmp_path / "out.db").exists()
