"""Procurement report tests, split from test_procurement by focus."""

from __future__ import annotations

import pytest

from tests.conftest import Runner
from tests.test_procurement import (
    add_part,
    add_purchase,
    add_supplier,
    catalog,
    err,
    line_add,
    ok,
    placed_order,
    receive,
    stocked_supplier,
)


@pytest.fixture()
def stocked(seeded: Runner) -> Runner:
    """Seeded fleet plus SUP-01 cataloguing fuses and cables."""
    stocked_supplier(seeded)
    return seeded


@pytest.fixture()
def placed(stocked: Runner) -> Runner:
    """Stocked fleet with PO-01 approved and placed."""
    placed_order(stocked)
    return stocked


def test_purchase_overdue_report_exit_and_arithmetic(placed: Runner) -> None:
    add_purchase(placed, "PO-02", ordered="2026-01-20")
    line_add(placed, "FUSE-01", 4, code="PO-02")
    ok(placed, "purchase approve PO-02", actor="finance.lead")
    ok(placed, "purchase place PO-02")
    # PO-02 expected 2026-01-25 (5-day lead): not overdue on the 20th.
    status, payload, _ = placed("purchase", "overdue", "--as-of", "2026-01-20")
    assert status == 1
    report = payload["overdue_report"]  # type: ignore[index]
    assert report["overdue_count"] == 1
    assert report["overdue"][0]["code"] == "PO-01"
    assert report["overdue"][0]["days_overdue"] == 5
    assert report["outstanding_cents"] == 14600
    receive(placed, "GR-01", "FUSE-01:10,CABLE-01:7", on="2026-01-21")
    status, payload, _ = placed("purchase", "overdue", "--as-of", "2026-01-20")
    assert status == 0
    assert payload["overdue_report"]["overdue_count"] == 0  # type: ignore[index]
    status, _, text = placed("purchase", "overdue", "--as-of", "2026-02-01", as_json=False)
    assert status == 1 and "overdue_count: 1" in text
    status, payload, _ = placed(
        "purchase", "overdue", "--as-of", "2026-02-01", "--supplier", "SUP-01"
    )
    assert status == 1
    assert payload["overdue_report"]["overdue"][0]["code"] == "PO-02"  # type: ignore[index]


def test_supplier_lead_time_performance(stocked: Runner) -> None:
    add_supplier(stocked, "SUP-02", lead=3)
    placed_order(stocked)  # expected 2026-01-15, promised 14 days
    receive(stocked, "GR-01", "FUSE-01:10,CABLE-01:7", on="2026-01-19")  # 4 days late
    add_purchase(stocked, "PO-02", ordered="2026-02-01")
    line_add(stocked, "FUSE-01", 4, code="PO-02")  # expected 2026-02-06, promised 5
    ok(stocked, "purchase approve PO-02", actor="finance.lead")
    ok(stocked, "purchase place PO-02")
    receive(stocked, "GR-02", "FUSE-01:4", on="2026-02-05", purchase="PO-02")  # on time
    report = ok(stocked, "supplier performance --as-of 2026-03-01")["performance"]
    by_code = {row["supplier"]: row for row in report["suppliers"]}
    sup = by_code["SUP-01"]
    assert sup["orders_placed"] == 2
    assert sup["orders_received"] == 2
    assert sup["promised_lead_milli_days"] == 9500  # (14 + 5) / 2
    assert sup["actual_lead_milli_days"] == 11000  # (18 + 4) / 2
    assert sup["on_time_bp"] == 5000
    assert sup["late_orders"] == 1
    assert sup["avg_lateness_milli_days"] == 4000
    assert sup["worst_lateness_days"] == 4
    assert by_code["SUP-02"]["orders_placed"] == 0
    assert by_code["SUP-02"]["actual_lead_milli_days"] is None
    assert by_code["SUP-02"]["on_time_bp"] is None
    only = ok(stocked, "supplier performance --as-of 2026-03-01 --supplier SUP-02")
    assert only["performance"]["count"] == 1


def test_reorder_suggestion_arithmetic(stocked: Runner) -> None:
    # FUSE reorder 10, SUP-01 at 12.50 with 5-day lead and minimum 4.
    add_supplier(stocked, "SUP-02", lead=30)
    catalog(stocked, supplier="SUP-02", price="9.00")  # cheaper wins
    ok(stocked, "part receive STK-01 --part FUSE-01 --site SITE-01 --quantity 3")
    ok(stocked, "part receive STK-02 --part CABLE-01 --site SITE-01 --quantity 5")
    status, payload, _ = stocked("purchase", "reorder", "--as-of", "2026-02-01")
    assert status == 1
    report = payload["reorder_report"]  # type: ignore[index]
    # Cable balance 5 > reorder 2: only the fuse is suggested.
    assert report["suggestion_count"] == 1
    item = report["suggestions"][0]
    assert item["part"] == "FUSE-01"
    assert item["suggested_supplier"] == "SUP-02"
    assert item["balance"] == 3
    assert item["deficit"] == 7
    assert item["lead_time_days"] == 30
    assert item["lead_demand"] == 10  # ceil(10 * 30 / 30)
    # Target 10 + 10 = 20, balance 3, nothing on order: suggest 17.
    assert item["suggested_quantity"] == 17
    assert item["estimated_cost_cents"] == 17 * 900
    assert report["estimated_cost_cents"] == 15300


def test_reorder_net_of_open_orders_and_minimum(stocked: Runner) -> None:
    ok(stocked, "part receive STK-01 --part FUSE-01 --site SITE-01 --quantity 8")
    placed_order(stocked)  # 10 fuses + 7 cables on order, none received
    status, payload, _ = stocked("purchase", "reorder", "--as-of", "2026-02-01")
    report = payload["reorder_report"]  # type: ignore[index]
    fuse = next(i for i in report["suggestions"] if i["part"] == "FUSE-01")
    # Lead demand ceil(10*5/30)=2, target 12, gross 4, on order 10: covered.
    assert fuse["lead_demand"] == 2
    assert fuse["on_order_quantity"] == 10
    assert fuse["suggested_quantity"] == 0
    assert fuse["covered_by_open_order"] is True
    assert status == 0  # nothing actionable
    # Cancel the order: gross 4 rounds to the minimum order of 4.
    ok(stocked, "purchase cancel PO-01")
    status, payload, _ = stocked("purchase", "reorder", "--as-of", "2026-02-01")
    assert status == 1
    fuse = payload["reorder_report"]["suggestions"][0]  # type: ignore[index]
    assert fuse["suggested_quantity"] == 4
    assert fuse["estimated_cost_cents"] == 4 * 1250


def test_reorder_without_supplier(seeded: Runner) -> None:
    add_part(seeded, "ORPHAN-01", reorder=6)
    ok(seeded, "part receive STK-01 --part ORPHAN-01 --site SITE-01 --quantity 1")
    status, payload, _ = seeded("purchase", "reorder", "--as-of", "2026-02-01")
    assert status == 1
    item = payload["reorder_report"]["suggestions"][0]  # type: ignore[index]
    assert item["suggested_supplier"] is None
    assert item["suggested_quantity"] == 5
    assert item["estimated_cost_cents"] is None


def test_purchase_spend_summary(placed: Runner) -> None:
    receive(placed, "GR-01", "FUSE-01:4", on="2026-01-10")
    add_purchase(placed, "PO-DRAFT", ordered="2026-01-05")
    line_add(placed, "CABLE-01", 10, code="PO-DRAFT")
    add_purchase(placed, "PO-LATE", ordered="2026-03-01")
    report = ok(placed, "purchase spend --from 2026-01-01 --to 2026-01-31")["spend_report"]
    assert report["orders"] == 2
    assert report["committed_cents"] == 14600
    assert report["received_value_cents"] == 5000
    assert report["outstanding_cents"] == 9600
    by_status = {row["status"]: row for row in report["by_status"]}
    assert by_status["partially_received"]["total_cents"] == 14600
    assert by_status["draft"]["total_cents"] == 3000
    assert report["by_supplier"][0]["supplier"] == "SUP-01"
    assert err(placed, "purchase spend --from 2026-02-01 --to 2026-01-01") == (
        2,
        "bad_period",
    )
