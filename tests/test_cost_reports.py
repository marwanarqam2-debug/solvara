"""Cost report depth: window boundaries, void/estimated, shares.

``cost_reports`` aggregates entries by status, kind and contractor.
Only actual/approved money reaches the kind and contractor splits;
estimated and void entries are reported in their own totals and
nowhere else. The incurred-on window is inclusive at both ends, and
contractor shares order by spend, then code.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from solvara import cost_reports
from solvara.costing import COST_KINDS
from solvara.errors import NotFoundError, ValidationError
from solvara.store import Store
from tests.conftest import Runner, ok
from tests.test_costing import add_contractor, add_entry, add_work


def test_empty_period_report_shape(seeded: Runner, db_path: Path) -> None:
    with Store(db_path) as store:
        report = cost_reports.cost_report(store, from_on="2026-02-01", to_on="2026-02-28")
    assert report["entries"] == 0
    assert report["estimated_cents"] == 0
    assert report["actual_cents"] == 0
    assert report["approved_cents"] == 0
    assert report["unapproved_cents"] == 0
    assert report["void_cents"] == 0
    assert report["internal_cents"] == 0
    assert report["contractor_cents"] == 0
    assert report["contractors"] == []
    assert report["by_kind"] == [{"kind": kind, "actual_cents": 0} for kind in COST_KINDS]
    assert report["site"] is None


def test_window_is_inclusive_and_void_estimated_stay_out_of_splits(
    seeded: Runner, db_path: Path
) -> None:
    add_work(seeded)
    add_contractor(seeded)
    # On the first and last day of the window: both count.
    add_entry(seeded, "CST-01", on="2026-02-01", extra="--contractor CON-01 --status actual")
    add_entry(
        seeded, "CST-02", kind="parts", rate="20", on="2026-02-28", extra="--status actual"
    )
    # One day outside on each side: neither counts.
    add_entry(seeded, "CST-03", rate="99", on="2026-01-31", extra="--status actual")
    add_entry(seeded, "CST-04", rate="99", on="2026-03-01", extra="--status actual")
    # Estimated and void inside the window: own totals only.
    add_entry(seeded, "CST-05", rate="70", on="2026-02-10", extra="--contractor CON-01")
    add_entry(seeded, "CST-06", kind="travel", rate="30", on="2026-02-10", extra="--status actual")
    ok(seeded, "cost void CST-06")
    with Store(db_path) as store:
        report = cost_reports.cost_report(
            store, from_on="2026-02-01", to_on="2026-02-28", site_code="SITE-01"
        )
    assert report["entries"] == 4
    assert report["actual_cents"] == 7_000  # 5000 labour + 2000 parts
    assert report["unapproved_cents"] == 7_000
    assert report["approved_cents"] == 0
    assert report["estimated_cents"] == 7_000
    assert report["void_cents"] == 3_000
    assert report["internal_cents"] == 2_000
    assert report["contractor_cents"] == 5_000
    by_kind = {item["kind"]: item["actual_cents"] for item in report["by_kind"]}
    assert by_kind["labour"] == 5_000
    assert by_kind["parts"] == 2_000
    assert by_kind["travel"] == 0  # voided, so no kind split
    assert report["contractors"] == [
        {"contractor": "CON-01", "actual_cents": 5_000, "share_bp": 7143}
    ]


def test_contractor_shares_order_by_spend_then_code(seeded: Runner, db_path: Path) -> None:
    add_work(seeded)
    add_contractor(seeded, "CON-B")
    add_contractor(seeded, "CON-A")
    add_contractor(seeded, "CON-C")
    add_entry(seeded, "CST-01", rate="30", extra="--contractor CON-B --status actual")
    add_entry(seeded, "CST-02", rate="30", extra="--contractor CON-A --status actual")
    add_entry(seeded, "CST-03", rate="40", extra="--contractor CON-C --status actual")
    with Store(db_path) as store:
        report = cost_reports.cost_report(store, from_on="2026-02-01", to_on="2026-02-28")
    assert [row["contractor"] for row in report["contractors"]] == ["CON-C", "CON-A", "CON-B"]
    shares = {row["contractor"]: row["share_bp"] for row in report["contractors"]}
    assert shares == {"CON-C": 4000, "CON-A": 3000, "CON-B": 3000}
    assert report["internal_cents"] == 0


def test_performance_insurance_boundary_and_negative_variance(
    seeded: Runner, db_path: Path
) -> None:
    add_contractor(seeded, extra="--insurance-expiry-on 2026-06-30")
    add_work(seeded)
    add_entry(seeded, "CST-E1", quantity="10", rate="50", extra="--contractor CON-01")
    add_entry(
        seeded, "CST-A1", quantity="8", rate="50", extra="--contractor CON-01 --status actual"
    )
    with Store(db_path) as store:
        on_expiry = cost_reports.contractor_performance(store, "CON-01", as_of="2026-06-30")
        day_after = cost_reports.contractor_performance(store, "CON-01", as_of="2026-07-01")
    assert on_expiry["insurance_expired"] is False  # expiry day still covered
    assert day_after["insurance_expired"] is True
    assert on_expiry["estimated_cents"] == 50_000
    assert on_expiry["actual_cents"] == 40_000
    assert on_expiry["cost_variance_cents"] == -10_000
    assert on_expiry["cost_variance_bp"] == -2000
    assert on_expiry["assignments"] == 0
    assert on_expiry["on_time_bp"] is None


def test_performance_counts_completed_work_once(seeded: Runner, db_path: Path) -> None:
    add_contractor(seeded)
    add_work(
        seeded,
        "WO-01",
        "--scheduled-start 2026-01-01T00:00:00Z --scheduled-end 2027-06-01T00:00:00Z",
    )
    ok(
        seeded,
        "assignment add ASG-01 --work-order WO-01 --contractor CON-01 --starts-on 2026-01-05",
    )
    ok(seeded, "assignment status ASG-01 completed")
    ok(
        seeded,
        "assignment add ASG-02 --work-order WO-01 --contractor CON-01 --starts-on 2026-02-01",
    )
    ok(seeded, "assignment status ASG-02 cancelled")
    ok(seeded, "work status WO-01 in_progress")
    ok(seeded, "work status WO-01 completed --note Done")
    with Store(db_path) as store:
        performance = cost_reports.contractor_performance(store, "CON-01", as_of="2026-07-01")
    assert performance["assignments"] == 2
    assert performance["completed_assignments"] == 1
    assert performance["cancelled_assignments"] == 1
    assert performance["open_assignments"] == 0
    # Two assignments, one work order: completed work counts once.
    assert performance["completed_work_orders"] == 1
    assert performance["on_time_assessed"] == 1
    assert performance["on_time"] == 1
    assert performance["on_time_bp"] == 10_000


def test_cost_report_error_paths(seeded: Runner, db_path: Path) -> None:
    add_contractor(seeded)
    with Store(db_path) as store:
        with pytest.raises(ValidationError) as reversed_window:
            cost_reports.cost_report(store, from_on="2026-03-01", to_on="2026-02-01")
        assert reversed_window.value.code == "bad_period"
        with pytest.raises(ValidationError):
            cost_reports.cost_report(store, from_on="2026-02-30", to_on="2026-03-01")
        with pytest.raises(NotFoundError):
            cost_reports.cost_report(
                store, from_on="2026-02-01", to_on="2026-02-28", site_code="SITE-99"
            )
        with pytest.raises(NotFoundError):
            cost_reports.contractor_performance(store, "CON-99", as_of="2026-07-01")
        with pytest.raises(ValidationError):
            cost_reports.contractor_performance(store, "CON-01", as_of="July")
    # A single-day window is legal.
    with Store(db_path) as store:
        one_day = cost_reports.cost_report(store, from_on="2026-02-01", to_on="2026-02-01")
    assert one_day["from"] == one_day["to"] == "2026-02-01"
