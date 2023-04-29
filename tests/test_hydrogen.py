"""Green hydrogen: electrolysers, production, storage, offtake, quality."""

from __future__ import annotations

import json
from pathlib import Path

from solvara import schema
from solvara.tables import TABLE_ORDER
from tests.conftest import (
    Runner,
    add_second_site,
    assert_cli_surface,
    entity_factory,
    err,
    err_status,
    ok,
    report_payload,
)

add_electrolyser = entity_factory(
    ("electrolyser", "add"),
    {
        "--site": "SITE-01",
        "--technology": "pem",
        "--rated-mw": "10",
        "--stack-count": "4",
        "--efficiency-percent": "70",
        "--commissioned-on": "2026-01-01",
    },
    "electrolyser",
    "EL-01",
)

add_production = entity_factory(
    ("hydrogen", "production-add"),
    {
        "--electrolyser": "EL-01",
        "--period-on": "2026-02-01",
        "--operating-hours": "20",
        "--electricity-mwh": "190",
        "--hydrogen-kg": "4000",
        "--water-litres": "40000",
    },
    "hydrogen_production",
    "HP-01",
)

add_storage = entity_factory(
    ("h2storage", "add"),
    {
        "--site": "SITE-01",
        "--storage-type": "compressed",
        "--capacity-kg": "10000",
        "--pressure-bar": "350",
    },
    "hydrogen_storage",
    "ST-01",
)

add_movement = entity_factory(
    ("h2storage", "movement-add"),
    {
        "--storage": "ST-01",
        "--direction": "in",
        "--quantity-kg": "4000",
        "--movement-on": "2026-02-01",
    },
    "storage_movement",
    "MV-01",
)

add_contract = entity_factory(
    ("offtake", "contract-add"),
    {
        "--counterparty": "BuyerCo",
        "--site": "SITE-01",
        "--contracted-kg": "5000",
        "--price-usd-per-kg": "4.50",
        "--starts-on": "2026-02-01",
        "--ends-on": "2027-02-01",
        "--take-or-pay-percent": "80",
    },
    "offtake_contract",
    "OC-01",
)

add_delivery = entity_factory(
    ("offtake", "delivery-add"),
    {
        "--contract": "OC-01",
        "--storage": "ST-01",
        "--delivery-on": "2026-02-10",
        "--quantity-kg": "3000",
    },
    "offtake_delivery",
    "DL-01",
)

add_quality = entity_factory(
    ("h2quality", "add"),
    {
        "--storage": "ST-01",
        "--test-on": "2026-02-11",
        "--purity-percent": "99.97",
        "--result": "pass",
        "--tester": "lab.tech",
    },
    "quality_test",
    "QT-01",
)


_HYDROGEN_TABLES = {
    "electrolysers",
    "hydrogen_production",
    "hydrogen_storage",
    "offtake_contracts",
    "offtake_deliveries",
    "quality_tests",
    "storage_movements",
}


def full_hydrogen_fixture(run: Runner) -> None:
    """Operational unit, confirmed production, stock, contract, delivery, test."""
    operational(run)
    confirmed_production(run)
    stocked_storage(run)
    active_contract(run)
    add_delivery(run)
    add_quality(run)


def operational(run: Runner, code: str = "EL-01", **over: str) -> dict:  # type: ignore[type-arg]
    unit = add_electrolyser(run, code, **over)
    ok(run, f"electrolyser status {code} operational")
    return unit


def confirmed_production(run: Runner, code: str = "HP-01", **over: str) -> dict:  # type: ignore[type-arg]
    record = add_production(run, code, **over)
    ok(run, f"hydrogen production-status {code} confirmed", actor="verifier")
    return record


def stocked_storage(run: Runner, quantity: str = "4000") -> None:
    add_storage(run)
    add_movement(run, **{"--quantity-kg": quantity})


def active_contract(run: Runner, code: str = "OC-01", **over: str) -> dict:  # type: ignore[type-arg]
    contract = add_contract(run, code, **over)
    ok(run, f"offtake contract-status {code} active")
    return contract


def show(run: Runner, text: str, key: str) -> dict:  # type: ignore[type-arg]
    return ok(run, text)[key]


# -- electrolysers ----------------------------------------------------


def test_electrolyser_lifecycle_and_totals(seeded: Runner) -> None:
    unit = add_electrolyser(seeded)
    assert unit["status"] == "commissioning"
    assert unit["rated_capacity_kw"] == 10_000
    assert unit["rated_capacity_mw"] == "10.000"
    assert unit["capacity_per_stack_kw"] == 2500
    # LHV 33.33 kWh/kg at 70% efficiency.
    assert unit["expected_specific_milli_kwh_per_kg"] == 47_614
    assert unit["lifetime_specific_milli_kwh_per_kg"] is None
    assert err(seeded, "electrolyser status EL-01 maintenance") == "bad_transition"
    assert err(seeded, "electrolyser status EL-01 commissioning") == "already_in_status"
    ok(seeded, "electrolyser status EL-01 operational")
    confirmed_production(seeded)
    shown = show(seeded, "electrolyser show EL-01", "electrolyser")
    assert shown["confirmed_hydrogen_kg_milli"] == 4_000_000
    assert shown["lifetime_specific_milli_kwh_per_kg"] == 47_500
    assert shown["production_records"] == 1 and shown["draft_records"] == 0
    ok(seeded, "electrolyser status EL-01 maintenance")
    ok(seeded, "electrolyser status EL-01 operational")
    listed = ok(seeded, "electrolyser list --site SITE-01 --technology pem")
    assert listed["count"] == 1
    assert ok(seeded, "electrolyser list --technology soec")["count"] == 0
    assert err_status(seeded, "electrolyser show EL-99")[0] == 1


def test_electrolyser_validation_rules(seeded: Runner) -> None:
    base = (
        "electrolyser add {code} --site {site} --technology pem"
        " --rated-mw {mw} --stack-count {stacks} --efficiency-percent {eff}"
    )
    fields = {"code": "EL-02", "site": "SITE-01", "mw": "5", "stacks": "2", "eff": "65"}
    assert err(seeded, base.format(**{**fields, "eff": "20"})) == "efficiency_out_of_range"
    assert err(seeded, base.format(**{**fields, "eff": "99"})) == "efficiency_out_of_range"
    assert err(seeded, base.format(**{**fields, "stacks": "0"})) == "non_positive_value"
    assert err(seeded, base.format(**{**fields, "mw": "0"})) == "non_positive_value"
    assert err_status(seeded, base.format(**{**fields, "site": "SITE-99"}))[0] == 1
    add_electrolyser(seeded)
    assert err(seeded, base.format(**{**fields, "code": "EL-01"})) == "duplicate_code"
    # No commissioning date: cannot enter operation.
    add_electrolyser(seeded, "EL-03", **{"--commissioned-on": ""})
    assert err(seeded, "electrolyser status EL-03 operational") == "commissioning_date_required"
    ok(seeded, "electrolyser status EL-03 decommissioned")
    assert err(seeded, "electrolyser status EL-03 operational") == "bad_transition"


def test_decommission_refused_with_draft_production(seeded: Runner) -> None:
    operational(seeded)
    add_production(seeded)
    assert err(seeded, "electrolyser status EL-01 decommissioned") == "draft_production_open"
    ok(seeded, "hydrogen production-status HP-01 confirmed", actor="verifier")
    ok(seeded, "electrolyser status EL-01 decommissioned")


# -- production --------------------------------------------------------


def test_production_derived_figures_and_second_person_confirm(seeded: Runner) -> None:
    operational(seeded)
    record = add_production(seeded)
    assert record["status"] == "draft"
    assert record["specific_milli_kwh_per_kg"] == 47_500
    assert record["specific_kwh_per_kg"] == "47.500"
    assert record["deviation_bp"] == -24
    assert record["water_litres_per_kg_milli"] == 10_000
    assert record["capacity_factor_bp"] == 9500
    assert err(seeded, "hydrogen production-status HP-01 locked") == "bad_transition"
    assert err(seeded, "hydrogen production-status HP-01 confirmed") == "segregation_of_duties"
    assert (
        err(
            seeded,
            "hydrogen production-status HP-01 confirmed --on 2026-01-15",
            actor="verifier",
        )
        == "confirmed_before_period"
    )
    confirmed = ok(
        seeded,
        "hydrogen production-status HP-01 confirmed --on 2026-02-02",
        actor="verifier",
    )["hydrogen_production"]
    assert confirmed["confirmed_by"] == "verifier"
    assert confirmed["confirmed_on"] == "2026-02-02"
    locked = ok(seeded, "hydrogen production-status HP-01 locked")["hydrogen_production"]
    assert locked["status"] == "locked"
    assert err(seeded, "hydrogen production-status HP-01 confirmed") == "bad_transition"
    listed = ok(seeded, "hydrogen production-list --electrolyser EL-01 --status locked")
    assert listed["count"] == 1
    assert ok(seeded, "hydrogen production-list --period-on 2026-02-01")["count"] == 1
    assert ok(seeded, "hydrogen production-list --period-on 2026-02-02")["count"] == 0


def test_production_validation_rules(seeded: Runner) -> None:
    add_electrolyser(seeded)  # still commissioning
    assert err(seeded, _production_cmd()) == "electrolyser_not_operational"
    ok(seeded, "electrolyser status EL-01 operational")
    assert err(seeded, _production_cmd(period="2025-12-31")) == ("production_before_commissioning")
    assert err(seeded, _production_cmd(hours="25")) == "operating_hours_out_of_range"
    assert err(seeded, _production_cmd(hours="0")) == "operating_hours_out_of_range"
    # 100 MWh for 4000 kg = 25 kWh/kg, below the LHV floor.
    assert err(seeded, _production_cmd(mwh="100")) == "specific_consumption_out_of_band"
    # 200 MWh in 20 h at 10 MW is exactly capacity; 4000 kg is fine,
    # but 1000 kg makes 200 kWh/kg.
    assert err(seeded, _production_cmd(mwh="200", kg="1000", water="10000")) == (
        "specific_consumption_out_of_band"
    )
    # Above rated capacity over the hours run.
    assert err(seeded, _production_cmd(mwh="201")) == "electricity_above_capacity"
    assert err(seeded, _production_cmd(water="20000")) == "water_below_stoichiometric"
    assert err(seeded, _production_cmd(kg="0")) == "non_positive_value"
    add_production(seeded)
    assert err(seeded, _production_cmd(code="HP-02")) == "production_period_exists"
    assert err(seeded, _production_cmd(code="HP-01", period="2026-02-02")) == ("duplicate_code")


def _production_cmd(
    code: str = "HP-01",
    period: str = "2026-02-01",
    hours: str = "20",
    mwh: str = "190",
    kg: str = "4000",
    water: str = "40000",
) -> str:
    return (
        f"hydrogen production-add {code} --electrolyser EL-01"
        f" --period-on {period} --operating-hours {hours}"
        f" --electricity-mwh {mwh} --hydrogen-kg {kg} --water-litres {water}"
    )


# -- storage -----------------------------------------------------------


def test_storage_movements_and_inventory_guards(seeded: Runner) -> None:
    vessel = add_storage(seeded)
    assert vessel["inventory_kg_milli"] == 0 and vessel["fill_bp"] == 0
    movement = add_movement(seeded)
    assert movement["direction"] == "in" and movement["status"] == "recorded"
    shown = show(seeded, "h2storage show ST-01", "hydrogen_storage")
    assert shown["inventory_kg"] == "4000.000"
    assert shown["headroom_kg_milli"] == 6_000_000
    assert shown["fill_bp"] == 4000
    assert shown["last_in_on"] == "2026-02-01"
    # Overfill and overdraw are refused atomically.
    assert err(seeded, _movement_cmd("MV-02", "in", "6001")) == ("storage_capacity_exceeded")
    assert err(seeded, _movement_cmd("MV-02", "out", "4001")) == "insufficient_inventory"
    add_movement(seeded, "MV-02", **{"--direction": "out", "--quantity-kg": "1500"})
    shown = show(seeded, "h2storage show ST-01", "hydrogen_storage")
    assert shown["inventory_kg_milli"] == 2_500_000
    assert shown["moved_in_kg_milli"] == 4_000_000
    assert shown["moved_out_kg_milli"] == 1_500_000
    listed = ok(seeded, "h2storage movement-list --storage ST-01 --direction out")
    assert listed["count"] == 1
    assert ok(seeded, "h2storage list --storage-type liquid")["count"] == 0


def _movement_cmd(code: str, direction: str, quantity: str) -> str:
    return (
        f"h2storage movement-add {code} --storage ST-01"
        f" --direction {direction} --quantity-kg {quantity}"
        " --movement-on 2026-02-05"
    )


def test_storage_lifecycle_and_movement_cancel(seeded: Runner) -> None:
    stocked_storage(seeded)
    assert err(seeded, "h2storage status ST-01 out_of_service") == "storage_not_empty"
    ok(seeded, "h2storage status ST-01 inspection")
    assert err(seeded, _movement_cmd("MV-02", "out", "100")) == "storage_not_in_service"
    # Cancellation still reverses the ledger during inspection, but
    # only by a second person and not before the movement date.
    assert err(seeded, "h2storage movement-cancel MV-01") == "segregation_of_duties"
    assert (
        err(seeded, "h2storage movement-cancel MV-01 --on 2026-01-01", actor="checker")
        == "cancelled_before_movement"
    )
    cancelled = ok(seeded, "h2storage movement-cancel MV-01 --on 2026-02-03", actor="checker")[
        "storage_movement"
    ]
    assert cancelled["status"] == "cancelled" and cancelled["cancelled_by"] == "checker"
    shown = show(seeded, "h2storage show ST-01", "hydrogen_storage")
    assert shown["inventory_kg_milli"] == 0
    assert err(seeded, "h2storage movement-cancel MV-01", actor="checker") == "already_in_status"
    ok(seeded, "h2storage status ST-01 out_of_service")
    assert err(seeded, "h2storage status ST-01 in_service") == "bad_transition"
    ok(seeded, "h2storage status ST-01 inspection")
    ok(seeded, "h2storage status ST-01 in_service")


def test_movement_cancel_reversal_guards(seeded: Runner) -> None:
    stocked_storage(seeded, quantity="9000")
    add_movement(seeded, "MV-02", **{"--direction": "out", "--quantity-kg": "8000"})
    # Cancelling the inbound 9000 would overdraw the remaining 1000.
    assert (
        err(seeded, "h2storage movement-cancel MV-01", actor="checker") == "insufficient_inventory"
    )
    add_movement(seeded, "MV-03", **{"--quantity-kg": "8000"})
    # Now full-ish (9000); cancelling the outbound would overfill.
    assert (
        err(seeded, "h2storage movement-cancel MV-02", actor="checker")
        == "storage_capacity_exceeded"
    )


def test_storage_validation_rules(seeded: Runner) -> None:
    base = (
        "h2storage add {code} --site SITE-01 --storage-type compressed"
        " --capacity-kg {capacity} --pressure-bar {pressure}"
    )
    assert err(seeded, base.format(code="ST-02", capacity="0", pressure="350")) == (
        "non_positive_value"
    )
    assert err(seeded, base.format(code="ST-02", capacity="100", pressure="0")) == (
        "non_positive_value"
    )
    add_storage(seeded)
    assert err(seeded, base.format(code="ST-01", capacity="100", pressure="10")) == (
        "duplicate_code"
    )
    assert err(seeded, _movement_cmd("MV-01", "in", "0")) == "non_positive_value"


# -- offtake -----------------------------------------------------------


def test_contract_lifecycle_and_overlap_guard(seeded: Runner) -> None:
    contract = add_contract(seeded)
    assert contract["status"] == "draft"
    assert contract["take_or_pay_minimum_kg_milli"] == 4_000_000
    assert contract["monthly_value_cents"] == 2_250_000
    assert contract["price_usd_per_kg"] == "4.5"
    assert err(seeded, "offtake contract-status OC-01 suspended") == "bad_transition"
    ok(seeded, "offtake contract-status OC-01 active")
    # Same counterparty/site overlapping term cannot also activate.
    add_contract(seeded, "OC-02", **{"--starts-on": "2026-06-01"})
    assert err(seeded, "offtake contract-status OC-02 active") == "contract_overlap"
    # A different counterparty may overlap freely.
    add_contract(seeded, "OC-03", **{"--counterparty": "OtherCo"})
    ok(seeded, "offtake contract-status OC-03 active")
    ok(seeded, "offtake contract-status OC-01 suspended")
    ok(seeded, "offtake contract-status OC-01 active")
    # Cannot expire before the term ends (ends 2027-02-01).
    assert err(seeded, "offtake contract-status OC-01 expired") == "not_ended"
    listed = ok(seeded, "offtake contract-list --status active --counterparty BuyerCo")
    assert listed["count"] == 1


def test_contract_validation_rules(seeded: Runner) -> None:
    base = (
        "offtake contract-add {code} --counterparty BuyerCo --site SITE-01"
        " --contracted-kg {kg} --price-usd-per-kg {price}"
        " --starts-on {starts} --ends-on {ends} --take-or-pay-percent {top}"
    )
    fields = {
        "code": "OC-02",
        "kg": "5000",
        "price": "4.50",
        "starts": "2026-02-01",
        "ends": "2027-02-01",
        "top": "80",
    }
    assert err(seeded, base.format(**{**fields, "ends": "2026-02-01"})) == "bad_period"
    assert err(seeded, base.format(**{**fields, "top": "101"})) == "percent_out_of_range"
    assert err(seeded, base.format(**{**fields, "kg": "0"})) == "non_positive_value"
    assert err(seeded, base.format(**{**fields, "price": "0"})) == "non_positive_value"


def test_delivery_lifecycle_draws_and_invoices(seeded: Runner) -> None:
    stocked_storage(seeded)
    add_contract(seeded)
    # Draft contract takes no deliveries.
    assert err(seeded, _delivery_cmd()) == "contract_not_active"
    ok(seeded, "offtake contract-status OC-01 active")
    assert err(seeded, _delivery_cmd(on="2026-01-15")) == "delivery_outside_term"
    assert err(seeded, _delivery_cmd(on="2027-02-01")) == "delivery_outside_term"
    delivery = add_delivery(seeded)
    assert delivery["status"] == "scheduled"
    assert delivery["amount_cents"] == 1_350_000
    assert delivery["invoiced_cents"] is None
    assert err(seeded, "offtake delivery-invoice DL-01") == "bad_transition"
    # Termination refused while a delivery is scheduled.
    assert err(seeded, "offtake contract-status OC-01 terminated") == ("scheduled_delivery_open")
    delivered = ok(seeded, "offtake delivery-deliver DL-01")["offtake_delivery"]
    assert delivered["delivered_by"] == "ops.lead"
    shown = show(seeded, "h2storage show ST-01", "hydrogen_storage")
    assert shown["inventory_kg_milli"] == 1_000_000
    invoiced = ok(seeded, "offtake delivery-invoice DL-01")["offtake_delivery"]
    assert invoiced["invoiced_cents"] == 1_350_000
    assert invoiced["invoiced_usd"] == "13500.00"
    assert err(seeded, "offtake delivery-cancel DL-01") == "bad_transition"
    contract = show(seeded, "offtake contract-show OC-01", "offtake_contract")
    assert contract["delivered_kg_milli"] == 3_000_000
    assert contract["invoiced_cents"] == 1_350_000
    listed = ok(seeded, "offtake delivery-list --contract OC-01 --status invoiced")
    assert listed["count"] == 1


def _delivery_cmd(code: str = "DL-01", on: str = "2026-02-10", kg: str = "3000") -> str:
    return (
        f"offtake delivery-add {code} --contract OC-01 --storage ST-01"
        f" --delivery-on {on} --quantity-kg {kg}"
    )


def test_delivery_guards_and_cancel_paths(seeded: Runner) -> None:
    add_second_site(seeded)
    stocked_storage(seeded, quantity="1000")
    active_contract(seeded)
    # Storage at another site cannot serve the contract.
    add_storage(seeded, "ST-02", **{"--site": "SITE-02"})
    assert (
        err(
            seeded,
            "offtake delivery-add DL-09 --contract OC-01 --storage ST-02"
            " --delivery-on 2026-02-10 --quantity-kg 100",
        )
        == "storage_site_mismatch"
    )
    add_delivery(seeded)  # 3000 kg scheduled against 1000 kg stock
    assert err(seeded, "offtake delivery-deliver DL-01") == "insufficient_inventory"
    cancelled = ok(seeded, "offtake delivery-cancel DL-01")["offtake_delivery"]
    assert cancelled["status"] == "cancelled"
    # Delivered cancellation is second-person and returns stock.
    add_delivery(seeded, "DL-02", **{"--quantity-kg": "1000"})
    ok(seeded, "offtake delivery-deliver DL-02")
    assert show(seeded, "h2storage show ST-01", "hydrogen_storage")["inventory_kg_milli"] == 0
    assert err(seeded, "offtake delivery-cancel DL-02") == "segregation_of_duties"
    ok(seeded, "offtake delivery-cancel DL-02", actor="checker")
    assert (
        show(seeded, "h2storage show ST-01", "hydrogen_storage")["inventory_kg_milli"] == 1_000_000
    )


def test_delivery_from_suspended_contract_and_storage_state(seeded: Runner) -> None:
    stocked_storage(seeded)
    active_contract(seeded)
    add_delivery(seeded)
    ok(seeded, "h2storage status ST-01 inspection")
    assert err(seeded, "offtake delivery-deliver DL-01") == "storage_not_in_service"
    ok(seeded, "h2storage status ST-01 in_service")
    ok(seeded, "offtake contract-status OC-01 suspended")
    # Already-scheduled deliveries may still be delivered.
    ok(seeded, "offtake delivery-deliver DL-01")
    # But no new deliveries while suspended.
    assert err(seeded, _delivery_cmd(code="DL-02")) == "contract_not_active"


def test_take_or_pay_fulfilment_math(seeded: Runner) -> None:
    stocked_storage(seeded, quantity="9000")
    active_contract(seeded)
    add_delivery(seeded)  # 3000 kg in February
    ok(seeded, "offtake delivery-deliver DL-01")
    add_delivery(seeded, "DL-02", **{"--delivery-on": "2026-02-20"})
    # Scheduled February quantity does not count toward fulfilment.
    report = report_payload(
        seeded,
        "offtake_fulfilment",
        "offtake fulfilment --contract OC-01 --period 2026-02",
        expect=1,
    )
    assert report["contracted_kg_milli"] == 5_000_000
    assert report["take_or_pay_minimum_kg_milli"] == 4_000_000
    assert report["delivered_kg_milli"] == 3_000_000
    assert report["shortfall_kg_milli"] == 1_000_000
    assert report["shortfall_liability_cents"] == 450_000
    assert report["shortfall_liability_usd"] == "4500.00"
    assert report["fulfilment_bp"] == 6000
    assert report["scheduled_kg_milli"] == 3_000_000
    # Delivering the second load clears the floor and over-delivers.
    ok(seeded, "offtake delivery-deliver DL-02")
    report = report_payload(
        seeded,
        "offtake_fulfilment",
        "offtake fulfilment --contract OC-01 --period 2026-02",
    )
    assert report["delivered_kg_milli"] == 6_000_000
    assert report["shortfall_kg_milli"] == 0 and report["shortfall"] is False
    assert report["over_delivered_kg_milli"] == 1_000_000
    # An untouched month is a full take-or-pay shortfall.
    report = report_payload(
        seeded,
        "offtake_fulfilment",
        "offtake fulfilment --contract OC-01 --period 2026-03",
        expect=1,
    )
    assert report["shortfall_kg_milli"] == 4_000_000
    assert report["shortfall_liability_cents"] == 1_800_000
    assert err(seeded, "offtake fulfilment --contract OC-01 --period 2026-13") == ("bad_month")
    assert err_status(seeded, "offtake fulfilment --contract OC-99 --period 2026-02")[0] == 1


# -- quality -----------------------------------------------------------


def test_quality_grades_and_source_rules(seeded: Runner) -> None:
    stocked_storage(seeded)
    test = add_quality(seeded)
    assert test["fuel_cell_grade"] is True and test["grade"] == "fuel_cell"
    assert test["source_kind"] == "storage" and test["site"] == "SITE-01"
    industrial = add_quality(seeded, "QT-02", **{"--purity-percent": "99.5"})
    assert industrial["grade"] == "industrial"
    assert industrial["fuel_cell_grade"] is False
    failed = add_quality(
        seeded,
        "QT-03",
        **{"--purity-percent": "98.5", "--result": "fail", "--contaminants": "oxygen"},
    )
    assert failed["grade"] == "substandard" and failed["result"] == "fail"
    # A pass below 99.0% is inconsistent.
    assert (
        err(
            seeded,
            "h2quality add QT-04 --storage ST-01 --test-on 2026-02-12"
            " --purity-percent 98.9 --result pass --tester lab.tech",
        )
        == "purity_below_pass_floor"
    )
    # Exactly one source.
    assert (
        err(
            seeded,
            "h2quality add QT-04 --test-on 2026-02-12"
            " --purity-percent 99.9 --result pass --tester lab.tech",
        )
        == "quality_source_required"
    )
    listed = ok(seeded, "h2quality list --storage ST-01 --result fail")
    assert listed["count"] == 1
    assert show(seeded, "h2quality show QT-01", "quality_test")["purity_bp"] == 9997


def test_quality_on_production_and_empty_storage(seeded: Runner) -> None:
    operational(seeded)
    add_production(seeded)
    add_storage(seeded)  # empty
    assert (
        err(
            seeded,
            "h2quality add QT-01 --storage ST-01 --test-on 2026-02-11"
            " --purity-percent 99.97 --result pass --tester lab.tech",
        )
        == "storage_empty"
    )
    assert (
        err(
            seeded,
            "h2quality add QT-01 --production HP-01 --test-on 2026-01-31"
            " --purity-percent 99.97 --result pass --tester lab.tech",
        )
        == "test_before_production"
    )
    test = ok(
        seeded,
        "h2quality add QT-01 --production HP-01 --test-on 2026-02-01"
        " --purity-percent 99.95 --result pass --tester lab.tech",
    )["quality_test"]
    assert test["source_kind"] == "production" and test["production"] == "HP-01"
    assert (
        err(
            seeded,
            "h2quality add QT-02 --production HP-01 --storage ST-01"
            " --test-on 2026-02-02 --purity-percent 99.95"
            " --result pass --tester lab.tech",
        )
        == "quality_source_required"
    )


def test_quality_summary_latest_failure_exit(seeded: Runner) -> None:
    stocked_storage(seeded)
    add_quality(seeded)
    summary = report_payload(seeded, "quality_summary", "h2quality summary")
    assert summary["test_count"] == 1 and summary["pass_bp"] == 10_000
    assert summary["fuel_cell_count"] == 1 and summary["failed"] is False
    add_quality(
        seeded,
        "QT-02",
        **{"--test-on": "2026-03-01", "--purity-percent": "98.0", "--result": "fail"},
    )
    summary = report_payload(seeded, "quality_summary", "h2quality summary", expect=1)
    assert summary["failed"] is True and summary["fail_count"] == 1
    assert summary["latest"][0]["result"] == "fail"
    add_quality(seeded, "QT-03", **{"--test-on": "2026-03-05"})
    summary = report_payload(seeded, "quality_summary", "h2quality summary")
    assert summary["failed"] is False and summary["test_count"] == 3


# -- reports -----------------------------------------------------------


def test_hydrogen_summary_trend_and_inventory(seeded: Runner) -> None:
    operational(seeded)
    confirmed_production(seeded)
    # February draft is counted separately, never in totals.
    add_production(seeded, "HP-02", **{"--period-on": "2026-02-02"})
    confirmed_production(
        seeded,
        "HP-03",
        **{
            "--period-on": "2026-03-01",
            "--electricity-mwh": "95",
            "--hydrogen-kg": "2000",
            "--water-litres": "20000",
            "--operating-hours": "10",
        },
    )
    stocked_storage(seeded)
    summary = report_payload(seeded, "hydrogen_summary", "hydrogen summary")
    assert summary["records"] == 2
    assert summary["hydrogen_kg_milli"] == 6_000_000
    assert summary["electricity_kwh"] == 285_000
    assert summary["specific_milli_kwh_per_kg"] == 47_500
    assert summary["draft_records"] == 1
    assert summary["draft_hydrogen_kg_milli"] == 4_000_000
    assert [row["period"] for row in summary["trend"]] == ["2026-02", "2026-03"]
    assert summary["trend"][1]["hydrogen_kg_milli"] == 2_000_000
    assert summary["electrolysers"][0]["electrolyser"] == "EL-01"
    assert summary["sites"][0]["inventory_kg_milli"] == 4_000_000
    assert summary["sites"][0]["fill_bp"] == 4000
    filtered = report_payload(seeded, "hydrogen_summary", "hydrogen summary --electrolyser EL-01")
    assert filtered["records"] == 2
    assert err_status(seeded, "hydrogen summary --site SITE-99")[0] == 1
    status, _payload, text = seeded("hydrogen", "summary", as_json=False)
    assert status == 0 and "produced 6000.000 kg" in text


def test_efficiency_outlier_report(seeded: Runner) -> None:
    operational(seeded)
    confirmed_production(seeded)  # 47.5 kWh/kg, on nameplate
    # Degraded day: 190 MWh for 3200 kg = 59.375 kWh/kg (+24.7%).
    add_production(
        seeded,
        "HP-02",
        **{"--period-on": "2026-02-02", "--hydrogen-kg": "3200", "--water-litres": "32000"},
    )
    # Suspiciously good day: 38 kWh/kg (-20.2%).
    add_production(
        seeded,
        "HP-03",
        **{"--period-on": "2026-02-03", "--electricity-mwh": "152"},
    )
    report = report_payload(seeded, "hydrogen_outliers", "hydrogen outliers", expect=1)
    assert report["examined"] == 3 and report["outlier_count"] == 2
    assert report["above_count"] == 1 and report["below_count"] == 1
    by_code = {row["production"]: row for row in report["outliers"]}
    assert by_code["HP-02"]["direction"] == "above"
    assert by_code["HP-02"]["specific_milli_kwh_per_kg"] == 59_375
    assert by_code["HP-03"]["direction"] == "below"
    # A wider threshold clears both.
    report = report_payload(seeded, "hydrogen_outliers", "hydrogen outliers --threshold-percent 30")
    assert report["outlier_count"] == 0 and report["outliers_found"] is False
    assert err(seeded, "hydrogen outliers --threshold-percent 0") == "bad_threshold"


def test_inventory_report_headroom_age_and_flags(seeded: Runner) -> None:
    stocked_storage(seeded, quantity="9600")  # 96% full, in on 2026-02-01
    add_storage(seeded, "ST-02", **{"--storage-type": "liquid"})
    report = report_payload(
        seeded,
        "hydrogen_inventory",
        "h2storage inventory --as-of 2026-06-01",
        expect=1,
    )
    assert report["storage_count"] == 2
    assert report["inventory_kg_milli"] == 9_600_000
    assert report["nearly_full_count"] == 1
    assert report["stale_count"] == 1  # 120 days > 90
    vessel = report["vessels"][0]
    assert vessel["storage"] == "ST-01" and vessel["stock_age_days"] == 120
    assert vessel["headroom_kg_milli"] == 400_000
    assert report["vessels"][1]["stock_age_days"] is None
    fresh = report_payload(
        seeded,
        "hydrogen_inventory",
        "h2storage inventory --as-of 2026-02-15 --stale-days 30",
        expect=1,
    )
    assert fresh["stale_count"] == 0 and fresh["nearly_full_count"] == 1
    assert err(seeded, "h2storage inventory --as-of 2026-02-15 --stale-days -1") == (
        "negative_value"
    )


def test_delivery_ledger_export(seeded: Runner) -> None:
    stocked_storage(seeded, quantity="9000")
    active_contract(seeded)
    add_delivery(seeded)
    ok(seeded, "offtake delivery-deliver DL-01")
    ok(seeded, "offtake delivery-invoice DL-01")
    add_delivery(seeded, "DL-02", **{"--delivery-on": "2026-03-10", "--quantity-kg": "1000"})
    add_delivery(seeded, "DL-03", **{"--delivery-on": "2026-03-15", "--quantity-kg": "500"})
    ok(seeded, "offtake delivery-cancel DL-03")
    ledger = report_payload(seeded, "offtake_ledger", "offtake ledger")
    assert ledger["count"] == 3
    assert [entry["code"] for entry in ledger["entries"]] == ["DL-01", "DL-02", "DL-03"]
    assert ledger["delivered_kg_milli"] == 3_000_000
    assert ledger["scheduled_kg_milli"] == 1_000_000
    assert ledger["cancelled_kg_milli"] == 500_000
    assert ledger["invoiced_cents"] == 1_350_000
    window = report_payload(
        seeded, "offtake_ledger", "offtake ledger --from 2026-03-01 --to 2026-03-31"
    )
    assert [entry["code"] for entry in window["entries"]] == ["DL-02", "DL-03"]
    assert err(seeded, "offtake ledger --from 2026-04-01 --to 2026-03-01") == ("bad_period")
    status, _payload, text = seeded("offtake", "ledger", as_json=False)
    assert status == 0 and "3 deliveries" in text


def test_empty_hydrogen_reports(seeded: Runner) -> None:
    summary = report_payload(seeded, "hydrogen_summary", "hydrogen summary")
    assert summary["records"] == 0 and summary["trend"] == []
    assert summary["specific_milli_kwh_per_kg"] is None
    outliers = report_payload(seeded, "hydrogen_outliers", "hydrogen outliers")
    assert outliers["examined"] == 0 and outliers["outlier_count"] == 0
    inventory = report_payload(
        seeded, "hydrogen_inventory", "h2storage inventory --as-of 2026-02-01"
    )
    assert inventory["storage_count"] == 0 and inventory["attention"] is False
    ledger = report_payload(seeded, "offtake_ledger", "offtake ledger")
    assert ledger["count"] == 0 and ledger["entries"] == []
    quality = report_payload(seeded, "quality_summary", "h2quality summary")
    assert quality["test_count"] == 0 and quality["pass_bp"] is None
    assert ok(seeded, "electrolyser list")["count"] == 0
    assert ok(seeded, "hydrogen production-list")["count"] == 0
    assert ok(seeded, "h2storage list")["count"] == 0
    assert ok(seeded, "offtake contract-list")["count"] == 0
    assert ok(seeded, "h2quality list")["count"] == 0


def test_hydrogen_tables_export_at_current_schema(seeded: Runner, tmp_path: Path) -> None:
    full_hydrogen_fixture(seeded)
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == schema.SCHEMA_VERSION  # type: ignore[index]
    counts = payload["counts"]  # type: ignore[index]
    hydrogen_tables = [name for name in TABLE_ORDER if name in _HYDROGEN_TABLES]
    assert len(hydrogen_tables) == 7
    for table in hydrogen_tables:
        assert counts[table] == 1, table
    export_path = tmp_path / "export.json"
    assert seeded("export", str(export_path))[0] == 0
    document = json.loads(export_path.read_text())
    assert document["schema_version"] == schema.SCHEMA_VERSION
    assert document["tables"]["electrolysers"][0]["code"] == "EL-01"
    assert document["tables"]["offtake_deliveries"][0]["quantity_kg_milli"] == 3_000_000
    assert seeded("verify", str(export_path))[0] == 0


def test_hydrogen_audit_trail_and_text_rendering(seeded: Runner) -> None:
    operational(seeded)
    confirmed_production(seeded)
    status, payload, _ = seeded("audit", "--entity", "hydrogen_production", "--code", "HP-01")
    assert status == 0
    actions = [entry["action"] for entry in payload["audit"]]  # type: ignore[index]
    assert actions == ["hydrogen.production_add", "hydrogen.production_status"]
    stocked_storage(seeded)
    active_contract(seeded)
    add_delivery(seeded)
    add_quality(seeded)
    for argv in (
        ("electrolyser", "list"),
        ("hydrogen", "production-list"),
        ("hydrogen", "outliers"),
        ("h2storage", "list"),
        ("h2storage", "movement-list"),
        ("h2storage", "inventory", "--as-of", "2026-03-01"),
        ("offtake", "contract-list"),
        ("offtake", "delivery-list"),
        ("offtake", "fulfilment", "--contract", "OC-01", "--period", "2026-02"),
        ("h2quality", "list"),
        ("h2quality", "summary"),
    ):
        status, _payload, text = seeded(*argv, as_json=False)
        assert status in (0, 1) and text.strip(), argv


def test_hydrogen_cli_surface_and_docs() -> None:
    assert_cli_surface(
        {
            "electrolyser add",
            "electrolyser status",
            "hydrogen production-add",
            "hydrogen production-status",
            "h2storage add",
            "h2storage status",
            "h2storage movement-add",
            "h2storage movement-cancel",
            "h2storage transfer",
            "offtake contract-add",
            "offtake contract-status",
            "offtake delivery-add",
            "offtake delivery-deliver",
            "offtake delivery-invoice",
            "offtake delivery-cancel",
            "h2quality add",
        },
        {
            "electrolyser list",
            "electrolyser show",
            "hydrogen production-list",
            "hydrogen production-show",
            "hydrogen summary",
            "hydrogen outliers",
            "h2storage list",
            "h2storage show",
            "h2storage movement-list",
            "h2storage movement-show",
            "h2storage inventory",
            "offtake contract-list",
            "offtake contract-show",
            "offtake delivery-list",
            "offtake delivery-show",
            "offtake fulfilment",
            "offtake history",
            "offtake ledger",
            "h2quality list",
            "h2quality show",
            "h2quality summary",
        },
    )


def test_storage_transfer_between_vessels(seeded: Runner) -> None:
    stocked_storage(seeded, quantity="6000")
    add_storage(seeded, "ST-02", **{"--storage-type": "liquid", "--capacity-kg": "3000"})
    # Overfilling the destination leaves both vessels untouched.
    assert (
        err(
            seeded,
            "h2storage transfer TR-01 --from ST-01 --to ST-02"
            " --quantity-kg 3001 --movement-on 2026-02-05",
        )
        == "storage_capacity_exceeded"
    )
    assert (
        show(seeded, "h2storage show ST-01", "hydrogen_storage")["inventory_kg_milli"] == 6_000_000
    )
    transfer = ok(
        seeded,
        "h2storage transfer TR-01 --from ST-01 --to ST-02"
        " --quantity-kg 2500 --movement-on 2026-02-05",
    )["storage_transfer"]
    assert transfer["out_movement"] == "TR-01-OUT"
    assert transfer["in_movement"] == "TR-01-IN"
    assert transfer["from_inventory_kg_milli"] == 3_500_000
    assert transfer["to_inventory_kg_milli"] == 2_500_000
    legs = ok(seeded, "h2storage movement-list --storage ST-02")
    assert [row["code"] for row in legs["storage_movements"]] == ["TR-01-IN"]
    assert (
        err(
            seeded,
            "h2storage transfer TR-02 --from ST-01 --to ST-01"
            " --quantity-kg 1 --movement-on 2026-02-05",
        )
        == "same_storage"
    )
    assert (
        err(
            seeded,
            "h2storage transfer TR-02 --from ST-02 --to ST-01"
            " --quantity-kg 9999 --movement-on 2026-02-05",
        )
        == "insufficient_inventory"
    )


def test_offtake_fulfilment_history(seeded: Runner) -> None:
    stocked_storage(seeded, quantity="9000")
    active_contract(seeded)  # Feb 2026 .. Jan 2027, floor 4000 kg/month
    add_delivery(seeded, **{"--quantity-kg": "4500"})
    ok(seeded, "offtake delivery-deliver DL-01")
    history = report_payload(
        seeded,
        "offtake_history",
        "offtake history --contract OC-01 --through 2026-04",
        expect=1,
    )
    assert history["month_count"] == 3
    assert [row["period"] for row in history["months"]] == [
        "2026-02",
        "2026-03",
        "2026-04",
    ]
    assert history["months"][0]["shortfall"] is False
    assert history["shortfall_months"] == 2
    assert history["shortfall_kg_milli"] == 8_000_000
    assert history["shortfall_liability_cents"] == 3_600_000
    february = report_payload(
        seeded,
        "offtake_history",
        "offtake history --contract OC-01 --through 2026-02",
    )
    assert february["month_count"] == 1 and february["shortfall_months"] == 0
    full = report_payload(seeded, "offtake_history", "offtake history --contract OC-01", expect=1)
    assert full["month_count"] == 12
    assert err(seeded, "offtake history --contract OC-01 --through 2026-13") == ("bad_month")


def test_storage_presentation_carries_latest_quality(seeded: Runner) -> None:
    stocked_storage(seeded)
    shown = show(seeded, "h2storage show ST-01", "hydrogen_storage")
    assert shown["latest_quality_test"] is None
    assert shown["latest_quality_result"] is None
    add_quality(seeded)
    add_quality(
        seeded,
        "QT-02",
        **{"--test-on": "2026-03-01", "--purity-percent": "99.5"},
    )
    shown = show(seeded, "h2storage show ST-01", "hydrogen_storage")
    assert shown["latest_quality_test"] == "QT-02"
    assert shown["latest_purity_bp"] == 9950
    assert shown["latest_quality_result"] == "pass"


def test_exact_money_and_floor_rounding(seeded: Runner) -> None:
    stocked_storage(seeded, quantity="9000")
    # 1.5 kg at $4.555/kg = $6.8325 -> 683 cents half-up, once.
    active_contract(
        seeded,
        **{
            "--price-usd-per-kg": "4.555",
            "--contracted-kg": "3333",
            "--take-or-pay-percent": "33.33",
        },
    )
    contract = show(seeded, "offtake contract-show OC-01", "offtake_contract")
    # Floor: 3333 kg x 33.33% = 1110.8889 kg -> 1110889 milli-kg.
    assert contract["take_or_pay_minimum_kg_milli"] == 1_110_889
    add_delivery(seeded, **{"--quantity-kg": "1.5"})
    delivery = show(seeded, "offtake delivery-show DL-01", "offtake_delivery")
    assert delivery["amount_cents"] == 683
    ok(seeded, "offtake delivery-deliver DL-01")
    invoiced = ok(seeded, "offtake delivery-invoice DL-01")["offtake_delivery"]
    assert invoiced["invoiced_cents"] == 683


def test_report_filters_and_remaining_guards(seeded: Runner) -> None:
    full_hydrogen_fixture(seeded)
    inventory = report_payload(
        seeded,
        "hydrogen_inventory",
        "h2storage inventory --as-of 2026-03-01 --site SITE-01",
    )
    assert inventory["storage_count"] == 1
    outliers = report_payload(
        seeded,
        "hydrogen_outliers",
        "hydrogen outliers --site SITE-01 --electrolyser EL-01",
    )
    assert outliers["examined"] == 1
    ledger = report_payload(seeded, "offtake_ledger", "offtake ledger --contract OC-01")
    assert ledger["count"] == 1
    quality = report_payload(seeded, "quality_summary", "h2quality summary --site SITE-01")
    assert quality["test_count"] == 1
    assert (
        err(
            seeded,
            "h2quality add QT-09 --storage ST-01 --test-on 2026-02-12"
            " --purity-percent 100.01 --result pass --tester lab.tech",
        )
        == "percent_out_of_range"
    )


def test_storage_out_of_service_blocked_by_scheduled_delivery(
    seeded: Runner,
) -> None:
    add_storage(seeded)  # empty, so only the delivery blocks
    active_contract(seeded)
    add_delivery(seeded)
    ok(seeded, "h2storage status ST-01 inspection")
    assert err(seeded, "h2storage status ST-01 out_of_service") == ("scheduled_delivery_open")
    ok(seeded, "offtake delivery-cancel DL-01")
    ok(seeded, "h2storage status ST-01 out_of_service")


def test_deliver_after_contract_expired(seeded: Runner) -> None:
    stocked_storage(seeded)
    active_contract(seeded, **{"--ends-on": "2026-03-01"})
    add_delivery(seeded)
    ok(seeded, "offtake contract-status OC-01 expired")
    assert err(seeded, "offtake delivery-deliver DL-01") == "contract_not_active"
