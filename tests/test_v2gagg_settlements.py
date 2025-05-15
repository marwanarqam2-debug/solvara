"""Aggregator settlements and member allocations: the money split."""

from __future__ import annotations

from tests.conftest import Runner, err, ok
from tests.test_v2gagg_pools import trading_pool

SETTLE = (
    "v2gaggsettle add {code} --pool POOL-01 --starts-on {starts}"
    " --ends-on {ends} --exported-kwh {exported} --imported-kwh {imported}"
    " --energy-revenue-usd {revenue} --availability-usd {availability}"
    " --imbalance-penalty-usd {penalty}"
)
ALLOC = (
    "v2gaggalloc add {code} --settlement {settlement} --member {member}"
    " --exported-kwh {exported} --availability-minutes {minutes}"
    " --gross-share-usd {share}{degradation}"
)


def add_settlement(
    run: Runner,
    code: str = "SET-01",
    starts: str = "2026-02-01",
    ends: str = "2026-03-01",
    exported: str = "1000",
    imported: str = "100",
    revenue: str = "300",
    availability: str = "100",
    penalty: str = "20",
):
    return ok(
        run,
        SETTLE.format(
            code=code,
            starts=starts,
            ends=ends,
            exported=exported,
            imported=imported,
            revenue=revenue,
            availability=availability,
            penalty=penalty,
        ),
    )["v2gagg_settlement"]


def confirm_settlement(run: Runner, code: str = "SET-01") -> None:
    ok(run, f"v2gaggsettle status {code} confirmed --on 2026-03-02", actor="finance.lead")


def add_allocation(
    run: Runner,
    code: str = "ALLOC-01",
    settlement: str = "SET-01",
    member: str = "MEM-01",
    exported: str = "600",
    minutes: str = "35000",
    share: str = "230",
    degradation: str = "",
):
    return ok(
        run,
        ALLOC.format(
            code=code,
            settlement=settlement,
            member=member,
            exported=exported,
            minutes=minutes,
            share=share,
            degradation=degradation,
        ),
    )["v2gagg_allocation"]


def test_settlement_money_split(seeded: Runner) -> None:
    trading_pool(seeded)
    settlement = add_settlement(seeded)
    assert settlement["status"] == "draft"
    # Gross $400, 10% aggregator fee, $20 penalty: $340 to split.
    assert settlement["gross_cents"] == 40_000
    assert settlement["fee_cents"] == 4_000
    assert settlement["net_distributable_cents"] == 34_000
    assert settlement["unallocated_cents"] == 34_000
    assert settlement["net_exported_wh"] == 900_000
    assert settlement["revenue_milli_cents_per_kwh"] == 30_000
    listed = ok(seeded, "v2gaggsettle list --pool POOL-01 --status draft")["v2gagg_settlements"]
    assert [row["code"] for row in listed] == ["SET-01"]


def test_settlement_guards(seeded: Runner) -> None:
    trading_pool(seeded)
    add_settlement(seeded)
    overlap = SETTLE.format(
        code="SET-02",
        starts="2026-02-15",
        ends="2026-03-15",
        exported="10",
        imported="0",
        revenue="3",
        availability="0",
        penalty="0",
    )
    assert err(seeded, overlap) == "v2gagg_settlement_overlap"
    penalty = SETTLE.format(
        code="SET-02",
        starts="2026-03-01",
        ends="2026-04-01",
        exported="10",
        imported="0",
        revenue="3",
        availability="0",
        penalty="99",
    )
    assert err(seeded, penalty) == "v2gagg_penalty_exceeds_revenue"
    phantom = SETTLE.format(
        code="SET-02",
        starts="2026-03-01",
        ends="2026-04-01",
        exported="0",
        imported="0",
        revenue="3",
        availability="0",
        penalty="0",
    )
    assert err(seeded, phantom) == "v2gagg_revenue_without_export"
    backwards = SETTLE.format(
        code="SET-02",
        starts="2026-04-01",
        ends="2026-03-01",
        exported="0",
        imported="0",
        revenue="0",
        availability="0",
        penalty="0",
    )
    assert err(seeded, backwards) == "v2gagg_period_invalid"
    # Recorder cannot confirm; confirmation cannot predate period end.
    assert err(seeded, "v2gaggsettle status SET-01 confirmed --on 2026-03-02") == (
        "segregation_of_duties"
    )
    assert (
        err(
            seeded,
            "v2gaggsettle status SET-01 confirmed --on 2026-02-15",
            actor="finance.lead",
        )
        == "v2gagg_confirmed_before_period_end"
    )
    # No allocations against a draft settlement.
    early = ALLOC.format(
        code="ALLOC-01",
        settlement="SET-01",
        member="MEM-01",
        exported="600",
        minutes="35000",
        share="230",
        degradation="",
    )
    assert err(seeded, early) == "v2gagg_settlement_not_confirmed"


def test_allocation_caps_and_degradation(seeded: Runner) -> None:
    trading_pool(seeded)
    add_settlement(seeded)
    confirm_settlement(seeded)
    allocation = add_allocation(seeded)
    # Degradation defaults to the pool rate: 600 kWh at $0.05 = $30.
    assert allocation["degradation_cents"] == 3_000
    assert allocation["net_cents"] == 20_000 and allocation["net_usd"] == "200.00"
    assert allocation["period_minutes"] == 40_320  # 28 days of February
    assert allocation["meets_availability_target"] is True
    duplicate = ALLOC.format(
        code="ALLOC-02",
        settlement="SET-01",
        member="MEM-01",
        exported="1",
        minutes="1",
        share="1",
        degradation="",
    )
    assert err(seeded, duplicate) == "v2gagg_allocation_exists"
    too_much_energy = ALLOC.format(
        code="ALLOC-02",
        settlement="SET-01",
        member="MEM-02",
        exported="500",
        minutes="30000",
        share="160",
        degradation="",
    )
    assert err(seeded, too_much_energy) == "v2gagg_allocation_energy_exceeds_settlement"
    too_much_money = ALLOC.format(
        code="ALLOC-02",
        settlement="SET-01",
        member="MEM-02",
        exported="400",
        minutes="30000",
        share="200",
        degradation="",
    )
    assert err(seeded, too_much_money) == "v2gagg_allocation_exceeds_net"
    too_available = ALLOC.format(
        code="ALLOC-02",
        settlement="SET-01",
        member="MEM-02",
        exported="400",
        minutes="99999",
        share="160",
        degradation="",
    )
    assert err(seeded, too_available) == "v2gagg_availability_exceeds_period"
    eaten = ALLOC.format(
        code="ALLOC-02",
        settlement="SET-01",
        member="MEM-02",
        exported="400",
        minutes="30000",
        share="10",
        degradation=" --degradation-usd 20",
    )
    assert err(seeded, eaten) == "v2gagg_degradation_exceeds_share"
    second = add_allocation(
        seeded,
        code="ALLOC-02",
        member="MEM-02",
        exported="400",
        minutes="30000",
        share="160",
    )
    assert second["net_cents"] == 14_000
    settlement = ok(seeded, "v2gaggsettle show SET-01")["v2gagg_settlement"]
    assert settlement["allocated_cents"] == 34_000
    assert settlement["unallocated_cents"] == 0
    assert settlement["allocation_coverage_bp"] == 10_000
    assert settlement["unpaid_allocations"] == 2


def test_allocation_approval_and_settlement_payment(seeded: Runner) -> None:
    trading_pool(seeded)
    add_settlement(seeded)
    confirm_settlement(seeded)
    add_allocation(seeded)
    add_allocation(
        seeded,
        code="ALLOC-02",
        member="MEM-02",
        exported="400",
        minutes="30000",
        share="160",
    )
    # Fully allocated but unpaid: the period cannot close yet.
    assert err(seeded, "v2gaggsettle status SET-01 paid") == (
        "v2gagg_settlement_not_fully_allocated"
    )
    assert err(seeded, "v2gaggsettle status SET-01 void") == ("v2gagg_settlement_allocations_open")
    assert err(seeded, "v2gaggalloc status ALLOC-01 approved --on 2026-03-03") == (
        "segregation_of_duties"
    )
    for code in ("ALLOC-01", "ALLOC-02"):
        ok(seeded, f"v2gaggalloc status {code} approved --on 2026-03-03", actor="finance.lead")
        ok(seeded, f"v2gaggalloc status {code} paid")
    paid = ok(seeded, "v2gaggsettle status SET-01 paid")["v2gagg_settlement"]
    assert paid["status"] == "paid" and paid["unpaid_allocations"] == 0
    assert err(seeded, "v2gaggalloc status ALLOC-01 held") == "bad_transition"
    listed = ok(seeded, "v2gaggalloc list --settlement SET-01 --status paid")["v2gagg_allocations"]
    assert [row["code"] for row in listed] == ["ALLOC-01", "ALLOC-02"]
