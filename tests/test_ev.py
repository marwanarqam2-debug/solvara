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
    assert_cli_surface,
    entity_factory,
    err,
    err_status,
    ok,
    report_payload,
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


def test_v2g_happy_path_second_person_and_revenue(seeded: Runner) -> None:
    fleet_ready(seeded)
    dispatch = add_dispatch(seeded)
    assert dispatch["status"] == "scheduled"
    assert dispatch["committed_wh"] == 80_000
    assert dispatch["fulfilment_bp"] is None
    # Scheduler cannot dispatch their own commitment.
    assert err(seeded, "v2g dispatch VG-01 --at 2026-02-02T17:00:00Z") == ("segregation_of_duties")
    dispatched = ok(seeded, "v2g dispatch VG-01 --at 2026-02-02T17:00:00Z", actor="grid.lead")[
        "v2g_dispatch"
    ]
    assert dispatched["approved_by"] == "grid.lead"
    assert err(seeded, "v2g complete VG-01 --delivered-kwh 81", actor="grid.lead") == (
        "delivery_above_commitment"
    )
    done = ok(seeded, "v2g complete VG-01 --delivered-kwh 60", actor="grid.lead")["v2g_dispatch"]
    assert done["status"] == "completed"
    assert done["fulfilment_bp"] == 7_500
    assert done["revenue_milli_cents"] == 1_500_000
    assert done["revenue_usd"] == "15.00"
    vehicle = ok(seeded, "evvehicle show EV-01")["ev_vehicle"]
    assert vehicle["v2g_delivered_wh"] == 60_000
    assert vehicle["v2g_revenue_milli_cents"] == 1_500_000
    assert ok(seeded, "v2g list --vehicle EV-01 --charger CH-01 --site SITE-01")["count"] == 1
    assert ok(seeded, "v2g show VG-01")["v2g_dispatch"]["code"] == "VG-01"
    assert err(seeded, "v2g show VG-99") == "v2g_dispatch_not_found"
    assert err(seeded, "v2g cancel VG-01") == "bad_transition"


def test_v2g_add_guards(seeded: Runner) -> None:
    available_charger(seeded, **{"--bidirectional": ""})
    add_vehicle(seeded)
    assert (
        err(
            seeded,
            "v2g add VG-01 --vehicle EV-01 --charger CH-01"
            " --starts-at 2026-02-02T18:00:00Z --ends-at 2026-02-02T20:00:00Z"
            " --committed-kw 40 --price-usd-per-kwh 0.25",
        )
        == "charger_not_bidirectional"
    )
    available_charger(seeded, "CH-02")
    add_vehicle(seeded, "EV-02", **{"--v2g": "", "--max-discharge-kw": ""})
    assert (
        err(
            seeded,
            "v2g add VG-01 --vehicle EV-02 --charger CH-02"
            " --starts-at 2026-02-02T18:00:00Z --ends-at 2026-02-02T20:00:00Z"
            " --committed-kw 40 --price-usd-per-kwh 0.25",
        )
        == "vehicle_not_v2g"
    )
    # Commitment above the vehicle's 50 kW discharge ceiling.
    assert (
        err(
            seeded,
            "v2g add VG-01 --vehicle EV-01 --charger CH-02"
            " --starts-at 2026-02-02T18:00:00Z --ends-at 2026-02-02T20:00:00Z"
            " --committed-kw 60 --price-usd-per-kwh 0.25",
        )
        == "commitment_above_ceiling"
    )
    assert (
        err(
            seeded,
            "v2g add VG-01 --vehicle EV-01 --charger CH-02"
            " --starts-at 2026-02-02T20:00:00Z --ends-at 2026-02-02T18:00:00Z"
            " --committed-kw 40 --price-usd-per-kwh 0.25",
        )
        == "bad_period"
    )
    add_dispatch(seeded, **{"--charger": "CH-02"})
    # Overlapping live dispatch on the same vehicle.
    assert (
        err(
            seeded,
            "v2g add VG-02 --vehicle EV-01 --charger CH-02"
            " --starts-at 2026-02-02T19:00:00Z --ends-at 2026-02-02T21:00:00Z"
            " --committed-kw 10 --price-usd-per-kwh 0.25",
        )
        == "dispatch_overlap"
    )
    # A scheduled dispatch pins charger and vehicle.
    assert err(seeded, "evcharger status CH-02 maintenance") == "charger_busy"
    assert err(seeded, "evvehicle status EV-01 retired") == "vehicle_busy"
    assert ok(seeded, "v2g cancel VG-01")["v2g_dispatch"]["status"] == "cancelled"


def test_v2g_fail_and_dispatch_rechecks(seeded: Runner) -> None:
    fleet_ready(seeded)
    add_dispatch(seeded)
    # Faulting the charger after scheduling blocks dispatch.
    add_fault(seeded)
    assert err(seeded, "v2g dispatch VG-01", actor="grid.lead") == "charger_not_available"
    ok(seeded, "evcharger fault-status CF-01 resolved --on 2026-02-04")
    ok(seeded, "v2g dispatch VG-01", actor="grid.lead")
    failed = ok(seeded, "v2g fail VG-01", actor="grid.lead")["v2g_dispatch"]
    assert failed["status"] == "failed"
    assert failed["delivered_wh"] == 0
    assert err(seeded, "v2g fail VG-01") == "already_in_status"
    # Vehicle sent to maintenance cannot be dispatched either: schedule
    # first, then maintenance is blocked by the commitment, so use a
    # second vehicle scheduled while active and retired via cancel path
    # is impossible; instead verify add-time status guard.
    ok(seeded, "evvehicle status EV-01 maintenance")
    assert (
        err(
            seeded,
            "v2g add VG-02 --vehicle EV-01 --charger CH-01"
            " --starts-at 2026-02-03T18:00:00Z --ends-at 2026-02-03T20:00:00Z"
            " --committed-kw 10 --price-usd-per-kwh 0.25",
        )
        == "vehicle_not_active"
    )


def test_v2g_delivery_above_pack_capacity(seeded: Runner) -> None:
    available_charger(seeded)
    add_vehicle(seeded, **{"--battery-kwh": "10"})
    add_dispatch(seeded)
    ok(seeded, "v2g dispatch VG-01", actor="grid.lead")
    assert err(seeded, "v2g complete VG-01 --delivered-kwh 20", actor="grid.lead") == (
        "delivery_above_capacity"
    )


def test_charger_fault_blocks_and_restores(seeded: Runner) -> None:
    fleet_ready(seeded)
    fault = add_fault(seeded)
    assert fault["status"] == "open"
    assert fault["downtime_hours"] is None
    charger = ok(seeded, "evcharger show CH-01")["ev_charger"]
    assert charger["status"] == "faulted"
    assert charger["open_faults"] == 1
    # Faulted charger cannot start sessions.
    assert (
        err(
            seeded,
            "charge start CS-01 --charger CH-01 --vehicle EV-01"
            " --starts-at 2026-02-03T08:00:00Z --soc-start-percent 20"
            " --price-usd-per-kwh 0.30",
        )
        == "charger_not_available"
    )
    assert err(seeded, "evcharger status CH-01 available") == "open_fault_blocks"
    assert ok(seeded, "evcharger fault-status CF-01 in_repair")["charger_fault"]["status"] == (
        "in_repair"
    )
    assert (
        err(seeded, "evcharger fault-status CF-01 resolved --on 2026-02-01")
        == "resolved_before_reported"
    )
    resolved = ok(seeded, "evcharger fault-status CF-01 resolved --on 2026-02-05")["charger_fault"]
    assert resolved["downtime_milli_hours"] == 48_000
    assert resolved["downtime_hours"] == "48.000"
    assert ok(seeded, "evcharger show CH-01")["ev_charger"]["status"] == "available"
    assert ok(seeded, "evcharger fault-list --charger CH-01 --status resolved")["count"] == 1
    assert ok(seeded, "evcharger fault-show CF-01")["charger_fault"]["code"] == "CF-01"
    assert err(seeded, "evcharger fault-show CF-99") == "charger_fault_not_found"
    assert err(seeded, "evcharger fault-status CF-01 open") == "bad_transition"


def test_fault_second_open_keeps_charger_down(seeded: Runner) -> None:
    available_charger(seeded)
    add_fault(seeded)
    add_fault(seeded, "CF-02", **{"--severity": "minor", "--description": "DisplayDark"})
    ok(seeded, "evcharger fault-status CF-01 resolved --on 2026-02-04")
    assert ok(seeded, "evcharger show CH-01")["ev_charger"]["status"] == "faulted"
    ok(seeded, "evcharger fault-status CF-02 in_repair")
    ok(seeded, "evcharger fault-status CF-02 open")
    ok(seeded, "evcharger fault-status CF-02 resolved --on 2026-02-06")
    assert ok(seeded, "evcharger show CH-01")["ev_charger"]["status"] == "available"


def test_fault_guards(seeded: Runner) -> None:
    add_charger(seeded)
    assert (
        err(
            seeded,
            "evcharger fault-add CF-01 --charger CH-01 --reported-on 2025-12-01"
            " --severity minor --description EarlyFault",
        )
        == "fault_before_installation"
    )
    # Fault during commissioning faults the charger; resolving without
    # an installation date does not invent availability.
    add_charger(seeded, "CH-02", **{"--installed-on": ""})
    add_fault(seeded, "CF-02", **{"--charger": "CH-02", "--reported-on": "2026-02-01"})
    assert ok(seeded, "evcharger show CH-02")["ev_charger"]["status"] == "faulted"
    ok(seeded, "evcharger fault-status CF-02 resolved --on 2026-02-02")
    assert ok(seeded, "evcharger show CH-02")["ev_charger"]["status"] == "faulted"
    # Maintenance chargers stay in maintenance when a fault is reported.
    available_charger(seeded, "CH-03")
    ok(seeded, "evcharger status CH-03 maintenance")
    add_fault(seeded, "CF-03", **{"--charger": "CH-03"})
    assert ok(seeded, "evcharger show CH-03")["ev_charger"]["status"] == "maintenance"
    # Decommissioned chargers take no faults.
    ok(seeded, "evcharger fault-status CF-03 resolved --on 2026-02-04")
    ok(seeded, "evcharger status CH-03 available")
    ok(seeded, "evcharger status CH-03 decommissioned")
    assert (
        err(
            seeded,
            "evcharger fault-add CF-04 --charger CH-03 --reported-on 2026-02-05"
            " --severity minor --description LateFault",
        )
        == "charger_decommissioned"
    )


def test_depot_lifecycle_second_person(seeded: Runner) -> None:
    depot = add_depot(seeded)
    assert depot["status"] == "draft"
    assert depot["supply_wh"] == 1_000_000
    assert depot["residual_wh"] == 200_000
    assert depot["self_sufficiency_bp"] == 4_000
    assert depot["solar_share_of_fleet_bp"] == 5_000
    assert depot["net_grid_wh"] == 500_000
    assert err(seeded, "depot status DE-01 confirmed --on 2026-02-02") == ("segregation_of_duties")
    assert err(seeded, "depot status DE-01 confirmed --on 2026-01-31", actor="energy.lead") == (
        "confirmed_before_period"
    )
    confirmed = ok(seeded, "depot status DE-01 confirmed --on 2026-02-02", actor="energy.lead")[
        "depot_energy"
    ]
    assert confirmed["confirmed_by"] == "energy.lead"
    assert (
        ok(seeded, "depot status DE-01 locked", actor="energy.lead")["depot_energy"]["status"]
        == "locked"
    )
    assert err(seeded, "depot status DE-01 confirmed", actor="energy.lead") == "bad_transition"
    assert ok(seeded, "depot list --site SITE-01 --status locked")["count"] == 1
    assert ok(seeded, "depot show DE-01")["depot_energy"]["code"] == "DE-01"
    assert err(seeded, "depot show DE-99") == "depot_energy_not_found"


def test_depot_balance_and_uniqueness(seeded: Runner) -> None:
    add_depot(seeded)
    assert (
        err(
            seeded,
            "depot add DE-02 --site SITE-01 --period-on 2026-02-01 --solar-kwh 1"
            " --grid-import-kwh 1 --grid-export-kwh 0 --fleet-kwh 1",
        )
        == "depot_period_exists"
    )
    assert (
        err(
            seeded,
            "depot add DE-02 --site SITE-01 --period-on 2026-02-02 --solar-kwh 100"
            " --grid-import-kwh 100 --grid-export-kwh 0 --fleet-kwh 300",
        )
        == "depot_balance"
    )
    assert (
        err(
            seeded,
            "depot add DE-02 --site SITE-01 --period-on 2026-02-02 --solar-kwh 0"
            " --grid-import-kwh 0 --grid-export-kwh 0 --fleet-kwh 0",
        )
        == "depot_empty"
    )


def _report_scenario(run: Runner) -> None:
    fleet_ready(run)
    completed_session(run)
    start_session(
        run,
        "CS-02",
        **{"--starts-at": "2026-02-02T08:00:00Z", "--soc-start-percent": "80"},
    )
    ok(
        run,
        "charge interrupt CS-02 --ends-at 2026-02-02T08:30:00Z"
        " --delivered-kwh 6 --soc-end-percent 90",
    )
    start_session(
        run,
        "CS-03",
        **{"--starts-at": "2026-03-01T08:00:00Z", "--soc-start-percent": "50"},
    )
    ok(run, "charge cancel CS-03 --at 2026-03-01T08:05:00Z")
    start_session(
        run,
        "CS-04",
        **{"--starts-at": "2026-03-02T08:00:00Z", "--soc-start-percent": "50"},
    )


def test_charging_summary_and_ledger(seeded: Runner) -> None:
    _report_scenario(seeded)
    summary = report_payload(seeded, "charging_summary", "charge summary")
    assert summary["sessions"] == 2
    assert summary["energy_delivered_wh"] == 42_000
    assert summary["cost_cents"] == 1_260
    assert summary["active_sessions"] == 1
    assert summary["cancelled_sessions"] == 1
    assert summary["completed_sessions"] == 1
    assert summary["interrupted_sessions"] == 1
    assert summary["gross_cost_milli_cents"] == 1_260_000
    assert summary["export_credit_milli_cents"] == 0
    assert summary["mean_delivered_wh"] == 21_000
    assert summary["mean_soc_gain_bp"] == 3_500
    assert summary["vehicles"][0]["vehicle"] == "EV-01"
    assert summary["chargers"][0]["charger"] == "CH-01"
    assert [row["period"] for row in summary["periods"]] == ["2026-02"]
    february = report_payload(
        seeded,
        "charging_summary",
        "charge summary --site SITE-01 --charger CH-01 --vehicle EV-01"
        " --from 2026-02-01 --to 2026-02-28",
    )
    assert february["sessions"] == 2
    march = report_payload(seeded, "charging_summary", "charge summary --from 2026-03-01")
    assert march["sessions"] == 0
    assert march["mean_delivered_wh"] is None
    assert err(seeded, "charge summary --from 2026-03-02 --to 2026-03-01") == "bad_period"
    assert err(seeded, "charge summary --charger CH-99") == "ev_charger_not_found"
    assert err(seeded, "charge summary --vehicle EV-99") == "ev_vehicle_not_found"
    assert err(seeded, "charge summary --site SITE-99") == "site_not_found"
    ledger = report_payload(seeded, "session_ledger", "charge ledger --from 2026-02-01")
    assert ledger["count"] == 4
    assert [entry["code"] for entry in ledger["entries"]] == ["CS-01", "CS-02", "CS-03", "CS-04"]
    assert ledger["energy_delivered_wh"] == 42_000
    assert ledger["active_sessions"] == 1
    assert ledger["cancelled_sessions"] == 1


def test_v2g_report_fulfilment_and_failure_exit(seeded: Runner) -> None:
    fleet_ready(seeded)
    add_dispatch(seeded)
    ok(seeded, "v2g dispatch VG-01", actor="grid.lead")
    ok(seeded, "v2g complete VG-01 --delivered-kwh 60", actor="grid.lead")
    add_dispatch(
        seeded,
        "VG-02",
        **{
            "--starts-at": "2026-02-03T18:00:00Z",
            "--ends-at": "2026-02-03T20:00:00Z",
        },
    )
    report = report_payload(seeded, "v2g_report", "v2g report")
    assert report["committed_wh"] == 80_000
    assert report["delivered_wh"] == 60_000
    assert report["shortfall_wh"] == 20_000
    assert report["fulfilment_bp"] == 7_500
    assert report["revenue_cents"] == 1_500
    assert report["scheduled_dispatches"] == 1
    assert report["committed_live_wh"] == 80_000
    assert report["attention"] is False
    assert report["vehicles"][0]["vehicle"] == "EV-01"
    assert report["chargers"][0]["charger"] == "CH-01"
    ok(seeded, "v2g dispatch VG-02", actor="grid.lead")
    ok(seeded, "v2g fail VG-02", actor="grid.lead")
    failed = report_payload(seeded, "v2g_report", "v2g report --vehicle EV-01", expect=1)
    assert failed["failed_dispatches"] == 1
    assert failed["attention"] is True


def test_charger_utilisation_and_downtime(seeded: Runner) -> None:
    _report_scenario(seeded)
    add_fault(seeded, **{"--reported-on": "2026-02-01", "--severity": "major"})
    ok(seeded, "evcharger fault-status CF-01 resolved --on 2026-02-03")
    report = report_payload(
        seeded,
        "charger_utilisation",
        "evcharger utilisation --from 2026-02-01 --to 2026-02-02 --site SITE-01",
    )
    assert report["window_seconds"] == 172_800
    assert report["charger_count"] == 1
    row = report["chargers"][0]
    assert row["sessions"] == 2
    assert row["busy_seconds"] == 5_400
    assert row["utilisation_bp"] == 313
    assert row["energy_delivered_wh"] == 42_000
    # Resolved Feb 3, clipped to the Feb 1..2 window: two days down.
    assert row["downtime_seconds"] == 172_800
    assert row["availability_bp"] == 0
    assert err(seeded, "evcharger utilisation --from 2026-02-02 --to 2026-02-01") == "bad_period"


def test_depot_report_self_sufficiency(seeded: Runner) -> None:
    add_depot(seeded)
    ok(seeded, "depot status DE-01 confirmed --on 2026-02-02", actor="energy.lead")
    add_depot(
        seeded,
        "DE-02",
        **{
            "--period-on": "2026-02-02",
            "--solar-kwh": "600",
            "--grid-import-kwh": "400",
            "--grid-export-kwh": "0",
            "--fleet-kwh": "900",
        },
    )
    report = report_payload(seeded, "depot_report", "depot report --site SITE-01")
    # Only the confirmed day counts; the draft is reported separately.
    assert report["days"] == 1
    assert report["draft_days"] == 1
    assert report["self_sufficiency_bp"] == 4_000
    assert report["fleet_consumption_kwh"] == "800.000"
    assert report["sites"][0]["site"] == "SITE-01"
    assert report["periods"][0]["period"] == "2026-02"
    ok(seeded, "depot status DE-02 confirmed --on 2026-02-03", actor="energy.lead")
    both = report_payload(seeded, "depot_report", "depot report --from 2026-02-01 --to 2026-02-28")
    assert both["days"] == 2
    assert both["solar_self_consumed_wh"] == 1_000_000
    assert both["self_sufficiency_bp"] == 5_000
    empty = report_payload(seeded, "depot_report", "depot report --from 2027-01-01")
    assert empty["days"] == 0
    assert empty["self_sufficiency_bp"] is None


def test_fault_aging_old_critical_exits_one(seeded: Runner) -> None:
    available_charger(seeded)
    add_fault(seeded, **{"--reported-on": "2026-01-01"})
    add_fault(
        seeded,
        "CF-02",
        **{
            "--reported-on": "2026-02-20",
            "--severity": "minor",
            "--description": "DisplayDark",
        },
    )
    report = report_payload(
        seeded,
        "fault_aging",
        "evcharger fault-aging --as-of 2026-02-15 --max-age-days 30",
        expect=1,
    )
    assert report["open_count"] == 2
    assert report["critical_count"] == 1
    assert report["critical_old_count"] == 1
    assert report["oldest_age_days"] == 45
    assert report["attention"] is True
    assert report["faults"][0]["fault"] == "CF-01"
    fresh = report_payload(
        seeded,
        "fault_aging",
        "evcharger fault-aging --as-of 2026-01-20 --site SITE-01",
    )
    assert fresh["attention"] is False
    assert (
        err(seeded, "evcharger fault-aging --as-of 2026-02-15 --max-age-days -1")
        == "negative_value"
    )
    ok(seeded, "evcharger fault-status CF-01 resolved --on 2026-02-16")
    ok(seeded, "evcharger fault-status CF-02 resolved --on 2026-02-21")
    clear = report_payload(seeded, "fault_aging", "evcharger fault-aging --as-of 2026-03-01")
    assert clear["open_count"] == 0
    assert clear["oldest_age_days"] is None


def test_text_rendering_of_reports_and_lists(seeded: Runner) -> None:
    _report_scenario(seeded)
    add_depot(seeded)
    commands = [
        "evcharger list",
        "evvehicle list",
        "charge list",
        "charge summary",
        "charge ledger",
        "v2g report",
        "depot list",
        "depot report",
        "evcharger fault-aging --as-of 2026-02-15",
        "evcharger utilisation --from 2026-02-01 --to 2026-02-28",
        "evcharger fault-list",
        "v2g list",
    ]
    for text in commands:
        status, _payload, output = seeded(*text.split(), as_json=False)
        assert status == 0, text
        assert output.strip(), text


def test_ev_cli_surface() -> None:
    mutating = {
        "evcharger add",
        "evcharger status",
        "evcharger fault-add",
        "evcharger fault-status",
        "evvehicle add",
        "evvehicle status",
        "evvehicle odometer",
        "charge start",
        "charge complete",
        "charge interrupt",
        "charge cancel",
        "v2g add",
        "v2g dispatch",
        "v2g complete",
        "v2g fail",
        "v2g cancel",
        "depot add",
        "depot status",
    }
    reads = {
        "evcharger list",
        "evcharger show",
        "evcharger fault-list",
        "evcharger fault-show",
        "evcharger fault-aging",
        "evcharger utilisation",
        "evvehicle list",
        "evvehicle show",
        "charge list",
        "charge show",
        "charge summary",
        "charge ledger",
        "v2g list",
        "v2g show",
        "v2g report",
        "depot list",
        "depot show",
        "depot report",
    }
    assert_cli_surface(mutating, reads)
