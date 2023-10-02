"""LDES units, cycles and dispatches through the CLI."""

from __future__ import annotations

from tests.conftest import Runner, assert_cli_surface, err, err_status, ok, report_payload

UNIT = (
    "ldes add LDES-01 --site SITE-01 --name ThermalStore --kind thermal"
    " --medium molten_salt --charge-kw 100 --discharge-kw 80"
    " --nameplate-kwh 10000 --current-kwh 9000 --stored-kwh 4500"
    " --min-soc-percent 10 --max-soc-percent 95"
    " --charge-efficiency-percent 90 --discharge-efficiency-percent 80"
    " --commissioned-on 2026-01-01"
)


def operating_unit(run: Runner) -> dict:  # type: ignore[type-arg]
    ok(run, UNIT)
    ok(run, "ldes status LDES-01 commissioning")
    return ok(run, "ldes status LDES-01 operating")["ldes_unit"]


def test_unit_registration_derives_soc_degradation_and_round_trip(seeded: Runner) -> None:
    unit = operating_unit(seeded)
    assert unit["soc_bp"] == 5000
    assert unit["degraded_bp"] == 1000
    assert unit["round_trip_bp"] == 7200
    assert unit["duration_milli_hours"] == 112500
    assert unit["available_wh"] == 3_600_000
    assert unit["headroom_wh"] == 4_050_000
    listed = ok(seeded, "ldes list --site SITE-01 --kind thermal")
    assert listed["count"] == 1
    assert ok(seeded, "ldes list --kind gravity")["count"] == 0


def test_unit_validation_refuses_mismatch_and_out_of_band(seeded: Runner) -> None:
    status, code = err_status(
        seeded, UNIT.replace("--medium molten_salt", "--medium compressed_air")
    )
    assert (status, code) == (2, "medium_mismatch")
    assert err(seeded, UNIT.replace("--current-kwh 9000", "--current-kwh 11000")) == (
        "capacity_above_nameplate"
    )
    # Stored energy above the 95% ceiling is refused, never clamped.
    status, code = err_status(seeded, UNIT.replace("--stored-kwh 4500", "--stored-kwh 8800"))
    assert (status, code) == (1, "soc_above_maximum")
    assert err(seeded, UNIT.replace("--stored-kwh 4500", "--stored-kwh 100")) == (
        "soc_below_minimum"
    )
    assert (
        err(seeded, UNIT.replace("--charge-efficiency-percent 90", "--charge-efficiency-percent 0"))
        == "efficiency_out_of_range"
    )
    assert err(seeded, UNIT.replace("--min-soc-percent 10", "--min-soc-percent 96")) == (
        "soc_out_of_range"
    )
    ok(seeded, UNIT)
    assert err(seeded, UNIT) == "duplicate_code"
    status, code = err_status(seeded, "ldes show LDES-99")
    assert (status, code) == (1, "ldes_unit_not_found")


def test_unit_lifecycle_guards(seeded: Runner) -> None:
    ok(seeded, UNIT.replace(" --commissioned-on 2026-01-01", ""))
    ok(seeded, "ldes status LDES-01 commissioning")
    assert err(seeded, "ldes status LDES-01 operating") == "not_commissioned"
    ok(seeded, "ldes status LDES-01 operating --commissioned-on 2026-01-02")
    assert err(seeded, "ldes status LDES-01 planned") == "bad_transition"
    assert err(seeded, "ldes status LDES-01 operating") == "already_in_status"
    ok(seeded, "ldes status LDES-01 maintenance")
    ok(seeded, "ldes status LDES-01 retired")
    assert err(seeded, "ldes status LDES-01 operating") == "bad_transition"


def charge_cycle(run: Runner, code: str = "CYC-01") -> dict:  # type: ignore[type-arg]
    return ok(
        run,
        f"ldescycle add {code} --unit LDES-01 --direction charge"
        " --starts-at 2026-02-01T00:00:00Z --ends-at 2026-02-01T10:00:00Z"
        " --power-kw 100",
    )["ldes_cycle"]


def test_charge_then_discharge_cycle_moves_inventory(seeded: Runner) -> None:
    operating_unit(seeded)
    cycle = charge_cycle(seeded)
    assert cycle["planned_energy_wh"] == 1_000_000
    assert cycle["planned_stored_delta_wh"] == 900_000
    assert cycle["soc_before_bp"] == 5000
    assert cycle["projected_soc_bp"] == 6000
    ok(seeded, "ldescycle status CYC-01 active")
    done = ok(seeded, "ldescycle status CYC-01 completed --realised-kwh 1000")["ldes_cycle"]
    assert done["realised_stored_delta_wh"] == 900_000
    assert done["loss_wh"] == 100_000
    assert done["final_soc_bp"] == 6000
    assert ok(seeded, "ldes show LDES-01")["ldes_unit"]["stored_wh"] == 5_400_000
    discharge = ok(
        seeded,
        "ldescycle add CYC-02 --unit LDES-01 --direction discharge"
        " --starts-at 2026-02-02T00:00:00Z --ends-at 2026-02-02T10:00:00Z"
        " --power-kw 80",
    )["ldes_cycle"]
    assert discharge["planned_stored_delta_wh"] == -1_000_000
    assert discharge["soc_before_bp"] == 6000
    ok(seeded, "ldescycle status CYC-02 active")
    done = ok(seeded, "ldescycle status CYC-02 completed --realised-kwh 800")["ldes_cycle"]
    assert done["final_soc_bp"] == 4889
    assert ok(seeded, "ldes show LDES-01")["ldes_unit"]["stored_wh"] == 4_400_000
    report = report_payload(seeded, "ldes_efficiency", "ldescycle report --unit LDES-01")
    assert report["charged_wh"] == 1_000_000
    assert report["discharged_wh"] == 800_000
    assert report["round_trip_bp"] == 8000
    assert report["loss_wh"] == 200_000
    assert report["by_unit"][0]["nameplate_round_trip_bp"] == 7200


def test_cycle_guards_overlap_continuity_and_rating(seeded: Runner) -> None:
    operating_unit(seeded)
    charge_cycle(seeded)
    assert (
        err(
            seeded,
            "ldescycle add CYC-02 --unit LDES-01 --direction charge"
            " --starts-at 2026-02-01T05:00:00Z --ends-at 2026-02-01T15:00:00Z"
            " --power-kw 50",
        )
        == "window_overlap"
    )
    assert (
        err(
            seeded,
            "ldescycle add CYC-03 --unit LDES-01 --direction discharge"
            " --starts-at 2026-02-03T00:00:00Z --ends-at 2026-02-03T10:00:00Z"
            " --power-kw 81",
        )
        == "power_above_rated"
    )
    # After CYC-01 the unit sits at 6000 bp; claiming 5000 breaks continuity.
    assert (
        err(
            seeded,
            "ldescycle add CYC-04 --unit LDES-01 --direction discharge"
            " --starts-at 2026-02-03T00:00:00Z --ends-at 2026-02-03T10:00:00Z"
            " --power-kw 80 --soc-before-percent 50",
        )
        == "soc_discontinuity"
    )
    # A 60-hour charge would project far above the 95% ceiling.
    assert (
        err(
            seeded,
            "ldescycle add CYC-05 --unit LDES-01 --direction charge"
            " --starts-at 2026-02-03T00:00:00Z --ends-at 2026-02-05T12:00:00Z"
            " --power-kw 100",
        )
        == "soc_out_of_range"
    )
    status, code = err_status(
        seeded,
        "ldescycle add CYC-06 --unit LDES-01 --direction charge"
        " --starts-at 2026-02-03T00:00:00Z --ends-at 2026-02-03T00:10:00Z"
        " --power-kw 1",
    )
    assert (status, code) == (2, "fractional_unit")


def test_cycle_completion_rolls_back_out_of_bounds(seeded: Runner) -> None:
    operating_unit(seeded)
    ok(
        seeded,
        "ldesreading add RDG-01 --unit LDES-01 --read-at 2026-01-15T00:00:00Z"
        " --measured-kwh 1500 --note LongDischarge",
    )
    ok(seeded, "ldesreading status RDG-01 verified", actor="metering.lead")
    ok(
        seeded,
        "ldescycle add CYC-01 --unit LDES-01 --direction discharge"
        " --starts-at 2026-02-01T00:00:00Z --ends-at 2026-02-02T00:00:00Z"
        " --power-kw 10",
    )
    ok(seeded, "ldescycle status CYC-01 active")
    # Realising 800 kWh would drain 1000 kWh from store, below the minimum.
    assert err(seeded, "ldescycle status CYC-01 completed --realised-kwh 800") == (
        "soc_below_minimum"
    )
    unit = ok(seeded, "ldes show LDES-01")["ldes_unit"]
    assert unit["stored_wh"] == 1_500_000  # rollback: inventory untouched
    assert ok(seeded, "ldescycle show CYC-01")["ldes_cycle"]["status"] == "active"
    assert err(seeded, "ldescycle status CYC-01 completed") == "realised_required"
    assert err(seeded, "ldescycle status CYC-01 completed --realised-kwh 2000") == (
        "realised_above_rating"
    )
    assert err(seeded, "ldescycle status CYC-01 failed") == "note_required"
    ok(seeded, "ldescycle status CYC-01 failed --note Trip")
    assert err(seeded, "ldescycle status CYC-01 active") == "bad_transition"


def test_unit_cannot_leave_service_mid_cycle(seeded: Runner) -> None:
    operating_unit(seeded)
    charge_cycle(seeded)
    ok(seeded, "ldescycle status CYC-01 active")
    assert err(seeded, "ldes status LDES-01 maintenance") == "unit_cycle_active"
    ok(seeded, "ldescycle status CYC-01 completed --realised-kwh 1000")
    ok(seeded, "ldes status LDES-01 maintenance")


def dispatch(run: Runner, code: str = "DSP-01", extra: str = "") -> dict:  # type: ignore[type-arg]
    return ok(
        run,
        f"ldesdispatch add {code} --unit LDES-01 --direction discharge"
        " --starts-at 2026-02-10T00:00:00Z --ends-at 2026-02-10T05:00:00Z"
        f" --power-kw 80 --price-usd-per-kwh 0.10 {extra}",
    )["ldes_dispatch"]


def test_dispatch_second_person_and_settlement(seeded: Runner) -> None:
    operating_unit(seeded)
    scheduled = dispatch(seeded)
    assert scheduled["scheduled_energy_wh"] == 400_000
    assert err(seeded, "ldesdispatch status DSP-01 dispatched") == "segregation_of_duties"
    ok(seeded, "ldesdispatch status DSP-01 dispatched", actor="grid.ops")
    done = ok(seeded, "ldesdispatch status DSP-01 completed --realised-kwh 400")["ldes_dispatch"]
    assert done["fulfilment_bp"] == 10_000
    assert done["settled_milli_cents"] == 4_000_000
    assert done["settled_usd"] == "40.00"
    report = report_payload(seeded, "ldes_dispatch_report", "ldesdispatch report")
    assert report["fulfilment_bp"] == 10_000
    assert report["settled_milli_cents"] == 4_000_000
    assert report["attention"] is False


def test_dispatch_deviation_needs_note_and_failure_exits_one(seeded: Runner) -> None:
    operating_unit(seeded)
    dispatch(seeded)
    ok(seeded, "ldesdispatch status DSP-01 dispatched", actor="grid.ops")
    # 300 of 400 kWh is a 25% shortfall: unexplained it is refused.
    assert err(seeded, "ldesdispatch status DSP-01 completed --realised-kwh 300") == (
        "note_required"
    )
    done = ok(
        seeded,
        "ldesdispatch status DSP-01 completed --realised-kwh 300"
        " --deviation-note CavernPressureLow",
    )["ldes_dispatch"]
    assert done["variance_bp"] == -2500
    dispatch(seeded, "DSP-02")
    ok(seeded, "ldesdispatch status DSP-02 dispatched", actor="grid.ops")
    ok(seeded, "ldesdispatch status DSP-02 failed")
    report = report_payload(seeded, "ldes_dispatch_report", "ldesdispatch report", expect=1)
    assert report["failed_count"] == 1
    assert report["attention"] is True


def test_dispatch_cycle_link_must_agree(seeded: Runner) -> None:
    operating_unit(seeded)
    ok(
        seeded,
        "ldescycle add CYC-01 --unit LDES-01 --direction discharge"
        " --starts-at 2026-02-10T00:00:00Z --ends-at 2026-02-10T05:00:00Z"
        " --power-kw 80",
    )
    ok(seeded, "ldescycle status CYC-01 active")
    ok(seeded, "ldescycle status CYC-01 completed --realised-kwh 400")
    dispatch(seeded)
    ok(seeded, "ldesdispatch status DSP-01 dispatched", actor="grid.ops")
    assert (
        err(seeded, "ldesdispatch status DSP-01 completed --realised-kwh 390 --cycle CYC-01")
        == "cycle_energy_mismatch"
    )
    done = ok(seeded, "ldesdispatch status DSP-01 completed --realised-kwh 400 --cycle CYC-01")[
        "ldes_dispatch"
    ]
    assert done["cycle"] == "CYC-01"


def test_ldes_cli_surface() -> None:
    assert_cli_surface(
        {
            "ldes add",
            "ldes status",
            "ldescycle add",
            "ldescycle status",
            "ldesdispatch add",
            "ldesdispatch status",
            "ldescontract add",
            "ldescontract status",
            "ldesaugment add",
            "ldesaugment status",
            "ldesreading add",
            "ldesreading status",
        },
        {
            "ldes list",
            "ldes show",
            "ldes report",
            "ldescycle list",
            "ldescycle show",
            "ldescycle report",
            "ldesdispatch list",
            "ldesdispatch show",
            "ldesdispatch report",
            "ldescontract list",
            "ldescontract show",
            "ldescontract report",
            "ldesaugment list",
            "ldesaugment show",
            "ldesreading list",
            "ldesreading show",
        },
    )
