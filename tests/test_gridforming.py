"""Grid-forming units and tuning tests: physics and activation gate."""

from __future__ import annotations

from solvara.gridforming import droop_response_w, expected_inertia_w, kinetic_energy_ws
from tests.conftest import Runner, err, err_status, ok

UNIT = (
    "gfunit add {code} --site SITE-01 --name Inverter1"
    " --control-mode virtual_synchronous_machine --rated-kw 500"
    " --operating-kw 300 --inertia-s 5 --droop-percent 4"
    " --nominal-freq-hz 50 --fault-current-pu 2.5"
)
TEST = (
    "gftest add {code} --unit GF-01 --kind inertia_step --tested-on 2026-01-10"
    " --measured-inertia-s {inertia} --measured-droop-percent {droop}"
    " --response-ms {ms}"
)


def add_unit(run: Runner, code: str = "GF-01") -> dict:  # type: ignore[type-arg]
    return ok(run, UNIT.format(code=code))["gf_unit"]


def prove_tuning(run: Runner, code: str = "GT-01") -> dict:  # type: ignore[type-arg]
    test = ok(run, TEST.format(code=code, inertia="5.2", droop="4.1", ms="120"))["gf_test"]
    ok(run, f"gftest status {code} verified --on 2026-01-12", actor="assurance.lead")
    return test


def active_unit(run: Runner) -> dict:  # type: ignore[type-arg]
    add_unit(run)
    prove_tuning(run)
    return ok(run, "gfunit status GF-01 active")["gf_unit"]


def test_physics_derivations() -> None:
    # H=5 s on 500 kW stores a 2.5 MWs equivalent; 4% droop moves
    # 125 kW for half a hertz on a 50 Hz system.
    assert kinetic_energy_ws(500_000, 5000) == 2_500_000
    assert droop_response_w(500_000, 400, 50_000) == 125_000
    # Swing equation: 1 Hz/s RoCoF answers with a fifth of rating.
    assert expected_inertia_w(500_000, 5000, 50_000, 1000) == 100_000
    assert expected_inertia_w(500_000, 5000, 50_000, 0) == 0
    # The same machine on 60 Hz answers proportionally less.
    assert expected_inertia_w(600_000, 6000, 60_000, 1000) == 120_000


def test_unit_registration_and_validation(seeded: Runner) -> None:
    unit = add_unit(seeded)
    assert unit["status"] == "draft" and unit["site"] == "SITE-01"
    assert unit["headroom_w"] == 200_000 and unit["headroom_bp"] == 4000
    assert unit["kinetic_energy_ws"] == 2_500_000
    assert unit["droop_response_500mhz_w"] == 125_000
    assert unit["fault_current_w"] == 1_250_000
    assert unit["uncommitted_headroom_w"] == 200_000
    assert err(seeded, UNIT.format(code="GF-01")) == "duplicate_code"
    over = UNIT.format(code="GF-02").replace("--operating-kw 300", "--operating-kw 501")
    assert err(seeded, over) == "operating_above_rated"
    low_h = UNIT.format(code="GF-02").replace("--inertia-s 5", "--inertia-s 0.4")
    assert err(seeded, low_h) == "inertia_out_of_range"
    steep = UNIT.format(code="GF-02").replace("--droop-percent 4", "--droop-percent 11")
    assert err(seeded, steep) == "droop_out_of_range"
    freq = UNIT.format(code="GF-02").replace("--nominal-freq-hz 50", "--nominal-freq-hz 55")
    assert err(seeded, freq) == "nominal_freq_out_of_range"
    fault = UNIT.format(code="GF-02").replace("--fault-current-pu 2.5", "--fault-current-pu 0.5")
    assert err(seeded, fault) == "fault_current_out_of_range"
    nowhere = UNIT.format(code="GF-02").replace("SITE-01", "SITE-99")
    assert err_status(seeded, nowhere)[0] == 1
    assert err_status(seeded, "gfunit show GF-99") == (1, "grid-forming_unit_not_found")
    listed = ok(seeded, "gfunit list --site SITE-01 --status draft")["gf_units"]
    assert [row["code"] for row in listed] == ["GF-01"]
    by_mode = ok(seeded, "gfunit list --control-mode droop")["gf_units"]
    assert by_mode == []


def test_activation_needs_verified_tuning_within_tolerance(seeded: Runner) -> None:
    add_unit(seeded)
    assert err(seeded, "gfunit status GF-01 active") == "tuning_unproven"
    # Measured 30% high: verified, but it does not prove the setting.
    wild = ok(seeded, TEST.format(code="GT-01", inertia="6.5", droop="4", ms="100"))["gf_test"]
    assert wild["inertia_variance_bp"] == 3000 and wild["within_tolerance"] is False
    assert err(seeded, "gftest status GT-01 verified --on 2026-01-12") == "segregation_of_duties"
    early = "gftest status GT-01 verified --on 2026-01-09"
    assert err(seeded, early, actor="assurance.lead") == "verified_before_test"
    ok(seeded, "gftest status GT-01 verified --on 2026-01-12", actor="assurance.lead")
    assert err(seeded, "gfunit status GF-01 active") == "tuning_unproven"
    # In tolerance but too slow to be inertia.
    slow = ok(seeded, TEST.format(code="GT-02", inertia="5.1", droop="4", ms="600"))["gf_test"]
    assert slow["within_tolerance"] is False
    ok(seeded, "gftest status GT-02 verified --on 2026-01-12", actor="assurance.lead")
    assert err(seeded, "gfunit status GF-01 active") == "tuning_unproven"
    # A voided good test proves nothing either.
    ok(seeded, TEST.format(code="GT-03", inertia="5.2", droop="4.1", ms="120"))
    ok(seeded, "gftest status GT-03 void")
    assert err(seeded, "gfunit status GF-01 active") == "tuning_unproven"
    prove_tuning(seeded, "GT-04")
    unit = ok(seeded, "gfunit status GF-01 active")["gf_unit"]
    assert unit["status"] == "active" and unit["verified_tests"] == 3
    assert err(seeded, "gfunit status GF-01 active") == "already_in_status"
    assert err(seeded, "gfunit status GF-01 draft") == "bad_transition"


def test_test_validation_and_retirement(seeded: Runner) -> None:
    unit = active_unit(seeded)
    assert unit["status"] == "active"
    bad = TEST.format(code="GT-09", inertia="31", droop="4", ms="100")
    assert err(seeded, bad) == "measured_inertia_out_of_range"
    bad_droop = TEST.format(code="GT-09", inertia="5", droop="21", ms="100")
    assert err(seeded, bad_droop) == "measured_droop_out_of_range"
    ghost = TEST.format(code="GT-09", inertia="5", droop="4", ms="100").replace("GF-01", "GF-99")
    assert err_status(seeded, ghost)[0] == 1
    listed = ok(seeded, "gftest list --unit GF-01 --status verified")["gf_tests"]
    assert [row["code"] for row in listed] == ["GT-01"]
    ok(seeded, "gfunit status GF-01 suspended")
    ok(seeded, "gfunit status GF-01 active")
    ok(seeded, "gfunit status GF-01 retired")
    late = TEST.format(code="GT-10", inertia="5", droop="4", ms="100")
    assert err(seeded, late) == "unit_retired"
    assert err(seeded, "gfunit status GF-01 active") == "bad_transition"
