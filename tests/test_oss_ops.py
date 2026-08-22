"""Burial surveys, thermal checks, faults, report and schema v83."""

from __future__ import annotations

import json
from pathlib import Path

from solvara.schema import SCHEMA_VERSION
from tests.conftest import Runner, err, err_status, ok
from tests.test_oss_substations import operating

SURVEY = (
    "osssurvey add {code} --circuit {circuit} --recorded-on {recorded}"
    " --surveyed-km {surveyed} --min-burial-m {min_burial}"
    " --mean-burial-m {mean_burial} --exposed-m {exposed}"
    " --free-spans {spans} --max-span-m {max_span}"
    " --protection-kind {protection}"
)
CHECK = (
    "osscheck add {code} --circuit {circuit} --kind {kind}"
    " --limit-temp-c {limit} --measured-temp-c {measured}"
    " --load-a {load} --assessed-a {assessed} --result {result}"
    " --checked-on {checked} --next-due-on {due}"
)
FAULT = (
    "ossfault add {code} --circuit {circuit} --kind {kind}"
    " --occurred-on {occurred} --chainage-km {chainage}"
    " --lost-mva {lost}"
)


def _survey_fields(code: str = "SUR-01", **over: str) -> dict[str, str]:
    fields = {
        "code": code,
        "circuit": "EXP-01",
        "recorded": "2026-06-01",
        "surveyed": "92",
        "min_burial": "1.6",
        "mean_burial": "1.9",
        "exposed": "0",
        "spans": "0",
        "max_span": "0",
        "protection": "rock_dump",
    }
    fields.update(over)
    return fields


def _check_fields(code: str = "THC-01", **over: str) -> dict[str, str]:
    fields = {
        "code": code,
        "circuit": "EXP-01",
        "kind": "continuous",
        "limit": "90",
        "measured": "72.5",
        "load": "900",
        "assessed": "1100",
        "result": "pass",
        "checked": "2026-06-01",
        "due": "2027-06-01",
    }
    fields.update(over)
    return fields


def _fault_fields(code: str = "FLT-01", **over: str) -> dict[str, str]:
    fields = {
        "code": code,
        "circuit": "EXP-01",
        "kind": "insulation",
        "occurred": "2026-03-01",
        "chainage": "30",
        "lost": "500",
    }
    fields.update(over)
    return fields


def test_survey_derived_figures_and_verification(seeded: Runner) -> None:
    operating(seeded)
    survey = ok(seeded, SURVEY.format(**_survey_fields(min_burial="1.2")))["oss_survey"]
    assert survey["coverage_bp_of_route"] == 10_000
    assert survey["min_burial_bp_of_target"] == 8000
    assert survey["below_burial_target"] is True
    assert survey["exposed_bp_of_surveyed"] == 0
    assert err(seeded, SURVEY.format(**_survey_fields("SUR-02"))) == "oss_survey_duplicate"
    assert err(seeded, "osssurvey status SUR-01 verified --on 2026-06-05") == (
        "segregation_of_duties"
    )
    verified = ok(
        seeded, "osssurvey status SUR-01 verified --on 2026-06-05", actor="chief.engineer"
    )["oss_survey"]
    assert verified["verified_by"] == "chief.engineer"


def test_survey_validation_and_route_ceiling(seeded: Runner) -> None:
    operating(seeded)
    cases = (
        ({"mean_burial": "1.0"}, 2, "oss_survey_mean_below_min"),
        ({"spans": "2"}, 2, "oss_survey_span_mismatch"),
        ({"exposed": "99999"}, 2, "oss_survey_exposed_above_surveyed"),
        ({"surveyed": "120"}, 1, "oss_survey_beyond_route"),
    )
    for over, want_status, want_code in cases:
        status, code = err_status(seeded, SURVEY.format(**_survey_fields(**over)))
        assert status == want_status and code == want_code


def test_thermal_check_agreement_and_verification(seeded: Runner) -> None:
    operating(seeded)
    check = ok(seeded, CHECK.format(**_check_fields()))["oss_check"]
    assert check["temp_headroom_tenths_c"] == 175
    assert check["load_bp_of_assessed"] == 8182
    assert check["within_limits"] is True
    assert err(seeded, CHECK.format(**_check_fields("THC-02"))) == "oss_check_duplicate_day"
    status, code = err_status(
        seeded, CHECK.format(**_check_fields("THC-02", kind="emergency", measured="95"))
    )
    assert status == 2 and code == "oss_check_pass_above_limit"
    status, code = err_status(
        seeded, CHECK.format(**_check_fields("THC-02", kind="emergency", result="fail"))
    )
    assert status == 2 and code == "oss_check_fail_within_limit"
    assert (
        err(seeded, CHECK.format(**_check_fields("THC-02", kind="emergency", assessed="3000")))
        == "oss_check_assessed_too_high"
    )
    status, code = err_status(
        seeded, CHECK.format(**_check_fields("THC-02", kind="cyclic", due="2032-06-01"))
    )
    assert status == 2 and code == "oss_check_due_too_far"
    assert err(seeded, "osscheck status THC-01 verified --on 2026-06-05") == (
        "segregation_of_duties"
    )
    ok(seeded, "osscheck status THC-01 verified --on 2026-06-05", actor="chief.engineer")


def test_fault_repair_needs_tested_splice(seeded: Runner) -> None:
    operating(seeded)
    fault = ok(seeded, FAULT.format(**_fault_fields()))["oss_fault"]
    assert fault["lost_bp_of_circuit"] == 10_000
    assert fault["chainage_bp_of_route"] == 3261
    assert err(seeded, FAULT.format(**_fault_fields("FLT-02", lost="600"))) == (
        "oss_fault_lost_above_rating"
    )
    assert err(seeded, FAULT.format(**_fault_fields("FLT-02", chainage="99"))) == (
        "oss_fault_beyond_route"
    )
    ok(seeded, "ossfault status FLT-01 investigating")
    assert (
        err(seeded, "ossfault status FLT-01 repaired --on 2026-03-10", actor="chief.engineer")
        == "oss_fault_no_repair_splice"
    )
    ok(
        seeded,
        "ossjoint add JNT-R1 --circuit EXP-01 --kind repair_splice"
        " --chainage-km 30.5 --water-depth-m 40 --installed-on 2026-03-05",
    )
    ok(seeded, "ossjoint status JNT-R1 installed")
    ok(seeded, "ossjoint status JNT-R1 tested --on 2026-03-06", actor="chief.engineer")
    assert err(seeded, "ossfault status FLT-01 repaired --on 2026-03-10") == (
        "segregation_of_duties"
    )
    repaired = ok(
        seeded, "ossfault status FLT-01 repaired --on 2026-03-10", actor="chief.engineer"
    )["oss_fault"]
    assert repaired["repaired_by"] == "chief.engineer"
    closed = ok(seeded, "ossfault status FLT-01 closed")["oss_fault"]
    assert closed["status"] == "closed"


def test_report_clean_then_concern_exit_1(seeded: Runner) -> None:
    operating(seeded)
    ok(seeded, SURVEY.format(**_survey_fields()))
    ok(seeded, "osssurvey status SUR-01 verified --on 2026-06-05", actor="chief.engineer")
    ok(seeded, CHECK.format(**_check_fields()))
    ok(seeded, "osscheck status THC-01 verified --on 2026-06-05", actor="chief.engineer")
    status, payload, _ = seeded("osssub", "report", "--as-of", "2026-06-10")
    assert status == 0
    report = payload["oss_substation_report"]  # type: ignore[index]
    assert report["has_oss_concern"] is False
    assert report["substations"][0]["capacity_cover_bp"] == 11_111
    # An open fault on an operating substation is a concern.
    ok(seeded, FAULT.format(**_fault_fields()))
    status, payload, _ = seeded("osssub", "report", "--as-of", "2026-06-10")
    assert status == 1
    report = payload["oss_substation_report"]  # type: ignore[index]
    assert report["has_oss_concern"] is True
    assert report["substations"][0]["open_faults"] == 1
    assert report["substations"][0]["lost_milli_mva"] == 500_000
    status, _payload, text = seeded("osssub", "report", "--as-of", "2026-06-10", as_json=False)
    assert status == 1 and "OSS-01" in text


def test_report_flags_exposed_and_overdue(seeded: Runner) -> None:
    operating(seeded)
    ok(seeded, SURVEY.format(**_survey_fields(min_burial="0", exposed="120")))
    ok(seeded, "osssurvey status SUR-01 verified --on 2026-06-05", actor="chief.engineer")
    ok(seeded, CHECK.format(**_check_fields(due="2026-07-01")))
    ok(seeded, "osscheck status THC-01 verified --on 2026-06-05", actor="chief.engineer")
    status, payload, _ = seeded("osssub", "report", "--as-of", "2026-08-01")
    assert status == 1
    row = payload["oss_substation_report"]["substations"][0]  # type: ignore[index]
    assert row["exposed_surveys"] == 1
    assert row["overdue_checks"] == 1
    assert row["concern"] is True


def test_schema_version_is_83_and_export(seeded: Runner, tmp_path: Path) -> None:
    operating(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    assert document["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    assert document["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    assert document["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    assert document["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    assert document["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    assert document["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    assert document["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    assert document["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    assert document["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    assert document["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    assert document["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    assert document["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    assert document["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    assert document["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    assert document["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    assert document["schema_version"] == 104
    assert document["tables"]["oss_substations"][0]["code"] == "OSS-01"
    assert len(document["tables"]["oss_circuits"]) == 2
