"""Grid thermal storage units and charge/discharge cycles."""

from __future__ import annotations

from tests.conftest import Runner, err_status, ok

UNIT = (
    "gtesunit add {code} --site SITE-01 --name SaltStore"
    " --medium {medium} --capacity-kwh {capacity}"
    " --charge-rate-kw {charge} --discharge-rate-kw {discharge}"
    " --hot-temp-c {hot} --cold-temp-c {cold}"
    " --heat-loss-cap-percent-day {cap}"
    " --roundtrip-target-percent {target}"
    " --starts-on {starts}{permit}"
)
CHECK = (
    "gtescheck add {code} --unit {unit} --checked-on {checked}"
    " --method thermography --coverage-percent {coverage}"
    " --defects-found {defects} --max-surface-temp-c {surface}"
    " --insulation-thickness-mm 300"
)
CYCLE = (
    "gtescycle add {code} --unit {unit} --cycle-on {on}"
    " --charged-kwh {charged} --discharged-kwh {discharged}"
    " --charge-hours {charge_hours} --discharge-hours {discharge_hours}"
    " --start-soc-percent {start_soc} --end-soc-percent {end_soc}"
    " --peak-temp-c {peak}"
)


def _unit_fields(**over: str) -> dict[str, str]:
    fields = {
        "code": "GTES-01",
        "medium": "molten_nitrate_salt",
        "capacity": "10000",
        "charge": "1000",
        "discharge": "500",
        "hot": "565",
        "cold": "290",
        "cap": "1",
        "target": "85",
        "starts": "2026-01-01",
        "permit": " --permit-ref PERMIT-7",
    }
    fields.update(over)
    return fields


def add_unit(run: Runner, code: str = "GTES-01", **over: str) -> dict:  # type: ignore[type-arg]
    return ok(run, UNIT.format(**_unit_fields(code=code, **over)))["gtes_unit"]


def add_check(run: Runner, code: str = "CHK-01", **over: str) -> dict:  # type: ignore[type-arg]
    fields = {
        "code": code,
        "unit": "GTES-01",
        "checked": "2026-01-05",
        "coverage": "95",
        "defects": "1",
        "surface": "60",
    }
    fields.update(over)
    return ok(run, CHECK.format(**fields))["gtes_check"]


def operating(run: Runner) -> dict:  # type: ignore[type-arg]
    """An approved, operating unit behind a passed insulation check."""
    add_unit(run)
    add_check(run)
    ok(run, "gtescheck status CHK-01 passed --on 2026-01-06", actor="chief.engineer")
    ok(run, "gtesunit status GTES-01 approved --on 2026-01-07", actor="chief.engineer")
    return ok(run, "gtesunit status GTES-01 operating --on 2026-01-08")["gtes_unit"]


def _cycle_fields(code: str, **over: str) -> dict[str, str]:
    fields = {
        "code": code,
        "unit": "GTES-01",
        "on": "2026-02-01",
        "charged": "8000",
        "discharged": "7200",
        "charge_hours": "8",
        "discharge_hours": "15",
        "start_soc": "10",
        "end_soc": "15",
        "peak": "560",
    }
    fields.update(over)
    return fields


def add_cycle(run: Runner, code: str = "CYC-01", **over: str) -> dict:  # type: ignore[type-arg]
    return ok(run, CYCLE.format(**_cycle_fields(code, **over)))["gtes_cycle"]


def test_unit_envelope_derived_figures(seeded: Runner) -> None:
    unit = add_unit(seeded)
    assert unit["status"] == "draft"
    assert unit["capacity_wh"] == 10_000_000
    assert unit["charge_duration_hours_milli"] == 10_000
    assert unit["discharge_duration_hours_milli"] == 20_000
    assert unit["temp_swing_c"] == 275
    assert unit["roundtrip_bp"] is None
    assert unit["latest_heat_loss_bp_day"] is None
    assert unit["tested_capacity_bp"] is None
    assert unit["latest_check_status"] is None
    listed = ok(seeded, "gtesunit list --medium molten_nitrate_salt")["gtes_units"]
    assert [row["code"] for row in listed] == ["GTES-01"]
    assert ok(seeded, "gtesunit list --medium rock_bed")["gtes_units"] == []


def test_unit_validation_bands(seeded: Runner) -> None:
    cases = [
        ({"charge": "6000"}, "gtes_duration_too_short"),
        ({"discharge": "40"}, "gtes_duration_too_long"),
        ({"hot": "90"}, "gtes_hot_temp_out_of_range"),
        ({"cold": "450"}, "gtes_cold_temp_out_of_range"),
        ({"hot": "320", "cold": "290"}, "gtes_temp_swing_too_small"),
        ({"cap": "0"}, "gtes_heat_loss_cap_out_of_range"),
        ({"cap": "6"}, "gtes_heat_loss_cap_out_of_range"),
        ({"target": "40"}, "gtes_roundtrip_target_out_of_range"),
        ({"target": "99.5"}, "gtes_roundtrip_target_out_of_range"),
        ({"capacity": "0"}, "non_positive_value"),
    ]
    for over, code in cases:
        status, found = err_status(seeded, UNIT.format(**_unit_fields(**over)))
        assert (status, found) == (2, code), over


def test_unit_unknown_site_and_duplicate_code(seeded: Runner) -> None:
    text = UNIT.format(**_unit_fields()).replace("SITE-01", "SITE-99")
    assert err_status(seeded, text) == (1, "site_not_found")
    add_unit(seeded)
    assert err_status(seeded, UNIT.format(**_unit_fields()))[0] == 1
    assert err_status(seeded, "gtesunit show GTES-99") == (1, "gtes_unit_not_found")


def test_approval_is_second_person_and_needs_permit(seeded: Runner) -> None:
    add_unit(seeded, permit="")
    assert err_status(seeded, "gtesunit status GTES-01 approved --on 2026-01-07")[0] == 1
    status, found = err_status(
        seeded, "gtesunit status GTES-01 approved --on 2026-01-07", actor="chief.engineer"
    )
    assert (status, found) == (1, "gtes_permit_ref_missing")


def test_operating_needs_latest_check_passed(seeded: Runner) -> None:
    add_unit(seeded)
    ok(seeded, "gtesunit status GTES-01 approved --on 2026-01-07", actor="chief.engineer")
    assert err_status(seeded, "gtesunit status GTES-01 operating --on 2026-01-08") == (
        1,
        "gtes_no_passed_insulation_check",
    )
    add_check(seeded, coverage="70", defects="5", surface="95")
    ok(seeded, "gtescheck status CHK-01 failed --on 2026-01-09", actor="chief.engineer")
    assert err_status(seeded, "gtesunit status GTES-01 operating --on 2026-01-10") == (
        1,
        "gtes_no_passed_insulation_check",
    )
    add_check(seeded, code="CHK-02", checked="2026-01-11")
    ok(seeded, "gtescheck status CHK-02 passed --on 2026-01-12", actor="chief.engineer")
    unit = ok(seeded, "gtesunit status GTES-01 operating --on 2026-01-13")["gtes_unit"]
    assert unit["status"] == "operating"
    assert unit["latest_check_status"] == "passed"
    assert unit["passed_checks"] == 1 and unit["failed_checks"] == 1


def test_cycle_derived_figures_and_verification(seeded: Runner) -> None:
    operating(seeded)
    cycle = add_cycle(seeded)
    assert cycle["status"] == "recorded"
    assert cycle["roundtrip_bp"] == 9000
    assert cycle["loss_wh"] == 800_000
    assert cycle["charged_bp_of_capacity"] == 8000
    assert cycle["avg_charge_power_w"] == 1_000_000
    assert cycle["avg_discharge_power_w"] == 480_000
    assert err_status(seeded, "gtescycle status CYC-01 verified --on 2026-02-02")[0] == 1
    assert err_status(
        seeded, "gtescycle status CYC-01 verified --on 2026-01-31", actor="chief.engineer"
    ) == (2, "gtes_cycle_verified_before_cycle")
    verified = ok(
        seeded, "gtescycle status CYC-01 verified --on 2026-02-02", actor="chief.engineer"
    )["gtes_cycle"]
    assert verified["verified_by"] == "chief.engineer"
    unit = ok(seeded, "gtesunit show GTES-01")["gtes_unit"]
    assert unit["verified_cycles"] == 1
    assert unit["charged_wh"] == 8_000_000
    assert unit["discharged_wh"] == 7_200_000
    assert unit["roundtrip_bp"] == 9000
    assert unit["equivalent_full_cycles_milli"] == 720
    listed = ok(seeded, "gtescycle list --unit GTES-01 --status verified")["gtes_cycles"]
    assert [row["code"] for row in listed] == ["CYC-01"]


def test_cycle_guards(seeded: Runner) -> None:
    operating(seeded)
    cases = [
        ({"discharged": "9000"}, 2, "gtes_discharge_above_charge"),
        ({"charged": "11000", "charge_hours": "12"}, 1, "gtes_cycle_above_capacity"),
        ({"charge_hours": "4"}, 1, "gtes_charge_power_above_rate"),
        ({"discharge_hours": "10"}, 1, "gtes_discharge_power_above_rate"),
        ({"peak": "600"}, 2, "gtes_peak_temp_above_envelope"),
        ({"peak": "200"}, 2, "gtes_peak_temp_below_envelope"),
        ({"start_soc": "101"}, 2, "gtes_soc_out_of_range"),
        ({"on": "2025-12-31"}, 2, "gtes_cycle_before_unit_start"),
    ]
    for over, status, code in cases:
        found_status, found = err_status(seeded, CYCLE.format(**_cycle_fields("CYC-X", **over)))
        assert (found_status, found) == (status, code), over
    add_cycle(seeded)
    assert err_status(seeded, CYCLE.format(**_cycle_fields("CYC-02"))) == (
        1,
        "gtes_cycle_duplicate",
    )
    ok(seeded, "gtescycle status CYC-01 void --on 2026-02-02")
    assert add_cycle(seeded, code="CYC-02")["code"] == "CYC-02"


def test_cycle_needs_operating_unit(seeded: Runner) -> None:
    add_unit(seeded)
    assert err_status(seeded, CYCLE.format(**_cycle_fields("CYC-01"))) == (
        1,
        "gtes_unit_not_operating",
    )
    assert err_status(seeded, "gtescycle show CYC-99") == (1, "gtes_cycle_not_found")


def test_unit_retirement_blockers(seeded: Runner) -> None:
    operating(seeded)
    add_cycle(seeded)
    assert (
        err_status(
            seeded, "gtesunit status GTES-01 retired --on 2026-03-01", actor="chief.engineer"
        )[0]
        == 1
    )
    ok(seeded, "gtescycle status CYC-01 verified --on 2026-02-02", actor="chief.engineer")
    assert err_status(seeded, "gtesunit status GTES-01 retired --on 2026-03-01")[0] == 1
    unit = ok(seeded, "gtesunit status GTES-01 retired --on 2026-03-01", actor="chief.engineer")[
        "gtes_unit"
    ]
    assert unit["status"] == "retired" and unit["retired_by"] == "chief.engineer"
    assert err_status(seeded, CYCLE.format(**_cycle_fields("CYC-09", on="2026-03-02"))) == (
        1,
        "gtes_unit_not_operating",
    )
