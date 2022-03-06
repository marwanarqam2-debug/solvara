import json
import os
from pathlib import Path

from solvara.cli import main
from solvara.schema import SCHEMA_VERSION
from tests.conftest import Runner


def test_maintenance_error_paths(seeded: Runner) -> None:
    cases = [
        (("work", "show", "NOPE-01"), "work_order_not_found"),
        (("permit", "request", "PER-01", "--work-order", "NOPE-01"), "work_order_not_found"),
        (("fault", "status", "NOPE-01", "resolved", "--resolution", "x"), "fault_not_found"),
        (("outage", "close", "NOPE-01", "--ends-at", "2026-01-02T00:00:00Z"), "outage_not_found"),
    ]
    for argv, error in cases:
        status, payload, _ = seeded(*argv)
        assert status == 1, argv
        assert payload["error"] == error  # type: ignore[index]
    seeded("work", "add", "WO-01", "--asset", "PV-01", "--title", "Job")
    status, payload, _ = seeded("work", "add", "WO-01", "--asset", "PV-01", "--title", "Dup")
    assert payload["error"] == "duplicate_code"  # type: ignore[index]
    status, payload, _ = seeded("work", "status", "WO-01", "open")
    assert payload["error"] == "already_in_status"  # type: ignore[index]
    seeded("work", "status", "WO-01", "cancelled")
    status, payload, _ = seeded("permit", "request", "PER-01", "--work-order", "WO-01")
    assert payload["error"] == "work_closed"  # type: ignore[index]
    seeded(
        "inspection",
        "add",
        "INS-01",
        "--asset",
        "PV-01",
        "--at",
        "2026-01-01T00:00:00Z",
        "--inspector",
        "tech",
        "--result",
        "pass",
    )
    status, payload, _ = seeded(
        "inspection",
        "add",
        "INS-01",
        "--asset",
        "PV-01",
        "--at",
        "2026-01-02T00:00:00Z",
        "--inspector",
        "tech",
        "--result",
        "pass",
    )
    assert payload["error"] == "duplicate_code"  # type: ignore[index]
    status, payload, _ = seeded(
        "inspection",
        "add",
        "INS-02",
        "--asset",
        "PV-01",
        "--at",
        "2026-01-02T00:00:00Z",
        "--inspector",
        "tech",
        "--result",
        "pass",
        "--score-percent",
        "150",
    )
    assert payload["error"] == "bad_score"  # type: ignore[index]


def test_permit_error_paths(seeded: Runner) -> None:
    seeded("work", "add", "WO-01", "--asset", "PV-01", "--title", "Job", "--requires-permit")
    seeded("permit", "request", "PER-01", "--work-order", "WO-01")
    status, payload, _ = seeded("permit", "activate", "PER-01")
    assert payload["error"] == "bad_transition"  # type: ignore[index]
    status, payload, _ = seeded(
        "permit",
        "issue",
        "PER-01",
        "--lock-holder",
        "tech",
        "--expires-at",
        "2020-01-01T00:00:00Z",
        actor="safety",
    )
    assert payload["error"] == "bad_period"  # type: ignore[index]
    seeded(
        "permit",
        "issue",
        "PER-01",
        "--lock-holder",
        "tech",
        "--expires-at",
        "2027-01-01T00:00:00Z",
        actor="safety",
    )
    status, payload, _ = seeded("permit", "release", "PER-01")
    assert payload["error"] == "bad_transition"  # type: ignore[index]
    seeded("permit", "activate", "PER-01")
    status, payload, _ = seeded("permit", "cancel", "PER-01")
    assert payload["error"] == "bad_transition"  # type: ignore[index]


def test_crew_error_paths(seeded: Runner) -> None:
    seeded("crew", "add", "CR-01", "--name", "Alex", "--role", "operator")
    status, payload, _ = seeded("crew", "add", "CR-01", "--name", "Dup", "--role", "operator")
    assert payload["error"] == "duplicate_code"  # type: ignore[index]
    status, payload, _ = seeded("crew", "status", "CR-01", "active")
    assert payload["error"] == "already_in_status"  # type: ignore[index]
    status, payload, _ = seeded("crew", "status", "NOPE-01", "inactive")
    assert payload["error"] == "crew_not_found"  # type: ignore[index]
    status, payload, _ = seeded(
        "cert",
        "add",
        "CERT-01",
        "--crew",
        "CR-01",
        "--kind",
        "electrical",
        "--issued-on",
        "2026-01-01",
        "--expires-on",
        "2025-01-01",
    )
    assert payload["error"] == "bad_period"  # type: ignore[index]
    seeded(
        "cert",
        "add",
        "CERT-01",
        "--crew",
        "CR-01",
        "--kind",
        "electrical",
        "--issued-on",
        "2025-01-01",
        "--expires-on",
        "2027-01-01",
    )
    status, payload, _ = seeded(
        "cert",
        "add",
        "CERT-01",
        "--crew",
        "CR-01",
        "--kind",
        "battery",
        "--issued-on",
        "2025-01-01",
        "--expires-on",
        "2027-01-01",
    )
    assert payload["error"] == "duplicate_code"  # type: ignore[index]
    status, payload, _ = seeded("shift", "cancel", "NOPE-01")
    assert payload["error"] == "shift_not_found"  # type: ignore[index]
    seeded(
        "shift",
        "add",
        "SH-01",
        "--crew",
        "CR-01",
        "--site",
        "SITE-01",
        "--duty",
        "operations",
        "--starts-at",
        "2026-02-01T08:00:00Z",
        "--ends-at",
        "2026-02-01T16:00:00Z",
    )
    seeded("shift", "cancel", "SH-01")
    status, payload, _ = seeded("shift", "cancel", "SH-01")
    assert payload["error"] == "already_in_status"  # type: ignore[index]
    status, payload, _ = seeded(
        "part", "consume", "--work-order", "NOPE-01", "--part", "PART-01", "--quantity", "1"
    )
    assert payload["error"] == "work_order_not_found"  # type: ignore[index]
    seeded("work", "add", "WO-01", "--asset", "PV-01", "--title", "Job")
    status, payload, _ = seeded(
        "part", "consume", "--work-order", "WO-01", "--part", "NOPE-01", "--quantity", "1"
    )
    assert payload["error"] == "part_not_found"  # type: ignore[index]
    seeded("part", "add", "PART-01", "--name", "Fuse")
    status, payload, _ = seeded("part", "add", "PART-01", "--name", "Dup")
    assert payload["error"] == "duplicate_code"  # type: ignore[index]


def test_transfer_error_paths(seeded: Runner, tmp_path: Path) -> None:
    missing = tmp_path / "missing.json"
    status, payload, _ = seeded("import", str(missing))
    assert status == 2
    assert payload["error"] == "bad_export"  # type: ignore[index]
    wrong_schema = tmp_path / "wrong.json"
    wrong_schema.write_text(json.dumps({"schema_version": 999, "tables": {}}))
    status, payload, _ = seeded("import", str(wrong_schema))
    assert payload["error"] == "schema_mismatch"  # type: ignore[index]
    bad_fields = tmp_path / "fields.json"
    bad_fields.write_text(
        json.dumps(
            {"schema_version": SCHEMA_VERSION, "tables": {"sites": [{"code": "X-01", "bogus": 1}]}}
        )
    )
    status, payload, _ = seeded("import", str(bad_fields))
    assert status == 1
    assert "unknown fields" in payload["import"]["failures"][0]["error"]  # type: ignore[index]
    status, payload, _ = seeded(
        "restore", str(tmp_path / "nope.db"), "--to", str(tmp_path / "out.db")
    )
    assert status == 2
    not_db = tmp_path / "not.db"
    not_db.write_text("hello")
    status, payload, _ = seeded("restore", str(not_db), "--to", str(tmp_path / "out.db"))
    assert status == 2


def test_access_error_paths(seeded: Runner) -> None:
    seeded("user", "add", "ADMIN1", "--name", "Ada", "--role", "admin", actor="ADMIN1")
    status, payload, _ = seeded(
        "user", "add", "ADMIN1", "--name", "Dup", "--role", "operator", actor="ADMIN1"
    )
    assert payload["error"] == "duplicate_code"  # type: ignore[index]
    status, payload, _ = seeded("user", "status", "NOPE1", "disabled", actor="ADMIN1")
    assert payload["error"] == "user_not_found"  # type: ignore[index]
    status, payload, _ = seeded("user", "status", "ADMIN1", "active", actor="ADMIN1")
    assert payload["error"] == "already_in_status"  # type: ignore[index]
    seeded("user", "add", "OP1", "--name", "Op", "--role", "operator", actor="ADMIN1")
    assert seeded("user", "status", "OP1", "disabled", actor="ADMIN1")[0] == 0
    status, payload, _ = seeded("site", "list", actor="OP1")
    assert payload["error"] == "unknown_actor"  # type: ignore[index]


def test_structured_logging(db_path: Path, capsys: object) -> None:
    os.environ["SOLVARA_LOG"] = "json"
    try:
        assert main(["--db", str(db_path), "--actor", "ops", "init"]) == 0
    finally:
        del os.environ["SOLVARA_LOG"]
