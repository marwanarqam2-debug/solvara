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
