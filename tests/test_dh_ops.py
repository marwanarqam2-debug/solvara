"""Heat meters/readings, regimes, daily losses, isolations, plans, surface."""

from __future__ import annotations

import json
from pathlib import Path

from solvara.schema import SCHEMA_VERSION
from solvara.tables import TABLE_ORDER
from tests.conftest import (
    Runner,
    assert_cli_surface,
    dh_active_network,
    dh_active_substation,
    dh_active_tank,
    err,
    err_status,
    ok,
    report_payload,
)

_DH_TABLES = {
    "dh_networks",
    "dh_substations",
    "dh_exchangers",
    "dh_heat_sources",
    "dh_storage_tanks",
    "dh_storage_moves",
    "dh_heat_meters",
    "dh_meter_readings",
    "dh_regimes",
    "dh_daily_records",
    "dh_peak_shaves",
    "dh_isolations",
    "dh_seasonal_plans",
}


def _meter(seeded: Runner) -> None:
    dh_active_network(seeded)
    dh_active_substation(seeded)
    ok(
        seeded,
        "dhmeter add HM-01 --substation SS-01 --serial SN-1 --kind ultrasonic"
        " --multiplier 1 --installed-on 2026-01-01",
    )


def test_meters_and_readings(seeded: Runner) -> None:
    _meter(seeded)
    # Serial belongs to one meter only.
    assert (
        err(
            seeded,
            "dhmeter add HM-02 --substation SS-01 --serial SN-1 --kind mechanical"
            " --multiplier 1 --installed-on 2026-01-01",
        )
        == "serial_duplicate"
    )
    first = ok(
        seeded,
        "dhreading add RD-01 --meter HM-01 --read-on 2026-01-01"
        " --cumulative-kwh 1000 --supply-c 85 --return-c 55 --flow-m3 40",
    )["dh_meter_reading"]
    assert first["delta_wh"] is None and first["delta_tenths_c"] == 300
    second = ok(
        seeded,
        "dhreading add RD-02 --meter HM-01 --read-on 2026-02-01"
        " --cumulative-kwh 3500 --supply-c 86 --return-c 56 --flow-m3 90",
    )["dh_meter_reading"]
    # 2500 kWh at $0.08/kWh is exactly 20000 cents.
    assert second["delta_wh"] == 2_500_000
    assert second["value_cents"] == 20_000
    # Backwards, duplicate-day and out-of-design readings are refused.
    assert (
        err(
            seeded,
            "dhreading add RD-03 --meter HM-01 --read-on 2026-03-01"
            " --cumulative-kwh 3000 --supply-c 85 --return-c 55 --flow-m3 10",
        )
        == "reading_backwards"
    )
    assert (
        err(
            seeded,
            "dhreading add RD-03 --meter HM-01 --read-on 2026-02-01"
            " --cumulative-kwh 3600 --supply-c 85 --return-c 55 --flow-m3 10",
        )
        == "reading_duplicate_day"
    )
    assert (
        err(
            seeded,
            "dhreading add RD-03 --meter HM-01 --read-on 2026-03-01"
            " --cumulative-kwh 4000 --supply-c 95 --return-c 55 --flow-m3 10",
        )
        == "temp_outside_design"
    )
    # Verification is second-person; unverified readings exit 1.
    report = report_payload(seeded, "dh_metering_report", "dhmeter report", expect=1)
    assert report["unverified_count"] == 2 and report["has_metering_concern"] is True
    assert err_status(seeded, "dhreading status RD-01 verified --on 2026-02-02")[1] == (
        "segregation_of_duties"
    )
    ok(seeded, "dhreading status RD-01 verified --on 2026-02-02", actor="qa.lead")
    ok(seeded, "dhreading status RD-02 verified --on 2026-02-02", actor="qa.lead")
    report = report_payload(seeded, "dh_metering_report", "dhmeter report --network DH-01")
    assert report["verified_delivered_wh"] == 2_500_000
    assert report["verified_value_cents"] == 20_000
    assert report["has_metering_concern"] is False
    # Faulty meters block readings and flag the report.
    ok(seeded, "dhmeter status HM-01 faulty")
    assert (
        err(
            seeded,
            "dhreading add RD-03 --meter HM-01 --read-on 2026-03-01"
            " --cumulative-kwh 4000 --supply-c 85 --return-c 55 --flow-m3 10",
        )
        == "meter_not_active"
    )
    report = report_payload(seeded, "dh_metering_report", "dhmeter report", expect=1)
    assert report["faulty_meters"] == ["HM-01"]


def test_regimes_overlap(seeded: Runner) -> None:
    dh_active_network(seeded)
    regime = ok(
        seeded,
        "dhregime add RG-01 --network DH-01 --name Winter --season heating"
        " --supply-c 90 --return-c 55 --effective-from 2026-01-01"
        " --effective-to 2026-04-01",
    )["dh_regime"]
    assert regime["delta_tenths_c"] == 350 and regime["effective_days"] == 90
    ok(seeded, "dhregime status RG-01 active")
    ok(
        seeded,
        "dhregime add RG-02 --network DH-01 --name LateWinter --season heating"
        " --supply-c 85 --return-c 55 --effective-from 2026-03-01"
        " --effective-to 2026-05-01",
    )
    assert err_status(seeded, "dhregime status RG-02 active")[1] == "regime_overlap"
    # A different season may overlap; retiring frees the heating slot.
    ok(
        seeded,
        "dhregime add RG-03 --network DH-01 --name Summer --season summer"
        " --supply-c 70 --return-c 50 --effective-from 2026-03-01"
        " --effective-to 2026-05-01",
    )
    ok(seeded, "dhregime status RG-03 active")
    ok(seeded, "dhregime status RG-01 retired")
    ok(seeded, "dhregime status RG-02 active")
    network = ok(seeded, "dhnetwork show DH-01")["dh_network"]
    assert network["active_regimes"] == 2
    assert (
        err(
            seeded,
            "dhregime add RG-04 --network DH-01 --name Bad --season heating"
            " --supply-c 95 --return-c 55 --effective-from 2026-06-01"
            " --effective-to 2026-07-01",
        )
        == "temp_outside_design"
    )


def test_daily_records_and_losses(seeded: Runner) -> None:
    dh_active_network(seeded)
    # Delivered beyond supplied and peak beyond capacity are refused.
    assert (
        err(
            seeded,
            "dhdaily add DY-09 --network DH-01 --period-on 2026-01-05"
            " --supplied-kwh 1000 --delivered-kwh 1100 --peak-kw 500"
            " --avg-supply-c 88 --avg-return-c 54",
        )
        == "delivered_exceeds_supplied"
    )
    assert (
        err(
            seeded,
            "dhdaily add DY-09 --network DH-01 --period-on 2026-01-05"
            " --supplied-kwh 1000 --delivered-kwh 900 --peak-kw 11000"
            " --avg-supply-c 88 --avg-return-c 54",
        )
        == "peak_exceeds_capacity"
    )
    day = ok(
        seeded,
        "dhdaily add DY-01 --network DH-01 --period-on 2026-01-05"
        " --supplied-kwh 100000 --delivered-kwh 88000 --peak-kw 6000"
        " --avg-supply-c 88 --avg-return-c 54",
    )["dh_daily_record"]
    # 12% loss against a 10% target.
    assert day["loss_wh"] == 12_000_000 and day["loss_bp"] == 1200
    assert day["loss_above_target"] is True
    assert (
        err(
            seeded,
            "dhdaily add DY-02 --network DH-01 --period-on 2026-01-05"
            " --supplied-kwh 1 --delivered-kwh 1 --peak-kw 1"
            " --avg-supply-c 88 --avg-return-c 54",
        )
        == "daily_duplicate_day"
    )
    # Draft days do not count in the loss report.
    report = report_payload(seeded, "dh_loss_report", "dhdaily report")
    assert report["record_count"] == 0 and report["has_loss_concern"] is False
    assert err_status(seeded, "dhdaily status DY-01 confirmed --on 2026-01-06")[1] == (
        "segregation_of_duties"
    )
    ok(seeded, "dhdaily status DY-01 confirmed --on 2026-01-06", actor="qa.lead")
    ok(
        seeded,
        "dhdaily add DY-02 --network DH-01 --period-on 2026-01-06"
        " --supplied-kwh 100000 --delivered-kwh 95000 --peak-kw 5500"
        " --avg-supply-c 87 --avg-return-c 53",
    )
    ok(seeded, "dhdaily status DY-02 confirmed --on 2026-01-07", actor="qa.lead")
    ok(seeded, "dhdaily status DY-02 locked", actor="qa.lead")
    # Blended loss 17000/200000 = 8.5% is inside target, one bad day.
    report = report_payload(seeded, "dh_loss_report", "dhdaily report --network DH-01")
    assert report["record_count"] == 2
    assert report["loss_bp"] == 850
    assert report["days_above_target"] == 1
    assert report["has_loss_concern"] is False
    assert report["by_network"][0]["mean_delta_tenths_c"] == 340
    # January window excludes nothing; February excludes both.
    report = report_payload(
        seeded, "dh_loss_report", "dhdaily report --from 2026-02-01 --to 2026-02-28"
    )
    assert report["record_count"] == 0


def test_isolations_block_work(seeded: Runner) -> None:
    _meter(seeded)
    isolation = ok(
        seeded,
        "dhisolation add ISO-01 --network DH-01 --substation SS-01"
        " --reason PumpRepair --starts-on 2026-02-01 --ends-on 2026-02-10",
    )["dh_isolation"]
    assert isolation["scope"] == "substation" and isolation["duration_days"] == 9
    # Overlapping open isolation on the same scope is refused.
    assert (
        err(
            seeded,
            "dhisolation add ISO-02 --network DH-01 --reason WholeNet"
            " --starts-on 2026-02-05 --ends-on 2026-02-06",
        )
        == "isolation_overlap"
    )
    ok(seeded, "dhisolation status ISO-01 active")
    shown = ok(seeded, "dhsubstation show SS-01")["dh_substation"]
    assert shown["isolated"] is True and shown["active_isolations"] == 1
    # Readings inside the isolation window are refused; outside pass.
    assert (
        err(
            seeded,
            "dhreading add RD-01 --meter HM-01 --read-on 2026-02-05"
            " --cumulative-kwh 100 --supply-c 85 --return-c 55 --flow-m3 5",
        )
        == "substation_isolated"
    )
    ok(
        seeded,
        "dhreading add RD-01 --meter HM-01 --read-on 2026-01-15"
        " --cumulative-kwh 100 --supply-c 85 --return-c 55 --flow-m3 5",
    )
    ok(seeded, "dhisolation status ISO-01 completed")
    ok(
        seeded,
        "dhreading add RD-02 --meter HM-01 --read-on 2026-02-05"
        " --cumulative-kwh 200 --supply-c 85 --return-c 55 --flow-m3 5",
    )
    # A substation from another network cannot be isolated here.
    ok(
        seeded,
        "dhnetwork add DH-02 --site SITE-01 --name East --generation 3g"
        " --capacity-kw 5000 --design-supply-c 110 --design-return-c 60"
        " --max-pressure-bar 25 --loss-target-percent 15"
        " --heat-price-usd-per-kwh 0.06",
    )
    assert (
        err(
            seeded,
            "dhisolation add ISO-03 --network DH-02 --substation SS-01"
            " --reason Wrong --starts-on 2026-03-01 --ends-on 2026-03-02",
        )
        == "substation_network_mismatch"
    )


def test_seasonal_plans_servability(seeded: Runner) -> None:
    dh_active_network(seeded)
    dh_active_tank(seeded)
    plan = ok(
        seeded,
        "dhseasonplan add PL-01 --network DH-01 --season heating --year 2026"
        " --forecast-demand-kwh 5000000 --forecast-peak-kw 10500"
        " --planned-supply-c 90",
    )["dh_seasonal_plan"]
    # 10.5 MW peak: beyond 10 MW capacity, within capacity + 1 MW discharge.
    assert plan["needs_storage"] is True and plan["servable"] is True
    assert plan["servable_peak_w"] == 11_000_000
    assert err_status(seeded, "dhseasonplan status PL-01 approved --on 2026-01-02")[1] == (
        "segregation_of_duties"
    )
    ok(seeded, "dhseasonplan status PL-01 approved --on 2026-01-02", actor="qa.lead")
    ok(seeded, "dhseasonplan status PL-01 locked", actor="qa.lead")
    # Duplicate season/year and unservable peak.
    assert (
        err(
            seeded,
            "dhseasonplan add PL-02 --network DH-01 --season heating --year 2026"
            " --forecast-demand-kwh 1 --forecast-peak-kw 1 --planned-supply-c 90",
        )
        == "plan_duplicate_season"
    )
    ok(
        seeded,
        "dhseasonplan add PL-02 --network DH-01 --season heating --year 2027"
        " --forecast-demand-kwh 9000000 --forecast-peak-kw 12000"
        " --planned-supply-c 90",
    )
    assert (
        err_status(seeded, "dhseasonplan status PL-02 approved --on 2026-01-02", actor="qa.lead")[1]
        == "plan_peak_unservable"
    )
    supply = report_payload(seeded, "dh_supply_report", "dhpeakshave report", expect=1)
    assert supply["unservable_plans"] == ["PL-02"]
    assert supply["has_supply_concern"] is True


def test_export_health_and_surface(seeded: Runner, tmp_path: Path) -> None:
    _meter(seeded)
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("health")
    assert status == 0 and payload["health"]["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("health")
    assert status == 0 and payload["health"]["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("health")
    assert status == 0 and payload["health"]["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("health")
    assert status == 0 and payload["health"]["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("health")
    assert status == 0 and payload["health"]["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("health")
    assert status == 0 and payload["health"]["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("health")
    assert status == 0 and payload["health"]["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("health")
    assert status == 0 and payload["health"]["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("health")
    assert status == 0 and payload["health"]["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("health")
    assert status == 0 and payload["health"]["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("health")
    assert status == 0 and payload["health"]["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("health")
    assert status == 0 and payload["health"]["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("health")
    assert status == 0 and payload["health"]["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("health")
    assert status == 0 and payload["health"]["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("health")
    assert status == 0 and payload["health"]["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("health")
    assert status == 0 and payload["health"]["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("health")
    assert status == 0 and payload["health"]["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("health")
    assert status == 0 and payload["health"]["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("health")
    assert status == 0 and payload["health"]["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("health")
    assert status == 0 and payload["health"]["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("health")
    assert status == 0 and payload["health"]["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("health")
    assert status == 0 and payload["health"]["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("health")
    assert status == 0 and payload["health"]["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("health")
    assert status == 0 and payload["health"]["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("health")
    assert status == 0 and payload["health"]["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("health")
    assert status == 0 and payload["health"]["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("health")
    assert status == 0 and payload["health"]["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("health")
    assert status == 0 and payload["health"]["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("health")
    assert status == 0 and payload["health"]["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("health")
    assert status == 0 and payload["health"]["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("health")
    assert status == 0 and payload["health"]["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("health")
    assert status == 0 and payload["health"]["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("health")
    assert status == 0 and payload["health"]["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("health")
    assert status == 0 and payload["health"]["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("health")
    assert status == 0 and payload["health"]["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("health")
    assert status == 0 and payload["health"]["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("health")
    assert status == 0 and payload["health"]["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("health")
    assert status == 0 and payload["health"]["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("health")
    assert status == 0 and payload["health"]["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("health")
    assert status == 0 and payload["health"]["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("health")
    assert status == 0 and payload["health"]["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("health")
    assert status == 0 and payload["health"]["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("health")
    assert status == 0 and payload["health"]["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("health")
    assert status == 0 and payload["health"]["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("health")
    assert status == 0 and payload["health"]["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("health")
    assert status == 0 and payload["health"]["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("health")
    assert status == 0 and payload["health"]["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("health")
    assert status == 0 and payload["health"]["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("health")
    assert status == 0 and payload["health"]["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("health")
    assert status == 0 and payload["health"]["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("health")
    assert status == 0 and payload["health"]["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("health")
    assert status == 0 and payload["health"]["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("health")
    assert status == 0 and payload["health"]["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("health")
    assert status == 0 and payload["health"]["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("health")
    assert status == 0 and payload["health"]["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("health")
    assert status == 0 and payload["health"]["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("health")
    assert status == 0 and payload["health"]["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("health")
    assert status == 0 and payload["health"]["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("health")
    assert status == 0 and payload["health"]["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("health")
    assert status == 0 and payload["health"]["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("health")
    assert status == 0 and payload["health"]["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("health")
    assert status == 0 and payload["health"]["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("health")
    assert status == 0 and payload["health"]["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("health")
    assert status == 0 and payload["health"]["schema_version"] == 104  # type: ignore[index]
    path = tmp_path / "export.json"
    assert seeded("export", str(path))[0] == 0
    document = json.loads(path.read_text())
    assert set(document["tables"]) >= _DH_TABLES
    assert [t for t in TABLE_ORDER if t in _DH_TABLES] == [
        "dh_networks",
        "dh_substations",
        "dh_exchangers",
        "dh_heat_sources",
        "dh_storage_tanks",
        "dh_storage_moves",
        "dh_heat_meters",
        "dh_meter_readings",
        "dh_regimes",
        "dh_daily_records",
        "dh_peak_shaves",
        "dh_isolations",
        "dh_seasonal_plans",
    ]
    groups = [
        "dhnetwork",
        "dhsubstation",
        "dhexchanger",
        "dhsource",
        "dhtank",
        "dhtankmove",
        "dhmeter",
        "dhreading",
        "dhregime",
        "dhdaily",
        "dhpeakshave",
        "dhisolation",
        "dhseasonplan",
    ]
    mutating = {f"{g} {a}" for g in groups for a in ("add", "status")}
    reads = {f"{g} {a}" for g in groups for a in ("list", "show")}
    reads |= {"dhnetwork report", "dhmeter report", "dhdaily report", "dhpeakshave report"}
    assert_cli_surface(mutating, reads)
