"""E-fuel plants, synthesis loops, catalysts and storage tanks."""

from __future__ import annotations

from tests.conftest import (
    Runner,
    ef_active_loop,
    ef_active_plant,
    ef_active_tank,
    ef_add_catalyst,
    ef_add_loop,
    ef_fill_tank,
    err,
    err_status,
    ok,
)


def test_plant_and_loop_lifecycle(seeded: Runner) -> None:
    # Route must match product; duplicate codes and sites are typed.
    assert err_status(
        seeded,
        "efplant add PLANT-09 --site SITE-01 --name Wrong"
        " --product green_ammonia --route methanation"
        " --capacity-tonnes-per-day 10"
        " --design-specific-energy-kwh-per-tonne 10000"
        " --carbon-limit-g-per-mj 3.0",
    ) == (2, "route_product_mismatch")
    plant = ef_active_plant(seeded)
    assert plant["opened_on"] == "2026-01-01"
    assert plant["capacity_tonnes_per_year"] == 182500
    assert plant["carbon_limit_g_per_mj"] == "3.0"
    assert err(seeded, "efplant status PLANT-01 draft") == "bad_transition"
    loop = ef_active_loop(seeded)
    assert loop["design_pressure_bar"] == "200.0" and loop["status"] == "active"
    # Sequence is unique among live loops; capacity capped by plant.
    assert (
        err(
            seeded,
            "efloop add LOOP-02 --plant PLANT-01 --name Other"
            " --kind compression --sequence 1"
            " --capacity-tonnes-per-day 100 --design-pressure-bar 50"
            " --design-temp-c 80",
        )
        == "loop_sequence_duplicate"
    )
    assert (
        err_status(
            seeded,
            "efloop add LOOP-02 --plant PLANT-01 --name Big"
            " --kind compression --sequence 2"
            " --capacity-tonnes-per-day 501 --design-pressure-bar 50"
            " --design-temp-c 80",
        )[1]
        == "loop_over_capacity"
    )
    # A running loop blocks plant retirement.
    assert err(seeded, "efplant status PLANT-01 retired") == "plant_loops_active"
    ok(seeded, "efloop status LOOP-01 maintenance")
    ok(seeded, "efloop status LOOP-01 retired")
    replacement = ef_add_loop(seeded, "LOOP-02")
    assert replacement["sequence"] == 1
    assert ok(seeded, "efloop list --plant PLANT-01 --kind synthesis")["count"] == 2
    assert ok(seeded, "efplant list --site SITE-01 --status active")["count"] == 1


def test_catalyst_activation_and_changeout(seeded: Runner) -> None:
    ef_active_plant(seeded)
    ef_active_loop(seeded)
    catalyst = ef_add_catalyst(seeded)
    assert catalyst["replacement_due_on"] == "2028-09-27"
    assert catalyst["initial_activity_percent"] == "98.00%"
    # Activation is second-person, dated, one active charge per loop.
    assert err_status(seeded, "efcatalyst status CAT-01 active")[1] == ("segregation_of_duties")
    assert (
        err_status(seeded, "efcatalyst status CAT-01 active --on 2025-12-31", actor="qa.lead")[1]
        == "activated_before_installed"
    )
    active = ok(seeded, "efcatalyst status CAT-01 active --on 2026-01-02", actor="qa.lead")[
        "ef_catalyst"
    ]
    assert active["activated_by"] == "qa.lead"
    ef_add_catalyst(seeded, "CAT-02", **{"--installed-on": "2026-06-01"})
    assert (
        err(seeded, "efcatalyst status CAT-02 active --on 2026-06-02", actor="qa.lead")
        == "catalyst_already_active"
    )
    # Degrade, spend, remove; then the replacement may activate.
    ok(seeded, "efcatalyst status CAT-01 degraded")
    ok(seeded, "efcatalyst status CAT-01 spent")
    assert err(seeded, "efloop status LOOP-01 retired") == "loop_catalysts_live"
    ok(seeded, "efcatalyst status CAT-01 removed")
    ok(seeded, "efcatalyst status CAT-02 active --on 2026-06-03", actor="qa.lead")
    listed = ok(seeded, "efcatalyst list --loop LOOP-01 --status active")
    assert listed["count"] == 1
    assert listed["ef_catalysts"][0]["code"] == "CAT-02"


def test_tank_inventory_moves_and_heel(seeded: Runner) -> None:
    ef_active_plant(seeded)
    assert (
        err_status(
            seeded,
            "eftank add TNK-09 --plant PLANT-01 --name Bad"
            " --kind ambient --capacity-tonnes 100 --heel-tonnes 100",
        )[1]
        == "heel_not_below_capacity"
    )
    ef_active_tank(seeded)
    tank = ef_fill_tank(seeded)
    assert tank["inventory_tonnes"] == 8000
    assert tank["available_tonnes"] == 7500 and tank["fill_bp"] == 8000
    assert tank["below_heel"] is False
    # Overfill and below-heel draws are refused whole at verification.
    ok(
        seeded,
        "eftankmove add MV-02 --tank TNK-01 --kind fill"
        " --quantity-tonnes 2001 --occurred-on 2026-01-12",
    )
    assert (
        err(seeded, "eftankmove status MV-02 verified --on 2026-01-13", actor="qa.lead")
        == "tank_overfill"
    )
    ok(seeded, "eftankmove status MV-02 void")
    ok(
        seeded,
        "eftankmove add MV-03 --tank TNK-01 --kind draw"
        " --quantity-tonnes 7501 --occurred-on 2026-01-12",
    )
    assert err_status(seeded, "eftankmove status MV-03 verified")[1] == ("segregation_of_duties")
    assert (
        err(seeded, "eftankmove status MV-03 verified --on 2026-01-13", actor="qa.lead")
        == "tank_below_heel"
    )
    ok(seeded, "eftankmove status MV-03 void")
    # Drawing exactly to the heel is allowed; retirement then works.
    ok(
        seeded,
        "eftankmove add MV-04 --tank TNK-01 --kind draw"
        " --quantity-tonnes 7500 --occurred-on 2026-01-14",
    )
    ok(seeded, "eftankmove status MV-04 verified --on 2026-01-15", actor="qa.lead")
    tank = ok(seeded, "eftank show TNK-01")["ef_tank"]
    assert tank["inventory_tonnes"] == 500 and tank["available_tonnes"] == 0
    assert tank["filled_tonnes"] == 8000 and tank["drawn_tonnes"] == 7500
    ok(seeded, "eftank status TNK-01 maintenance")
    retired = ok(seeded, "eftank status TNK-01 retired")["ef_tank"]
    assert retired["status"] == "retired"
    assert ok(seeded, "eftankmove list --tank TNK-01 --status verified")["count"] == 2
