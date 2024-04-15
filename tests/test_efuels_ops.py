"""Terminals, offtake contracts, shipments, safety and intensity."""

from __future__ import annotations

import json

from solvara.schema import SCHEMA_VERSION
from solvara.tables import TABLE_ORDER
from tests.conftest import (
    Runner,
    assert_cli_surface,
    ef_active_contract,
    ef_active_plant,
    ef_active_safety,
    ef_active_tank,
    ef_active_terminal,
    ef_add_contract,
    ef_add_intensity,
    ef_add_safety,
    ef_add_shipment,
    ef_fill_tank,
    ef_ready_plant,
    ef_verified_intensity,
    err,
    err_status,
    ok,
    report_payload,
)

_EF_TABLES = {
    "ef_plants",
    "ef_loops",
    "ef_catalysts",
    "ef_tanks",
    "ef_tank_moves",
    "ef_terminals",
    "ef_contracts",
    "ef_shipments",
    "ef_safety_cases",
    "ef_intensity_records",
}


def test_contract_overlap_and_take_or_pay(seeded: Runner) -> None:
    ef_active_plant(seeded)
    # Carbon cap may not be looser than the plant limit.
    assert (
        err_status(
            seeded,
            "efcontract add CON-09 --plant PLANT-01 --buyer OtherCo"
            " --starts-on 2026-01-01 --ends-on 2027-01-01"
            " --total-tonnes 1000 --price-usd-per-tonne 800"
            " --take-or-pay-percent 80 --max-carbon-g-per-mj 3.1",
        )[1]
        == "carbon_cap_over_plant_limit"
    )
    contract = ef_active_contract(seeded)
    assert contract["take_or_pay_min_tonnes"] == 80000
    assert contract["take_or_pay_shortfall_tonnes"] == 80000
    assert contract["contract_value_cents"] == 100000 * 80000
    assert contract["price_per_tonne_usd"] == "800.00"
    # Overlapping live contract for same plant and buyer refused.
    ef_add_contract(
        seeded,
        "CON-02",
        **{"--starts-on": "2026-06-01", "--ends-on": "2027-06-01"},
    )
    assert err(seeded, "efcontract status CON-02 active") == "contract_overlap"
    ok(seeded, "efcontract status CON-02 terminated")
    assert ok(seeded, "efcontract list --plant PLANT-01 --status active")["count"] == 1


def test_shipment_loading_gates_and_delivery(seeded: Runner) -> None:
    ef_ready_plant(seeded)
    shipment = ef_add_shipment(seeded)
    assert shipment["value_cents"] == 5000 * 80000
    assert shipment["loading_days"] == 1
    assert shipment["carbon_tenths_g_per_mj"] is None
    tank = ok(seeded, "eftank show TNK-01")["ef_tank"]
    assert tank["promised_tonnes"] == 5000 and tank["unpromised_tonnes"] == 2500
    # Over-promising the tank or the contract is refused at planning.
    assert (
        err(
            seeded,
            "efshipment add SHIP-02 --contract CON-01 --terminal TERM-01"
            " --tank TNK-01 --quantity-tonnes 2501 --carrier GasCarrier"
            " --on 2026-02-01",
        )
        == "shipment_over_available"
    )
    ok(seeded, "efshipment status SHIP-01 loading --on 2026-02-02")
    loaded = ok(seeded, "efshipment status SHIP-01 loaded --on 2026-02-03")["ef_shipment"]
    # January carbon snapshot: 100 t over 10,000 t ammonia = 0.5 g/MJ.
    assert loaded["carbon_tenths_g_per_mj"] == 5
    assert loaded["carbon_g_per_mj"] == "0.5"
    tank = ok(seeded, "eftank show TNK-01")["ef_tank"]
    assert tank["inventory_tonnes"] == 3000 and tank["drawn_tonnes"] == 5000
    ok(seeded, "efshipment status SHIP-01 in_transit --on 2026-02-04")
    assert (
        err_status(seeded, "efshipment status SHIP-01 delivered --on 2026-02-01")[1]
        == "delivered_before_loaded"
    )
    delivered = ok(seeded, "efshipment status SHIP-01 delivered --on 2026-02-20")["ef_shipment"]
    assert delivered["status"] == "delivered"
    contract = ok(seeded, "efcontract show CON-01")["ef_contract"]
    assert contract["delivered_tonnes"] == 5000
    assert contract["remaining_tonnes"] == 95000
    assert contract["delivered_value_cents"] == 5000 * 80000


def test_shipment_safety_and_carbon_gates(seeded: Runner) -> None:
    ef_active_plant(seeded)
    ef_active_tank(seeded)
    ef_fill_tank(seeded)
    ef_active_terminal(seeded)
    ef_active_contract(seeded)
    ef_add_shipment(seeded)
    # No safety case: loading refused.
    assert err(seeded, "efshipment status SHIP-01 loading --on 2026-02-02") == "safety_case_missing"
    ef_active_safety(seeded)
    ok(seeded, "efshipment status SHIP-01 loading --on 2026-02-02")
    # No verified intensity: the load cannot snapshot carbon.
    assert err(seeded, "efshipment status SHIP-01 loaded --on 2026-02-03") == "intensity_missing"
    # Verified intensity above the contract cap also refuses the load.
    ef_verified_intensity(seeded, **{"--co2-emitted-tonnes": "1000"})
    assert (
        err(seeded, "efshipment status SHIP-01 loaded --on 2026-02-03")
        == "carbon_over_contract_cap"
    )
    tank = ok(seeded, "eftank show TNK-01")["ef_tank"]
    assert tank["inventory_tonnes"] == 8000  # nothing drawn on refusal


def test_safety_case_lifecycle(seeded: Runner) -> None:
    ef_active_plant(seeded)
    case = ef_add_safety(seeded)
    assert case["expired_by_date"] is False
    assert err_status(seeded, "efsafety status SAFE-01 active")[1] == ("segregation_of_duties")
    assert (
        err(
            seeded,
            "efsafety add SAFE-02 --plant PLANT-01 --title Other"
            " --kind process_safety --issued-on 2026-01-01"
            " --expires-on 2030-01-01",
        )
        == "safety_case_duplicate"
    )
    active = ef_active_safety(seeded, "SAFE-03", **{"--kind": "storage"})
    assert active["approved_by"] == "qa.lead"
    assert (
        err(seeded, "efsafety status SAFE-03 expired --on 2026-06-01") == "safety_case_not_expired"
    )
    ok(seeded, "efsafety status SAFE-03 suspended")
    ok(seeded, "efsafety status SAFE-03 withdrawn")
    assert ok(seeded, "efsafety list --plant PLANT-01")["count"] == 2


def test_intensity_accounting(seeded: Runner) -> None:
    ef_active_plant(seeded)
    record = ef_add_intensity(seeded)
    assert record["specific_energy_kwh_per_tonne"] == 10000
    assert record["renewable_share_bp"] == 9000
    assert record["hydrogen_kg_per_tonne"] == 176
    assert record["carbon_tenths_g_per_mj"] == 5
    assert record["above_carbon_limit"] is False
    assert record["above_design_energy"] is False
    # One live record per plant-month; nameplate and mass balance hold.
    assert (
        err(
            seeded,
            "efintensity add INT-02 --plant PLANT-01 --period 2026-01"
            " --production-tonnes 10 --renewable-energy-mwh 100"
            " --grid-energy-mwh 0 --hydrogen-tonnes 2"
            " --co2-captured-tonnes 0 --co2-emitted-tonnes 0",
        )
        == "intensity_period_duplicate"
    )
    assert (
        err_status(
            seeded,
            "efintensity add INT-02 --plant PLANT-01 --period 2026-02"
            " --production-tonnes 20000 --renewable-energy-mwh 100"
            " --grid-energy-mwh 0 --hydrogen-tonnes 2"
            " --co2-captured-tonnes 0 --co2-emitted-tonnes 0",
        )[1]
        == "production_over_nameplate"
    )
    assert (
        err_status(
            seeded,
            "efintensity add INT-02 --plant PLANT-01 --period 2026-02"
            " --production-tonnes 100 --renewable-energy-mwh 100"
            " --grid-energy-mwh 0 --hydrogen-tonnes 101"
            " --co2-captured-tonnes 0 --co2-emitted-tonnes 0",
        )[1]
        == "hydrogen_over_production"
    )
    # Verification is second-person and only after the month closes.
    assert err_status(seeded, "efintensity status INT-01 verified")[1] == ("segregation_of_duties")
    assert (
        err_status(seeded, "efintensity status INT-01 verified --on 2026-01-15", actor="qa.lead")[1]
        == "verified_before_period_end"
    )
    verified = ok(seeded, "efintensity status INT-01 verified --on 2026-02-05", actor="qa.lead")[
        "ef_intensity_record"
    ]
    assert verified["verified_by"] == "qa.lead"
    plant = ok(seeded, "efplant show PLANT-01")["ef_plant"]
    assert plant["verified_production_tonnes"] == 10000


def test_reports_and_exit_codes(seeded: Runner) -> None:
    ef_ready_plant(seeded)
    ef_add_shipment(seeded)
    ok(seeded, "efshipment status SHIP-01 loading --on 2026-02-02")
    ok(seeded, "efshipment status SHIP-01 loaded --on 2026-02-03")
    report = report_payload(seeded, "ef_plant_report", "efplant report --as-of 2026-03-01")
    assert report["plant_count"] == 1 and report["has_plant_concern"] is False
    assert report["plants"][0]["latest_carbon_tenths_g_per_mj"] == 5
    intensity = report_payload(
        seeded, "ef_intensity_report", "efintensity report --as-of 2026-03-01"
    )
    assert intensity["verified_production_tonnes"] == 10000
    assert intensity["weighted_carbon_tenths_g_per_mj"] == 5
    assert intensity["renewable_share_bp"] == 9000
    # Contract ending inside the horizon with shortfall exits 1.
    status, payload, _ = seeded("efcontract", "report", "--as-of", "2026-12-15")
    assert status == 1
    contracts = payload["ef_contract_report"]  # type: ignore[index]
    assert contracts["shortfall_contracts"] == ["CON-01"]
    status, _, _ = seeded("efcontract", "report", "--as-of", "2026-03-01")
    assert status == 0
    # Safety case expiring inside the horizon exits 1.
    status, payload, _ = seeded(
        "efsafety", "report", "--as-of", "2030-12-15", "--within-days", "90"
    )
    assert status == 1
    safety = payload["ef_safety_report"]  # type: ignore[index]
    assert safety["expiring"] == ["SAFE-01"] and safety["expired"] == []
    status, payload, _ = seeded("efsafety", "report", "--as-of", "2031-02-01")
    assert status == 1
    assert payload["ef_safety_report"]["expired"] == ["SAFE-01"]  # type: ignore[index]


def test_cli_surface_schema_and_export(seeded: Runner, tmp_path) -> None:  # type: ignore[no-untyped-def]
    assert SCHEMA_VERSION == 48
    assert set(TABLE_ORDER) >= _EF_TABLES
    groups = (
        "efplant",
        "efloop",
        "efcatalyst",
        "eftank",
        "eftankmove",
        "efterminal",
        "efcontract",
        "efshipment",
        "efsafety",
        "efintensity",
    )
    mutating = {f"{group} {action}" for group in groups for action in ("add", "status")}
    reads = {f"{group} {action}" for group in groups for action in ("list", "show")} | {
        "efplant report",
        "efcontract report",
        "efsafety report",
        "efintensity report",
    }
    assert_cli_surface(mutating, reads)
    ef_ready_plant(seeded)
    ef_add_shipment(seeded)
    export_path = tmp_path / "export.json"
    status, _, _ = seeded("export", str(export_path))
    assert status == 0
    exported = json.loads(export_path.read_text())
    tables = exported["tables"]
    for table in _EF_TABLES:
        assert table in tables, table
    assert len(tables["ef_plants"]) == 1
    assert len(tables["ef_shipments"]) == 1
