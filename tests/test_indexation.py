"""Price indices, escalation clauses, disputes and adjustments."""

import pytest

from solvara.errors import ValidationError
from solvara.units import escalation_bp
from tests.conftest import Runner, january_contract, january_settlement


def ok(run: Runner, text: str, actor: str = "ops.lead") -> dict:  # type: ignore[type-arg]
    status, payload, _ = run(*text.split(), actor=actor)
    assert status == 0, text
    return payload  # type: ignore[return-value]


def err(run: Runner, text: str, actor: str = "ops.lead") -> str:
    status, payload, _ = run(*text.split(), actor=actor)
    assert status in (1, 2), text  # conflict=1, validation=2
    return payload["error"]  # type: ignore[index,return-value]


def _index_with_values(run: Runner) -> None:
    ok(run, "index add CPI ConsumerPrices --publisher StatsOffice")
    ok(run, "index value-add CPI 2026-01 100")
    ok(run, "index value-add CPI 2026-02 110")
    ok(run, "index value-add CPI 2026-03 90")


def _contract(run: Runner) -> None:
    ok(
        run,
        "contract add CON-01 --site SITE-01 --counterparty GridBuyer --kind ppa"
        " --starts-on 2026-01-01 --ends-on 2026-04-01 --fixed-fee-usd 50",
    )
    ok(run, "contract status CON-01 active")


def test_clause_evaluation_cap_floor_and_schedule(seeded: Runner) -> None:
    _index_with_values(seeded)
    _contract(seeded)
    clause = ok(
        seeded,
        "clause add ESC-01 --contract CON-01 --index CPI --base-period 2026-01"
        " --cap-bp 500 --floor-bp=-200",
    )["clause"]
    assert clause["base_value_milli"] == 100_000
    feb = ok(seeded, "clause evaluate ESC-01 --period 2026-02")["evaluation"]
    assert feb["raw_movement_bp"] == 1000
    assert feb["applied_movement_bp"] == 500
    assert feb["capped"] is True and feb["floored"] is False
    assert feb["escalated_amount_cents"] == 5250
    mar = ok(seeded, "clause evaluate ESC-01 --period 2026-03")["evaluation"]
    assert mar["raw_movement_bp"] == -1000
    assert mar["applied_movement_bp"] == -200
    assert mar["floored"] is True
    assert mar["escalated_amount_cents"] == 4900
    schedule = ok(seeded, "clause schedule ESC-01 --periods 4")["schedule"]
    assert schedule["missing_periods"] == 1
    assert schedule["partial"] is True
    assert schedule["periods"][3] == {
        "period": "2026-04",
        "value_milli": None,
        "missing": True,
    }
    values = ok(seeded, "index values CPI")["values"]
    assert [v["change_bp"] for v in values] == [None, 1000, -1818]
    indices = ok(seeded, "index list")["indices"]
    assert indices[0]["values"] == 3
    assert indices[0]["first_period"] == "2026-01"
    fee = ok(seeded, "clause fee --contract CON-01 --period-start 2026-02-01")["fee"]
    assert fee["fixed_fee_cents"] == 5250 and fee["escalated"] is True
    missing = ok(seeded, "clause fee --contract CON-01 --period-start 2026-04-01")["fee"]
    assert missing["fixed_fee_cents"] == 5000
    assert missing["index_value_missing"] is True


def test_clause_and_index_errors(seeded: Runner) -> None:
    _index_with_values(seeded)
    _contract(seeded)
    assert err(seeded, "index value-add CPI 2026-01 101") == "duplicate_index_value"
    assert err(seeded, "index value-add CPI 2026-13 101") == "bad_period"
    assert err(seeded, "index value-add CPI 2026-04 0") == "non_positive_value"
    assert (
        err(
            seeded,
            "clause add ESC-X --contract CON-01 --index CPI --base-period 2025-12",
        )
        == "index_value_missing"
    )
    assert (
        err(
            seeded,
            "clause add ESC-X --contract CON-01 --index CPI --base-period 2026-01" " --cap-bp=-1",
        )
        == "bad_cap"
    )
    assert (
        err(
            seeded,
            "clause add ESC-X --contract CON-01 --index CPI --base-period 2026-01"
            " --floor-bp 100",
        )
        == "bad_floor"
    )
    ok(seeded, "clause add ESC-01 --contract CON-01 --index CPI --base-period 2026-01")
    assert (
        err(
            seeded,
            "clause add ESC-02 --contract CON-01 --index CPI --base-period 2026-01",
        )
        == "clause_overlap"
    )
    # A tariff-price clause coexists and needs an explicit base price.
    ok(
        seeded,
        "clause add ESC-T --contract CON-01 --index CPI --base-period 2026-01"
        " --applies-to tariff_price",
    )
    assert err(seeded, "clause evaluate ESC-T --period 2026-02") == "base_price_required"
    priced = ok(
        seeded,
        "clause evaluate ESC-T --period 2026-02 --base-price-usd-per-kwh 0.10",
    )["evaluation"]
    assert priced["escalated_price_micro_cents_per_kwh"] == 11_000_000
    assert err(seeded, "clause evaluate ESC-01 --period 2026-09") == "index_value_missing"
    assert err(seeded, "clause schedule ESC-01 --periods 0") == "bad_periods"
    ok(seeded, "clause end ESC-01")
    assert err(seeded, "clause end ESC-01") == "already_in_status"
    ok(seeded, "clause add ESC-02 --contract CON-01 --index CPI --base-period 2026-02")
    listed = ok(seeded, "clause list --contract CON-01 --status active")["clauses"]
    assert [c["code"] for c in listed] == ["ESC-02", "ESC-T"]
    shown = ok(seeded, "clause show ESC-02")["clause"]
    assert shown["base_value_milli"] == 110_000


def test_billing_generation_escalates_fixed_fee(seeded: Runner) -> None:
    _index_with_values(seeded)
    _contract(seeded)
    ok(seeded, "clause add ESC-01 --contract CON-01 --index CPI --base-period 2026-01")
    generated = ok(seeded, "billing generate CON-01")["billing"]
    fees = {p["code"]: p["fixed_fee_cents"] for p in generated["periods"]}
    assert fees == {
        "CON-01-260101": 5000,
        "CON-01-260201": 5500,
        "CON-01-260301": 4500,
    }


def test_dispute_and_adjustment_lifecycle(seeded: Runner) -> None:
    january_settlement(seeded)
    january_contract(seeded)
    dispute = ok(
        seeded,
        "dispute raise DSP-01 --settlement SET-01 --reason meter-reading" " --disputed-usd 50",
    )["dispute"]
    assert dispute["status"] == "open"
    assert dispute["disputed_cents"] == 5000
    assert (
        err(
            seeded,
            "dispute raise DSP-02 --settlement SET-01 --reason again" " --disputed-usd 10",
        )
        == "dispute_already_open"
    )
    assert err(seeded, "dispute review DSP-01") == "segregation_of_duties"
    assert (
        err(seeded, "dispute accept DSP-01 --resolution ok", actor="finance.lead")
        == "bad_transition"
    )
    ok(seeded, "dispute review DSP-01", actor="finance.lead")
    summary = ok(seeded, "dispute summary")["summary"]
    assert summary["open_disputed_cents"] == 5000
    ok(
        seeded,
        "dispute accept DSP-01 --resolution reading-was-estimated",
        actor="finance.lead",
    )
    adjustment = ok(
        seeded,
        "adjustment add ADJ-01 --billing-period CON-01-260101 --kind credit"
        " --amount-usd 30 --reason dispute-outcome --dispute DSP-01",
    )["adjustment"]
    assert adjustment["status"] == "draft"
    assert err(seeded, "adjustment apply ADJ-01") == "bad_transition"
    assert err(seeded, "adjustment approve ADJ-01") == "segregation_of_duties"
    ok(seeded, "adjustment approve ADJ-01", actor="finance.lead")
    applied = ok(seeded, "adjustment apply ADJ-01", actor="finance.lead")["adjustment"]
    assert applied["period_amount_cents"] == 22000
    assert applied["outstanding_cents"] == 22000
    assert applied["period_status"] == "invoiced"
    resolved = ok(seeded, "dispute resolve DSP-01 --adjustment-usd 30")["dispute"]
    assert resolved["status"] == "resolved"
    assert resolved["adjustment_cents"] == 3000
    listed = ok(seeded, "dispute list --settlement SET-01")["disputes"]
    assert [d["code"] for d in listed] == ["DSP-01"]
    adjustments = ok(seeded, "adjustment list --billing-period CON-01-260101 --status applied")[
        "adjustments"
    ]
    assert [a["code"] for a in adjustments] == ["ADJ-01"]
    shown = ok(seeded, "adjustment show ADJ-01")["adjustment"]
    assert shown["dispute"] == "DSP-01"


def test_dispute_and_adjustment_errors(seeded: Runner) -> None:
    january_settlement(seeded, finalize=False)
    assert (
        err(
            seeded,
            "dispute raise DSP-01 --settlement SET-01 --reason early" " --disputed-usd 10",
        )
        == "settlement_not_finalized"
    )
    ok(seeded, "settlement finalize SET-01", actor="finance.lead")
    assert (
        err(
            seeded,
            "dispute raise DSP-01 --settlement SET-01 --reason too-much" " --disputed-usd 999",
        )
        == "dispute_exceeds_settlement"
    )
    january_contract(seeded)
    ok(
        seeded,
        "dispute raise DSP-01 --settlement SET-01 --reason claim" " --disputed-usd 40",
    )
    assert (
        err(
            seeded,
            "adjustment add ADJ-01 --billing-period CON-01-260101 --kind credit"
            " --amount-usd 10 --reason premature --dispute DSP-01",
        )
        == "dispute_not_accepted"
    )
    assert (
        err(
            seeded,
            "adjustment add ADJ-01 --billing-period CON-01-260201 --kind credit"
            " --amount-usd 10 --reason not-invoiced",
        )
        == "period_not_invoiced"
    )
    ok(seeded, "dispute review DSP-01", actor="finance.lead")
    ok(seeded, "dispute reject DSP-01 --resolution readings-verified", actor="finance.lead")
    assert err(seeded, "dispute resolve DSP-01 --adjustment-usd 10") == "bad_transition"
    resolved = ok(seeded, "dispute resolve DSP-01 --adjustment-usd 0")["dispute"]
    assert resolved["adjustment_cents"] == 0
    shown = ok(seeded, "dispute show DSP-01")["dispute"]
    assert shown["resolution"] == "readings-verified"


def test_credit_adjustment_can_close_paid_period(seeded: Runner) -> None:
    january_settlement(seeded)
    january_contract(seeded)
    ok(seeded, "billing pay CON-01-260101 --amount-usd 200")
    ok(
        seeded,
        "adjustment add ADJ-09 --billing-period CON-01-260101 --kind credit"
        " --amount-usd 50 --reason goodwill",
    )
    ok(seeded, "adjustment approve ADJ-09", actor="finance.lead")
    applied = ok(seeded, "adjustment apply ADJ-09", actor="finance.lead")["adjustment"]
    assert applied["period_amount_cents"] == 20000
    assert applied["period_status"] == "paid"
    assert applied["outstanding_cents"] == 0
    # A debit note on a paid period reopens the amount owed.
    ok(
        seeded,
        "adjustment add ADJ-10 --billing-period CON-01-260101 --kind debit"
        " --amount-usd 5 --reason correction",
    )
    ok(seeded, "adjustment approve ADJ-10", actor="finance.lead")
    debited = ok(seeded, "adjustment apply ADJ-10", actor="finance.lead")["adjustment"]
    assert debited["period_amount_cents"] == 20500
    assert debited["outstanding_cents"] == 500
    ok(
        seeded,
        "adjustment add ADJ-11 --billing-period CON-01-260101 --kind credit"
        " --amount-usd 1 --reason withdrawn",
    )
    rejected = ok(seeded, "adjustment reject ADJ-11")["adjustment"]
    assert rejected["status"] == "rejected"
    assert err(seeded, "adjustment approve ADJ-11", actor="finance.lead") == "bad_transition"


def test_escalation_bp_rejects_zero_base() -> None:
    with pytest.raises(ValidationError):
        escalation_bp(100_000, 0, None, None)
    assert escalation_bp(110_000, 100_000, 500, None) == (1000, 500, True, False)


def test_more_indexation_error_paths(seeded: Runner) -> None:
    _index_with_values(seeded)
    _contract(seeded)
    fee = ok(seeded, "clause fee --contract CON-01 --period-start 2026-02-01")["fee"]
    assert fee["escalated"] is False and fee["clause"] is None
    ok(
        seeded,
        "clause add ESC-T --contract CON-01 --index CPI --base-period 2026-01"
        " --applies-to tariff_price",
    )
    schedule = ok(seeded, "clause schedule ESC-T --periods 2")["schedule"]
    assert "escalated_amount_cents" not in schedule["periods"][1]
    ok(seeded, "contract status CON-01 terminated")
    assert (
        err(
            seeded,
            "clause add ESC-09 --contract CON-01 --index CPI" " --base-period 2026-01",
        )
        == "contract_closed"
    )


def test_more_dispute_error_paths(seeded: Runner) -> None:
    january_settlement(seeded)
    january_contract(seeded)
    status, payload, _ = seeded(
        "dispute",
        "raise",
        "DSP-01",
        "--settlement",
        "SET-01",
        "--reason",
        "",
        "--disputed-usd",
        "10",
    )
    assert (status, payload["error"]) == (2, "note_required")  # type: ignore[index]
    ok(
        seeded,
        "dispute raise DSP-01 --settlement SET-01 --reason claim" " --disputed-usd 40",
    )
    ok(seeded, "dispute review DSP-01", actor="finance.lead")
    status, payload, _ = seeded(
        "dispute", "accept", "DSP-01", "--resolution", "", actor="finance.lead"
    )
    assert (status, payload["error"]) == (2, "note_required")  # type: ignore[index]
    ok(seeded, "dispute accept DSP-01 --resolution agreed", actor="finance.lead")
    assert err(seeded, "dispute resolve DSP-01 --adjustment-usd=-1") == "negative_value"
    assert err(seeded, "dispute resolve DSP-01 --adjustment-usd 41") == "adjustment_exceeds_dispute"
    status, payload, _ = seeded(
        "adjustment",
        "add",
        "ADJ-01",
        "--billing-period",
        "CON-01-260101",
        "--kind",
        "credit",
        "--amount-usd",
        "10",
        "--reason",
        "",
    )
    assert (status, payload["error"]) == (2, "note_required")  # type: ignore[index]
    ok(
        seeded,
        "adjustment add ADJ-01 --billing-period CON-01-260101 --kind credit"
        " --amount-usd 10 --reason agreed --dispute DSP-01",
    )
    ok(seeded, "adjustment approve ADJ-01", actor="finance.lead")
    ok(seeded, "adjustment apply ADJ-01", actor="finance.lead")
    assert err(seeded, "adjustment reject ADJ-01") == "bad_transition"
    assert err(seeded, "dispute review DSP-01", actor="finance.lead") == "bad_transition"
