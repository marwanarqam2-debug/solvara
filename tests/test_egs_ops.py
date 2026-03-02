"""Enhanced geothermal wells, stages and monitor arrays.

The envelope gates: reservoir interval inside drilled depth,
monitor wells flowing nothing, one live wellbore per site,
second-person approval, stage design inside the well envelope,
one pumping stage at a time, monitor kind/depth agreement and
second-person closure. Seismic events and flow tests live in
``test_egs_reports`` with the well report.
"""

from __future__ import annotations

from tests.conftest import Runner, err, ok

WELL = (
    "egswell add {code} --site {site} --role {role}"
    " --pad-ref {pad} --wellbore-ref {wellbore}"
    " --drilled-on {drilled} --depth-milli-m {depth}"
    " --reservoir-top-milli-m {top}"
    " --reservoir-bottom-milli-m {bottom}"
    " --target-temp-milli-c {temp}"
    " --max-pressure-milli-bar {pressure}"
    " --max-rate-milli-l-s {rate}"
)
STAGE = (
    "egsstage add {code} --well {well} --stage-no {no}"
    " --scheduled-on {scheduled}"
    " --planned-fluid-milli-m3 {fluid}"
    " --planned-proppant-kg {proppant}"
    " --design-pressure-milli-bar {pressure}"
    " --design-rate-milli-l-s {rate}"
)
MONITOR = (
    "egsmonitor add {code} --site {site} --array-ref {array}"
    " --kind {kind} --installed-on {installed}"
    " --sensor-count {sensors} --depth-milli-m {depth}"
    " --sample-rate-hz {sample}"
    " --detection-threshold-milli-mag {threshold}"
)


def _well_fields(code: str, **over: str) -> dict[str, str]:
    fields = {
        "code": code,
        "site": "SITE-01",
        "role": "injector",
        "pad": "PAD-1",
        "wellbore": f"WB-{code}",
        "drilled": "2026-01-10",
        "depth": "4500000",
        "top": "3800000",
        "bottom": "4400000",
        "temp": "220000",
        "pressure": "350000",
        "rate": "80000",
    }
    fields.update(over)
    return fields


def add_well(run: Runner, code: str = "INJ-01", **over: str) -> dict:  # type: ignore[type-arg]
    return ok(run, WELL.format(**_well_fields(code, **over)))["egs_well"]


def active_well(run: Runner, code: str = "INJ-01", **over: str) -> dict:  # type: ignore[type-arg]
    add_well(run, code, **over)
    return ok(
        run,
        f"egswell status {code} active --on 2026-01-15",
        actor="chief.engineer",
    )["egs_well"]


def _stage_fields(code: str, **over: str) -> dict[str, str]:
    fields = {
        "code": code,
        "well": "INJ-01",
        "no": "1",
        "scheduled": "2026-02-01",
        "fluid": "5000000",
        "proppant": "200000",
        "pressure": "300000",
        "rate": "60000",
    }
    fields.update(over)
    return fields


def add_stage(run: Runner, code: str = "STG-01", **over: str) -> dict:  # type: ignore[type-arg]
    return ok(run, STAGE.format(**_stage_fields(code, **over)))["egs_stage"]


def pumping_stage(run: Runner, code: str = "STG-01", **over: str) -> dict:  # type: ignore[type-arg]
    add_stage(run, code, **over)
    return ok(run, f"egsstage status {code} pumping --on 2026-02-01")["egs_stage"]


def completed_stage(run: Runner, code: str = "STG-01", **over: str) -> dict:  # type: ignore[type-arg]
    pumping_stage(run, code, **over)
    return ok(
        run,
        f"egsstage status {code} completed --on 2026-02-03",
        actor="chief.engineer",
    )["egs_stage"]


def _monitor_fields(code: str, **over: str) -> dict[str, str]:
    fields = {
        "code": code,
        "site": "SITE-01",
        "array": f"ARR-{code}",
        "kind": "borehole_geophone",
        "installed": "2026-01-05",
        "sensors": "12",
        "depth": "1500000",
        "sample": "500",
        "threshold": "-1500",
    }
    fields.update(over)
    return fields


def add_monitor(run: Runner, code: str = "MON-01", **over: str) -> dict:  # type: ignore[type-arg]
    return ok(run, MONITOR.format(**_monitor_fields(code, **over)))["egs_monitor"]


def active_monitor(run: Runner, code: str = "MON-01", **over: str) -> dict:  # type: ignore[type-arg]
    add_monitor(run, code, **over)
    return ok(
        run,
        f"egsmonitor status {code} active --on 2026-01-06",
        actor="chief.engineer",
    )["egs_monitor"]


def test_well_envelope_and_derived_interval(seeded: Runner) -> None:
    well = add_well(seeded)
    assert well["status"] == "draft"
    assert well["site"] == "SITE-01"
    assert well["role"] == "injector"
    assert well["depth_m"] == "4500.000"
    assert well["target_temp_c"] == "220.000"
    assert well["max_pressure_bar"] == "350.000"
    assert well["max_rate_l_s"] == "80.000"
    assert well["reservoir_interval_milli_m"] == 600000
    assert well["reservoir_share_bp"] == 1333
    assert well["stages"] == 0
    assert well["completed_stages"] == 0
    assert well["fluid_milli_m3_total"] == 0
    assert well["proppant_kg_total"] == 0
    assert well["seismic_events"] == 0
    assert well["max_magnitude_milli"] is None
    assert well["latest_verified_rate_milli_l_s"] is None
    assert well["approved_by"] is None


def test_well_roles_and_rate_envelope(seeded: Runner) -> None:
    producer = add_well(seeded, "PRO-01", role="producer")
    assert producer["role"] == "producer"
    monitor = add_well(seeded, "OBS-01", role="monitor", rate="0")
    assert monitor["max_rate_milli_l_s"] == 0
    cases = [
        ({"role": "monitor", "rate": "1000"}, "egs_monitor_well_rate"),
        ({"role": "injector", "rate": "0"}, "egs_well_rate_envelope_missing"),
        ({"role": "producer", "rate": "0"}, "egs_well_rate_envelope_missing"),
    ]
    for index, (over, code) in enumerate(cases):
        text = WELL.format(**_well_fields(f"BAD-{index}", **over))
        assert err(seeded, text) == code


def test_well_reservoir_interval_gates(seeded: Runner) -> None:
    cases = [
        ({"top": "4400000"}, "egs_reservoir_interval_inverted"),
        ({"top": "4500000"}, "egs_reservoir_interval_inverted"),
        ({"bottom": "4600000"}, "egs_reservoir_below_depth"),
        ({"depth": "4300000"}, "egs_reservoir_below_depth"),
    ]
    for index, (over, code) in enumerate(cases):
        text = WELL.format(**_well_fields(f"BAD-{index}", **over))
        assert err(seeded, text) == code
    edge = add_well(seeded, "EDGE-01", bottom="4500000")
    assert edge["reservoir_interval_milli_m"] == 700000


def test_well_numeric_ranges(seeded: Runner) -> None:
    cases = [
        ({"depth": "499999"}, "egs_depth_milli_m_out_of_range"),
        ({"depth": "8000001"}, "egs_depth_milli_m_out_of_range"),
        ({"top": "99999"}, "egs_reservoir_top_milli_m_out_of_range"),
        ({"top": "7900001"}, "egs_reservoir_top_milli_m_out_of_range"),
        ({"bottom": "99999"}, "egs_reservoir_bottom_milli_m_out_of_range"),
        ({"bottom": "8000001"}, "egs_reservoir_bottom_milli_m_out_of_range"),
        ({"temp": "79999"}, "egs_target_temp_milli_c_out_of_range"),
        ({"temp": "400001"}, "egs_target_temp_milli_c_out_of_range"),
        ({"pressure": "9999"}, "egs_max_pressure_milli_bar_out_of_range"),
        ({"pressure": "700001"}, "egs_max_pressure_milli_bar_out_of_range"),
        ({"rate": "-1"}, "egs_max_rate_milli_l_s_out_of_range"),
        ({"rate": "500001"}, "egs_max_rate_milli_l_s_out_of_range"),
    ]
    for index, (over, code) in enumerate(cases):
        text = WELL.format(**_well_fields(f"BAD-{index}", **over))
        assert err(seeded, text) == code


def test_well_range_boundaries_accepted(seeded: Runner) -> None:
    shallow = add_well(
        seeded,
        "SHL-01",
        depth="500000",
        top="100000",
        bottom="500000",
        temp="80000",
        pressure="10000",
        rate="1",
    )
    assert shallow["depth_milli_m"] == 500000
    assert shallow["target_temp_milli_c"] == 80000
    deep = add_well(
        seeded,
        "DEP-01",
        depth="8000000",
        top="7900000",
        bottom="8000000",
        temp="400000",
        pressure="700000",
        rate="500000",
    )
    assert deep["depth_milli_m"] == 8000000
    assert deep["max_rate_milli_l_s"] == 500000


def test_well_duplicate_wellbore_and_code(seeded: Runner) -> None:
    add_well(seeded)
    duplicate = WELL.format(**_well_fields("INJ-02", wellbore="WB-INJ-01"))
    assert err(seeded, duplicate) == "egs_well_duplicate_wellbore"
    other_pad = add_well(seeded, "INJ-02", pad="PAD-2")
    assert other_pad["pad_ref"] == "PAD-2"
    listed = ok(seeded, "egswell list --site SITE-01 --role injector")
    assert [row["code"] for row in listed["egs_wells"]] == [
        "INJ-01",
        "INJ-02",
    ]
    by_pad = ok(seeded, "egswell list --pad-ref PAD-2")
    assert [row["code"] for row in by_pad["egs_wells"]] == ["INJ-02"]
    by_status = ok(seeded, "egswell list --status draft")
    assert len(by_status["egs_wells"]) == 2
    assert ok(seeded, "egswell list --status active")["egs_wells"] == []


def test_well_approval_is_second_person_and_dated(seeded: Runner) -> None:
    add_well(seeded)
    early = "egswell status INJ-01 active --on 2026-01-09"
    assert err(seeded, early, actor="chief.engineer") == ("egs_well_activated_before_drilled")
    own = "egswell status INJ-01 active --on 2026-01-15"
    assert err(seeded, own) != "egs_well_activated_before_drilled"
    well = ok(seeded, own, actor="chief.engineer")["egs_well"]
    assert well["status"] == "active"
    assert well["approved_by"] == "chief.engineer"
    assert well["approved_on"] == "2026-01-15"
    suspended = ok(seeded, "egswell status INJ-01 suspended --on 2026-03-01")
    assert suspended["egs_well"]["status"] == "suspended"
    resumed = ok(seeded, "egswell status INJ-01 active --on 2026-03-02")
    assert resumed["egs_well"]["approved_by"] == "chief.engineer"


def test_well_retirement_gates(seeded: Runner) -> None:
    active_well(seeded)
    early = "egswell status INJ-01 retired --on 2026-01-09"
    assert err(seeded, early, actor="chief.engineer") == ("egs_well_retired_before_drilled")
    pumping_stage(seeded)
    blocked = "egswell status INJ-01 retired --on 2026-02-02"
    assert err(seeded, blocked, actor="chief.engineer") == ("egs_well_stage_pumping")
    ok(
        seeded,
        "egsstage status STG-01 aborted --on 2026-02-02",
        actor="chief.engineer",
    )
    retired = ok(seeded, blocked, actor="chief.engineer")["egs_well"]
    assert retired["status"] == "retired"
    assert retired["retired_by"] == "chief.engineer"
    again = add_well(seeded, "INJ-09", wellbore="WB-INJ-01")
    assert again["wellbore_ref"] == "WB-INJ-01"


def test_well_unknown_and_bad_filters(seeded: Runner) -> None:
    assert err(seeded, "egswell show NOPE-01") == "egs_well_not_found"
    missing_site = WELL.format(**_well_fields("INJ-01", site="NOPE-01"))
    assert err(seeded, missing_site) != ""


def test_stage_design_inside_envelope(seeded: Runner) -> None:
    active_well(seeded)
    stage = add_stage(seeded)
    assert stage["status"] == "planned"
    assert stage["well"] == "INJ-01"
    assert stage["site"] == "SITE-01"
    assert stage["well_role"] == "injector"
    assert stage["planned_fluid_m3"] == "5000.000"
    assert stage["proppant_milli_kg_m3"] == 40000
    assert stage["pressure_headroom_bp"] == 1429
    assert stage["rate_headroom_bp"] == 2500
    assert stage["seismic_events"] == 0
    assert stage["max_magnitude_milli"] is None
    at_limit = add_stage(seeded, "STG-02", no="2", pressure="350000", rate="80000")
    assert at_limit["pressure_headroom_bp"] == 0
    assert at_limit["rate_headroom_bp"] == 0


def test_stage_envelope_and_role_gates(seeded: Runner) -> None:
    active_well(seeded)
    active_well(seeded, "OBS-01", role="monitor", rate="0")
    add_well(seeded, "DRF-01")
    cases = [
        ({"pressure": "350001"}, "egs_stage_pressure_above_envelope"),
        ({"rate": "80001"}, "egs_stage_rate_above_envelope"),
        ({"scheduled": "2026-01-09"}, "egs_stage_before_drilled"),
        ({"well": "OBS-01"}, "egs_stage_monitor_well"),
        ({"well": "DRF-01"}, "egs_well_not_active"),
        ({"well": "NOPE-01"}, "egs_well_not_found"),
    ]
    for index, (over, code) in enumerate(cases):
        text = STAGE.format(**_stage_fields(f"BAD-{index}", **over))
        assert err(seeded, text) == code


def test_stage_numeric_ranges(seeded: Runner) -> None:
    active_well(seeded)
    cases = [
        ({"no": "0"}, "egs_stage_no_out_of_range"),
        ({"no": "201"}, "egs_stage_no_out_of_range"),
        ({"fluid": "999"}, "egs_planned_fluid_milli_m3_out_of_range"),
        ({"fluid": "100000001"}, "egs_planned_fluid_milli_m3_out_of_range"),
        ({"proppant": "-1"}, "egs_planned_proppant_kg_out_of_range"),
        ({"proppant": "10000001"}, "egs_planned_proppant_kg_out_of_range"),
        ({"pressure": "999"}, "egs_design_pressure_milli_bar_out_of_range"),
        ({"pressure": "700001"}, "egs_design_pressure_milli_bar_out_of_range"),
        ({"rate": "99"}, "egs_design_rate_milli_l_s_out_of_range"),
        ({"rate": "500001"}, "egs_design_rate_milli_l_s_out_of_range"),
    ]
    for index, (over, code) in enumerate(cases):
        text = STAGE.format(**_stage_fields(f"BAD-{index}", **over))
        assert err(seeded, text) == code


def test_stage_proppant_concentration_gate(seeded: Runner) -> None:
    active_well(seeded)
    thick = STAGE.format(**_stage_fields("BAD-01", fluid="1000000", proppant="500001"))
    assert err(seeded, thick) == "egs_stage_proppant_concentration"
    at_limit = add_stage(seeded, "STG-01", fluid="1000000", proppant="500000")
    assert at_limit["proppant_milli_kg_m3"] == 500000
    slickwater = add_stage(seeded, "STG-02", no="2", proppant="0")
    assert slickwater["proppant_milli_kg_m3"] == 0


def test_stage_duplicate_number_and_void_reuse(seeded: Runner) -> None:
    active_well(seeded)
    add_stage(seeded)
    duplicate = STAGE.format(**_stage_fields("STG-02"))
    assert err(seeded, duplicate) == "egs_stage_duplicate_number"
    ok(seeded, "egsstage status STG-01 void --on 2026-01-20")
    reused = add_stage(seeded, "STG-02")
    assert reused["stage_no"] == 1
    listed = ok(seeded, "egsstage list --well INJ-01 --status planned")
    assert [row["code"] for row in listed["egs_stages"]] == ["STG-02"]
    by_site = ok(seeded, "egsstage list --site SITE-01")
    assert len(by_site["egs_stages"]) == 2


def test_stage_pumping_is_one_at_a_time(seeded: Runner) -> None:
    active_well(seeded)
    pumping_stage(seeded)
    add_stage(seeded, "STG-02", no="2", scheduled="2026-02-05")
    early = "egsstage status STG-02 pumping --on 2026-02-04"
    assert err(seeded, early) == "egs_stage_pumped_before_scheduled"
    clash = "egsstage status STG-02 pumping --on 2026-02-05"
    assert err(seeded, clash) == "egs_stage_already_pumping"
    ok(
        seeded,
        "egsstage status STG-01 completed --on 2026-02-05",
        actor="chief.engineer",
    )
    second = ok(seeded, clash)["egs_stage"]
    assert second["status"] == "pumping"
    well = ok(seeded, "egswell show INJ-01")["egs_well"]
    assert well["stages"] == 2
    assert well["completed_stages"] == 1
    assert well["pumping_stages"] == 1
    assert well["fluid_milli_m3_total"] == 5000000
    assert well["proppant_kg_total"] == 200000


def test_stage_closure_is_second_person_and_dated(seeded: Runner) -> None:
    active_well(seeded)
    pumping_stage(seeded)
    own = "egsstage status STG-01 completed --on 2026-02-03"
    assert err(seeded, own) != ""
    early = "egsstage status STG-01 completed --on 2026-01-31"
    assert err(seeded, early, actor="chief.engineer") == ("egs_stage_closed_before_scheduled")
    closed = ok(seeded, own, actor="chief.engineer")["egs_stage"]
    assert closed["status"] == "completed"
    assert closed["closed_by"] == "chief.engineer"
    assert closed["closed_on"] == "2026-02-03"
    assert err(seeded, "egsstage status STG-01 void --on 2026-02-04") != ""
    assert err(seeded, "egsstage show NOPE-01") == "egs_stage_not_found"


def test_stage_abort_and_suspended_well(seeded: Runner) -> None:
    active_well(seeded)
    add_stage(seeded)
    ok(seeded, "egswell status INJ-01 suspended --on 2026-01-20")
    blocked = "egsstage status STG-01 pumping --on 2026-02-01"
    assert err(seeded, blocked) == "egs_well_not_active"
    ok(seeded, "egswell status INJ-01 active --on 2026-01-21")
    ok(seeded, blocked)
    aborted = ok(
        seeded,
        "egsstage status STG-01 aborted --on 2026-02-02",
        actor="chief.engineer",
    )["egs_stage"]
    assert aborted["status"] == "aborted"
    well = ok(seeded, "egswell show INJ-01")["egs_well"]
    assert well["completed_stages"] == 0
    assert well["fluid_milli_m3_total"] == 0


def test_monitor_kinds_and_depth_agreement(seeded: Runner) -> None:
    borehole = add_monitor(seeded)
    assert borehole["kind"] == "borehole_geophone"
    assert borehole["depth_m"] == "1500.000"
    assert borehole["seismic_events"] == 0
    surface = add_monitor(seeded, "MON-02", kind="surface_array", depth="0", sensors="40")
    assert surface["depth_milli_m"] == 0
    shallow = add_monitor(seeded, "MON-03", kind="shallow_borehole", depth="500000")
    assert shallow["depth_milli_m"] == 500000
    cases = [
        ({"kind": "surface_array", "depth": "1"}, "egs_surface_array_depth"),
        ({"depth": "0"}, "egs_monitor_depth_missing"),
        (
            {"kind": "shallow_borehole", "depth": "500001"},
            "egs_shallow_borehole_too_deep",
        ),
        ({"sensors": "2"}, "egs_geophone_string_too_short"),
    ]
    for index, (over, code) in enumerate(cases):
        text = MONITOR.format(**_monitor_fields(f"BAD-{index}", **over))
        assert err(seeded, text) == code


def test_monitor_numeric_ranges(seeded: Runner) -> None:
    cases = [
        ({"sensors": "0"}, "egs_sensor_count_out_of_range"),
        ({"sensors": "501"}, "egs_sensor_count_out_of_range"),
        ({"depth": "-1"}, "egs_depth_milli_m_out_of_range"),
        ({"depth": "8000001"}, "egs_depth_milli_m_out_of_range"),
        ({"sample": "9"}, "egs_sample_rate_hz_out_of_range"),
        ({"sample": "10001"}, "egs_sample_rate_hz_out_of_range"),
        (
            {"threshold": "-3001"},
            "egs_detection_threshold_milli_mag_out_of_range",
        ),
        (
            {"threshold": "2001"},
            "egs_detection_threshold_milli_mag_out_of_range",
        ),
    ]
    for index, (over, code) in enumerate(cases):
        text = MONITOR.format(**_monitor_fields(f"BAD-{index}", **over))
        assert err(seeded, text) == code
    edge = add_monitor(
        seeded,
        "MON-09",
        sensors="500",
        depth="8000000",
        sample="10000",
        threshold="2000",
    )
    assert edge["sensor_count"] == 500
    assert edge["detection_threshold_milli_mag"] == 2000


def test_monitor_duplicate_array_and_listing(seeded: Runner) -> None:
    add_monitor(seeded)
    duplicate = MONITOR.format(**_monitor_fields("MON-02", array="ARR-MON-01"))
    assert err(seeded, duplicate) == "egs_monitor_duplicate_array"
    add_monitor(seeded, "MON-02", kind="surface_array", depth="0")
    listed = ok(seeded, "egsmonitor list --site SITE-01")
    assert [row["code"] for row in listed["egs_monitors"]] == [
        "MON-01",
        "MON-02",
    ]
    by_kind = ok(seeded, "egsmonitor list --kind surface_array")
    assert [row["code"] for row in by_kind["egs_monitors"]] == ["MON-02"]
    by_status = ok(seeded, "egsmonitor list --status draft")
    assert len(by_status["egs_monitors"]) == 2
    assert err(seeded, "egsmonitor show NOPE-01") == "egs_monitor_not_found"


def test_monitor_activation_and_retirement(seeded: Runner) -> None:
    add_monitor(seeded)
    early = "egsmonitor status MON-01 active --on 2026-01-04"
    assert err(seeded, early, actor="chief.engineer") == ("egs_monitor_activated_before_installed")
    own = "egsmonitor status MON-01 active --on 2026-01-06"
    assert err(seeded, own) != ""
    monitor = ok(seeded, own, actor="chief.engineer")["egs_monitor"]
    assert monitor["status"] == "active"
    assert monitor["approved_by"] == "chief.engineer"
    ok(seeded, "egsmonitor status MON-01 suspended --on 2026-03-01")
    ok(seeded, "egsmonitor status MON-01 active --on 2026-03-02")
    early_retire = "egsmonitor status MON-01 retired --on 2026-01-04"
    assert err(seeded, early_retire, actor="chief.engineer") == (
        "egs_monitor_retired_before_installed"
    )
    retired = ok(
        seeded,
        "egsmonitor status MON-01 retired --on 2026-04-01",
        actor="chief.engineer",
    )["egs_monitor"]
    assert retired["status"] == "retired"
    again = add_monitor(seeded, "MON-09", array="ARR-MON-01")
    assert again["array_ref"] == "ARR-MON-01"
