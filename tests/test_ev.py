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
