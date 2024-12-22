"""Grid-forming contracts, response events and settlements."""

from __future__ import annotations

from tests.conftest import Runner, err, err_status, ok
from tests.test_gridforming import active_unit

CONTRACT = (
    "gfcontract add {code} --unit GF-01 --buyer GridCo"
    " --service synthetic_inertia --starts-on 2026-02-01 --ends-on 2027-02-01"
    " --committed-kw {kw} --min-inertia-s {inertia}"
    " --rate-usd-per-kw-month 12 --response-deadline-ms 250"
)
EVENT = (
    "gfevent add {code} --unit GF-01 --contract GF-C1 --kind frequency_drop"
    " --occurred-on 2026-03-01 --rocof-hz-per-s 1 --freq-deviation-hz 0.4"
    " --response-kw {kw} --response-ms {ms} --duration-s 10 --energy-kwh {kwh}"
)
SETTLE = (
    "gfsettle add {code} --contract GF-C1 --period-start 2026-02-01"
    " --period-end 2026-03-01 --available-minutes {minutes}"
    " --delivered-kwh 40 --due-on 2026-03-15"
)


def active_contract(run: Runner, code: str = "GF-C1", kw: str = "150") -> dict:  # type: ignore[type-arg]
    ok(run, CONTRACT.format(code=code, kw=kw, inertia="4.5"))
    return ok(run, f"gfcontract status {code} active")["gf_contract"]


def test_contract_headroom_overlap_and_activation(seeded: Runner) -> None:
    active_unit(seeded)
    # Headroom is 200 kW; 201 kW cannot be promised.
    over = CONTRACT.format(code="GF-C0", kw="201", inertia="4.5")
    assert err(seeded, over) == "headroom_exceeded"
    # Nor an inertia constant above the 5 s tuning.
    assert err(seeded, CONTRACT.format(code="GF-C0", kw="100", inertia="5.5")) == (
        "inertia_above_tuning"
    )
    contract = active_contract(seeded)
    assert contract["committed_w"] == 150_000 and contract["headroom_w"] == 200_000
    assert contract["committed_headroom_bp"] == 7500 and contract["term_days"] == 365
    # Same service over overlapping dates is already sold.
    assert err(seeded, CONTRACT.format(code="GF-C2", kw="10", inertia="4")) == "service_overlap"
    # A different service still shares the same headroom pool.
    other = CONTRACT.format(code="GF-C2", kw="60", inertia="4").replace(
        "synthetic_inertia", "voltage_support"
    )
    assert err(seeded, other) == "headroom_exceeded"
    ok(seeded, other.replace("--committed-kw 60", "--committed-kw 50"))
    ok(seeded, "gfcontract status GF-C2 active")
    unit = ok(seeded, "gfunit show GF-01")["gf_unit"]
    assert unit["committed_w"] == 200_000 and unit["uncommitted_headroom_w"] == 0
    # Retirement is refused under live contracts.
    assert err(seeded, "gfunit status GF-01 retired") == "unit_contracts_live"
    listed = ok(seeded, "gfcontract list --unit GF-01 --status active")["gf_contracts"]
    assert [row["code"] for row in listed] == ["GF-C1", "GF-C2"]
    assert err_status(seeded, "gfcontract show GF-C9") == (1, "grid-forming_contract_not_found")


def test_contract_needs_active_unit(seeded: Runner) -> None:
    from tests.test_gridforming import add_unit

    add_unit(seeded)
    ok(seeded, CONTRACT.format(code="GF-C1", kw="100", inertia="4"))
    assert err(seeded, "gfcontract status GF-C1 active") == "unit_not_active"
    bad_term = CONTRACT.format(code="GF-C2", kw="10", inertia="4").replace(
        "--ends-on 2027-02-01", "--ends-on 2026-02-01"
    )
    assert err(seeded, bad_term) == "bad_term"


def test_response_event_compliance_against_swing_equation(seeded: Runner) -> None:
    active_unit(seeded)
    active_contract(seeded)
    # RoCoF 1 Hz/s expects 100 kW; answering 95 kW in 180 ms complies.
    event = ok(seeded, EVENT.format(code="GE-01", kw="95", ms="180", kwh="0.2"))["gf_event"]
    assert event["expected_inertia_w"] == 100_000
    assert event["response_ratio_bp"] == 9500 and event["compliant"] is True
    assert event["deadline_ms"] == 250 and event["within_deadline"] is True
    assert err(seeded, "gfevent status GE-01 verified --on 2026-03-02") == (
        "segregation_of_duties"
    )
    ok(seeded, "gfevent status GE-01 verified --on 2026-03-02", actor="assurance.lead")
    # Half the expected response, late: recorded honestly, not compliant.
    weak = ok(seeded, EVENT.format(code="GE-02", kw="50", ms="400", kwh="0.1"))["gf_event"]
    assert weak["response_ratio_bp"] == 5000 and weak["compliant"] is False
    # Upward response may not exceed the 200 kW headroom.
    assert err(seeded, EVENT.format(code="GE-03", kw="201", ms="100", kwh="0.5")) == (
        "response_above_available"
    )
    # Energy cannot exceed response held for the whole duration.
    assert err(seeded, EVENT.format(code="GE-03", kw="95", ms="100", kwh="1")) == (
        "energy_above_response"
    )
    flat = EVENT.format(code="GE-03", kw="95", ms="100", kwh="0.2").replace(
        "--rocof-hz-per-s 1", "--rocof-hz-per-s 0"
    )
    assert err(seeded, flat) == "frequency_event_flat"
    outside = EVENT.format(code="GE-03", kw="95", ms="100", kwh="0.2").replace(
        "2026-03-01", "2025-03-01"
    )
    assert err(seeded, outside) == "event_outside_term"
    listed = ok(seeded, "gfevent list --contract GF-C1 --status verified")["gf_events"]
    assert [row["code"] for row in listed] == ["GE-01"]
    contract = ok(seeded, "gfcontract show GF-C1")["gf_contract"]
    assert contract["verified_events"] == 1


def test_settlement_availability_pay_and_confirmation(seeded: Runner) -> None:
    active_unit(seeded)
    active_contract(seeded)
    # February 2026 is 28 days = 40320 minutes. 150 kW at $12/kW-month
    # pro-rata to 28/30 of a month at full availability is $1680.
    settle = ok(seeded, SETTLE.format(code="GS-01", minutes="40320"))["gf_settlement"]
    assert settle["period_minutes"] == 40320 and settle["availability_bp"] == 10000
    assert settle["amount_cents"] == 168_000
    # Half availability halves the pay; periods may not overlap.
    assert err(seeded, SETTLE.format(code="GS-02", minutes="20160")) == "settlement_overlap"
    assert err(seeded, SETTLE.format(code="GS-02", minutes="40321")) == (
        "availability_above_period"
    )
    march = (
        SETTLE.format(code="GS-02", minutes="22320")
        .replace("2026-02-01", "2026-03-01")
        .replace("2026-03-01 --available", "2026-04-01 --available")
        .replace("--due-on 2026-03-15", "--due-on 2026-04-15")
    )
    half = ok(seeded, march)["gf_settlement"]
    assert half["availability_bp"] == 5000 and half["amount_cents"] == 93_000
    # Confirmation is second-person and cannot predate the period end.
    assert err(seeded, "gfsettle status GS-01 confirmed --on 2026-03-02") == (
        "segregation_of_duties"
    )
    early = "gfsettle status GS-01 confirmed --on 2026-02-15"
    assert err(seeded, early, actor="finance.lead") == "confirmed_before_period"
    ok(seeded, "gfsettle status GS-01 confirmed --on 2026-03-02", actor="finance.lead")
    ok(seeded, "gfsettle status GS-01 settled --on 2026-03-10", actor="finance.lead")
    contract = ok(seeded, "gfcontract show GF-C1")["gf_contract"]
    assert contract["confirmed_amount_cents"] == 168_000
    assert contract["draft_settlements"] == 1 and contract["delivered_wh"] == 40_000
    # A draft settlement blocks termination.
    assert err(seeded, "gfcontract status GF-C1 terminated") == "settlements_draft"
    listed = ok(seeded, "gfsettle list --contract GF-C1 --status settled")["gf_settlements"]
    assert [row["code"] for row in listed] == ["GS-01"]
