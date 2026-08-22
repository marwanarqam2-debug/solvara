"""Heat-loss audits, insulation checks, capacity tests, report."""

from __future__ import annotations

import json
from pathlib import Path

from solvara.schema import SCHEMA_VERSION
from tests.conftest import Runner, assert_cli_surface, err_status, ok
from tests.test_gtes_units import add_check, add_cycle, add_unit, operating

AUDIT = (
    "gtesaudit add {code} --unit GTES-01 --audit-on {on}"
    " --hold-hours {hold} --start-kwh {start} --end-kwh {end}"
    " --ambient-temp-c {ambient} --surface-temp-c {surface}"
)
CAP = (
    "gtescap add {code} --unit GTES-01 --tested-on {on}"
    " --charged-kwh {charged} --discharged-kwh {discharged}"
    " --hold-hours {hold} --peak-temp-c {peak}"
)


def _audit_fields(code: str, **over: str) -> dict[str, str]:
    fields = {
        "code": code,
        "on": "2026-02-10",
        "hold": "48",
        "start": "10000",
        "end": "9800",
        "ambient": "20",
        "surface": "55",
    }
    fields.update(over)
    return fields


def add_audit(run: Runner, code: str = "AUD-01", **over: str) -> dict:  # type: ignore[type-arg]
    return ok(run, AUDIT.format(**_audit_fields(code, **over)))["gtes_audit"]


def _cap_fields(code: str, **over: str) -> dict[str, str]:
    fields = {
        "code": code,
        "on": "2026-02-15",
        "charged": "10000",
        "discharged": "9200",
        "hold": "12",
        "peak": "560",
    }
    fields.update(over)
    return fields


def add_cap(run: Runner, code: str = "CAP-01", **over: str) -> dict:  # type: ignore[type-arg]
    return ok(run, CAP.format(**_cap_fields(code, **over)))["gtes_test"]


def test_audit_derived_loss_and_verification(seeded: Runner) -> None:
    operating(seeded)
    audit = add_audit(seeded)
    assert audit["loss_wh"] == 200_000
    assert audit["loss_bp"] == 200
    assert audit["loss_bp_per_day"] == 100
    assert audit["within_cap"] is True
    assert err_status(seeded, "gtesaudit status AUD-01 verified --on 2026-02-11")[0] == 1
    assert err_status(
        seeded, "gtesaudit status AUD-01 verified --on 2026-02-09", actor="chief.engineer"
    ) == (2, "gtes_audit_verified_before_audit")
    ok(seeded, "gtesaudit status AUD-01 verified --on 2026-02-11", actor="chief.engineer")
    unit = ok(seeded, "gtesunit show GTES-01")["gtes_unit"]
    assert unit["verified_audits"] == 1
    assert unit["latest_heat_loss_bp_day"] == 100
    assert unit["latest_audit_on"] == "2026-02-10"
    listed = ok(seeded, "gtesaudit list --unit GTES-01 --status verified")["gtes_audits"]
    assert [row["code"] for row in listed] == ["AUD-01"]


def test_audit_above_cap_is_evidence_not_refusal(seeded: Runner) -> None:
    operating(seeded)
    audit = add_audit(seeded, end="9600")
    assert audit["loss_bp_per_day"] == 200
    assert audit["within_cap"] is False


def test_audit_guards(seeded: Runner) -> None:
    operating(seeded)
    cases = [
        ({"hold": "0.5"}, 2, "gtes_hold_out_of_range"),
        ({"hold": "721"}, 2, "gtes_hold_out_of_range"),
        ({"end": "10100"}, 2, "gtes_audit_end_above_start"),
        ({"ambient": "70"}, 2, "gtes_ambient_temp_out_of_range"),
        ({"surface": "10"}, 2, "gtes_surface_below_ambient"),
        ({"start": "11000", "end": "10900"}, 1, "gtes_audit_above_capacity"),
        ({"surface": "600"}, 2, "gtes_surface_above_envelope"),
        ({"on": "2025-12-31"}, 2, "gtes_audit_before_unit_start"),
    ]
    for over, status, code in cases:
        found_status, found = err_status(seeded, AUDIT.format(**_audit_fields("AUD-X", **over)))
        assert (found_status, found) == (status, code), over
    add_audit(seeded)
    assert err_status(seeded, AUDIT.format(**_audit_fields("AUD-02"))) == (
        1,
        "gtes_audit_duplicate",
    )
    assert err_status(seeded, "gtesaudit show AUD-99") == (1, "gtes_audit_not_found")


def test_check_pass_gate_and_decision(seeded: Runner) -> None:
    add_unit(seeded)
    weak = add_check(seeded, coverage="70", defects="5", surface="95")
    assert weak["passable"] is False
    assert err_status(seeded, "gtescheck status CHK-01 passed --on 2026-01-06")[0] == 1
    assert err_status(
        seeded, "gtescheck status CHK-01 passed --on 2026-01-06", actor="chief.engineer"
    ) == (1, "gtes_check_not_passable")
    assert err_status(
        seeded, "gtescheck status CHK-01 failed --on 2026-01-04", actor="chief.engineer"
    ) == (2, "gtes_check_decided_before_check")
    failed = ok(seeded, "gtescheck status CHK-01 failed --on 2026-01-06", actor="chief.engineer")[
        "gtes_check"
    ]
    assert failed["decided_by"] == "chief.engineer"
    strong = add_check(seeded, code="CHK-02", checked="2026-01-11")
    assert strong["passable"] is True
    passed = ok(seeded, "gtescheck status CHK-02 passed --on 2026-01-12", actor="chief.engineer")[
        "gtes_check"
    ]
    assert passed["status"] == "passed"
    listed = ok(seeded, "gtescheck list --unit GTES-01 --method thermography")["gtes_checks"]
    assert [row["code"] for row in listed] == ["CHK-01", "CHK-02"]


def test_check_guards(seeded: Runner) -> None:
    add_unit(seeded)
    assert err_status(
        seeded,
        "gtescheck add CHK-X --unit GTES-01 --checked-on 2026-01-05"
        " --method thermography --coverage-percent 5 --defects-found 0"
        " --max-surface-temp-c 50 --insulation-thickness-mm 300",
    ) == (2, "gtes_coverage_out_of_range")
    assert err_status(
        seeded,
        "gtescheck add CHK-X --unit GTES-01 --checked-on 2026-01-05"
        " --method thermography --coverage-percent 95 --defects-found 0"
        " --max-surface-temp-c 50 --insulation-thickness-mm 5",
    ) == (2, "gtes_thickness_out_of_range")
    add_check(seeded)
    assert err_status(
        seeded,
        "gtescheck add CHK-02 --unit GTES-01 --checked-on 2026-01-05"
        " --method thermography --coverage-percent 95 --defects-found 0"
        " --max-surface-temp-c 50 --insulation-thickness-mm 300",
    ) == (1, "gtes_check_duplicate")
    assert err_status(seeded, "gtescheck show CHK-99") == (1, "gtes_check_not_found")


def test_capacity_test_derived_and_verification(seeded: Runner) -> None:
    operating(seeded)
    test = add_cap(seeded)
    assert test["tested_capacity_bp"] == 9200
    assert test["roundtrip_bp"] == 9200
    assert test["loss_wh"] == 800_000
    assert err_status(seeded, "gtescap status CAP-01 verified --on 2026-02-16")[0] == 1
    ok(seeded, "gtescap status CAP-01 verified --on 2026-02-16", actor="chief.engineer")
    unit = ok(seeded, "gtesunit show GTES-01")["gtes_unit"]
    assert unit["verified_tests"] == 1
    assert unit["tested_capacity_bp"] == 9200
    assert unit["latest_test_on"] == "2026-02-15"
    listed = ok(seeded, "gtescap list --unit GTES-01 --status verified")["gtes_tests"]
    assert [row["code"] for row in listed] == ["CAP-01"]


def test_capacity_test_guards(seeded: Runner) -> None:
    add_unit(seeded)
    assert err_status(seeded, CAP.format(**_cap_fields("CAP-01"))) == (
        1,
        "gtes_unit_not_testable",
    )
    ok(seeded, "gtesunit status GTES-01 approved --on 2026-01-07", actor="chief.engineer")
    cases = [
        ({"discharged": "10100"}, 2, "gtes_discharge_above_charge"),
        ({"charged": "11000", "discharged": "10000"}, 1, "gtes_test_above_capacity"),
        ({"hold": "721"}, 2, "gtes_hold_out_of_range"),
        ({"peak": "600"}, 2, "gtes_peak_temp_above_envelope"),
        ({"on": "2025-12-31"}, 2, "gtes_test_before_unit_start"),
    ]
    for over, status, code in cases:
        found_status, found = err_status(seeded, CAP.format(**_cap_fields("CAP-X", **over)))
        assert (found_status, found) == (status, code), over
    add_cap(seeded)
    assert err_status(seeded, CAP.format(**_cap_fields("CAP-02"))) == (1, "gtes_test_duplicate")
    assert err_status(seeded, "gtescap show CAP-99") == (1, "gtes_test_not_found")


def _healthy(run: Runner) -> None:
    operating(run)
    add_cycle(run)
    ok(run, "gtescycle status CYC-01 verified --on 2026-02-02", actor="chief.engineer")
    add_audit(run)
    ok(run, "gtesaudit status AUD-01 verified --on 2026-02-11", actor="chief.engineer")
    add_cap(run)
    ok(run, "gtescap status CAP-01 verified --on 2026-02-16", actor="chief.engineer")


def test_report_healthy_unit_exits_zero(seeded: Runner) -> None:
    _healthy(seeded)
    status, payload, _ = seeded("gtesunit", "report", "--as-of", "2026-02-20")
    assert status == 0
    report = payload["gtes_unit_report"]  # type: ignore[index]
    assert report["unit_count"] == 1 and report["operating_count"] == 1
    assert report["concern_count"] == 0 and report["has_gtes_concern"] is False
    row = report["units"][0]
    assert row["roundtrip_bp"] == 9000 and row["roundtrip_low"] is False
    assert row["heat_loss_bp_day"] == 100 and row["heat_loss_high"] is False
    assert row["tested_capacity_bp"] == 9200 and row["capacity_low"] is False
    assert row["latest_check_status"] == "passed" and row["concern"] is False


def test_report_concerns_exit_one(seeded: Runner) -> None:
    operating(seeded)
    add_cycle(seeded, discharged="6000", discharge_hours="15")
    status, payload, _ = seeded("gtesunit", "report", "--as-of", "2026-02-20")
    assert status == 1
    row = payload["gtes_unit_report"]["units"][0]  # type: ignore[index]
    assert row["unverified_cycles"] == 1 and row["concern"] is True
    ok(seeded, "gtescycle status CYC-01 verified --on 2026-02-02", actor="chief.engineer")
    add_audit(seeded, end="9600")
    ok(seeded, "gtesaudit status AUD-01 verified --on 2026-02-11", actor="chief.engineer")
    add_cap(seeded, discharged="8000")
    ok(seeded, "gtescap status CAP-01 verified --on 2026-02-16", actor="chief.engineer")
    status, payload, _ = seeded("gtesunit", "report", "--as-of", "2026-02-20")
    assert status == 1
    report = payload["gtes_unit_report"]  # type: ignore[index]
    row = report["units"][0]
    assert row["roundtrip_bp"] == 7500 and row["roundtrip_low"] is True
    assert row["heat_loss_bp_day"] == 200 and row["heat_loss_high"] is True
    assert row["tested_capacity_bp"] == 8000 and row["capacity_low"] is True
    assert report["has_gtes_concern"] is True and report["concern_count"] == 1


def test_report_stale_and_draft_units(seeded: Runner) -> None:
    add_unit(seeded, code="GTES-02")
    status, payload, _ = seeded("gtesunit", "report", "--as-of", "2027-01-01")
    assert status == 0
    row = payload["gtes_unit_report"]["units"][0]  # type: ignore[index]
    assert row["status"] == "draft" and row["concern"] is False
    _healthy(seeded)
    status, payload, _ = seeded("gtesunit", "report", "--as-of", "2026-12-31")
    assert status == 1
    rows = {r["unit"]: r for r in payload["gtes_unit_report"]["units"]}  # type: ignore[index]
    assert rows["GTES-01"]["stale_cycles"] is True
    assert rows["GTES-01"]["stale_audits"] is True
    assert rows["GTES-02"]["concern"] is False
    assert err_status(seeded, "gtesunit report --site SITE-99") == (1, "site_not_found")


def test_export_carries_gtes_tables(seeded: Runner, tmp_path: Path) -> None:
    _healthy(seeded)
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    assert document["schema_version"] == 104
    tables = document["tables"]
    expected = {
        "gtes_units": ["GTES-01"],
        "gtes_cycles": ["CYC-01"],
        "gtes_audits": ["AUD-01"],
        "gtes_checks": ["CHK-01"],
        "gtes_tests": ["CAP-01"],
    }
    for table, codes in expected.items():
        assert [row["code"] for row in tables[table]] == codes, table


def test_schema_and_cli_surface(seeded: Runner) -> None:
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    groups = ("gtesunit", "gtescycle", "gtesaudit", "gtescheck", "gtescap")
    mutating = {f"{group} {action}" for group in groups for action in ("add", "status")}
    reads = {f"{group} {action}" for group in groups for action in ("list", "show")}
    reads.add("gtesunit report")
    assert_cli_surface(mutating, reads)
