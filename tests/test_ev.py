"""EV fleet: chargers, vehicles, charging, V2G, faults, depot."""

from __future__ import annotations

import pytest

from solvara import ev_fleet
from solvara.errors import ValidationError
from solvara.schema import SCHEMA_VERSION
from solvara.store import Store
from solvara.tables import TABLE_ORDER
from tests.conftest import (
    Runner,
    add_second_site,
    add_tariff,
    entity_factory,
    err,
    err_status,
    ok,
)

add_charger = entity_factory(
    ("evcharger", "add"),
    {
        "--site": "SITE-01",
        "--connector": "ccs",
        "--max-power-kw": "150",
        "--bidirectional": None,
        "--installed-on": "2026-01-01",
    },
    "ev_charger",
    "CH-01",
)
add_vehicle = entity_factory(
    ("evvehicle", "add"),
    {
        "--fleet": "NorthDepot",
        "--battery-kwh": "60",
        "--max-charge-kw": "100",
        "--max-discharge-kw": "50",
        "--v2g": None,
        "--odometer-km": "12000.5",
    },
    "ev_vehicle",
    "EV-01",
)
start_session = entity_factory(
    ("charge", "start"),
    {
        "--charger": "CH-01",
        "--vehicle": "EV-01",
        "--starts-at": "2026-02-01T08:00:00Z",
        "--soc-start-percent": "20",
        "--price-usd-per-kwh": "0.30",
    },
    "charging_session",
    "CS-01",
)
add_dispatch = entity_factory(
    ("v2g", "add"),
    {
        "--vehicle": "EV-01",
        "--charger": "CH-01",
        "--starts-at": "2026-02-02T18:00:00Z",
        "--ends-at": "2026-02-02T20:00:00Z",
        "--committed-kw": "40",
        "--price-usd-per-kwh": "0.25",
    },
    "v2g_dispatch",
    "VG-01",
)
add_fault = entity_factory(
    ("evcharger", "fault-add"),
    {
        "--charger": "CH-01",
        "--reported-on": "2026-02-03",
        "--severity": "critical",
        "--description": "ConnectorLatchFailed",
    },
    "charger_fault",
    "CF-01",
)
add_depot = entity_factory(
    ("depot", "add"),
    {
        "--site": "SITE-01",
        "--period-on": "2026-02-01",
        "--solar-kwh": "400",
        "--grid-import-kwh": "600",
        "--grid-export-kwh": "100",
        "--fleet-kwh": "800",
    },
    "depot_energy",
    "DE-01",
)

_EV_TABLES = {
    "ev_chargers",
    "ev_vehicles",
    "charging_sessions",
    "v2g_dispatches",
    "charger_faults",
    "depot_energy",
}


def available_charger(run: Runner, code: str = "CH-01", **over: str | None) -> dict:  # type: ignore[type-arg]
    add_charger(run, code, **over)
    return ok(run, f"evcharger status {code} available")["ev_charger"]


def fleet_ready(run: Runner) -> None:
    available_charger(run)
    add_vehicle(run)


def completed_session(run: Runner, code: str = "CS-01") -> dict:  # type: ignore[type-arg]
    start_session(run, code)
    return ok(
        run,
        f"charge complete {code} --ends-at 2026-02-01T09:00:00Z"
        " --delivered-kwh 36 --soc-end-percent 80",
    )["charging_session"]


def test_schema_v31_tables_registered() -> None:
    assert SCHEMA_VERSION >= 31
    assert set(TABLE_ORDER) >= _EV_TABLES


def test_charger_lifecycle_and_totals(seeded: Runner) -> None:
    charger = add_charger(seeded)
    assert charger["status"] == "commissioning"
    assert charger["bidirectional"] is True
    assert charger["max_power_kw"] == "150.000"
    assert charger["session_count"] == 0
    assert err(seeded, "evcharger add CH-01 --site SITE-01 --connector ccs --max-power-kw 50") == (
        "duplicate_code"
    )
    assert ok(seeded, "evcharger status CH-01 available")["ev_charger"]["status"] == "available"
    assert err(seeded, "evcharger status CH-01 available") == "already_in_status"
    assert ok(seeded, "evcharger status CH-01 maintenance")["ev_charger"]["status"] == (
        "maintenance"
    )
    assert ok(seeded, "evcharger status CH-01 available")["ev_charger"]["status"] == "available"
    assert ok(seeded, "evcharger status CH-01 decommissioned")["ev_charger"]["status"] == (
        "decommissioned"
    )
    assert err(seeded, "evcharger status CH-01 available") == "bad_transition"
    listed = ok(seeded, "evcharger list --site SITE-01 --status decommissioned --connector ccs")
    assert listed["count"] == 1
    assert ok(seeded, "evcharger list --status available")["count"] == 0
    assert ok(seeded, "evcharger show CH-01")["ev_charger"]["code"] == "CH-01"
    assert err(seeded, "evcharger show CH-99") == "ev_charger_not_found"


def test_charger_guards(seeded: Runner) -> None:
    add_charger(seeded, "CH-02", **{"--installed-on": "", "--bidirectional": ""})
    assert err(seeded, "evcharger status CH-02 available") == "installed_date_required"
    add_second_site(seeded)
    other = add_charger(seeded, "CH-03", **{"--site": "SITE-02", "--connector": "type2"})
    assert other["site"] == "SITE-02"
    assert err_status(
        seeded, "evcharger add CH-04 --site SITE-01 --connector ccs --max-power-kw 0"
    ) == (2, "non_positive_value")
    assert err(seeded, "evcharger add CH-04 --site SITE-99 --connector ccs --max-power-kw 50") == (
        "site_not_found"
    )
    with pytest.raises(ValidationError):
        ev_fleet.live_blocker(Store.__new__(Store), "site_id", 1)  # type: ignore[arg-type]


def test_vehicle_lifecycle_odometer_and_totals(seeded: Runner) -> None:
    vehicle = add_vehicle(seeded)
    assert vehicle["v2g_capable"] is True
    assert vehicle["battery_capacity_kwh"] == "60.000"
    assert vehicle["odometer_km"] == "12000.500"
    assert vehicle["charge_hours_milli_full"] == 600
    updated = ok(seeded, "evvehicle odometer EV-01 --odometer-km 12100.25")["ev_vehicle"]
    assert updated["odometer_milli_km"] == 12_100_250
    assert err(seeded, "evvehicle odometer EV-01 --odometer-km 12000") == "odometer_backwards"
    assert ok(seeded, "evvehicle status EV-01 maintenance")["ev_vehicle"]["status"] == (
        "maintenance"
    )
    assert ok(seeded, "evvehicle status EV-01 active")["ev_vehicle"]["status"] == "active"
    assert ok(seeded, "evvehicle list --fleet NorthDepot --status active")["count"] == 1
    assert ok(seeded, "evvehicle show EV-01")["ev_vehicle"]["code"] == "EV-01"
    assert ok(seeded, "evvehicle status EV-01 retired")["ev_vehicle"]["status"] == "retired"
    assert err(seeded, "evvehicle odometer EV-01 --odometer-km 12200") == "vehicle_retired"
    assert err(seeded, "evvehicle status EV-01 active") == "bad_transition"
    assert err(seeded, "evvehicle show EV-99") == "ev_vehicle_not_found"


def test_vehicle_validation(seeded: Runner) -> None:
    base = "evvehicle add EV-02 --fleet NorthDepot --battery-kwh 40 --max-charge-kw 50"
    assert err(seeded, f"{base} --v2g") == "discharge_power_required"
    assert err(seeded, f"{base} --max-discharge-kw 20") == "discharge_without_v2g"
    plain = add_vehicle(
        seeded, "EV-02", **{"--v2g": "", "--max-discharge-kw": "", "--odometer-km": ""}
    )
    assert plain["v2g_capable"] is False
    assert plain["max_discharge_w"] == 0
    assert plain["odometer_milli_km"] == 0
    assert err_status(
        seeded,
        "evvehicle add EV-03 --fleet NorthDepot --battery-kwh 0 --max-charge-kw 50",
    ) == (2, "non_positive_value")


def test_session_happy_path_exact_cost(seeded: Runner) -> None:
    fleet_ready(seeded)
    session = completed_session(seeded)
    assert session["status"] == "completed"
    assert session["energy_delivered_wh"] == 36_000
    assert session["cost_milli_cents"] == 1_080_000
    assert session["cost_cents"] == 1_080
    assert session["cost_usd"] == "10.80"
    assert session["soc_gain_bp"] == 6_000
    assert session["duration_seconds"] == 3_600
    charger = ok(seeded, "evcharger show CH-01")["ev_charger"]
    assert charger["energy_delivered_wh"] == 36_000
    vehicle = ok(seeded, "evvehicle show EV-01")["ev_vehicle"]
    assert vehicle["charging_cost_milli_cents"] == 1_080_000
    assert ok(seeded, "charge list --charger CH-01 --vehicle EV-01 --site SITE-01")["count"] == 1
    assert ok(seeded, "charge list --status active")["count"] == 0
    assert ok(seeded, "charge show CS-01")["charging_session"]["code"] == "CS-01"
    assert err(seeded, "charge show CS-99") == "charging_session_not_found"
    # Completing twice is a lifecycle conflict.
    assert (
        err(
            seeded,
            "charge complete CS-01 --ends-at 2026-02-01T10:00:00Z"
            " --delivered-kwh 1 --soc-end-percent 81",
        )
        == "already_in_status"
    )


def test_session_export_credit_and_interrupt(seeded: Runner) -> None:
    fleet_ready(seeded)
    start_session(
        seeded,
        **{"--export-price-usd-per-kwh": "0.20", "--soc-start-percent": "80"},
    )
    done = ok(
        seeded,
        "charge complete CS-01 --ends-at 2026-02-01T09:00:00Z"
        " --delivered-kwh 0 --exported-kwh 12 --soc-end-percent 60",
    )["charging_session"]
    assert done["net_energy_wh"] == -12_000
    assert done["cost_milli_cents"] == -240_000
    assert done["cost_usd"] == "-2.40"
    start_session(
        seeded,
        "CS-02",
        **{"--starts-at": "2026-02-01T10:00:00Z", "--soc-start-percent": "60"},
    )
    partial = ok(
        seeded,
        "charge interrupt CS-02 --ends-at 2026-02-01T10:30:00Z"
        " --delivered-kwh 6 --soc-end-percent 70",
    )["charging_session"]
    assert partial["status"] == "interrupted"
    assert partial["cost_cents"] == 180


def test_session_start_guards(seeded: Runner) -> None:
    add_charger(seeded)
    add_vehicle(seeded)
    # Charger still commissioning.
    assert (
        err(
            seeded,
            "charge start CS-01 --charger CH-01 --vehicle EV-01"
            " --starts-at 2026-02-01T08:00:00Z --soc-start-percent 20"
            " --price-usd-per-kwh 0.30",
        )
        == "charger_not_available"
    )
    ok(seeded, "evcharger status CH-01 available")
    ok(seeded, "evvehicle status EV-01 maintenance")
    assert (
        err(
            seeded,
            "charge start CS-01 --charger CH-01 --vehicle EV-01"
            " --starts-at 2026-02-01T08:00:00Z --soc-start-percent 20"
            " --price-usd-per-kwh 0.30",
        )
        == "vehicle_not_active"
    )
    ok(seeded, "evvehicle status EV-01 active")
    start_session(seeded)
    # One live commitment per charger and per vehicle.
    add_vehicle(seeded, "EV-02")
    assert (
        err(
            seeded,
            "charge start CS-02 --charger CH-01 --vehicle EV-02"
            " --starts-at 2026-02-01T08:30:00Z --soc-start-percent 20"
            " --price-usd-per-kwh 0.30",
        )
        == "already_committed"
    )
    available_charger(seeded, "CH-02")
    assert (
        err(
            seeded,
            "charge start CS-02 --charger CH-02 --vehicle EV-01"
            " --starts-at 2026-02-01T08:30:00Z --soc-start-percent 20"
            " --price-usd-per-kwh 0.30",
        )
        == "already_committed"
    )
    # Charger/vehicle cannot leave service while pinned.
    assert err(seeded, "evcharger status CH-01 maintenance") == "charger_busy"
    assert err(seeded, "evvehicle status EV-01 maintenance") == "vehicle_busy"
    cancelled = ok(seeded, "charge cancel CS-01 --at 2026-02-01T08:15:00Z")["charging_session"]
    assert cancelled["status"] == "cancelled"
    assert cancelled["cost_milli_cents"] == 0
    assert err(seeded, "charge cancel CS-01 --at 2026-02-01T08:20:00Z") == "already_in_status"


def test_session_cancel_time_and_overlap(seeded: Runner) -> None:
    fleet_ready(seeded)
    start_session(seeded)
    assert err(seeded, "charge cancel CS-01 --at 2026-02-01T07:00:00Z") == "bad_period"
    ok(
        seeded,
        "charge complete CS-01 --ends-at 2026-02-01T09:00:00Z"
        " --delivered-kwh 36 --soc-end-percent 80",
    )
    # A new start inside the recorded window overlaps history.
    assert (
        err(
            seeded,
            "charge start CS-02 --charger CH-01 --vehicle EV-01"
            " --starts-at 2026-02-01T08:30:00Z --soc-start-percent 50"
            " --price-usd-per-kwh 0.30",
        )
        == "session_overlap"
    )


def test_session_close_guards(seeded: Runner) -> None:
    fleet_ready(seeded)
    start_session(seeded)
    close = "charge complete CS-01 --ends-at {end} --delivered-kwh {kwh} --soc-end-percent {soc}"
    assert err(seeded, close.format(end="2026-02-01T07:00:00Z", kwh="1", soc="21")) == "bad_period"
    assert (
        err(seeded, close.format(end="2026-02-01T09:00:00Z", kwh="0", soc="20"))
        == "session_no_energy"
    )
    # 120 kWh in one hour beats the vehicle's 100 kW charge limit.
    assert (
        err(seeded, close.format(end="2026-02-01T09:00:00Z", kwh="120", soc="100"))
        == "energy_above_power_limit"
    )
    # SoC fell while net-charging.
    assert (
        err(seeded, close.format(end="2026-02-01T09:00:00Z", kwh="6", soc="10")) == "soc_direction"
    )
    # 36 kWh cannot move a 60 kWh pack by only 5 points.
    assert (
        err(seeded, close.format(end="2026-02-01T09:00:00Z", kwh="36", soc="25"))
        == "soc_energy_mismatch"
    )
    assert err_status(seeded, close.format(end="2026-02-01T09:00:00Z", kwh="6", soc="101")) == (
        2,
        "percent_out_of_range",
    )
    # The session survived every refused close.
    assert ok(seeded, "charge show CS-01")["charging_session"]["status"] == "active"


def test_session_export_requires_bidirectional_pair(seeded: Runner) -> None:
    available_charger(seeded, **{"--bidirectional": ""})
    add_vehicle(seeded)
    start_session(seeded, **{"--soc-start-percent": "80"})
    assert (
        err(
            seeded,
            "charge complete CS-01 --ends-at 2026-02-01T09:00:00Z"
            " --delivered-kwh 0 --exported-kwh 6 --soc-end-percent 70",
        )
        == "export_not_bidirectional"
    )
    ok(seeded, "charge cancel CS-01 --at 2026-02-01T08:10:00Z")
    available_charger(seeded, "CH-02")
    add_vehicle(seeded, "EV-02", **{"--v2g": "", "--max-discharge-kw": ""})
    start_session(
        seeded,
        "CS-02",
        **{
            "--charger": "CH-02",
            "--vehicle": "EV-02",
            "--starts-at": "2026-02-01T10:00:00Z",
            "--soc-start-percent": "80",
        },
    )
    assert (
        err(
            seeded,
            "charge complete CS-02 --ends-at 2026-02-01T11:00:00Z"
            " --delivered-kwh 0 --exported-kwh 6 --soc-end-percent 70",
        )
        == "export_not_bidirectional"
    )


def test_session_tariff_snapshot_and_price_rules(seeded: Runner) -> None:
    fleet_ready(seeded)
    assert add_tariff(seeded, "T-IMP-01", "import", "0.28")[0] == 0
    assert add_tariff(seeded, "T-EXP-01", "export", "0.10")[0] == 0
    start = (
        "charge start {code} --charger CH-01 --vehicle EV-01"
        " --starts-at 2026-02-01T08:00:00Z --soc-start-percent 20 {extra}"
    )
    assert err(seeded, start.format(code="CS-01", extra="")) == "price_required"
    assert (
        err(
            seeded,
            start.format(code="CS-01", extra="--tariff T-IMP-01 --price-usd-per-kwh 0.30"),
        )
        == "price_ambiguous"
    )
    assert err(seeded, start.format(code="CS-01", extra="--tariff T-XXX-01")) == (
        "tariff_not_found"
    )
    assert err(seeded, start.format(code="CS-01", extra="--tariff T-EXP-01")) == (
        "tariff_wrong_kind"
    )
    session = ok(seeded, start.format(code="CS-01", extra="--tariff T-IMP-01"))["charging_session"]
    assert session["tariff_reference"] == "T-IMP-01"
    assert session["price_usd_per_kwh"] == "0.28"
    done = ok(
        seeded,
        "charge complete CS-01 --ends-at 2026-02-01T09:00:00Z"
        " --delivered-kwh 36 --soc-end-percent 80",
    )["charging_session"]
    assert done["cost_cents"] == 1_008


def test_session_tariff_wrong_site_and_validity(seeded: Runner) -> None:
    fleet_ready(seeded)
    add_second_site(seeded)
    assert (
        seeded(
            "tariff",
            "add",
            "T-IMP-02",
            "--site",
            "SITE-02",
            "--kind",
            "import",
            "--price-usd-per-kwh",
            "0.28",
            "--valid-from",
            "2026-01-01T00:00:00Z",
        )[0]
        == 0
    )
    assert add_tariff(seeded, "T-IMP-03", "import", "0.28", "2026-03-01T00:00:00Z")[0] == 0
    start = (
        "charge start CS-01 --charger CH-01 --vehicle EV-01"
        " --starts-at 2026-02-01T08:00:00Z --soc-start-percent 20 --tariff {tariff}"
    )
    assert err(seeded, start.format(tariff="T-IMP-02")) == "tariff_wrong_site"
    assert err(seeded, start.format(tariff="T-IMP-03")) == "tariff_not_valid"
