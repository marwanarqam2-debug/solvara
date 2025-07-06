"""Heavy lifts and mobilisations: crane, wind and campaign gates."""

from __future__ import annotations

from tests.conftest import Runner, err, ok
from tests.test_ofl_bases import active_base

LIFT = (
    "ofllift add {code} --base {base} --asset {asset}"
    " --component-kind {kind} --lift-on {lift_on} --mass-kg {mass}"
    " --rigging-kg {rigging} --wind-limit-ms {limit}"
    " --forecast-wind-ms {forecast}"
)
MOB = (
    "oflmob add {code} --base {base} --kind {kind}"
    " --starts-on {starts} --ends-on {ends}"
    " --planned-turbines {turbines} --technician-count {techs}"
    " --vessel-days {vessel_days} --helicopter-hours {heli}"
    " --budget {budget}"
)


def add_turbine(run: Runner, code: str = "WT-01") -> None:
    ok(
        run,
        f"asset add {code} --site SITE-01 --kind wind_turbine"
        f" --name Turbine{code} --rated-kw 8000",
    )


def add_lift(run: Runner, code: str = "LIFT-01", **over: str) -> dict:  # type: ignore[type-arg]
    fields = {
        "code": code,
        "base": "BASE-01",
        "asset": "WT-01",
        "kind": "gearbox",
        "lift_on": "2026-07-10",
        "mass": "45000",
        "rigging": "3000",
        "limit": "12",
        "forecast": "8.5",
    }
    fields.update(over)
    return ok(run, LIFT.format(**fields))["ofl_lift"]


def add_mob(run: Runner, code: str = "MOB-01", **over: str) -> dict:  # type: ignore[type-arg]
    fields = {
        "code": code,
        "base": "BASE-01",
        "kind": "major_component",
        "starts": "2026-07-01",
        "ends": "2026-07-31",
        "turbines": "6",
        "techs": "18",
        "vessel_days": "20",
        "heli": "12.5",
        "budget": "900000",
    }
    fields.update(over)
    return ok(run, MOB.format(**fields))["ofl_mobilisation"]


def test_lift_derivations(seeded: Runner) -> None:
    active_base(seeded)
    add_turbine(seeded)
    lift = add_lift(seeded)
    assert lift["status"] == "planned" and lift["asset"] == "WT-01"
    assert lift["gross_mass_kg"] == 48_000
    assert lift["crane_utilisation_bp"] == 4000
    assert lift["crane_headroom_kg"] == 72_000
    assert lift["rigging_share_bp"] == 625
    assert lift["wind_margin_milli_ms"] == 3500
    assert lift["within_wind_limit"] is True
    listed = ok(seeded, "ofllift list --base BASE-01 --asset WT-01")
    assert [row["code"] for row in listed["ofl_lifts"]] == ["LIFT-01"]
    assert err(seeded, "ofllift show LIFT-99") == "ofl_lift_not_found"


def test_lift_crane_wind_and_site_gates(seeded: Runner) -> None:
    active_base(seeded)
    add_turbine(seeded)
    gross_over = LIFT.format(
        code="LIFT-02",
        base="BASE-01",
        asset="WT-01",
        kind="transformer",
        lift_on="2026-07-10",
        mass="118000",
        rigging="2001",
        limit="12",
        forecast="8",
    )
    assert err(seeded, gross_over) == "ofl_gross_above_crane_capacity"
    # Gross exactly at capacity is allowed; the rigging counts.
    at_limit = add_lift(seeded, code="LIFT-03", mass="118000", rigging="2000")
    assert at_limit["crane_utilisation_bp"] == 10_000
    assert at_limit["crane_headroom_kg"] == 0
    storm = LIFT.format(
        code="LIFT-04",
        base="BASE-01",
        asset="WT-01",
        kind="blade",
        lift_on="2026-07-10",
        mass="20000",
        rigging="1000",
        limit="25.001",
        forecast="8",
    )
    assert err(seeded, storm) == "ofl_wind_limit_out_of_range"
    missing_asset = storm.replace("25.001", "12").replace("WT-01", "WT-99")
    assert err(seeded, missing_asset) == "asset_not_found"
    ok(seeded, "site add SITE-02 --name FarField --kind wind --grid-limit-kw 500")
    ok(
        seeded,
        "asset add WT-02 --site SITE-02 --kind wind_turbine" " --name TurbineWT02 --rated-kw 8000",
    )
    wrong_site = storm.replace("25.001", "12").replace("WT-01", "WT-02")
    assert err(seeded, wrong_site) == "ofl_asset_site_mismatch"


def test_lift_approval_second_person_and_wind(seeded: Runner) -> None:
    active_base(seeded)
    add_turbine(seeded)
    add_lift(seeded)
    assert err(seeded, "ofllift status LIFT-01 approved --on 2026-07-09") == "segregation_of_duties"
    assert (
        err(
            seeded,
            "ofllift status LIFT-01 approved --on 2026-07-11",
            actor="marine.lead",
        )
        == "ofl_approved_after_lift"
    )
    approved = ok(seeded, "ofllift status LIFT-01 approved --on 2026-07-09", actor="marine.lead")[
        "ofl_lift"
    ]
    assert approved["approved_by"] == "marine.lead"
    assert approved["approved_on"] == "2026-07-09"
    # An approved lift blocks retiring its base until it completes.
    assert err(seeded, "oflbase status BASE-01 retired") == "ofl_base_commitments_open"
    ok(seeded, "ofllift status LIFT-01 completed")
    assert err(seeded, "ofllift status LIFT-01 cancelled") == "bad_transition"
    gusty = add_lift(seeded, code="LIFT-02", forecast="12.5")
    assert gusty["within_wind_limit"] is False
    assert gusty["wind_margin_milli_ms"] == -500
    assert (
        err(seeded, "ofllift status LIFT-02 approved --on 2026-07-09", actor="marine.lead")
        == "ofl_forecast_above_wind_limit"
    )
    ok(seeded, "ofllift status LIFT-02 cancelled")
    ok(seeded, "oflbase status BASE-01 retired")


def test_mobilisation_derivations(seeded: Runner) -> None:
    active_base(seeded)
    mob = add_mob(seeded)
    assert mob["status"] == "draft" and mob["base"] == "BASE-01"
    assert mob["duration_days"] == 30
    assert mob["technician_days"] == 540
    assert mob["turbines_per_day_milli"] == 200
    assert mob["budget_cents"] == 90_000_000
    assert mob["budget_per_turbine_cents"] == 15_000_000
    assert mob["budget_per_technician_day_cents"] == 166_667
    assert mob["vessel_days_per_turbine_milli"] == 3333
    assert mob["helicopter_milli_hours"] == 12_500
    listed = ok(seeded, "oflmob list --base BASE-01 --kind major_component")
    assert [row["code"] for row in listed["ofl_mobilisations"]] == ["MOB-01"]
    assert err(seeded, "oflmob show MOB-99") == "ofl_mobilisation_not_found"


def test_mobilisation_drafting_gates(seeded: Runner) -> None:
    active_base(seeded)
    inverted = MOB.format(
        code="MOB-02",
        base="BASE-01",
        kind="inspection",
        starts="2026-07-31",
        ends="2026-07-01",
        turbines="6",
        techs="18",
        vessel_days="20",
        heli="0",
        budget="100000",
    )
    assert err(seeded, inverted) == "ofl_window_inverted"
    no_access = inverted.replace("2026-07-31", "2026-07-01").replace(
        "--ends-on 2026-07-01", "--ends-on 2026-07-31"
    )
    no_access = no_access.replace("--vessel-days 20", "--vessel-days 0")
    assert err(seeded, no_access) == "ofl_no_access_means"
    # Helicopter-only access is a real mobilisation.
    heli_only = add_mob(seeded, code="MOB-03", vessel_days="0", heli="40")
    assert heli_only["vessel_days"] == 0
    army = MOB.format(
        code="MOB-04",
        base="BASE-01",
        kind="annual_service",
        starts="2026-08-01",
        ends="2026-08-31",
        turbines="2",
        techs="49",
        vessel_days="10",
        heli="0",
        budget="100000",
    )
    assert err(seeded, army) == "ofl_crew_out_of_range"
    at_cap = add_mob(
        seeded, code="MOB-05", turbines="2", techs="48", starts="2026-08-01", ends="2026-08-31"
    )
    assert at_cap["technician_count"] == 48


def test_mobilisation_activation_overlap_and_retirement(seeded: Runner) -> None:
    active_base(seeded)
    add_mob(seeded)
    assert err(seeded, "oflmob status MOB-01 active --on 2026-07-01") == "segregation_of_duties"
    assert (
        err(seeded, "oflmob status MOB-01 active --on 2026-06-30", actor="marine.lead")
        == "ofl_confirmed_before_start"
    )
    active = ok(seeded, "oflmob status MOB-01 active --on 2026-07-01", actor="marine.lead")[
        "ofl_mobilisation"
    ]
    assert active["confirmed_by"] == "marine.lead"
    assert err(seeded, "oflbase status BASE-01 retired") == "ofl_base_commitments_open"
    add_mob(seeded, code="MOB-02", starts="2026-07-15", ends="2026-08-15")
    assert (
        err(seeded, "oflmob status MOB-02 active --on 2026-07-15", actor="marine.lead")
        == "ofl_mobilisation_overlap"
    )
    # A different kind may share the window; the same kind may follow on.
    add_mob(seeded, code="MOB-03", kind="blade_campaign")
    ok(seeded, "oflmob status MOB-03 active --on 2026-07-01", actor="marine.lead")
    add_mob(seeded, code="MOB-04", starts="2026-07-31", ends="2026-08-31")
    ok(seeded, "oflmob status MOB-04 active --on 2026-07-31", actor="marine.lead")
    ok(seeded, "oflmob status MOB-01 completed")
    ok(seeded, "oflmob status MOB-03 cancelled")
    ok(seeded, "oflmob status MOB-04 completed")
    assert err(seeded, "oflmob status MOB-01 active") == "bad_transition"
    ok(seeded, "oflbase status BASE-01 retired")
