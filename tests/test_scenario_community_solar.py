"""End-to-end community-solar month: enrollment to applied credits.

A garden month crosses five registers and four pairs of hands:
subscribers verify, subscriptions activate against the carve-out
and concentration caps, a generation period is confirmed,
allocated and settled by three different people, and the resulting
bill credits are applied against subscriber accounts.  The
invariant is conservation: allocated watt-hours sum to the
subscribed share of generation, credit minus fee is net on every
row and in the ledger, and applied plus outstanding re-adds to net.
"""

from tests.conftest import (
    Runner,
    cs_active_subscription,
    cs_add_period,
    cs_open_garden,
    cs_verified_subscriber,
    err,
    ok,
)


def _enroll_three(run: Runner) -> None:
    cs_open_garden(run)
    cs_verified_subscriber(run, "SUB-01")
    cs_verified_subscriber(run, "SUB-02")
    cs_verified_subscriber(run, "SUB-03", "low_income")
    cs_active_subscription(run, "SS-01", **{"--shares": "10"})
    cs_active_subscription(run, "SS-02", **{"--subscriber": "SUB-02", "--shares": "30"})
    cs_active_subscription(run, "SS-03", **{"--subscriber": "SUB-03", "--shares": "10"})


def _run_period(run: Runner, code: str = "PD-01", **over: str) -> dict:  # type: ignore[type-arg]
    cs_add_period(run, code, **over)
    # Confirm, allocate and settle are three segregated steps after
    # the creator: no hand may do two of them.
    assert err(run, f"csperiod status {code} confirmed --on 2026-02-01") == (
        "segregation_of_duties"
    )
    ok(run, f"csperiod status {code} confirmed --on 2026-02-01", actor="qa.lead")
    assert (
        err(run, f"csperiod status {code} allocated --on 2026-02-02", actor="qa.lead")
        == "segregation_of_duties"
    )
    assert ok(run, f"cscredit list --period {code}")["count"] == 0
    allocated = ok(run, f"csperiod status {code} allocated --on 2026-02-02", actor="billing.lead")[
        "cs_period"
    ]
    assert (
        err(run, f"csperiod status {code} settled --on 2026-02-03", actor="billing.lead")
        == "segregation_of_duties"
    )
    ok(run, f"csperiod status {code} settled --on 2026-02-03", actor="finance.lead")
    return allocated


def _credits(run: Runner, period: str = "PD-01") -> list[dict]:  # type: ignore[type-arg]
    listed = ok(run, f"cscredit list --period {period}")
    return listed["cs_bill_credits"]


def test_garden_month_conserves_energy_and_money(seeded: Runner) -> None:
    _enroll_three(seeded)
    allocated = _run_period(seeded)
    # 50 of 100 shares subscribed: half the 10,000 kWh is allocated,
    # the rest stays explicitly unallocated rather than vanishing.
    assert allocated["allocated_wh"] == 5_000_000
    assert allocated["unallocated_wh"] == 5_000_000
    assert allocated["allocated_wh"] + allocated["unallocated_wh"] == 10_000_000

    credits = _credits(seeded)
    assert len(credits) == 3
    assert sum(credit["allocated_wh"] for credit in credits) == allocated["allocated_wh"]
    for credit in credits:
        assert credit["net_cents"] == credit["credit_cents"] - credit["fee_cents"]
        assert credit["status"] == "settled"
    # $500 of credit at 10c/kWh, fees prorated over the 31-day month.
    assert sum(credit["credit_cents"] for credit in credits) == 50_000
    assert sum(credit["fee_cents"] for credit in credits) == 5_166
    assert sum(credit["net_cents"] for credit in credits) == 44_834

    ledger = ok(seeded, "cscredit ledger --garden GD-01")["cs_credit_ledger"]
    assert ledger["credit_count"] == 3
    assert ledger["net_cents"] == 44_834
    assert ledger["applied_cents"] == 0
    assert ledger["outstanding_cents"] == ledger["net_cents"]
    assert ledger["has_negative_credits"] is False

    # Apply one credit in full and another in part; the ledger and
    # the subscriber accounts must move by exactly those amounts.
    ok(seeded, "cscredit apply PD-01 SS-01 --amount-usd 89.67 --on 2026-02-10")
    partial = ok(seeded, "cscredit apply PD-01 SS-02 --amount-usd 100 --on 2026-02-10")[
        "cs_bill_credit"
    ]
    assert partial["status"] == "partially_applied"
    assert partial["applied_cents"] + partial["remaining_cents"] == partial["net_cents"]
    ledger = ok(seeded, "cscredit ledger --garden GD-01")["cs_credit_ledger"]
    assert ledger["applied_cents"] == 8_967 + 10_000
    assert ledger["applied_cents"] + ledger["outstanding_cents"] == ledger["net_cents"]
    subscriber = ok(seeded, "cssubscriber show SUB-01")["cs_subscriber"]
    assert subscriber["applied_credit_cents"] == 8_967
    # Over-applying the remainder refuses instead of clamping.
    assert err(seeded, "cscredit apply PD-01 SS-02 --amount-usd 169.01 --on 2026-02-11") == (
        "credit_overapplied"
    )


def test_mid_period_churn_and_replacement_prorate(seeded: Runner) -> None:
    cs_open_garden(seeded)
    cs_verified_subscriber(seeded, "SUB-01")
    cs_verified_subscriber(seeded, "SUB-02")
    cs_active_subscription(seeded, "SS-01", **{"--shares": "10"})
    cs_active_subscription(seeded, "SS-02", **{"--subscriber": "SUB-02", "--shares": "10"})
    # SS-01 churns halfway through a 30-day period and a replacement
    # subscriber takes the same shares from that day.
    ok(seeded, "cssubscription status SS-01 churned --on 2026-01-16 --reason Moved")
    cs_verified_subscriber(seeded, "SUB-04")
    cs_active_subscription(
        seeded,
        "SS-04",
        on="2026-01-16",
        **{"--subscriber": "SUB-04", "--shares": "10", "--starts-on": "2026-01-16"},
    )
    cs_add_period(seeded, **{"--period-end": "2026-01-31", "--generated-kwh": "9000"})
    ok(seeded, "csperiod status PD-01 confirmed --on 2026-01-31", actor="qa.lead")
    allocated = ok(seeded, "csperiod status PD-01 allocated --on 2026-02-01", actor="billing.lead")[
        "cs_period"
    ]
    # Share-days 150 + 300 + 150 of 3,000 possible: a 20% pool.
    assert allocated["allocated_wh"] == 1_800_000
    by_subscription = {c["subscription"]: c for c in _credits(seeded)}
    assert by_subscription["SS-01"]["allocated_wh"] == 450_000
    assert by_subscription["SS-02"]["allocated_wh"] == 900_000
    assert by_subscription["SS-04"]["allocated_wh"] == 450_000
    # Fees prorate by active days too: half a month, half the fee.
    assert by_subscription["SS-01"]["fee_cents"] == 500
    assert by_subscription["SS-02"]["fee_cents"] == 1_000
    assert by_subscription["SS-04"]["fee_cents"] == 500
    assert sum(c["net_cents"] for c in by_subscription.values()) == 16_000


def test_voided_credit_leaves_the_ledger(seeded: Runner) -> None:
    _enroll_three(seeded)
    cs_add_period(seeded)
    ok(seeded, "csperiod status PD-01 confirmed --on 2026-02-01", actor="qa.lead")
    ok(seeded, "csperiod status PD-01 allocated --on 2026-02-02", actor="billing.lead")
    # A pending credit voids second-person, never by its allocator.
    assert err(seeded, "cscredit void PD-01 SS-03", actor="billing.lead") == (
        "segregation_of_duties"
    )
    voided = ok(seeded, "cscredit void PD-01 SS-03", actor="finance.lead")["cs_bill_credit"]
    assert voided["status"] == "void"
    ok(seeded, "csperiod status PD-01 settled --on 2026-02-03", actor="finance.lead")
    # The ledger counts only live credits: the voided low-income
    # share is out of every total, not netted against the others.
    ledger = ok(seeded, "cscredit ledger --garden GD-01")["cs_credit_ledger"]
    assert ledger["credit_count"] == 2
    assert ledger["allocated_wh"] == 4_000_000
    assert ledger["net_cents"] == 8_967 + 26_900
    assert err(seeded, "cscredit apply PD-01 SS-03 --amount-usd 1 --on 2026-02-10") == (
        "credit_not_settled"
    )


def test_second_garden_month_accumulates_in_the_ledger(seeded: Runner) -> None:
    _enroll_three(seeded)
    _run_period(seeded)
    january = ok(seeded, "cscredit ledger --garden GD-01")["cs_credit_ledger"]
    # February: the same subscriptions, 8,000 kWh generated, and the
    # segregated confirm/allocate/settle chain runs again in March.
    cs_add_period(
        seeded,
        "PD-02",
        **{
            "--period-start": "2026-02-01",
            "--period-end": "2026-03-01",
            "--generated-kwh": "8000",
        },
    )
    ok(seeded, "csperiod status PD-02 confirmed --on 2026-03-01", actor="qa.lead")
    allocated = ok(seeded, "csperiod status PD-02 allocated --on 2026-03-02", actor="billing.lead")[
        "cs_period"
    ]
    assert allocated["allocated_wh"] == 4_000_000
    ok(seeded, "csperiod status PD-02 settled --on 2026-03-03", actor="finance.lead")
    february = _credits(seeded, "PD-02")
    assert sum(credit["allocated_wh"] for credit in february) == 4_000_000
    # 28-day fees: 50 shares at $1 prorated 28/30 is $46.66 after per-credit rounding.
    assert sum(credit["fee_cents"] for credit in february) == 4_666
    assert sum(credit["credit_cents"] for credit in february) == 40_000
    # The ledger is cumulative across months, and a windowed ledger
    # isolates February without touching January's totals.
    ledger = ok(seeded, "cscredit ledger --garden GD-01")["cs_credit_ledger"]
    assert ledger["credit_count"] == 6
    assert ledger["net_cents"] == january["net_cents"] + 40_000 - 4_666
    assert ledger["outstanding_cents"] == ledger["net_cents"]
    windowed = ok(seeded, "cscredit ledger --garden GD-01 --from 2026-02-01 --to 2026-02-28")[
        "cs_credit_ledger"
    ]
    assert windowed["credit_count"] == 3
    assert windowed["net_cents"] == 40_000 - 4_666
