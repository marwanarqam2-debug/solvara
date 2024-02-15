"""Community solar generation periods, allocation and bill credits."""

from __future__ import annotations

from tests.conftest import (
    Runner,
    cs_active_subscription,
    cs_add_period,
    cs_open_garden,
    cs_verified_subscriber,
    err,
    err_status,
    ok,
)


def _three_subscribers(run: Runner) -> None:
    cs_open_garden(run)
    cs_verified_subscriber(run, "SUB-01")
    cs_verified_subscriber(run, "SUB-02")
    cs_verified_subscriber(run, "SUB-03", "low_income")
    cs_active_subscription(run, "SS-01", **{"--shares": "10"})
    cs_active_subscription(run, "SS-02", **{"--subscriber": "SUB-02", "--shares": "30"})
    cs_active_subscription(run, "SS-03", **{"--subscriber": "SUB-03", "--shares": "10"})


def _settled_period(run: Runner) -> dict:  # type: ignore[type-arg]
    _three_subscribers(run)
    cs_add_period(run)
    ok(run, "csperiod status PD-01 confirmed --on 2026-02-01", actor="qa.lead")
    ok(run, "csperiod status PD-01 allocated --on 2026-02-02", actor="billing.lead")
    return ok(run, "csperiod status PD-01 settled --on 2026-02-03", actor="finance.lead")[
        "cs_period"
    ]


def test_period_allocation_exact_and_segregated(seeded: Runner) -> None:
    _three_subscribers(seeded)
    period = cs_add_period(seeded)
    assert period["period_days"] == 31 and period["total_shares"] == 100
    # Confirmation is second-person and not before the period ends.
    assert err_status(seeded, "csperiod status PD-01 confirmed --on 2026-02-01")[1] == (
        "segregation_of_duties"
    )
    assert (
        err_status(seeded, "csperiod status PD-01 confirmed --on 2026-01-15", actor="qa.lead")[1]
        == "confirmed_before_period_end"
    )
    ok(seeded, "csperiod status PD-01 confirmed --on 2026-02-01", actor="qa.lead")
    # The confirmer cannot allocate; failure leaves no credits (rollback).
    assert (
        err_status(seeded, "csperiod status PD-01 allocated --on 2026-02-02", actor="qa.lead")[1]
        == "segregation_of_duties"
    )
    assert ok(seeded, "cscredit list --period PD-01")["count"] == 0
    allocated = ok(seeded, "csperiod status PD-01 allocated --on 2026-02-02", actor="billing.lead")[
        "cs_period"
    ]
    # 50 of 100 shares subscribed: pool is half of 10,000 kWh.
    assert allocated["allocated_wh"] == 5_000_000
    assert allocated["unallocated_wh"] == 5_000_000
    assert allocated["credit_count"] == 3
    credit = ok(seeded, "cscredit show PD-01 SS-01")["cs_bill_credit"]
    # 10 shares: 1,000 kWh at $0.10 = $100; fee 10 x $1 x 31/30 = $10.33.
    assert credit["allocated_wh"] == 1_000_000 and credit["credit_cents"] == 10000
    assert credit["fee_cents"] == 1033 and credit["net_cents"] == 8967
    assert credit["status"] == "pending"
    big = ok(seeded, "cscredit show PD-01 SS-02")["cs_bill_credit"]
    assert big["allocated_wh"] == 3_000_000 and big["net_cents"] == 30000 - 3100
    # Pending credit cannot apply; settlement needs a fourth hand.
    assert err_status(seeded, "cscredit apply PD-01 SS-01 --amount-usd 1")[1] == (
        "credit_not_settled"
    )
    for actor in ("ops.lead", "qa.lead", "billing.lead"):
        assert (
            err_status(seeded, "csperiod status PD-01 settled --on 2026-02-03", actor=actor)[1]
            == "segregation_of_duties"
        )
    assert ok(seeded, "csperiod show PD-01")["cs_period"]["status"] == "allocated"
    settled = ok(seeded, "csperiod status PD-01 settled --on 2026-02-03", actor="finance.lead")[
        "cs_period"
    ]
    assert settled["settled_by"] == "finance.lead"
    assert ok(seeded, "cscredit show PD-01 SS-01")["cs_bill_credit"]["status"] == "settled"


def test_credit_application_partial_and_full(seeded: Runner) -> None:
    _settled_period(seeded)
    # Over-application is refused, never clamped.
    assert (
        err_status(seeded, "cscredit apply PD-01 SS-01 --amount-usd 89.68" " --on 2026-02-10")[1]
        == "credit_overapplied"
    )
    partial = ok(seeded, "cscredit apply PD-01 SS-01 --amount-usd 40 --on 2026-02-10")[
        "cs_bill_credit"
    ]
    assert partial["status"] == "partially_applied" and partial["remaining_cents"] == 4967
    applied = ok(seeded, "cscredit apply PD-01 SS-01 --amount-usd 49.67 --on 2026-02-11")[
        "cs_bill_credit"
    ]
    assert applied["status"] == "applied" and applied["applied_cents"] == 8967
    assert err_status(seeded, "cscredit apply PD-01 SS-01 --amount-usd 0.01")[1] == (
        "credit_not_settled"
    )
    assert ok(seeded, "cssubscriber show SUB-01")["cs_subscriber"]["applied_credit_cents"] == 8967
    listed = ok(seeded, "cscredit list --garden GD-01 --status settled")
    assert listed["count"] == 2
    status, _, text = seeded("cscredit", "list", as_json=False)
    assert status == 0 and "SS-02" in text


def test_period_validation_overlap_and_void(seeded: Runner) -> None:
    cs_open_garden(seeded)
    # Generation above nameplate (100 kW x 24 x 31 days) is refused.
    assert err(
        seeded,
        "csperiod add PD-09 --garden GD-01 --period-start 2026-01-01"
        " --period-end 2026-02-01 --generated-kwh 74401",
    ) == ("generation_above_nameplate")
    cs_add_period(seeded)
    assert (
        err(
            seeded,
            "csperiod add PD-02 --garden GD-01 --period-start 2026-01-15"
            " --period-end 2026-02-15 --generated-kwh 100",
        )
        == "period_overlap"
    )
    # No eligible subscriptions: allocation refuses, period stays confirmed.
    ok(seeded, "csperiod status PD-01 confirmed --on 2026-02-01", actor="qa.lead")
    assert (
        err_status(seeded, "csperiod status PD-01 allocated --on 2026-02-02", actor="billing.lead")[
            1
        ]
        == "no_eligible_subscriptions"
    )
    assert ok(seeded, "csperiod show PD-01")["cs_period"]["status"] == "confirmed"
    # Voiding frees the window for a replacement period.
    ok(seeded, "csperiod status PD-01 void")
    replacement = cs_add_period(seeded, "PD-02")
    assert replacement["status"] == "draft"
    assert err_status(seeded, "csperiod status PD-02 settled")[1] == "bad_transition"
    assert err_status(seeded, "csperiod show PD-99")[0] == 1
    assert err_status(seeded, "cscredit show PD-02 SS-99")[1] == "bill_credit_not_found"


def test_prorated_weights_and_largest_remainder(seeded: Runner) -> None:
    # Small garden: 10 shares, no carve-out, no fee or credit rate.
    cs_open_garden(
        seeded,
        **{
            "--capacity-kw": "10",
            "--low-income-carveout-percent": "0",
            "--max-subscriber-percent": "100",
            "--credit-rate-usd-per-kwh": "0",
            "--fee-usd-per-share-month": "0",
        },
    )
    for code in ("SUB-01", "SUB-02", "SUB-03"):
        cs_verified_subscriber(seeded, code)
    for sub, subscriber in (("SS-01", "SUB-01"), ("SS-02", "SUB-02"), ("SS-03", "SUB-03")):
        cs_active_subscription(seeded, sub, **{"--subscriber": subscriber, "--shares": "1"})
    # 3 of 10 shares over 30 days; 10.004 kWh gives a 3,001 Wh pool,
    # split 1001/1000/1000 by largest remainder, ties by code.
    cs_add_period(seeded, **{"--period-end": "2026-01-31", "--generated-kwh": "10.004"})
    ok(seeded, "csperiod status PD-01 confirmed --on 2026-01-31", actor="qa.lead")
    ok(seeded, "csperiod status PD-01 allocated --on 2026-02-01", actor="billing.lead")
    parts = [
        ok(seeded, f"cscredit show PD-01 {code}")["cs_bill_credit"]["allocated_wh"]
        for code in ("SS-01", "SS-02", "SS-03")
    ]
    assert parts == [1001, 1000, 1000] and sum(parts) == 3001


def test_mid_period_churn_prorates(seeded: Runner) -> None:
    cs_open_garden(seeded)
    cs_verified_subscriber(seeded, "SUB-01")
    cs_verified_subscriber(seeded, "SUB-02")
    cs_active_subscription(seeded, "SS-01", **{"--shares": "10"})
    cs_active_subscription(seeded, "SS-02", **{"--subscriber": "SUB-02", "--shares": "10"})
    # SS-01 churns halfway through a 30-day period: half the weight.
    ok(seeded, "cssubscription status SS-01 churned --on 2026-01-16 --reason moved")
    cs_add_period(seeded, **{"--period-end": "2026-01-31", "--generated-kwh": "10000"})
    ok(seeded, "csperiod status PD-01 confirmed --on 2026-01-31", actor="qa.lead")
    allocated = ok(seeded, "csperiod status PD-01 allocated --on 2026-02-01", actor="billing.lead")[
        "cs_period"
    ]
    # Weight 10x15 + 10x30 of 100x30 possible: pool 15% of 10,000 kWh.
    assert allocated["allocated_wh"] == 1_500_000
    churned = ok(seeded, "cscredit show PD-01 SS-01")["cs_bill_credit"]
    stayed = ok(seeded, "cscredit show PD-01 SS-02")["cs_bill_credit"]
    assert churned["allocated_wh"] == 500_000 and stayed["allocated_wh"] == 1_000_000
    # Fee prorates by active days: 10 shares x $1 x 15/30 = $5.
    assert churned["fee_cents"] == 500 and stayed["fee_cents"] == 1000
    # A pending credit voids second-person, not by the allocator.
    assert err_status(seeded, "cscredit void PD-01 SS-01", actor="billing.lead")[1] == (
        "segregation_of_duties"
    )
    voided = ok(seeded, "cscredit void PD-01 SS-01", actor="finance.lead")["cs_bill_credit"]
    assert voided["status"] == "void"


def test_negative_net_and_ledger_report(seeded: Runner) -> None:
    # High fee, low generation: net credit goes negative, unclamped.
    cs_open_garden(seeded, **{"--fee-usd-per-share-month": "50"})
    cs_verified_subscriber(seeded)
    cs_active_subscription(seeded, "SS-01", **{"--shares": "10"})
    cs_add_period(seeded, **{"--generated-kwh": "100"})
    ok(seeded, "csperiod status PD-01 confirmed --on 2026-02-01", actor="qa.lead")
    ok(seeded, "csperiod status PD-01 allocated --on 2026-02-02", actor="billing.lead")
    credit = ok(seeded, "cscredit show PD-01 SS-01")["cs_bill_credit"]
    # Pool 10% of 100 kWh = 10 kWh = $1 credit; fee 10 x $50 x 31/30.
    assert credit["credit_cents"] == 100 and credit["fee_cents"] == 51667
    assert credit["net_cents"] == -51567 and credit["amount_due_cents"] == 51567
    status, payload, _ = seeded("cscredit", "ledger", "--garden", "GD-01")
    assert status == 1
    ledger = payload["cs_credit_ledger"]  # type: ignore[index]
    assert ledger["has_negative_credits"] is True and ledger["negative_count"] == 1
    assert ledger["net_cents"] == -51567 and ledger["by_garden"][0]["garden"] == "GD-01"
    # Settled negative credit still cannot be applied.
    ok(seeded, "csperiod status PD-01 settled --on 2026-02-03", actor="finance.lead")
    assert (
        err_status(seeded, "cscredit apply PD-01 SS-01 --amount-usd 1" " --on 2026-02-10")[1]
        == "credit_overapplied"
    )
