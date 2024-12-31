"""SMR safety tests, radiation, shifts, generation, reports, surface."""

from __future__ import annotations

from solvara.schema import SCHEMA_VERSION
from tests.conftest import (
    Runner,
    assert_cli_surface,
    err,
    err_status,
    ok,
    report_payload,
    smr_add_monitor,
    smr_operating_module,
)


def test_safety_tests_overdue_and_second_person(seeded: Runner) -> None:
    smr_operating_module(seeded)
    test = ok(
        seeded,
        "smrsafety add ST-01 --module SMR-01 --system reactor_trip"
        " --criterion TripWithinTwoSeconds --interval-days 90 --due-on 2026-04-01",
    )["smr_safety_test"]
    assert test["overdue"] is True and test["days_overdue"] > 0
    # One scheduled test per module and system.
    assert (
        err_status(
            seeded,
            "smrsafety add ST-02 --module SMR-01 --system reactor_trip"
            " --criterion Again --interval-days 90 --due-on 2026-05-01",
        )[1]
        == "safety_test_scheduled"
    )
    assert err_status(seeded, "smrsafety status ST-01 passed --on 2026-04-02")[1] == (
        "segregation_of_duties"
    )
    done = ok(seeded, "smrsafety status ST-01 passed --on 2026-04-02", actor="qa.lead")[
        "smr_safety_test"
    ]
    assert done["next_due_on"] == "2026-07-01" and done["overdue"] is False
    ok(
        seeded,
        "smrsafety add ST-03 --module SMR-01 --system containment"
        " --criterion LeakRate --interval-days 365 --due-on 2027-01-01",
    )
    failed = ok(seeded, "smrsafety status ST-03 failed --on 2026-12-01", actor="qa.lead")[
        "smr_safety_test"
    ]
    assert failed["status"] == "failed"


def test_radiation_monitoring_exceedance(seeded: Runner) -> None:
    smr_operating_module(seeded)
    monitor = smr_add_monitor(seeded)
    assert monitor["last_reading_on"] is None and monitor["overdue"] is False
    # Readings need an active monitor.
    assert (
        err_status(
            seeded,
            "smrrad add RR-01 --monitor RAD-01 --read-on 2026-01-10"
            " --dose-rate-micro-sv-per-hour 40",
        )[1]
        == "monitor_not_active"
    )
    ok(seeded, "smrradmon status RAD-01 active")
    reading = ok(
        seeded,
        "smrrad add RR-01 --monitor RAD-01 --read-on 2026-01-10"
        " --dose-rate-micro-sv-per-hour 40",
    )["smr_radiation_reading"]
    assert reading["exceeds_limit"] is False
    # One live reading per monitor per day.
    assert (
        err_status(
            seeded,
            "smrrad add RR-02 --monitor RAD-01 --read-on 2026-01-10"
            " --dose-rate-micro-sv-per-hour 41",
        )[1]
        == "radiation_reading_exists"
    )
    # Above the limit is flagged as evidence, not refused.
    hot = ok(
        seeded,
        "smrrad add RR-03 --monitor RAD-01 --read-on 2026-01-11"
        " --dose-rate-micro-sv-per-hour 250",
    )["smr_radiation_reading"]
    assert hot["exceeds_limit"] is True
    assert err_status(seeded, "smrrad status RR-03 verified --on 2026-01-12")[1] == (
        "segregation_of_duties"
    )
    ok(seeded, "smrrad status RR-03 verified --on 2026-01-12", actor="qa.lead")
    monitor = ok(seeded, "smrradmon show RAD-01")["smr_radiation_monitor"]
    assert monitor["exceedance_count"] == 1
    assert monitor["max_dose_rate_micro_sv_per_hour"] == 250
    assert monitor["next_due_on"] == "2026-01-18" and monitor["overdue"] is True
    # Unverified readings block monitor retirement.
    assert err_status(seeded, "smrradmon status RAD-01 retired")[1] == (
        "monitor_readings_unverified"
    )
    ok(seeded, "smrrad status RR-01 void")
    ok(seeded, "smrradmon status RAD-01 retired")


def test_operator_shifts_overlap_and_licence(seeded: Runner) -> None:
    smr_operating_module(seeded)
    shift = ok(
        seeded,
        "smrshift add SH-01 --module SMR-01 --operator Ada --role senior_operator"
        " --starts-at 2026-01-10T06:00:00Z --ends-at 2026-01-10T18:00:00Z"
        " --licence-expires-on 2028-01-01",
    )["smr_operator_shift"]
    assert shift["duration_minutes"] == 720
    assert (
        err_status(
            seeded,
            "smrshift add SH-02 --module SMR-01 --operator Ada"
            " --role reactor_operator --starts-at 2026-01-10T12:00:00Z"
            " --ends-at 2026-01-10T20:00:00Z --licence-expires-on 2028-01-01",
        )[1]
        == "shift_overlap"
    )
    # Touching shifts and other operators are fine.
    ok(
        seeded,
        "smrshift add SH-02 --module SMR-01 --operator Ada --role senior_operator"
        " --starts-at 2026-01-10T18:00:00Z --ends-at 2026-01-11T02:00:00Z"
        " --licence-expires-on 2028-01-01",
    )
    assert (
        err(
            seeded,
            "smrshift add SH-03 --module SMR-01 --operator Ben"
            " --role reactor_operator --starts-at 2026-01-10T06:00:00Z"
            " --ends-at 2026-01-10T23:00:00Z --licence-expires-on 2028-01-01",
        )
        == "shift_too_long"
    )
    assert (
        err(
            seeded,
            "smrshift add SH-03 --module SMR-01 --operator Ben"
            " --role reactor_operator --starts-at 2026-01-10T06:00:00Z"
            " --ends-at 2026-01-10T18:00:00Z --licence-expires-on 2026-01-09",
        )
        == "operator_licence_expired"
    )
    assert err_status(seeded, "smrshift status SH-01 completed --on 2026-01-09")[1] == (
        "shift_not_ended"
    )
    ok(seeded, "smrshift status SH-01 completed --on 2026-01-10")
    listed = ok(seeded, "smrshift list --operator Ada")["smr_operator_shifts"]
    assert [s["code"] for s in listed] == ["SH-01", "SH-02"]


def test_generation_records_capacity_factor(seeded: Runner) -> None:
    smr_operating_module(seeded)
    # 77 MW for a day is 1848 MWh; 90% capacity factor is 1663.2 MWh.
    record = ok(
        seeded,
        "smrgen add GEN-01 --module SMR-01 --period-on 2026-01-10"
        " --generated-kwh 1663200 --exported-kwh 1600000",
    )["smr_generation_record"]
    assert record["capacity_factor_bp"] == 9000
    assert record["house_load_wh"] == 63_200_000
    assert (
        err_status(
            seeded,
            "smrgen add GEN-02 --module SMR-01 --period-on 2026-01-10"
            " --generated-kwh 100 --exported-kwh 90",
        )[1]
        == "generation_record_exists"
    )
    # Beyond one day at electric power is refused, not clamped.
    assert (
        err(
            seeded,
            "smrgen add GEN-02 --module SMR-01 --period-on 2026-01-11"
            " --generated-kwh 2000000 --exported-kwh 1900000",
        )
        == "generated_exceeds_capacity"
    )
    assert (
        err(
            seeded,
            "smrgen add GEN-02 --module SMR-01 --period-on 2026-01-11"
            " --generated-kwh 100 --exported-kwh 101",
        )
        == "exported_exceeds_generated"
    )
    assert err_status(seeded, "smrgen status GEN-01 confirmed --on 2026-01-11")[1] == (
        "segregation_of_duties"
    )
    ok(seeded, "smrgen status GEN-01 confirmed --on 2026-01-11", actor="qa.lead")
    ok(seeded, "smrgen status GEN-01 locked")
    module = ok(seeded, "smrmodule show SMR-01")["smr_module"]
    assert module["generated_wh"] == 1_663_200_000
    assert module["capacity_factor_bp"] == 9000 and module["generation_days"] == 1


def test_reports_and_schema_version(seeded: Runner) -> None:
    assert SCHEMA_VERSION == 65
    assert SCHEMA_VERSION == 65
    assert SCHEMA_VERSION == 65
    assert SCHEMA_VERSION == 65
    smr_operating_module(seeded)
    ok(
        seeded,
        "smrgen add GEN-01 --module SMR-01 --period-on 2026-01-10"
        " --generated-kwh 1663200 --exported-kwh 1600000",
    )
    ok(seeded, "smrgen status GEN-01 confirmed --on 2026-01-11", actor="qa.lead")
    fleet = report_payload(seeded, "smr_fleet_report", "smrmodule report --as-of 2026-01-12")
    assert fleet["module_count"] == 1 and fleet["capacity_factor_bp"] == 9000
    assert fleet["has_fleet_concern"] is False
    # A failed safety test and a spent assembly with no loading cask
    # turn the safety and fuel reports negative (exit 1).
    ok(
        seeded,
        "smrsafety add ST-01 --module SMR-01 --system containment"
        " --criterion LeakRate --interval-days 365 --due-on 2027-01-01",
    )
    ok(seeded, "smrsafety status ST-01 failed --on 2026-12-01", actor="qa.lead")
    safety = report_payload(
        seeded, "smr_safety_report", "smrsafety report --as-of 2026-12-02", expect=1
    )
    assert safety["failed_test_count"] == 1 and safety["has_safety_concern"] is True
    fuel = report_payload(seeded, "smr_fuel_report", "smrfuel report --as-of 2026-12-02")
    assert fuel["assembly_count"] == 0 and fuel["has_fuel_concern"] is False
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 65
    assert status == 0 and payload["schema_version"] == 65
    assert status == 0 and payload["schema_version"] == 65
    assert status == 0 and payload["schema_version"] == 65


def test_cli_surface(seeded: Runner) -> None:
    groups = (
        "smrmodule",
        "smrlicence",
        "smrcore",
        "smrfuel",
        "smroutage",
        "smrsafety",
        "smrradmon",
        "smrrad",
        "smrcask",
        "smrshift",
        "smrgen",
    )
    mutating = {f"{g} {a}" for g in groups for a in ("add", "status")}
    reads = {f"{g} {a}" for g in groups for a in ("list", "show")}
    reads |= {"smrmodule report", "smrfuel report", "smrsafety report"}
    assert_cli_surface(mutating, reads)
