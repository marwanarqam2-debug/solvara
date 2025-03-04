"""Daily balances and seasonal allocations: verification and caps."""

from __future__ import annotations

from tests.conftest import Runner, err, ok
from tests.test_avnx_systems import active_system

BALANCE = (
    "avnxbalance add {code} --system {system} --recorded-on {recorded}"
    " --storage-litres {storage} --inflow-litres {inflow}"
    " --irrigation-litres {irrigation} --rainfall-litres {rainfall}"
    " --evaporation-litres {evaporation} --energy-kwh {energy}"
    " --solar-kwh {solar}"
)
ALLOC = (
    "avnxalloc add {code} --system {system} --kind {kind}"
    " --starts-on {starts} --ends-on {ends}"
    " --water-budget-litres {water} --energy-budget-kwh {energy}"
    " --min-solar-share-percent {solar}"
)


def add_balance(run: Runner, code: str = "BAL-01", **over: str) -> dict:  # type: ignore[type-arg]
    fields = {
        "code": code,
        "system": "NX-01",
        "recorded": "2026-07-01",
        "storage": "600000",
        "inflow": "250000",
        "irrigation": "200000",
        "rainfall": "10000",
        "evaporation": "5000",
        "energy": "60",
        "solar": "45",
    }
    fields.update(over)
    return ok(run, BALANCE.format(**fields))["avnx_balance"]


def add_alloc(run: Runner, code: str = "ALLOC-01", **over: str) -> dict:  # type: ignore[type-arg]
    fields = {
        "code": code,
        "system": "NX-01",
        "kind": "dry_season",
        "starts": "2026-07-01",
        "ends": "2026-10-01",
        "water": "18000000",
        "energy": "5400",
        "solar": "70",
    }
    fields.update(over)
    return ok(run, ALLOC.format(**fields))["avnx_allocation"]


def test_balance_derivations_and_day_uniqueness(seeded: Runner) -> None:
    active_system(seeded)
    balance = add_balance(seeded)
    assert balance["net_flow_litres"] == 55_000
    assert balance["storage_fill_bp"] == 6667
    assert balance["solar_share_bp"] == 7500 and balance["meets_solar_target"] is True
    assert balance["budget_share_bp"] == 6667 and balance["over_budget"] is False
    # 200k litres over 40 ha is 0.5 mm of irrigation depth.
    assert balance["irrigation_depth_milli_mm"] == 500
    clash = BALANCE.format(
        code="BAL-02",
        system="NX-01",
        recorded="2026-07-01",
        storage="1",
        inflow="0",
        irrigation="0",
        rainfall="0",
        evaporation="0",
        energy="0",
        solar="0",
    )
    assert err(seeded, clash) == "avnx_balance_day_taken"
    overfull = BALANCE.format(
        code="BAL-02",
        system="NX-01",
        recorded="2026-07-02",
        storage="900001",
        inflow="0",
        irrigation="0",
        rainfall="0",
        evaporation="0",
        energy="0",
        solar="0",
    )
    assert err(seeded, overfull) == "avnx_storage_above_capacity"


def test_balance_verification_second_person(seeded: Runner) -> None:
    active_system(seeded)
    add_balance(seeded)
    assert (
        err(seeded, "avnxbalance status BAL-01 verified --on 2026-07-01") == "segregation_of_duties"
    )
    status, payload, _ = seeded(
        *["avnxbalance", "status", "BAL-01", "verified", "--on", "2026-06-30"], actor="ops.two"
    )
    assert status == 2 and payload["error"] == "avnx_verified_before_balance"  # type: ignore[index]
    verified = ok(seeded, "avnxbalance status BAL-01 verified --on 2026-07-02", actor="ops.two")[
        "avnx_balance"
    ]
    assert verified["verified_by"] == "ops.two"
    assert err(seeded, "avnxbalance status BAL-01 void") == "bad_transition"
    listed = ok(seeded, "avnxbalance list --system NX-01 --status verified")
    assert [row["code"] for row in listed["avnx_balances"]] == ["BAL-01"]


def test_allocation_joint_budget_coherence(seeded: Runner) -> None:
    active_system(seeded)
    alloc = add_alloc(seeded)
    assert alloc["window_days"] == 92
    assert alloc["implied_specific_energy_wh_per_m3"] == 300
    assert alloc["min_solar_wh"] == 3_780_000
    assert alloc["max_grid_wh"] == 1_620_000
    assert alloc["daily_water_litres"] == 195_652
    # Water past daily budget x days, and energy past the ceiling.
    too_wet = ALLOC.format(
        code="ALLOC-02",
        system="NX-01",
        kind="wet_season",
        starts="2026-07-01",
        ends="2026-08-01",
        water="10000000",
        energy="3000",
        solar="50",
    )
    assert err(seeded, too_wet) == "avnx_allocation_water_above_daily_budget"
    too_thirsty = ALLOC.format(
        code="ALLOC-02",
        system="NX-01",
        kind="wet_season",
        starts="2026-07-01",
        ends="2026-08-01",
        water="9000000",
        energy="9000",
        solar="50",
    )
    assert err(seeded, too_thirsty) == "avnx_specific_energy_above_ceiling"


def test_allocation_activation_overlap_and_completion(seeded: Runner) -> None:
    active_system(seeded)
    add_alloc(seeded)
    add_alloc(
        seeded,
        code="ALLOC-02",
        starts="2026-08-01",
        ends="2026-11-01",
        water="9000000",
        energy="2700",
        kind="wet_season",
    )
    assert (
        err(seeded, "avnxalloc status ALLOC-01 active --on 2026-07-01") == "segregation_of_duties"
    )
    ok(seeded, "avnxalloc status ALLOC-01 active --on 2026-07-01", actor="ops.two")
    status, payload, _ = seeded(
        *["avnxalloc", "status", "ALLOC-02", "active", "--on", "2026-08-01"], actor="ops.two"
    )
    assert status == 1 and payload["error"] == "avnx_allocation_overlap"  # type: ignore[index]
    # A season never closes on an unverified balance inside it.
    add_balance(seeded)
    assert (
        err(seeded, "avnxalloc status ALLOC-01 completed") == "avnx_allocation_unverified_balances"
    )
    ok(seeded, "avnxbalance status BAL-01 verified --on 2026-07-02", actor="ops.two")
    completed = ok(seeded, "avnxalloc status ALLOC-01 completed")["avnx_allocation"]
    assert completed["status"] == "completed"
    listed = ok(seeded, "avnxalloc list --system NX-01 --kind dry_season")
    assert [row["code"] for row in listed["avnx_allocations"]] == ["ALLOC-01"]
