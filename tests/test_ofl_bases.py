"""O&M bases and staging lots: port promises and crane bounds."""

from __future__ import annotations

from tests.conftest import Runner, err, ok

BASE = (
    "oflbase add {code} --site {site} --name {name} --port-name {port}"
    " --distance-nm {distance} --berth-count {berths}"
    " --warehouse-area-m2 {warehouse} --laydown-area-m2 {laydown}"
    " --crane-capacity-kg {crane} --max-draft-m {draft}{commissioned}"
)
STAGE = (
    "oflstage add {code} --base {base} --component-kind {kind}"
    " --quantity {quantity} --reserved-quantity {reserved}"
    " --unit-mass-kg {mass} --criticality {criticality}"
    " --min-stock {min_stock}"
)


def add_base(run: Runner, code: str = "BASE-01", **over: str) -> dict:  # type: ignore[type-arg]
    fields = {
        "code": code,
        "site": "SITE-01",
        "name": "GrimsbyBase",
        "port": "Grimsby",
        "distance": "25.5",
        "berths": "4",
        "warehouse": "2000",
        "laydown": "6000",
        "crane": "120000",
        "draft": "6.5",
        "commissioned": " --commissioned-on 2026-06-01",
    }
    fields.update(over)
    return ok(run, BASE.format(**fields))["ofl_base"]


def active_base(run: Runner, code: str = "BASE-01", **over: str) -> None:
    add_base(run, code=code, **over)
    ok(run, f"oflbase status {code} active")


def add_staging(run: Runner, code: str = "STG-01", **over: str) -> dict:  # type: ignore[type-arg]
    fields = {
        "code": code,
        "base": "BASE-01",
        "kind": "gearbox",
        "quantity": "3",
        "reserved": "1",
        "mass": "45000",
        "criticality": "critical",
        "min_stock": "1",
    }
    fields.update(over)
    return ok(run, STAGE.format(**fields))["ofl_staging"]


def test_base_promises_and_derivations(seeded: Runner) -> None:
    base = add_base(seeded)
    assert base["status"] == "draft" and base["site"] == "SITE-01"
    assert base["distance_milli_nm"] == 25_500
    # 25.5 nautical miles at exactly 1.852 km each.
    assert base["distance_km_milli"] == 47_226
    assert base["total_area_m2"] == 8000
    assert base["warehouse_share_bp"] == 2500
    assert base["crane_capacity_tonnes_milli"] == 120_000
    assert base["area_per_berth_m2"] == 2000
    assert base["max_draft_mm"] == 6500
    listed = ok(seeded, "oflbase list --site SITE-01 --status draft")
    assert [row["code"] for row in listed["ofl_bases"]] == ["BASE-01"]
    assert err(seeded, "oflbase show BASE-99") == "ofl_base_not_found"


def test_base_range_gates(seeded: Runner) -> None:
    far = BASE.format(
        code="BASE-02",
        site="SITE-01",
        name="FarBase",
        port="Aberdeen",
        distance="500.001",
        berths="4",
        warehouse="1000",
        laydown="1000",
        crane="50000",
        draft="5",
        commissioned="",
    )
    assert err(seeded, far) == "ofl_distance_out_of_range"
    crowded = far.replace("500.001", "40").replace("--berth-count 4", "--berth-count 51")
    assert err(seeded, crowded) == "ofl_berths_out_of_range"
    no_area = far.replace("500.001", "40").replace(
        "--warehouse-area-m2 1000 --laydown-area-m2 1000",
        "--warehouse-area-m2 0 --laydown-area-m2 0",
    )
    assert err(seeded, no_area) == "ofl_no_shore_area"
    # Exactly 500 nautical miles and 50 berths are inside the gates.
    edge = add_base(seeded, code="BASE-03", distance="500", berths="50")
    assert edge["distance_km_milli"] == 926_000


def test_base_activation_and_retirement_gate(seeded: Runner) -> None:
    add_base(seeded, commissioned="")
    assert err(seeded, "oflbase status BASE-01 active") == "ofl_base_not_commissioned"
    ok(seeded, "oflbase status BASE-01 retired")
    assert err(seeded, "oflbase status BASE-01 active") == "bad_transition"
    active_base(seeded, code="BASE-02")
    ok(seeded, "oflbase status BASE-02 suspended")
    ok(seeded, "oflbase status BASE-02 active")
    ok(seeded, "oflbase status BASE-02 retired")


def test_staging_derivations_and_min_stock(seeded: Runner) -> None:
    active_base(seeded)
    lot = add_staging(seeded)
    assert lot["status"] == "planned" and lot["base"] == "BASE-01"
    assert lot["available_quantity"] == 2
    assert lot["total_mass_kg"] == 135_000
    assert lot["available_mass_kg"] == 90_000
    assert lot["reserved_share_bp"] == 3333
    assert lot["crane_utilisation_bp"] == 3750
    assert lot["below_min_stock"] is False
    thin = add_staging(
        seeded, code="STG-02", kind="blade", quantity="2", reserved="2", min_stock="1"
    )
    assert thin["available_quantity"] == 0 and thin["below_min_stock"] is True
    listed = ok(seeded, "oflstage list --base BASE-01 --criticality critical")
    assert [row["code"] for row in listed["ofl_stagings"]] == ["STG-01", "STG-02"]
    assert err(seeded, "oflstage show STG-99") == "ofl_staging_not_found"


def test_staging_crane_and_reservation_gates(seeded: Runner) -> None:
    active_base(seeded)
    heavy = STAGE.format(
        code="STG-02",
        base="BASE-01",
        kind="transformer",
        quantity="1",
        reserved="0",
        mass="120001",
        criticality="major",
        min_stock="0",
    )
    assert err(seeded, heavy) == "ofl_unit_above_crane_capacity"
    # A unit exactly at crane capacity stages; one kilogram more does not.
    at_limit = add_staging(seeded, code="STG-03", mass="120000", quantity="1", reserved="0")
    assert at_limit["crane_utilisation_bp"] == 10_000
    over_reserved = STAGE.format(
        code="STG-04",
        base="BASE-01",
        kind="hub",
        quantity="1",
        reserved="2",
        mass="10000",
        criticality="minor",
        min_stock="0",
    )
    assert err(seeded, over_reserved) == "ofl_reserved_above_quantity"
    missing_base = over_reserved.replace("BASE-01", "BASE-99").replace(
        "--reserved-quantity 2", "--reserved-quantity 1"
    )
    assert err(seeded, missing_base) == "ofl_base_not_found"


def test_staging_lifecycle_needs_active_base(seeded: Runner) -> None:
    add_base(seeded)
    add_staging(seeded)
    assert err(seeded, "oflstage status STG-01 staged --on 2026-07-01") == "ofl_base_not_active"
    ok(seeded, "oflbase status BASE-01 active")
    staged = ok(seeded, "oflstage status STG-01 staged --on 2026-07-01")["ofl_staging"]
    assert staged["status"] == "staged" and staged["staged_on"] == "2026-07-01"
    ok(seeded, "oflstage status STG-01 depleted")
    assert err(seeded, "oflstage status STG-01 staged") == "bad_transition"
    add_staging(seeded, code="STG-02")
    ok(seeded, "oflstage status STG-02 cancelled")
    ok(seeded, "oflbase status BASE-01 retired")
    retired = STAGE.format(
        code="STG-03",
        base="BASE-01",
        kind="hub",
        quantity="1",
        reserved="0",
        mass="10000",
        criticality="minor",
        min_stock="0",
    )
    assert err(seeded, retired) == "ofl_base_retired"
