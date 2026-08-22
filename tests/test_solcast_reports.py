"""Forecast accuracy scores, nowcast alerts and the station report."""

from __future__ import annotations

import json
from pathlib import Path

from solvara.schema import SCHEMA_VERSION
from tests.conftest import Runner, err, ok
from tests.test_solcast_ops import (
    active_station,
    add_calib,
    add_run,
    add_station,
    published_run,
)

SCORE = (
    "solscore add {code} --run {run} --scored-on {scored}"
    " --sample-count {samples} --mae-milli {mae}"
    " --rmse-milli {rmse} --bias-milli {bias} --mape-bp {mape}"
    " --skill-bp {skill} --coverage-bp {coverage}"
)
ALERT = (
    "solalert add {code} --station {station} --kind {kind}"
    " --severity {severity} --starts-at {starts} --ends-at {ends}"
    " --expected-change-bp {change}"
    " --threshold-ghi-milli {threshold}"
)


def _score_fields(code: str, **over: str) -> dict[str, str]:
    fields = {
        "code": code,
        "run": "RUN-01",
        "scored": "2026-06-02",
        "samples": "12",
        "mae": "42000",
        "rmse": "61000",
        "bias": "-9000",
        "mape": "850",
        "skill": "3600",
        "coverage": "10000",
    }
    fields.update(over)
    return fields


def add_score(run: Runner, code: str = "SCR-01", **over: str) -> dict:  # type: ignore[type-arg]
    return ok(run, SCORE.format(**_score_fields(code, **over)))["solcast_score"]


def verified_score(run: Runner, code: str = "SCR-01", **over: str) -> dict:  # type: ignore[type-arg]
    add_score(run, code, **over)
    return ok(run, f"solscore status {code} verified --on 2026-06-03", actor="chief.engineer")[
        "solcast_score"
    ]


def _alert_fields(code: str, **over: str) -> dict[str, str]:
    fields = {
        "code": code,
        "station": "SOL-01",
        "kind": "ramp_down",
        "severity": "critical",
        "starts": "2026-06-02T10:00:00Z",
        "ends": "2026-06-02T12:00:00Z",
        "change": "-4500",
        "threshold": "300000",
    }
    fields.update(over)
    return fields


def add_alert(run: Runner, code: str = "AL-01", **over: str) -> dict:  # type: ignore[type-arg]
    return ok(run, ALERT.format(**_alert_fields(code, **over)))["solcast_alert"]


def test_score_envelope_grade_and_station_rollup(seeded: Runner) -> None:
    active_station(seeded)
    published_run(seeded)
    score = add_score(seeded)
    assert score["grade"] == "A"
    assert score["beats_persistence"] is True
    assert score["station"] == "SOL-01"
    assert score["model_ref"] == "SOLAR-NWP"
    ok(seeded, "solscore status SCR-01 verified --on 2026-06-03", actor="chief.engineer")
    station = ok(seeded, "solstation show SOL-01")["solcast_station"]
    assert station["verified_scores"] == 1
    assert station["mean_mape_bp"] == 850
    run = ok(seeded, "solrun show RUN-01")["solcast_run"]
    assert run["verified_scores"] == 1
    assert run["verified_mape_bp"] == 850
    listed = ok(seeded, "solscore list --station SOL-01 --status verified")
    assert [row["code"] for row in listed["solcast_scores"]] == ["SCR-01"]


def test_score_grades_are_derived(seeded: Runner) -> None:
    active_station(seeded)
    published_run(seeded)
    assert add_score(seeded, mape="1500", skill="2000")["grade"] == "B"
    ok(seeded, "solscore status SCR-01 void --on 2026-06-03")
    assert add_score(seeded, "SCR-02", mape="3000", skill="100")["grade"] == "C"
    ok(seeded, "solscore status SCR-02 void --on 2026-06-03")
    weak = add_score(seeded, "SCR-03", mape="4200", skill="-500")
    assert weak["grade"] == "D"
    assert weak["beats_persistence"] is False


def test_score_statistics_must_cohere(seeded: Runner) -> None:
    active_station(seeded)
    published_run(seeded)
    cases = [
        ({"rmse": "41000"}, "solcast_rmse_below_mae"),
        ({"bias": "43000"}, "solcast_bias_above_mae"),
        ({"bias": "-43000"}, "solcast_bias_above_mae"),
        ({"samples": "13"}, "solcast_samples_above_steps"),
        (
            {"samples": "6", "coverage": "9000"},
            "solcast_coverage_above_samples",
        ),
        ({"scored": "2026-05-31"}, "solcast_scored_before_window_end"),
        ({"samples": "0"}, "solcast_sample_count_invalid"),
        ({"mape": "20001"}, "solcast_mape_bp_out_of_range"),
        ({"skill": "10001"}, "solcast_skill_bp_out_of_range"),
        ({"coverage": "10001"}, "solcast_coverage_bp_out_of_range"),
    ]
    for over, code in cases:
        assert err(seeded, SCORE.format(**_score_fields("SCR-01", **over))) == code, over
    # Half the steps at half coverage is honest partial scoring.
    partial = add_score(seeded, samples="6", coverage="5000")
    assert partial["coverage_bp"] == 5000


def test_score_needs_published_run_and_one_live_score(seeded: Runner) -> None:
    active_station(seeded)
    add_run(seeded)
    assert err(seeded, SCORE.format(**_score_fields("SCR-01"))) == ("solcast_run_not_scorable")
    ok(seeded, "solrun status RUN-01 published --on 2026-06-01", actor="chief.engineer")
    add_score(seeded)
    assert err(seeded, SCORE.format(**_score_fields("SCR-02"))) == ("solcast_score_duplicate_run")
    # A scored run cannot be voided out from under its score.
    assert err(seeded, "solrun status RUN-01 void --on 2026-06-04") == ("solcast_scores_live")
    ok(seeded, "solscore status SCR-01 void --on 2026-06-04")
    add_score(seeded, "SCR-02")


def test_score_verify_second_person_and_dating(seeded: Runner) -> None:
    active_station(seeded)
    published_run(seeded)
    add_score(seeded)
    assert err(seeded, "solscore status SCR-01 verified --on 2026-06-03") == (
        "segregation_of_duties"
    )
    assert (
        err(
            seeded,
            "solscore status SCR-01 verified --on 2026-06-01",
            actor="chief.engineer",
        )
        == "solcast_score_verified_before_scored"
    )
    verified = ok(
        seeded,
        "solscore status SCR-01 verified --on 2026-06-03",
        actor="chief.engineer",
    )["solcast_score"]
    assert verified["verified_by"] == "chief.engineer"


def test_alert_envelope_and_lifecycle(seeded: Runner) -> None:
    active_station(seeded)
    alert = add_alert(seeded)
    assert alert["status"] == "raised"
    assert alert["duration_minutes"] == 120
    assert alert["is_open"] is True
    # Clearing needs acknowledgement first, then a second person.
    assert (
        err(seeded, "solalert status AL-01 cleared --on 2026-06-02", actor="chief.engineer")
        == "bad_transition"
    )
    ok(seeded, "solalert status AL-01 acknowledged --on 2026-06-02")
    assert err(seeded, "solalert status AL-01 cleared --on 2026-06-02") == ("segregation_of_duties")
    cleared = ok(seeded, "solalert status AL-01 cleared --on 2026-06-02", actor="chief.engineer")[
        "solcast_alert"
    ]
    assert cleared["status"] == "cleared"
    assert cleared["is_open"] is False
    assert cleared["acknowledged_by"] == "ops.lead"
    listed = ok(seeded, "solalert list --station SOL-01 --severity critical")
    assert [row["code"] for row in listed["solcast_alerts"]] == ["AL-01"]


def test_alert_sign_severity_and_window_guards(seeded: Runner) -> None:
    active_station(seeded)
    cases = [
        ({"change": "4500"}, "solcast_alert_sign_mismatch"),
        (
            {"kind": "ramp_up", "change": "-4500"},
            "solcast_alert_sign_mismatch",
        ),
        (
            {"kind": "soiling_suspect", "change": "500", "severity": "minor"},
            "solcast_alert_sign_mismatch",
        ),
        ({"change": "-2000"}, "solcast_alert_critical_too_small"),
        ({"change": "0", "severity": "minor"}, "solcast_expected_change_bp_out_of_range"),
        (
            {"ends": "2026-06-02T10:00:00Z"},
            "solcast_alert_window_inverted",
        ),
        (
            {"ends": "2026-06-04T10:01:00Z"},
            "solcast_alert_window_too_long",
        ),
        ({"threshold": "1500001"}, "solcast_threshold_ghi_milli_out_of_range"),
    ]
    for over, code in cases:
        assert err(seeded, ALERT.format(**_alert_fields("AL-01", **over))) == code, over
    # Sensor drift may go either way.
    drift = add_alert(seeded, kind="sensor_drift", severity="major", change="1800")
    assert drift["kind"] == "sensor_drift"


def test_alert_open_overlap_and_retire_block(seeded: Runner) -> None:
    active_station(seeded)
    add_alert(seeded)
    assert (
        err(
            seeded,
            ALERT.format(
                **_alert_fields(
                    "AL-02",
                    starts="2026-06-02T11:00:00Z",
                    ends="2026-06-02T13:00:00Z",
                )
            ),
        )
        == "solcast_alert_open_overlap"
    )
    # A different kind may overlap; the same kind may follow on.
    add_alert(seeded, "AL-02", kind="cloud_front", change="-3800")
    assert (
        err(
            seeded,
            "solstation status SOL-01 retired --on 2026-06-03",
            actor="chief.engineer",
        )
        == "solcast_alerts_open"
    )
    ok(seeded, "solalert status AL-01 void --on 2026-06-03")
    add_alert(
        seeded,
        "AL-03",
        starts="2026-06-02T11:00:00Z",
        ends="2026-06-02T13:00:00Z",
    )


def test_alert_needs_active_station(seeded: Runner) -> None:
    add_station(seeded)
    assert err(seeded, ALERT.format(**_alert_fields("AL-01"))) == ("solcast_station_not_active")


def test_report_clean_network_exits_zero(seeded: Runner) -> None:
    active_station(seeded)
    published_run(seeded)
    verified_score(seeded)
    status, payload, _ = seeded("solstation", "report", "--as-of", "2026-06-03")
    assert status == 0
    report = payload["solcast_station_report"]  # type: ignore[index]
    assert report["station_count"] == 1
    assert report["active_count"] == 1
    assert report["active_bp"] == 10000
    assert report["concern_count"] == 0
    assert report["has_solcast_concern"] is False
    row = report["stations"][0]
    assert row["calibration_days_left"] == 212
    assert row["mean_mape_bp"] == 850
    assert row["concerns"] == []


def test_report_flags_unscored_run_and_critical_alert(seeded: Runner) -> None:
    active_station(seeded)
    published_run(seeded)
    add_alert(seeded)
    status, payload, _ = seeded("solstation", "report", "--as-of", "2026-06-03")
    assert status == 1
    report = payload["solcast_station_report"]  # type: ignore[index]
    assert report["concern_count"] == 1
    assert report["unscored_published_run_count"] == 1
    assert report["critical_open_alert_count"] == 1
    assert report["stations"][0]["concerns"] == [
        "unscored_published_run",
        "critical_alert_open",
    ]


def test_report_flags_calibration_state_and_mape(seeded: Runner) -> None:
    active_station(seeded)
    published_run(seeded)
    verified_score(seeded, mape="4200", skill="-500")
    add_calib(seeded, "CAL-02", calibrated="2026-06-01")
    status, payload, _ = seeded("solstation", "report", "--as-of", "2026-12-20")
    assert status == 1
    concerns = payload["solcast_station_report"]["stations"][0]["concerns"]  # type: ignore[index]
    assert concerns == [
        "calibration_expiring",
        "unverified_calibration",
        "mape_above_threshold",
    ]
    # Past expiry the concern hardens to no cover at all.
    status, payload, _ = seeded("solstation", "report", "--as-of", "2027-02-01")
    assert status == 1
    concerns = payload["solcast_station_report"]["stations"][0]["concerns"]  # type: ignore[index]
    assert concerns[0] == "calibration_not_covering"


def test_report_ignores_non_active_and_filters_kind(seeded: Runner) -> None:
    add_station(seeded)
    add_station(seeded, "SOL-02", kind="reference_cell", azimuth="90")
    status, payload, _ = seeded(
        "solstation", "report", "--sensor-kind", "reference_cell", "--as-of", "2027-02-01"
    )
    assert status == 0
    report = payload["solcast_station_report"]  # type: ignore[index]
    assert report["station_count"] == 1
    assert report["active_count"] == 0
    assert report["stations"][0]["concern"] is False


def test_export_carries_solcast_tables(seeded: Runner, tmp_path: Path) -> None:
    active_station(seeded)
    published_run(seeded)
    verified_score(seeded)
    add_alert(seeded)
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    assert document["schema_version"] == 104
    tables = document["tables"]
    expected = {
        "solcast_stations": ["SOL-01"],
        "solcast_calibrations": ["CAL-01"],
        "solcast_runs": ["RUN-01"],
        "solcast_scores": ["SCR-01"],
        "solcast_alerts": ["AL-01"],
    }
    for table, codes in expected.items():
        assert [row["code"] for row in tables[table]] == codes, table


def test_schema_and_mutating_surface(run: Runner) -> None:
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    from solvara.cli import MUTATING, build_parser, leaf_commands

    groups = ("solstation", "solcalib", "solrun", "solscore", "solalert")
    leaves = {leaf for leaf in leaf_commands(build_parser()) if leaf.split()[0] in groups}
    assert "solstation report" in leaves and "solalert add" in leaves
    assert {leaf for leaf in leaves if leaf in MUTATING} == {
        f"{group} {action}" for group in groups for action in ("add", "status")
    }
    assert len(leaves) == 21
