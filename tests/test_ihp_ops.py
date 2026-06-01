"""Heat-pump units, loops and performance runs.

The envelope gates: refrigerant sink ceilings, lift and rated
COP caps, minimum COP against the nameplate, one live unit
reference per plant, second-person approval, loop medium/side
agreement with envelope, capacity and velocity gates, run
envelope and nameplate caps with COP, grade and result
derived, and retirement blocked by active loops or unverified
records. Refrigerant checks and the unit report live in
``test_ihp_reports``.
"""

from __future__ import annotations

import pytest

from tests.conftest import Runner, err, ok

UNIT = (
    "ihpunit add {code} --site {site} --plant-ref {plant}"
    " --unit-ref {ref} --source-kind {source}"
    " --refrigerant {refrigerant} --compressor-kind {compressor}"
    " --commissioned-on {commissioned}"
    " --rated-heat-kw {heat} --rated-power-kw {power}"
    " --source-temp-min-milli-c {source_min}"
    " --source-temp-max-milli-c {source_max}"
    " --sink-temp-min-milli-c {sink_min}"
    " --sink-temp-max-milli-c {sink_max}"
    " --min-cop-milli {min_cop} --design-life-years {life}"
)
LOOP = (
    "ihploop add {code} --unit {unit} --loop-kind {kind}"
    " --medium {medium} --commissioned-on {commissioned}"
    " --design-flow-milli-l-s {flow}"
    " --supply-temp-milli-c {supply}"
    " --return-temp-milli-c {returned}"
    " --max-pressure-milli-bar {pressure} --pipe-dn-mm {dn}"
)
RUN = (
    "ihprun add {code} --unit {unit} --run-ref {ref}"
    " --run-on {run_on} --duration-minutes {duration}"
    " --source-temp-milli-c {source} --sink-temp-milli-c {sink}"
    " --heat-kwh-milli {heat} --electricity-kwh-milli {elec}"
    " --aux-kwh-milli {aux}"
)


def _unit_fields(code: str, **over: str) -> dict[str, str]:
    fields = {
        "code": code,
        "site": "SITE-01",
        "plant": "P1",
        "ref": f"U-{code}",
        "source": "waste_heat",
        "refrigerant": "r717_ammonia",
        "compressor": "screw",
        "commissioned": "2026-01-01",
        "heat": "4000",
        "power": "1000",
        "source_min": "10000",
        "source_max": "40000",
        "sink_min": "50000",
        "sink_max": "90000",
        "min_cop": "3000",
        "life": "20",
    }
    fields.update(over)
    return fields


def add_unit(run: Runner, code: str = "IHP-01", **over: str) -> dict:  # type: ignore[type-arg]
    return ok(run, UNIT.format(**_unit_fields(code, **over)))["ihp_unit"]


def active_unit(run: Runner, code: str = "IHP-01", **over: str) -> dict:  # type: ignore[type-arg]
    add_unit(run, code, **over)
    return ok(run, f"ihpunit status {code} active --on 2026-01-02", actor="qa.lead")["ihp_unit"]


def _loop_fields(code: str, **over: str) -> dict[str, str]:
    fields = {
        "code": code,
        "unit": "IHP-01",
        "kind": "sink",
        "medium": "water",
        "commissioned": "2026-01-01",
        "flow": "48000",
        "supply": "80000",
        "returned": "60000",
        "pressure": "16000",
        "dn": "200",
    }
    fields.update(over)
    return fields


def add_loop(run: Runner, code: str = "LOOP-SINK", **over: str) -> dict:  # type: ignore[type-arg]
    return ok(run, LOOP.format(**_loop_fields(code, **over)))["ihp_loop"]


def active_loops(run: Runner) -> None:
    add_loop(run)
    add_loop(
        run,
        "LOOP-SRC",
        kind="source",
        medium="glycol",
        flow="60000",
        supply="30000",
        returned="20000",
        dn="250",
    )
    for code in ("LOOP-SINK", "LOOP-SRC"):
        ok(run, f"ihploop status {code} active --on 2026-01-02", actor="qa.lead")


def _run_fields(code: str, **over: str) -> dict[str, str]:
    fields = {
        "code": code,
        "unit": "IHP-01",
        "ref": f"R-{code}",
        "run_on": "2026-01-05",
        "duration": "1440",
        "source": "30000",
        "sink": "80000",
        "heat": "80000000",
        "elec": "20000000",
        "aux": "0",
    }
    fields.update(over)
    return fields


def add_run(run: Runner, code: str = "RUN-01", **over: str) -> dict:  # type: ignore[type-arg]
    return ok(run, RUN.format(**_run_fields(code, **over)))["ihp_run"]


def test_unit_derived_figures(seeded: Runner) -> None:
    unit = add_unit(seeded)
    assert unit["status"] == "draft"
    assert unit["rated_cop_milli"] == 4000
    assert unit["envelope_lift_milli_c"] == 80000
    assert unit["seasonal_cop_milli"] is None
    assert unit["runs"] == 0 and unit["active_loops"] == 0


@pytest.mark.parametrize(
    ("over", "code"),
    [
        ({"heat": "9"}, "ihp_rated_heat_kw_out_of_range"),
        ({"power": "4"}, "ihp_rated_power_kw_out_of_range"),
        ({"source_min": "40000"}, "ihp_source_envelope_inverted"),
        ({"sink_min": "90000"}, "ihp_sink_envelope_inverted"),
        ({"refrigerant": "r290_propane"}, "ihp_sink_above_refrigerant"),
        ({"source_min": "-20000", "sink_max": "120000"}, "ihp_lift_too_high"),
        ({"heat": "9000"}, "ihp_rated_cop_too_high"),
        ({"min_cop": "4001"}, "ihp_min_cop_above_rated"),
        ({"life": "4"}, "ihp_design_life_years_out_of_range"),
    ],
)
def test_unit_envelope_gates(seeded: Runner, over: dict[str, str], code: str) -> None:
    assert err(seeded, UNIT.format(**_unit_fields("IHP-X", **over))) == code


def test_unit_duplicate_ref_and_second_person(seeded: Runner) -> None:
    add_unit(seeded)
    assert (
        err(seeded, UNIT.format(**_unit_fields("IHP-02", ref="U-IHP-01")))
        == "ihp_unit_duplicate_ref"
    )
    status, payload, _ = seeded("ihpunit", "status", "IHP-01", "active", "--on", "2026-01-02")
    assert status == 1
    assert payload["error"] == "segregation_of_duties"  # type: ignore[index]
    unit = ok(seeded, "ihpunit status IHP-01 active --on 2026-01-02", actor="qa.lead")["ihp_unit"]
    assert unit["approved_by"] == "qa.lead"


def test_unit_activation_before_commissioned(seeded: Runner) -> None:
    add_unit(seeded)
    assert (
        err(seeded, "ihpunit status IHP-01 active --on 2025-12-31", actor="qa.lead")
        == "ihp_unit_activated_before_commissioned"
    )


def test_loop_derived_figures(seeded: Runner) -> None:
    active_unit(seeded)
    loop = add_loop(seeded)
    assert loop["delta_t_milli_c"] == 20000
    assert loop["capacity_milli_kw"] == 4018560
    assert loop["capacity_bp"] == 10046
    assert 0 < loop["velocity_milli_m_s"] <= 3000


@pytest.mark.parametrize(
    ("over", "code"),
    [
        ({"medium": "glycol"}, "ihp_loop_medium_mismatch"),
        ({"kind": "source", "medium": "steam"}, "ihp_loop_medium_mismatch"),
        ({"supply": "60000", "returned": "60000"}, "ihp_loop_delta_t_inverted"),
        ({"supply": "95000"}, "ihp_loop_sink_outside_envelope"),
        (
            {"kind": "source", "medium": "glycol", "supply": "45000", "returned": "35000"},
            "ihp_loop_source_outside_envelope",
        ),
        ({"flow": "1000"}, "ihp_loop_capacity_mismatch"),
        ({"flow": "200000"}, "ihp_loop_velocity_high"),
        ({"medium": "steam", "supply": "90000", "returned": "70000"}, "ihp_loop_steam_too_cold"),
        ({"commissioned": "2025-12-31"}, "ihp_loop_before_unit"),
    ],
)
def test_loop_gates(seeded: Runner, over: dict[str, str], code: str) -> None:
    active_unit(seeded)
    assert err(seeded, LOOP.format(**_loop_fields("LOOP-X", **over))) == code


def test_loop_duplicate_and_second_person(seeded: Runner) -> None:
    active_unit(seeded)
    add_loop(seeded)
    assert err(seeded, LOOP.format(**_loop_fields("LOOP-02"))) == "ihp_loop_duplicate_kind"
    status, payload, _ = seeded("ihploop", "status", "LOOP-SINK", "active", "--on", "2026-01-02")
    assert status == 1
    assert payload["error"] == "segregation_of_duties"  # type: ignore[index]


def test_run_derived_figures(seeded: Runner) -> None:
    active_unit(seeded)
    run_row = add_run(seeded)
    assert run_row["cop_milli"] == 4000
    assert run_row["lift_milli_c"] == 50000
    assert run_row["grade"] == "good"
    assert run_row["result"] == "pass"
    assert run_row["passed"] is True


def test_run_aux_counts_against_cop(seeded: Runner) -> None:
    active_unit(seeded)
    run_row = add_run(seeded, elec="16000000", aux="4000000")
    assert run_row["cop_milli"] == 4000
    assert run_row["input_kwh_milli"] == 20000000


def test_run_below_minimum_fails_exactly(seeded: Runner) -> None:
    active_unit(seeded)
    # COP 2.9995 rounds to 3000 milli but is below the promise.
    run_row = add_run(seeded, heat="59990000")
    assert run_row["cop_milli"] == 3000
    assert run_row["result"] == "fail"


@pytest.mark.parametrize(
    ("over", "code"),
    [
        ({"source": "5000"}, "ihp_run_source_outside_envelope"),
        ({"sink": "95000"}, "ihp_run_sink_outside_envelope"),
        ({"heat": "200000000"}, "ihp_run_heat_above_nameplate"),
        ({"elec": "40000000"}, "ihp_run_input_above_nameplate"),
        ({"run_on": "2025-12-31"}, "ihp_run_before_unit"),
        ({"duration": "14"}, "ihp_duration_minutes_out_of_range"),
    ],
)
def test_run_gates(seeded: Runner, over: dict[str, str], code: str) -> None:
    active_unit(seeded)
    assert err(seeded, RUN.format(**_run_fields("RUN-X", **over))) == code


def test_run_needs_active_unit(seeded: Runner) -> None:
    add_unit(seeded)
    assert err(seeded, RUN.format(**_run_fields("RUN-01"))) == "ihp_unit_not_active"


def test_run_duplicate_and_verification(seeded: Runner) -> None:
    active_unit(seeded)
    add_run(seeded)
    assert (
        err(seeded, RUN.format(**_run_fields("RUN-02", ref="R-RUN-01"))) == "ihp_run_duplicate_ref"
    )
    status, payload, _ = seeded("ihprun", "status", "RUN-01", "verified", "--on", "2026-01-06")
    assert status == 1
    assert payload["error"] == "segregation_of_duties"  # type: ignore[index]
    verified = ok(seeded, "ihprun status RUN-01 verified --on 2026-01-06", actor="qa.lead")[
        "ihp_run"
    ]
    assert verified["verified_by"] == "qa.lead"
    unit = ok(seeded, "ihpunit show IHP-01")["ihp_unit"]
    assert unit["seasonal_cop_milli"] == 4000
    assert unit["verified_runs"] == 1


def test_retirement_blocked_by_active_loop(seeded: Runner) -> None:
    active_unit(seeded)
    active_loops(seeded)
    assert (
        err(seeded, "ihpunit status IHP-01 retired --on 2026-02-01", actor="qa.lead")
        == "ihp_unit_loops_active"
    )


def test_retirement_blocked_by_unverified_run(seeded: Runner) -> None:
    active_unit(seeded)
    add_run(seeded)
    assert (
        err(seeded, "ihpunit status IHP-01 retired --on 2026-02-01", actor="qa.lead")
        == "ihp_unit_runs_unverified"
    )


def test_lists_and_filters(seeded: Runner) -> None:
    active_unit(seeded)
    active_loops(seeded)
    add_run(seeded)
    units = ok(seeded, "ihpunit list --source-kind waste_heat")["ihp_units"]
    assert [row["code"] for row in units] == ["IHP-01"]
    loops = ok(seeded, "ihploop list --unit IHP-01 --loop-kind source")["ihp_loops"]
    assert [row["code"] for row in loops] == ["LOOP-SRC"]
    runs = ok(seeded, "ihprun list --grade good --result pass")["ihp_runs"]
    assert [row["code"] for row in runs] == ["RUN-01"]
    assert ok(seeded, "ihpunit list --source-kind river")["ihp_units"] == []
