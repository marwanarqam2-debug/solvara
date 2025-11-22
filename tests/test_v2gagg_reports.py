"""Aggregator pool report, held money and cross-entity guards."""

from __future__ import annotations

from solvara.schema import SCHEMA_VERSION
from tests.conftest import Runner, err, ok
from tests.test_v2gagg_pools import add_member, add_pool, add_vehicle, trading_pool
from tests.test_v2gagg_settlements import add_allocation, add_settlement, confirm_settlement


def settled_pool(run: Runner) -> None:
    trading_pool(run)
    add_settlement(run)
    confirm_settlement(run)
    add_allocation(run)


def test_schema_version_is_71() -> None:
    assert SCHEMA_VERSION == 80
    assert SCHEMA_VERSION == 80
    assert SCHEMA_VERSION == 80
    assert SCHEMA_VERSION == 80


def test_pool_report_totals(seeded: Runner) -> None:
    settled_pool(seeded)
    report = ok(seeded, "v2gaggpool report --site SITE-01 --as-of 2026-03-05")["v2gagg_pool_report"]
    assert report["pool_count"] == 1 and report["active_count"] == 1
    assert report["active_members"] == 2
    assert report["active_export_limit_w"] == 40_000
    assert report["exported_wh"] == 1_000_000
    assert report["net_distributable_cents"] == 34_000
    assert report["allocated_cents"] == 20_000
    assert report["unallocated_cents"] == 14_000
    assert report["unpaid_allocations"] == 1 and report["held_allocations"] == 0
    assert report["has_v2gagg_concern"] is False
    row = report["pools"][0]
    assert row["pool"] == "POOL-01" and row["allocation_coverage_bp"] == 5882
    status, _, text = seeded(
        "v2gaggpool", "report", "--as-of", "2026-03-05", actor="ops.lead", as_json=False
    )
    assert status == 0 and "1 aggregator pools" in text and "POOL-01" in text


def test_held_allocation_is_a_concern(seeded: Runner) -> None:
    settled_pool(seeded)
    ok(seeded, "v2gaggalloc status ALLOC-01 held")
    status, payload, _ = seeded("v2gaggpool", "report", "--as-of", "2026-03-05", actor="ops.lead")
    assert status == 1
    report = payload["v2gagg_pool_report"]  # type: ignore[index]
    assert report["held_allocations"] == 1 and report["concern_count"] == 1
    assert report["has_v2gagg_concern"] is True
    # Held money can be released back to pending, then voided, which
    # frees the allocation caps for a corrected share.
    ok(seeded, "v2gaggalloc status ALLOC-01 pending")
    ok(seeded, "v2gaggalloc status ALLOC-01 void")
    settlement = ok(seeded, "v2gaggsettle show SET-01")["v2gagg_settlement"]
    assert settlement["allocated_cents"] == 0
    assert settlement["unallocated_cents"] == 34_000


def test_below_min_members_is_a_concern(seeded: Runner) -> None:
    trading_pool(seeded)
    ok(seeded, "v2gaggmember status MEM-02 suspended --on 2026-02-01", actor="finance.lead")
    status, payload, _ = seeded("v2gaggpool", "report", "--as-of", "2026-02-05", actor="ops.lead")
    assert status == 1
    report = payload["v2gagg_pool_report"]  # type: ignore[index]
    assert report["pools"][0]["below_min_members"] is True
    assert report["has_v2gagg_concern"] is True


def test_cross_entity_guards(seeded: Runner) -> None:
    settled_pool(seeded)
    # Member with an unpaid allocation cannot withdraw.
    assert err(seeded, "v2gaggmember status MEM-01 withdrawn") == ("v2gagg_member_allocations_open")
    # Pool with a confirmed settlement cannot close.
    assert err(seeded, "v2gaggpool status POOL-01 closed") == ("v2gagg_pool_settlements_open")
    # A member of another pool cannot share this settlement.
    add_vehicle(seeded, "EV-03")
    add_pool(seeded, code="POOL-02", minimum="1")
    add_member(seeded, code="MEM-03", pool="POOL-02", vehicle="EV-03")
    ok(seeded, "v2gaggmember status MEM-03 active --on 2026-01-03", actor="finance.lead")
    assert (
        err(
            seeded,
            "v2gaggalloc add ALLOC-09 --settlement SET-01 --member MEM-03"
            " --exported-kwh 10 --availability-minutes 100 --gross-share-usd 5",
        )
        == "v2gagg_member_wrong_pool"
    )


def test_void_settlement_frees_the_period(seeded: Runner) -> None:
    trading_pool(seeded)
    add_settlement(seeded)
    ok(seeded, "v2gaggsettle status SET-01 void")
    replacement = add_settlement(seeded, code="SET-02")
    assert replacement["status"] == "draft"
    report = ok(seeded, "v2gaggpool report --as-of 2026-03-05")["v2gagg_pool_report"]
    assert report["pools"][0]["draft_settlements"] == 1
    assert report["net_distributable_cents"] == 0
