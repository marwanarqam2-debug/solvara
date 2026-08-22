"""Microseismic events, flow tests and the EGS well report.

Traffic-light derivation, detection-threshold and quality
gates, stage attribution, role/kind agreement for flow tests,
index and grade derivation, report concerns with exit 1, the
export tables and the schema/command surface.
"""

from __future__ import annotations

import json
from pathlib import Path

from solvara.schema import SCHEMA_VERSION
from tests.conftest import Runner, err, ok
from tests.test_egs_ops import (
    active_monitor,
    active_well,
    add_monitor,
    add_stage,
    add_well,
    completed_stage,
    pumping_stage,
)

EVENT = (
    "egsseis add {code} --monitor {monitor} --well {well}"
    " --detected-at {detected} --magnitude-milli {magnitude}"
    " --depth-milli-m {depth} --distance-milli-m {distance}"
    " --uncertainty-milli-m {uncertainty} --quality {quality}"
)
FLOW = (
    "egsflow add {code} --well {well} --kind {kind}"
    " --tested-on {tested} --duration-minutes {duration}"
    " --rate-milli-l-s {rate}"
    " --wellhead-pressure-milli-bar {pressure}"
    " --bottomhole-temp-milli-c {temp} --recovery-bp {recovery}"
)


def _event_fields(code: str, **over: str) -> dict[str, str]:
    fields = {
        "code": code,
        "monitor": "MON-01",
        "well": "INJ-01",
        "detected": "2026-02-01T10:00:00Z",
        "magnitude": "1400",
        "depth": "4100000",
        "distance": "800000",
        "uncertainty": "200000",
        "quality": "good",
    }
    fields.update(over)
    return fields


def add_event(run: Runner, code: str = "EV-01", **over: str) -> dict:  # type: ignore[type-arg]
    stage = over.pop("stage", None)
    text = EVENT.format(**_event_fields(code, **over))
    if stage is not None:
        text += f" --stage {stage}"
    return ok(run, text)["egs_seismic_event"]


def verified_event(run: Runner, code: str = "EV-01", **over: str) -> dict:  # type: ignore[type-arg]
    add_event(run, code, **over)
    return ok(
        run,
        f"egsseis status {code} verified --on 2026-02-04",
        actor="chief.engineer",
    )["egs_seismic_event"]


def _flow_fields(code: str, **over: str) -> dict[str, str]:
    fields = {
        "code": code,
        "well": "INJ-01",
        "kind": "injectivity",
        "tested": "2026-02-10",
        "duration": "1440",
        "rate": "50000",
        "pressure": "100000",
        "temp": "210000",
        "recovery": "8000",
    }
    fields.update(over)
    return fields


def add_flow(run: Runner, code: str = "FT-01", **over: str) -> dict:  # type: ignore[type-arg]
    return ok(run, FLOW.format(**_flow_fields(code, **over)))["egs_flow_test"]


def verified_flow(run: Runner, code: str = "FT-01", **over: str) -> dict:  # type: ignore[type-arg]
    add_flow(run, code, **over)
    return ok(
        run,
        f"egsflow status {code} verified --on 2026-02-11",
        actor="chief.engineer",
    )["egs_flow_test"]


def stimulated(run: Runner) -> None:
    """Active injector + monitor, one completed stage."""
    active_well(run)
    active_monitor(run)
    completed_stage(run)


def test_event_traffic_light_bands(seeded: Runner) -> None:
    active_well(seeded)
    active_monitor(seeded)
    bands = [
        ("EV-G1", "-1500", "green", False, False),
        ("EV-G2", "0", "green", False, False),
        ("EV-G3", "999", "green", False, False),
        ("EV-A1", "1000", "amber", False, False),
        ("EV-A2", "1999", "amber", False, False),
        ("EV-R1", "2000", "red", False, True),
        ("EV-R2", "2499", "red", False, True),
        ("EV-R3", "2500", "red", True, True),
        ("EV-R4", "4000", "red", True, True),
    ]
    for index, (code, magnitude, light, felt, pause) in enumerate(bands):
        event = add_event(
            seeded,
            code,
            magnitude=magnitude,
            detected=f"2026-02-01T{10 + index:02d}:00:00Z",
        )
        assert event["traffic_light"] == light
        assert event["felt_likely"] is felt
        assert event["requires_pause"] is pause
        assert event["monitor"] == "MON-01"
        assert event["well"] == "INJ-01"
        assert event["stage"] is None
    well = ok(seeded, "egswell show INJ-01")["egs_well"]
    assert well["seismic_events"] == 9
    assert well["amber_events"] == 2
    assert well["red_events"] == 4
    assert well["max_magnitude_milli"] == 4000
    monitor = ok(seeded, "egsmonitor show MON-01")["egs_monitor"]
    assert monitor["seismic_events"] == 9
    assert monitor["red_events"] == 4
    assert monitor["unverified_events"] == 9


def test_event_threshold_and_quality_gates(seeded: Runner) -> None:
    active_well(seeded)
    active_monitor(seeded)
    cases = [
        ({"magnitude": "-1501"}, "egs_event_below_threshold"),
        ({"uncertainty": "500001"}, "egs_event_quality_uncertainty"),
        (
            {"quality": "fair", "uncertainty": "2000001"},
            "egs_event_quality_uncertainty",
        ),
        (
            {"quality": "poor", "uncertainty": "3000000"},
            "egs_event_uncertainty_above_distance",
        ),
        ({"detected": "2026-01-09T10:00:00Z"}, "egs_event_before_drilled"),
        ({"detected": "2026-01-04T10:00:00Z"}, "egs_event_before_drilled"),
    ]
    for index, (over, code) in enumerate(cases):
        text = EVENT.format(**_event_fields(f"BAD-{index}", **over))
        assert err(seeded, text) == code
    at_threshold = add_event(seeded, "EV-01", magnitude="-1500")
    assert at_threshold["traffic_light"] == "green"
    fair_edge = add_event(
        seeded,
        "EV-02",
        quality="fair",
        uncertainty="2000000",
        distance="2000000",
        detected="2026-02-01T11:00:00Z",
    )
    assert fair_edge["quality"] == "fair"
    poor = add_event(
        seeded,
        "EV-03",
        quality="poor",
        uncertainty="2800000",
        detected="2026-02-01T12:00:00Z",
    )
    assert poor["quality"] == "poor"


def test_event_numeric_ranges(seeded: Runner) -> None:
    active_well(seeded)
    active_monitor(seeded)
    cases = [
        ({"magnitude": "-3001"}, "egs_magnitude_milli_out_of_range"),
        ({"magnitude": "7001"}, "egs_magnitude_milli_out_of_range"),
        ({"depth": "-1"}, "egs_depth_milli_m_out_of_range"),
        ({"depth": "12000001"}, "egs_depth_milli_m_out_of_range"),
        ({"distance": "-1"}, "egs_distance_milli_m_out_of_range"),
        ({"distance": "50000001"}, "egs_distance_milli_m_out_of_range"),
        ({"uncertainty": "-1"}, "egs_uncertainty_milli_m_out_of_range"),
        ({"uncertainty": "10000001"}, "egs_uncertainty_milli_m_out_of_range"),
    ]
    for index, (over, code) in enumerate(cases):
        text = EVENT.format(**_event_fields(f"BAD-{index}", **over))
        assert err(seeded, text) == code


def test_event_monitor_and_well_state_gates(seeded: Runner) -> None:
    active_well(seeded)
    add_monitor(seeded)
    draft = EVENT.format(**_event_fields("BAD-01"))
    assert err(seeded, draft) == "egs_monitor_not_active"
    ok(
        seeded,
        "egsmonitor status MON-01 active --on 2026-01-06",
        actor="chief.engineer",
    )
    ok(seeded, "egsmonitor status MON-01 suspended --on 2026-01-20")
    assert err(seeded, draft) == "egs_monitor_not_active"
    ok(seeded, "egsmonitor status MON-01 active --on 2026-01-21")
    missing_well = EVENT.format(**_event_fields("BAD-02", well="NOPE-01"))
    assert err(seeded, missing_well) == "egs_well_not_found"
    missing_monitor = EVENT.format(**_event_fields("BAD-03", monitor="NOPE-01"))
    assert err(seeded, missing_monitor) == "egs_monitor_not_found"
    add_event(seeded)
    duplicate = EVENT.format(**_event_fields("EV-02"))
    assert err(seeded, duplicate) == "egs_event_duplicate_detection"
    listed = ok(seeded, "egsseis list --well INJ-01 --quality good")
    assert [row["code"] for row in listed["egs_seismic_events"]] == ["EV-01"]
    by_monitor = ok(seeded, "egsseis list --monitor MON-01 --status recorded")
    assert len(by_monitor["egs_seismic_events"]) == 1
    assert err(seeded, "egsseis show NOPE-01") == "egs_event_not_found"


def test_event_stage_attribution(seeded: Runner) -> None:
    active_well(seeded)
    active_well(seeded, "PRO-01", role="producer")
    active_monitor(seeded)
    add_stage(seeded)
    planned = EVENT.format(**_event_fields("BAD-01")) + " --stage STG-01"
    assert err(seeded, planned) == "egs_event_stage_not_pumped"
    ok(seeded, "egsstage status STG-01 pumping --on 2026-02-01")
    wrong_well = EVENT.format(**_event_fields("BAD-02", well="PRO-01")) + " --stage STG-01"
    assert err(seeded, wrong_well) == "egs_event_stage_well_mismatch"
    early = (
        EVENT.format(**_event_fields("BAD-03", detected="2026-01-31T10:00:00Z")) + " --stage STG-01"
    )
    assert err(seeded, early) == "egs_event_before_stage"
    event = add_event(seeded, stage="STG-01")
    assert event["stage"] == "STG-01"
    stage = ok(seeded, "egsstage show STG-01")["egs_stage"]
    assert stage["seismic_events"] == 1
    assert stage["max_magnitude_milli"] == 1400
    by_stage = ok(seeded, "egsseis list --stage STG-01")
    assert [row["code"] for row in by_stage["egs_seismic_events"]] == ["EV-01"]


def test_event_verification_is_second_person(seeded: Runner) -> None:
    active_well(seeded)
    active_monitor(seeded)
    add_event(seeded)
    own = "egsseis status EV-01 verified --on 2026-02-04"
    assert err(seeded, own) != ""
    early = "egsseis status EV-01 verified --on 2026-01-31"
    assert err(seeded, early, actor="chief.engineer") == ("egs_event_verified_before_detected")
    event = ok(seeded, own, actor="chief.engineer")["egs_seismic_event"]
    assert event["status"] == "verified"
    assert event["verified_by"] == "chief.engineer"
    void_own = "egsseis status EV-01 void --on 2026-02-05"
    assert err(seeded, void_own, actor="chief.engineer") != ""
    voided = ok(seeded, void_own, actor="ops.lead")["egs_seismic_event"]
    assert voided["status"] == "void"
    assert voided["verified_by"] is None
    replacement = add_event(seeded, "EV-02")
    assert replacement["magnitude_milli"] == 1400


def test_flow_index_grade_and_volume(seeded: Runner) -> None:
    active_well(seeded)
    flow = add_flow(seeded)
    assert flow["kind"] == "injectivity"
    assert flow["well_role"] == "injector"
    assert flow["index_milli_l_s_bar"] == 500
    assert flow["grade"] == "A"
    assert flow["volume_milli_m3"] == 4320000
    assert flow["rate_l_s"] == "50.000"
    grades = [
        ("FT-B", "25000", "100000", 250, "B"),
        ("FT-C", "10000", "100000", 100, "C"),
        ("FT-D", "9000", "100000", 90, "D"),
        ("FT-A2", "80000", "100000", 800, "A"),
    ]
    for offset, (code, rate, pressure, index, grade) in enumerate(grades):
        row = add_flow(
            seeded,
            code,
            kind="step_rate",
            tested=f"2026-02-{11 + offset}",
            rate=rate,
            pressure=pressure,
        )
        assert row["index_milli_l_s_bar"] == index
        assert row["grade"] == grade
    falloff = add_flow(
        seeded,
        "FT-F",
        kind="falloff",
        tested="2026-02-20",
        rate="0",
        pressure="0",
        recovery="9000",
    )
    assert falloff["index_milli_l_s_bar"] is None
    assert falloff["grade"] == "A"
    assert falloff["volume_milli_m3"] == 0


def test_flow_falloff_grades(seeded: Runner) -> None:
    active_well(seeded)
    cases = [
        ("FT-01", "10000", "A"),
        ("FT-02", "9000", "A"),
        ("FT-03", "8999", "B"),
        ("FT-04", "7500", "B"),
        ("FT-05", "7499", "C"),
        ("FT-06", "5000", "C"),
        ("FT-07", "4999", "D"),
        ("FT-08", "1", "D"),
    ]
    for index, (code, recovery, grade) in enumerate(cases):
        row = add_flow(
            seeded,
            code,
            kind="falloff",
            tested=f"2026-02-{10 + index}",
            rate="0",
            pressure="0",
            recovery=recovery,
        )
        assert row["grade"] == grade


def test_flow_role_kind_matrix(seeded: Runner) -> None:
    active_well(seeded)
    active_well(seeded, "PRO-01", role="producer")
    active_well(seeded, "OBS-01", role="monitor", rate="0")
    rejected = [
        ("INJ-01", "productivity"),
        ("PRO-01", "injectivity"),
        ("OBS-01", "injectivity"),
        ("OBS-01", "productivity"),
        ("OBS-01", "step_rate"),
    ]
    for index, (well, kind) in enumerate(rejected):
        text = FLOW.format(**_flow_fields(f"BAD-{index}", well=well, kind=kind))
        assert err(seeded, text) == "egs_flow_test_kind_role_mismatch"
    producer = add_flow(seeded, "FT-P", well="PRO-01", kind="productivity")
    assert producer["grade"] == "A"
    monitor = add_flow(
        seeded,
        "FT-M",
        well="OBS-01",
        kind="falloff",
        rate="0",
        pressure="0",
    )
    assert monitor["well_role"] == "monitor"


def test_flow_envelope_and_coherence_gates(seeded: Runner) -> None:
    active_well(seeded)
    cases = [
        ({"rate": "80001"}, "egs_flow_test_rate_above_envelope"),
        ({"pressure": "350001"}, "egs_flow_test_pressure_above_envelope"),
        ({"temp": "240001"}, "egs_flow_test_temp_above_target"),
        ({"tested": "2026-01-09"}, "egs_flow_test_before_drilled"),
        ({"rate": "0"}, "egs_flow_test_rate_missing"),
        ({"pressure": "0"}, "egs_flow_test_pressure_missing"),
        (
            {"kind": "falloff", "recovery": "0"},
            "egs_flow_test_recovery_missing",
        ),
        ({"well": "NOPE-01"}, "egs_well_not_found"),
    ]
    for index, (over, code) in enumerate(cases):
        text = FLOW.format(**_flow_fields(f"BAD-{index}", **over))
        assert err(seeded, text) == code
    at_temp_edge = add_flow(seeded, temp="240000")
    assert at_temp_edge["bottomhole_temp_milli_c"] == 240000
    duplicate = FLOW.format(**_flow_fields("FT-02"))
    assert err(seeded, duplicate) == "egs_flow_test_duplicate_day"
    listed = ok(seeded, "egsflow list --well INJ-01 --kind injectivity")
    assert [row["code"] for row in listed["egs_flow_tests"]] == ["FT-01"]
    by_site = ok(seeded, "egsflow list --site SITE-01 --status recorded")
    assert len(by_site["egs_flow_tests"]) == 1
    assert err(seeded, "egsflow show NOPE-01") == "egs_flow_test_not_found"


def test_flow_numeric_ranges(seeded: Runner) -> None:
    active_well(seeded)
    cases = [
        ({"duration": "9"}, "egs_duration_minutes_out_of_range"),
        ({"duration": "43201"}, "egs_duration_minutes_out_of_range"),
        ({"rate": "-1"}, "egs_rate_milli_l_s_out_of_range"),
        ({"rate": "500001"}, "egs_rate_milli_l_s_out_of_range"),
        (
            {"pressure": "-1"},
            "egs_wellhead_pressure_milli_bar_out_of_range",
        ),
        (
            {"pressure": "700001"},
            "egs_wellhead_pressure_milli_bar_out_of_range",
        ),
        ({"temp": "-1"}, "egs_bottomhole_temp_milli_c_out_of_range"),
        ({"temp": "450001"}, "egs_bottomhole_temp_milli_c_out_of_range"),
        ({"recovery": "-1"}, "egs_recovery_bp_out_of_range"),
        ({"recovery": "10001"}, "egs_recovery_bp_out_of_range"),
    ]
    for index, (over, code) in enumerate(cases):
        text = FLOW.format(**_flow_fields(f"BAD-{index}", **over))
        assert err(seeded, text) == code


def test_flow_verification_is_second_person(seeded: Runner) -> None:
    active_well(seeded)
    add_flow(seeded)
    own = "egsflow status FT-01 verified --on 2026-02-11"
    assert err(seeded, own) != ""
    early = "egsflow status FT-01 verified --on 2026-02-09"
    assert err(seeded, early, actor="chief.engineer") == ("egs_flow_test_verified_before_tested")
    flow = ok(seeded, own, actor="chief.engineer")["egs_flow_test"]
    assert flow["status"] == "verified"
    well = ok(seeded, "egswell show INJ-01")["egs_well"]
    assert well["flow_tests"] == 1
    assert well["verified_flow_tests"] == 1
    assert well["latest_verified_rate_milli_l_s"] == 50000
    voided = ok(seeded, "egsflow status FT-01 void --on 2026-02-12")
    assert voided["egs_flow_test"]["verified_by"] is None
    replacement = add_flow(seeded, "FT-02")
    assert replacement["tested_on"] == "2026-02-10"


def test_report_clean_stimulated_well(seeded: Runner) -> None:
    stimulated(seeded)
    verified_event(seeded)
    verified_flow(seeded)
    status, payload, _ = seeded("egswell", "report", "--as-of", "2026-02-15")
    assert status == 0
    report = payload["egs_well_report"]  # type: ignore[index]
    assert report["well_count"] == 1
    assert report["active_count"] == 1
    assert report["active_bp"] == 10000
    assert report["concern_count"] == 0
    assert report["has_egs_concern"] is False
    assert report["completed_stage_count"] == 1
    assert report["amber_event_count"] == 1
    row = report["wells"][0]
    assert row["well"] == "INJ-01"
    assert row["concern"] is False
    assert row["concerns"] == []
    assert row["fluid_milli_m3_total"] == 5000000
    assert row["proppant_kg_total"] == 200000
    assert row["max_magnitude_milli"] == 1400
    assert row["latest_verified_rate_milli_l_s"] == 50000
    assert row["active_monitors"] == 1


def test_report_concerns_exit_one(seeded: Runner) -> None:
    active_well(seeded)
    completed_stage(seeded)
    status, payload, _ = seeded("egswell", "report", "--as-of", "2026-02-15")
    assert status == 1
    report = payload["egs_well_report"]  # type: ignore[index]
    assert report["has_egs_concern"] is True
    row = report["wells"][0]
    assert "no_verified_flow_test" in row["concerns"]
    assert "no_active_monitor" in row["concerns"]


def test_report_unverified_red_and_flow(seeded: Runner) -> None:
    stimulated(seeded)
    add_event(seeded, magnitude="2600")
    add_flow(seeded)
    status, payload, _ = seeded("egswell", "report", "--as-of", "2026-02-15")
    assert status == 1
    report = payload["egs_well_report"]  # type: ignore[index]
    row = report["wells"][0]
    assert "red_event_unverified" in row["concerns"]
    assert "unverified_flow_test" in row["concerns"]
    assert "red_magnitude_reached" in row["concerns"]
    assert report["red_event_count"] == 1
    assert report["unverified_event_count"] == 1
    ok(
        seeded,
        "egsseis status EV-01 verified --on 2026-02-04",
        actor="chief.engineer",
    )
    ok(
        seeded,
        "egsflow status FT-01 verified --on 2026-02-11",
        actor="chief.engineer",
    )
    status, payload, _ = seeded("egswell", "report", "--as-of", "2026-02-15")
    assert status == 1
    row = payload["egs_well_report"]["wells"][0]  # type: ignore[index]
    assert row["concerns"] == ["red_magnitude_reached"]


def test_report_stale_pumping_and_role_filter(seeded: Runner) -> None:
    active_well(seeded)
    active_well(seeded, "PRO-01", role="producer")
    active_monitor(seeded)
    pumping_stage(seeded)
    status, payload, _ = seeded("egswell", "report", "--role", "injector", "--as-of", "2026-02-20")
    assert status == 1
    report = payload["egs_well_report"]  # type: ignore[index]
    assert report["well_count"] == 1
    assert report["role"] == "injector"
    row = report["wells"][0]
    assert row["pumping_days"] == 19
    assert "stage_pumping_stale" in row["concerns"]
    status, payload, _ = seeded("egswell", "report", "--role", "producer", "--as-of", "2026-02-20")
    assert status == 0
    assert payload["egs_well_report"]["well_count"] == 1  # type: ignore[index]


def test_report_draft_and_monitor_wells_no_concern(seeded: Runner) -> None:
    add_well(seeded)
    active_well(seeded, "OBS-01", role="monitor", rate="0")
    status, payload, _ = seeded("egswell", "report", "--as-of", "2026-02-15")
    assert status == 0
    report = payload["egs_well_report"]  # type: ignore[index]
    assert report["well_count"] == 2
    assert report["concern_count"] == 0
    assert report["active_bp"] == 5000


def test_well_retirement_blocked_by_unverified(seeded: Runner) -> None:
    stimulated(seeded)
    add_event(seeded)
    blocked = "egswell status INJ-01 retired --on 2026-03-01"
    assert err(seeded, blocked, actor="chief.engineer") == ("egs_well_events_unverified")
    ok(
        seeded,
        "egsseis status EV-01 verified --on 2026-02-04",
        actor="chief.engineer",
    )
    add_flow(seeded)
    assert err(seeded, blocked, actor="chief.engineer") == ("egs_well_flow_tests_unverified")
    ok(
        seeded,
        "egsflow status FT-01 verified --on 2026-02-11",
        actor="chief.engineer",
    )
    monitor_blocked = "egsmonitor status MON-01 retired --on 2026-03-01"
    retired = ok(seeded, blocked, actor="chief.engineer")["egs_well"]
    assert retired["status"] == "retired"
    monitor = ok(seeded, monitor_blocked, actor="chief.engineer")
    assert monitor["egs_monitor"]["status"] == "retired"


def test_export_carries_egs_tables(seeded: Runner, tmp_path: Path) -> None:
    stimulated(seeded)
    verified_event(seeded, stage="STG-01")
    verified_flow(seeded)
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    assert document["schema_version"] == 104
    tables = document["tables"]
    expected = {
        "egs_wells": ["INJ-01"],
        "egs_stages": ["STG-01"],
        "egs_monitors": ["MON-01"],
        "egs_seismic_events": ["EV-01"],
        "egs_flow_tests": ["FT-01"],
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
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    from solvara.cli import MUTATING, build_parser, leaf_commands

    groups = ("egswell", "egsstage", "egsmonitor", "egsseis", "egsflow")
    leaves = {leaf for leaf in leaf_commands(build_parser()) if leaf.split()[0] in groups}
    assert "egswell report" in leaves and "egsflow add" in leaves
    assert {leaf for leaf in leaves if leaf in MUTATING} == {
        f"{group} {action}" for group in groups for action in ("add", "status")
    }
    assert len(leaves) == 21


def test_report_text_mode_and_empty_report(run: Runner) -> None:
    status, _payload, text = run("egswell", "report", "--as-of", "2026-02-15", as_json=False)
    assert status == 0
    assert "0 enhanced geothermal wells" in text
    assert "0 with concerns" in text
    status, payload, _ = run("egswell", "report", "--as-of", "2026-02-15")
    assert status == 0
    report = payload["egs_well_report"]  # type: ignore[index]
    assert report["well_count"] == 0
    assert report["active_bp"] is None
    assert report["wells"] == []
