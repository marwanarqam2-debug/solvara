"""Round 108: verify survives non-scalar identity values.

An export row whose ``id`` or ``code`` was a JSON array or object
crashed ``verify`` with an unhashable-type error instead of being
reported as the type failure it is. Duplicate detection now only
tracks scalar identities; genuine duplicates still report.
"""

from __future__ import annotations

import json
from pathlib import Path

from solvara.schema import SCHEMA_VERSION
from tests.conftest import Runner


def _verify(run: Runner, tmp_path: Path, tables: dict) -> tuple[int, dict]:  # type: ignore[type-arg]
    path = tmp_path / "export.json"
    path.write_text(
        json.dumps({"schema_version": SCHEMA_VERSION, "tables": tables}), encoding="utf-8"
    )
    status, payload, _ = run("verify", str(path))
    return status, payload["verify"]  # type: ignore[index,return-value]


def test_unhashable_id_and_code_report_instead_of_crashing(seeded: Runner, tmp_path: Path) -> None:
    status, result = _verify(
        seeded, tmp_path, {"sites": [{"id": [], "code": {"nested": 1}}, {"id": [], "code": []}]}
    )
    assert status == 1
    assert result["valid"] is False
    errors = [failure["error"] for failure in result["failures"]]
    assert any("must be" in error for error in errors)


def test_unhashable_document_revision_reports_instead_of_crashing(
    seeded: Runner, tmp_path: Path
) -> None:
    status, result = _verify(
        seeded,
        tmp_path,
        {"documents": [{"code": "DOC-01", "revision": [1]}, {"code": "DOC-01", "revision": [1]}]},
    )
    assert status == 1 and result["valid"] is False


def test_bool_and_float_identities_are_type_failures(seeded: Runner, tmp_path: Path) -> None:
    status, result = _verify(
        seeded, tmp_path, {"sites": [{"id": True, "code": "SITE-09"}, {"id": 1.5, "code": 7}]}
    )
    assert status == 1 and result["valid"] is False
    assert result["failures"]


def test_genuine_duplicates_still_report(seeded: Runner, tmp_path: Path) -> None:
    status, result = _verify(
        seeded,
        tmp_path,
        {"sites": [{"id": 41, "code": "SITE-41"}, {"id": 41, "code": "SITE-41"}]},
    )
    assert status == 1 and result["valid"] is False
    errors = [failure["error"] for failure in result["failures"]]
    assert "duplicate id: 41" in errors
    assert "duplicate code: SITE-41" in errors


def test_import_of_unhashable_row_fails_that_row_only(seeded: Runner, tmp_path: Path) -> None:
    path = tmp_path / "import.json"
    path.write_text(
        json.dumps(
            {"schema_version": SCHEMA_VERSION, "tables": {"sites": [{"id": [], "code": {}}]}}
        ),
        encoding="utf-8",
    )
    status, payload, _ = seeded("import", str(path))
    assert status == 1  # partial
    result = payload["import"]  # type: ignore[index]
    assert result["imported"]["sites"] == 0
    assert result["failures"]
