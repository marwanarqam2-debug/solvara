"""Budget report depth: variance phasing and the overspend roll-up.

Allocated-to-date phases by whole months through the as-of month,
actuals stop at the as-of day, and the forecast is actuals plus
allocations still to come -- so early overspending pushes the
forecast above the budget total. Categories with no allocation
report a null variance ratio rather than dividing by zero, and
the overspend report only judges approved or locked baselines.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from solvara import budget_reports
from solvara.errors import NotFoundError, ValidationError
from solvara.store import Store
from tests.conftest import Runner, add_second_site, ok
from tests.test_budgets import add_budget
from tests.test_costing import add_entry, add_work


def _variance_seed(run: Runner) -> None:
    # 1200 total: labour 600 in January, parts 600 in February.
    add_budget(run, amount="1200")
    ok(run, "budget allocate BUD-01 --category labour --month 1 --amount-usd 600")
    ok(run, "budget allocate BUD-01 --category parts --month 2 --amount-usd 600")
    ok(run, "budget approve BUD-01", actor="finance.lead")
    add_work(run)
    # Labour on the as-of day itself counts; February labour does not
    # count in a January report. Parts overspends its January phase
    # (zero) and equipment folds into the unallocated "other".
    add_entry(run, "CST-L1", rate="150", on="2026-01-31", extra="--status actual")
    add_entry(run, "CST-L2", rate="50", on="2026-02-01", extra="--status actual")
    add_entry(run, "CST-P1", kind="parts", rate="700", on="2026-01-15", extra="--status actual")
    add_entry(run, "CST-EQ", kind="equipment", rate="30", on="2026-01-20", extra="--status actual")
    # Estimates and voided actuals are not actuals.
    add_entry(run, "CST-EST", rate="999", on="2026-01-10")
    add_entry(run, "CST-VOID", kind="parts", rate="500", on="2026-01-25", extra="--status actual")
    ok(run, "cost void CST-VOID")


def test_variance_january_phasing_forecast_and_categories(seeded: Runner, db_path: Path) -> None:
    _variance_seed(seeded)
    with Store(db_path) as store:
        report = budget_reports.budget_variance(store, "BUD-01", as_of="2026-01-31")
    assert report["through_month"] == 1 and report["status"] == "approved"
    assert report["allocated_cents"] == 120_000
    assert report["allocated_to_date_cents"] == 60_000
    assert report["actual_cents"] == 88_000  # 150 + 700 + 30, in cents
    assert report["variance_cents"] == -28_000
    assert report["variance_bp"] == -4667  # -28000/60000, half-up
    assert report["remaining_cents"] == 32_000
    # Actuals plus the February allocation still to come.
    assert report["forecast_cents"] == 148_000
    assert report["overspent"] is True
    assert report["overspent_categories"] == ["parts", "other"]
    categories = {row["category"]: row for row in report["categories"]}
    assert [row["category"] for row in report["categories"]] == [
        "labour",
        "parts",
        "contractors",
        "insurance",
        "land",
        "other",
    ]
    labour = categories["labour"]
    assert labour["allocated_to_date_cents"] == 60_000
    assert labour["actual_cents"] == 15_000 and labour["overspent"] is False
    assert labour["forecast_cents"] == 15_000  # nothing phased later
    parts = categories["parts"]
    assert parts["allocated_to_date_cents"] == 0
    assert parts["variance_bp"] is None  # no phase, no ratio
    assert parts["forecast_cents"] == 130_000  # 700 spent + 600 to come
    for name in ("contractors", "insurance", "land"):
        row = categories[name]
        assert row["allocated_cents"] == 0 and row["actual_cents"] == 0
        assert row["variance_bp"] is None and row["overspent"] is False
    months = {row["month"]: row for row in report["months"]}
    assert months[1] == {"month": 1, "allocated_cents": 60_000, "actual_cents": 88_000}
    assert months[2] == {"month": 2, "allocated_cents": 60_000, "actual_cents": 0}
    assert months[12] == {"month": 12, "allocated_cents": 0, "actual_cents": 0}


def test_variance_before_and_after_the_budget_year(seeded: Runner, db_path: Path) -> None:
    _variance_seed(seeded)
    with Store(db_path) as store:
        before = budget_reports.budget_variance(store, "BUD-01", as_of="2025-12-31")
        february = budget_reports.budget_variance(store, "BUD-01", as_of="2026-02-28")
        after = budget_reports.budget_variance(store, "BUD-01", as_of="2027-06-30")
        with pytest.raises(NotFoundError) as missing:
            budget_reports.budget_variance(store, "BUD-99", as_of="2026-01-31")
    # Before the year nothing is phased or spent; forecast is the total.
    assert before["through_month"] == 0 and before["actual_cents"] == 0
    assert before["forecast_cents"] == 120_000 and before["overspent"] is False
    # February phases the parts allocation and admits February labour.
    assert february["through_month"] == 2
    assert february["allocated_to_date_cents"] == 120_000
    assert february["actual_cents"] == 93_000
    assert february["overspent_categories"] == ["parts", "other"]
    # After the year every month is phased, so forecast equals actuals.
    assert after["through_month"] == 12 and after["actual_cents"] == 93_000
    assert after["forecast_cents"] == after["actual_cents"]
    assert after["remaining_cents"] == 27_000
    assert missing.value.code == "budget_not_found"


def test_overspend_report_only_judges_approved_baselines(seeded: Runner, db_path: Path) -> None:
    _variance_seed(seeded)
    ok(seeded, "budget lock BUD-01", actor="finance.lead")
    # A fleet budget with ample phase absorbs the same actuals.
    add_budget(seeded, "BUD-FLEET", amount="12000", extra="")
    for category, amount in (("labour", 3000), ("parts", 6000), ("other", 3000)):
        ok(
            seeded,
            f"budget allocate BUD-FLEET --category {category}" f" --month 1 --amount-usd {amount}",
        )
    ok(seeded, "budget approve BUD-FLEET", actor="finance.lead")
    # A draft budget at the second site is wildly overspent on paper,
    # but a draft is not a baseline and must not be judged.
    add_second_site(seeded)
    ok(seeded, "asset add PV-02 --site SITE-02 --kind solar_array --name South" " --rated-kw 100")
    ok(seeded, "work add WO-02 --asset PV-02 --title InspectSouth")
    add_budget(seeded, "BUD-DRAFT", amount="10", extra="--site SITE-02")
    ok(seeded, "budget allocate BUD-DRAFT --category parts --month 1 --amount-usd 10")
    add_entry(
        seeded,
        "CST-S2",
        work_order="WO-02",
        kind="parts",
        rate="999",
        on="2026-01-18",
        extra="--status actual",
    )
    with Store(db_path) as store:
        report = budget_reports.overspend_report(store, year=2026, as_of="2026-01-31")
        calm = budget_reports.overspend_report(store, year=2026, as_of="2025-12-31")
        other_year = budget_reports.overspend_report(store, year=2027, as_of="2027-01-31")
        with pytest.raises(ValidationError) as bad_year:
            budget_reports.overspend_report(store, year=1999, as_of="2026-01-31")
    # Checked: the locked site budget and the approved fleet budget.
    assert report["budgets_checked"] == 2 and report["count"] == 1
    assert report["overspent"] is True
    only = report["budgets"][0]
    assert only["budget"] == "BUD-01" and only["site"] == "SITE-01"
    assert only["status"] == "locked"
    assert only["overspent_categories"] == ["parts", "other"]
    # Only the overspent category rows ride along, not the whole table.
    assert [row["category"] for row in only["categories"]] == ["parts", "other"]
    assert only["forecast_cents"] == 148_000
    assert calm["count"] == 0 and calm["overspent"] is False
    assert calm["budgets_checked"] == 2
    assert other_year["budgets_checked"] == 0 and other_year["count"] == 0
    assert bad_year.value.code == "bad_year"
