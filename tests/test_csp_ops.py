"""CSP fluid inventory, thermal dispatch, washing and output."""

from __future__ import annotations

from tests.conftest import Runner, entity_factory, err, err_status, ok
from tests.test_csp import operating_plant

add_stock = entity_factory(
    ("cspfluidstock", "add"),
    {
        "--plant": "CSP-01",
        "--fluid-kind": "nitrate_salt",
        "--capacity-kg": "2000000",
        "--min-level-kg": "500000",
        "--unit-cost-usd-per-kg": "0.80",
        "--inventory-kg": "1000000",
    },
    "csp_fluid_stock",
    "FS-01",
)
add_movement = entity_factory(
    ("cspfluidmove", "add"),
    {
        "--stock": "FS-01",
        "--kind": "receipt",
        "--quantity-kg": "100000",
        "--occurred-on": "2026-01-02",
    },
    "csp_fluid_movement",
    "FM-01",
)
add_dispatch = entity_factory(
    ("thermaldispatch", "add"),
    {
        "--plant": "CSP-01",
        "--storage": "TS-01",
        "--mode": "charge",
        "--starts-at": "2026-01-01T08:00:00Z",
        "--ends-at": "2026-01-01T12:00:00Z",
        "--thermal-kwh": "200000",
        "--receiver": "REC-01",
    },
    "thermal_dispatch",
    "TD-01",
)
add_wash = entity_factory(
    ("mirrorwash", "add"),
    {
        "--field": "HF-01",
        "--method": "wet",
        "--planned-mirrors": "5000",
        "--starts-on": "2026-01-05",
        "--ends-on": "2026-01-07",
    },
    "mirror_wash",
    "MW-01",
)
add_reading = entity_factory(
    ("reflectivity", "add"),
    {
        "--field": "HF-01",
        "--recorded-on": "2026-01-03",
        "--measured-percent": "92",
        "--sample-count": "100",
        "--method": "portable_reflectometer",
    },
    "reflectivity_reading",
    "RF-01",
)
add_output = entity_factory(
    ("cspoutput", "add"),
    {
        "--plant": "CSP-01",
        "--period-on": "2026-01-01",
        "--solar-thermal-kwh": "400000",
        "--electric-kwh": "150000",
        "--auxiliary-kwh": "5000",
        "--operating-minutes": "600",
    },
    "csp_output_record",
    "OUT-01",
)


def executed_charge(run: Runner) -> dict:  # type: ignore[type-arg]
    """TD-01 charge executed third-hand; TS-01 holds 200 MWh."""
    operating_plant(run)
    dispatch = add_dispatch(run)
    assert dispatch["mean_thermal_w"] == 50_000_000
    assert dispatch["conversion_bp"] is None
    # Drafter cannot approve; approver cannot execute.
    status, code = err_status(run, "thermaldispatch status TD-01 approved")
    assert (status, code) == (1, "segregation_of_duties")
    ok(run, "thermaldispatch status TD-01 approved", actor="ops.second")
    status, code = err_status(run, "thermaldispatch status TD-01 executed", actor="ops.second")
    assert (status, code) == (1, "segregation_of_duties")
    executed = ok(run, "thermaldispatch status TD-01 executed", actor="ops.third")[
        "thermal_dispatch"
    ]
    assert executed["status"] == "executed" and executed["executed_by"] == "ops.third"
    storage = ok(run, "thermalstorage show TS-01")["thermal_storage_unit"]
    assert storage["stored_thermal_wh"] == 200_000_000 and storage["fill_bp"] == 4000
    return executed


def test_fluid_inventory_verified_movements(seeded: Runner) -> None:
    run = seeded
    operating_plant(run)
    stock = add_stock(run)
    assert stock["fill_bp"] == 5000 and stock["below_min_level"] is False
    assert stock["inventory_value_cents"] == 80_000_000
    # One live stock per fluid kind per plant.
    status, code = err_status(
        run,
        "cspfluidstock add FS-02 --plant CSP-01 --fluid-kind nitrate_salt"
        " --capacity-kg 100 --min-level-kg 0 --unit-cost-usd-per-kg 1",
    )
    assert (status, code) == (1, "fluid_stock_duplicate")
    ok(run, "cspfluidstock status FS-01 active")
    movement = add_movement(run)
    assert movement["signed_kg"] == 100000 and movement["value_cents"] == 8_000_000
    # Recorder cannot verify; inventory moves only at verification.
    status, code = err_status(run, "cspfluidmove status FM-01 verified --on 2026-01-03")
    assert (status, code) == (1, "segregation_of_duties")
    assert ok(run, "cspfluidstock show FS-01")["csp_fluid_stock"]["inventory_kg"] == 1000000
    verified = ok(run, "cspfluidmove status FM-01 verified --on 2026-01-03", actor="qa.lead")[
        "csp_fluid_movement"
    ]
    assert verified["status"] == "verified"
    assert ok(run, "cspfluidstock show FS-01")["csp_fluid_stock"]["inventory_kg"] == 1100000
    # An issue beyond inventory is refused whole at verification and
    # leaves movement recorded and inventory untouched (rollback).
    add_movement(run, "FM-02", **{"--kind": "issue", "--quantity-kg": "2000000"})
    status, code = err_status(
        run, "cspfluidmove status FM-02 verified --on 2026-01-04", actor="qa.lead"
    )
    assert (status, code) == (1, "fluid_insufficient")
    assert ok(run, "cspfluidmove show FM-02")["csp_fluid_movement"]["status"] == "recorded"
    assert ok(run, "cspfluidstock show FS-01")["csp_fluid_stock"]["inventory_kg"] == 1100000
    ok(run, "cspfluidmove status FM-02 void")
    # A receipt that would overfill is likewise refused.
    add_movement(run, "FM-03", **{"--quantity-kg": "1000000"})
    status, code = err_status(
        run, "cspfluidmove status FM-03 verified --on 2026-01-04", actor="qa.lead"
    )
    assert (status, code) == (1, "fluid_over_capacity")
    ok(run, "cspfluidmove status FM-03 void")
    # Retirement refused while fluid remains on the books.
    status, code = err_status(run, "cspfluidstock status FS-01 retired")
    assert (status, code) == (1, "stock_not_empty")
    assert ok(run, "cspfluidmove list --stock FS-01 --status verified")["count"] == 1


def test_dispatch_physics_overlap_and_discharge(seeded: Runner) -> None:
    run = seeded
    executed_charge(run)
    # Over-rate charge: 500 MWh in one hour at a 100 MW charge rate.
    status, code = err_status(
        run,
        "thermaldispatch add TD-X --plant CSP-01 --storage TS-01"
        " --mode charge --starts-at 2026-01-02T08:00:00Z"
        " --ends-at 2026-01-02T09:00:00Z --thermal-kwh 500000"
        " --receiver REC-01",
    )
    assert (status, code) == (1, "dispatch_above_rate")
    # Charge without a receiver, discharge electric above thermal.
    assert (
        err(
            run,
            "thermaldispatch add TD-X --plant CSP-01 --storage TS-01"
            " --mode charge --starts-at 2026-01-02T08:00:00Z"
            " --ends-at 2026-01-02T12:00:00Z --thermal-kwh 1000",
        )
        == "receiver_required"
    )
    assert (
        err(
            run,
            "thermaldispatch add TD-X --plant CSP-01 --storage TS-01"
            " --mode discharge --starts-at 2026-01-01T18:00:00Z"
            " --ends-at 2026-01-01T22:00:00Z --thermal-kwh 1000"
            " --electric-kwh 2000",
        )
        == "electric_above_thermal"
    )
    # Discharge 160 MWh thermal -> 64 MWh electric over four hours.
    discharge = add_dispatch(
        run,
        "TD-02",
        **{
            "--mode": "discharge",
            "--starts-at": "2026-01-01T18:00:00Z",
            "--ends-at": "2026-01-01T22:00:00Z",
            "--thermal-kwh": "160000",
            "--electric-kwh": "64000",
            "--receiver": "",
        },
    )
    assert discharge["conversion_bp"] == 4000
    # An overlapping approved dispatch on the same unit is refused.
    add_dispatch(
        run,
        "TD-03",
        **{
            "--mode": "discharge",
            "--starts-at": "2026-01-01T20:00:00Z",
            "--ends-at": "2026-01-01T23:00:00Z",
            "--thermal-kwh": "10000",
            "--electric-kwh": "4000",
            "--receiver": "",
        },
    )
    ok(run, "thermaldispatch status TD-02 approved", actor="ops.second")
    status, code = err_status(run, "thermaldispatch status TD-03 approved", actor="ops.second")
    assert (status, code) == (1, "dispatch_overlap")
    ok(run, "thermaldispatch status TD-03 cancelled")
    ok(run, "thermaldispatch status TD-02 executed", actor="ops.third")
    storage = ok(run, "thermalstorage show TS-01")["thermal_storage_unit"]
    assert storage["stored_thermal_wh"] == 40_000_000
    assert storage["discharged_electric_wh"] == 64_000_000
    # Discharge beyond stored heat refuses and stays approved.
    add_dispatch(
        run,
        "TD-04",
        **{
            "--mode": "discharge",
            "--starts-at": "2026-01-02T18:00:00Z",
            "--ends-at": "2026-01-02T22:00:00Z",
            "--thermal-kwh": "100000",
            "--electric-kwh": "40000",
            "--receiver": "",
        },
    )
    ok(run, "thermaldispatch status TD-04 approved", actor="ops.second")
    status, code = err_status(run, "thermaldispatch status TD-04 executed", actor="ops.third")
    assert (status, code) == (1, "storage_insufficient")
    assert ok(run, "thermaldispatch show TD-04")["thermal_dispatch"]["status"] == "approved"
    assert ok(run, "thermaldispatch list --mode charge --status executed")["count"] == 1


def test_mirror_wash_and_reflectivity(seeded: Runner) -> None:
    run = seeded
    operating_plant(run)
    reading = add_reading(run)
    assert reading["below_target"] is True and reading["shortfall_bp"] == 200
    status, code = err_status(run, "reflectivity status RF-01 verified --on 2026-01-04")
    assert (status, code) == (1, "segregation_of_duties")
    ok(run, "reflectivity status RF-01 verified --on 2026-01-04", actor="qa.lead")
    field = ok(run, "heliofield show HF-01")["heliostat_field"]
    assert field["latest_reflectivity_bp"] == 9200 and field["below_target"] is True
    # Duplicate same-day same-method reading and oversize sample.
    status, code = err_status(
        run,
        "reflectivity add RF-02 --field HF-01 --recorded-on 2026-01-03"
        " --measured-percent 93 --sample-count 10"
        " --method portable_reflectometer",
    )
    assert (status, code) == (1, "reading_duplicate")
    status, code = err_status(
        run,
        "reflectivity add RF-02 --field HF-01 --recorded-on 2026-01-04"
        " --measured-percent 93 --sample-count 20000 --method lab_sample",
    )
    assert (status, code) == (1, "sample_above_field")
    wash = add_wash(run)
    assert wash["status"] == "draft" and wash["completion_bp"] is None
    status, code = err_status(run, "mirrorwash status MW-01 approved")
    assert (status, code) == (1, "segregation_of_duties")
    ok(run, "mirrorwash status MW-01 approved", actor="ops.second")
    # Overlapping wash on the same field cannot also be approved.
    add_wash(run, "MW-02")
    status, code = err_status(run, "mirrorwash status MW-02 approved", actor="ops.second")
    assert (status, code) == (1, "wash_overlap")
    ok(run, "mirrorwash status MW-02 cancelled")
    ok(run, "mirrorwash status MW-01 in_progress")
    # Completion needs actuals; dry/wet water and regression rules.
    assert err(run, "mirrorwash status MW-01 completed") == "actuals_required"
    assert (
        err(
            run,
            "mirrorwash status MW-01 completed --washed-mirrors 5000"
            " --water-l 0 --cost-usd 1000"
            " --reflectivity-before-percent 92"
            " --reflectivity-after-percent 95",
        )
        == "wet_wash_no_water"
    )
    assert (
        err(
            run,
            "mirrorwash status MW-01 completed --washed-mirrors 5000"
            " --water-l 10000 --cost-usd 1000"
            " --reflectivity-before-percent 95"
            " --reflectivity-after-percent 92",
        )
        == "reflectivity_regressed"
    )
    completed = ok(
        run,
        "mirrorwash status MW-01 completed --on 2026-01-07"
        " --washed-mirrors 5000 --water-l 10000 --cost-usd 2500"
        " --reflectivity-before-percent 92 --reflectivity-after-percent 95",
    )["mirror_wash"]
    assert completed["reflectivity_gain_bp"] == 300
    assert completed["completion_bp"] == 10000 and completed["meets_target"] is True
    assert completed["cost_per_mirror_cents"] == 50
    assert completed["water_per_mirror_milli_l"] == 2000
    field = ok(run, "heliofield show HF-01")["heliostat_field"]
    assert field["last_washed_on"] == "2026-01-07" and field["open_washes"] == 0


def test_output_records_caps_and_confirmation(seeded: Runner) -> None:
    run = seeded
    operating_plant(run)
    record = add_output(run)
    assert record["conversion_bp"] == 3750
    assert record["capacity_factor_bp"] == 1250
    assert record["net_electric_wh"] == 145_000_000
    # One live record per plant-day; caps are exact, never clamped.
    status, code = err_status(
        run,
        "cspoutput add OUT-02 --plant CSP-01 --period-on 2026-01-01"
        " --solar-thermal-kwh 1000 --electric-kwh 100"
        " --auxiliary-kwh 0 --operating-minutes 60",
    )
    assert (status, code) == (1, "output_duplicate")
    status, code = err_status(
        run,
        "cspoutput add OUT-02 --plant CSP-01 --period-on 2026-01-02"
        " --solar-thermal-kwh 3000000 --electric-kwh 2000000"
        " --auxiliary-kwh 0 --operating-minutes 60",
    )
    assert (status, code) == (1, "output_above_rating")
    status, code = err_status(
        run,
        "cspoutput add OUT-02 --plant CSP-01 --period-on 2026-01-02"
        " --solar-thermal-kwh 20000000 --electric-kwh 100000"
        " --auxiliary-kwh 0 --operating-minutes 60",
    )
    assert (status, code) == (1, "thermal_above_aperture")
    assert (
        err(
            run,
            "cspoutput add OUT-02 --plant CSP-01 --period-on 2026-01-02"
            " --solar-thermal-kwh 1000 --electric-kwh 100"
            " --auxiliary-kwh 0 --operating-minutes 0",
        )
        == "output_without_operation"
    )
    status, code = err_status(run, "cspoutput status OUT-01 confirmed --on 2026-01-02")
    assert (status, code) == (1, "segregation_of_duties")
    assert (
        err(
            run,
            "cspoutput status OUT-01 confirmed --on 2025-12-31",
            actor="qa.lead",
        )
        == "confirmed_before_period"
    )
    confirmed = ok(run, "cspoutput status OUT-01 confirmed --on 2026-01-02", actor="qa.lead")[
        "csp_output_record"
    ]
    assert confirmed["confirmed_by"] == "qa.lead"
    assert ok(run, "cspoutput status OUT-01 locked")["csp_output_record"]["status"] == ("locked")
    assert err(run, "cspoutput status OUT-01 void") == "bad_transition"
    assert ok(run, "cspoutput list --plant CSP-01 --status locked")["count"] == 1
