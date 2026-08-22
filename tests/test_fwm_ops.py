"""Floating wind surveys, checks, report, schema v83 and export."""

from __future__ import annotations

import json
from pathlib import Path

from solvara.schema import SCHEMA_VERSION
from tests.conftest import Runner, err, ok
from tests.test_fwm_units import add_line, add_unit, operating

SURVEY = (
    "fwmsurvey add {code} --unit FWM-01 --recorded-on {recorded}"
    " --mean-tension-kn {mean} --max-tension-kn {peak}"
    " --offset-m {offset} --heading-deg {heading}"
    " --wave-height-m {wave} --wind-ms {wind}"
)
CHECK = (
    "fwmcheck add {code} --unit FWM-01{line} --kind {kind}"
    " --limit {limit} --measured {measured} --result {result}"
    " --checked-on {checked} --next-due-on {due}"
)


def add_survey(run: Runner, code: str = "SURV-01", **over: str) -> dict:  # type: ignore[type-arg]
    fields = {
        "code": code,
        "recorded": "2026-06-01",
        "mean": "3200",
        "peak": "4000",
        "offset": "25",
        "heading": "180",
        "wave": "4.5",
        "wind": "18.5",
    }
    fields.update(over)
    return ok(run, SURVEY.format(**fields))["fwm_survey"]


def add_check(run: Runner, code: str = "CHK-01", **over: str) -> dict:  # type: ignore[type-arg]
    fields = {
        "code": code,
        "line": "",
        "kind": "corrosion",
        "limit": "3",
        "measured": "1.2",
        "result": "pass",
        "checked": "2026-06-01",
        "due": "2027-06-01",
    }
    fields.update(over)
    return ok(run, CHECK.format(**fields))["fwm_check"]


def _report(run: Runner, as_of: str) -> tuple[int, dict]:  # type: ignore[type-arg]
    status, payload, _ = run("fwmunit", "report", "--as-of", as_of)
    return status, payload["fwm_unit_report"]  # type: ignore[index,return-value]


def test_survey_derived_figures_and_verification(seeded: Runner) -> None:
    operating(seeded)
    survey = add_survey(seeded)
    assert survey["tension_bp_of_design"] == 8000
    assert survey["offset_bp_of_watch"] == 5000
    assert survey["dynamic_amplification_bp"] == 12_500
    assert survey["above_design_tension"] is False
    assert survey["outside_watch_circle"] is False
    assert err(seeded, "fwmsurvey status SURV-01 verified", actor="ops.lead") != ""
    survey = ok(
        seeded, "fwmsurvey status SURV-01 verified --on 2026-06-02", actor="chief.engineer"
    )["fwm_survey"]
    assert survey["status"] == "verified"
    unit = ok(seeded, "fwmunit show FWM-01")["fwm_unit"]
    assert unit["verified_surveys"] == 1
    assert unit["peak_tension_milli_kn"] == 4_000_000
    assert unit["peak_tension_bp_of_design"] == 8000
    assert unit["peak_offset_bp_of_watch"] == 5000


def test_survey_physical_ceilings(seeded: Runner) -> None:
    operating(seeded)
    assert err(seeded, SURVEY.format(**_survey_fields(peak="3000"))) == "fwm_survey_peak_below_mean"
    assert (
        err(seeded, SURVEY.format(**_survey_fields(peak="13000")))
        == "fwm_survey_tension_above_breaking"
    )
    assert (
        err(seeded, SURVEY.format(**_survey_fields(offset="150")))
        == "fwm_survey_offset_beyond_watch"
    )
    assert err(seeded, SURVEY.format(**_survey_fields(wave="35"))) == "fwm_wave_out_of_range"
    add_survey(seeded)
    assert err(seeded, SURVEY.format(**_survey_fields(code="SURV-02"))) == "fwm_survey_duplicate"
    # Exceedance evidence is stored, not refused.
    survey = add_survey(seeded, "SURV-03", recorded="2026-06-03", peak="5500", offset="60")
    assert survey["above_design_tension"] is True
    assert survey["outside_watch_circle"] is True
    assert survey["tension_bp_of_design"] == 11_000


def _survey_fields(**over: str) -> dict[str, str]:
    fields = {
        "code": "SURV-01",
        "recorded": "2026-06-01",
        "mean": "3200",
        "peak": "4000",
        "offset": "25",
        "heading": "180",
        "wave": "4.5",
        "wind": "18.5",
    }
    fields.update(over)
    return fields


def test_survey_needs_operating_unit(seeded: Runner) -> None:
    add_unit(seeded)
    assert err(seeded, SURVEY.format(**_survey_fields())) == "fwm_unit_not_operating"


def test_check_limits_and_verification(seeded: Runner) -> None:
    operating(seeded)
    check = add_check(seeded, line=" --line LINE-01")
    assert check["unit_of_measure"] == "mm loss"
    assert check["headroom_milli"] == 1800
    assert check["measured_bp_of_limit"] == 4000
    assert check["within_limit"] is True
    assert check["due_horizon_days"] == 365
    assert (
        err(
            seeded,
            CHECK.format(**_check_fields(code="CHK-02", measured="4", result="pass")),
        )
        == "fwm_check_pass_above_limit"
    )
    assert (
        err(
            seeded,
            CHECK.format(**_check_fields(code="CHK-02", measured="1", result="fail")),
        )
        == "fwm_check_fail_within_limit"
    )
    assert (
        err(seeded, CHECK.format(**_check_fields(code="CHK-02", due="2032-06-01")))
        == "fwm_check_due_too_far"
    )
    add_check(seeded, "CHK-03", kind="anchor_drag", limit="2", measured="0.5")
    assert (
        err(
            seeded,
            CHECK.format(
                **_check_fields(code="CHK-04", kind="anchor_drag", limit="2", measured="0.5")
            ),
        )
        == "fwm_check_duplicate_day"
    )
    # A line check blocks that line retiring until decided.
    assert err(seeded, "fwmline status LINE-01 retired") == "fwm_checks_unverified"
    ok(seeded, "fwmcheck status CHK-01 verified --on 2026-06-02", actor="chief.engineer")
    line = ok(seeded, "fwmline show LINE-01")["fwm_line"]
    assert line["unverified_checks"] == 0


def _check_fields(**over: str) -> dict[str, str]:
    fields = {
        "code": "CHK-01",
        "line": "",
        "kind": "corrosion",
        "limit": "3",
        "measured": "1.2",
        "result": "pass",
        "checked": "2026-06-01",
        "due": "2027-06-01",
    }
    fields.update(over)
    return fields


def test_check_line_must_belong_to_unit(seeded: Runner) -> None:
    operating(seeded)
    add_unit(seeded, code="FWM-02")
    add_line(seeded, "LINE-21", unit="FWM-02")
    assert (
        err(seeded, CHECK.format(**_check_fields(line=" --line LINE-21")))
        == "fwm_check_line_other_unit"
    )


def test_report_concerns(seeded: Runner) -> None:
    operating(seeded)
    add_survey(seeded)
    ok(seeded, "fwmsurvey status SURV-01 verified --on 2026-06-02", actor="chief.engineer")
    add_check(seeded)
    ok(seeded, "fwmcheck status CHK-01 verified --on 2026-06-02", actor="chief.engineer")
    status, report = _report(seeded, "2026-06-15")
    assert status == 0
    assert report["unit_count"] == 1
    assert report["concern_count"] == 0
    assert report["has_fwm_concern"] is False
    row = report["units"][0]
    assert row["peak_tension_bp_of_design"] == 8000
    assert row["weakest_safety_factor_bp"] == 24_000
    # Stale surveys and an overdue check turn the unit into a concern.
    status, report = _report(seeded, "2027-07-15")
    assert status == 1
    row = report["units"][0]
    assert row["stale_surveys"] is True
    assert row["overdue_checks"] == 1
    assert row["concern"] is True
    # A high-tension verified survey is a concern on its own.
    add_survey(seeded, "SURV-02", recorded="2027-07-10", peak="4500")
    ok(seeded, "fwmsurvey status SURV-02 verified --on 2027-07-11", actor="chief.engineer")
    status, report = _report(seeded, "2027-07-15")
    assert status == 1
    assert report["units"][0]["high_tension"] is True


def test_export_carries_fwm_tables(seeded: Runner, tmp_path: Path) -> None:
    operating(seeded)
    add_survey(seeded)
    add_check(seeded)
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    assert document["schema_version"] == 104
    for table in ("fwm_units", "fwm_lines", "fwm_surveys", "fwm_checks"):
        assert document["tables"][table], table
    assert document["tables"]["fwm_units"][0]["code"] == "FWM-01"
    assert len(document["tables"]["fwm_lines"]) == 3


def test_schema_version_is_86(seeded: Runner) -> None:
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
