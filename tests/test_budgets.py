"""O&M budgets: phasing, approval, variance, forecast and overspend."""

import json
from pathlib import Path

from solvara.budgets import category_for
from tests.conftest import Runner
from tests.test_costing import add_contractor, add_entry, add_work
from tests.test_indexation import err, ok


def add_budget(
    run: Runner,
    code: str = "BUD-01",
    *,
    amount: str = "1200",
    year: int = 2026,
    extra: str = "--site SITE-01",
    actor: str = "ops.lead",
) -> dict:  # type: ignore[type-arg]
    return ok(
        run,
        f"budget add {code} --year {year} --amount-usd {amount} {extra}".strip(),
        actor=actor,
    )["budget"]


def test_budget_phasing_allocation_and_approval(seeded: Runner) -> None:
    created = add_budget(seeded)
    assert created["site"] == "SITE-01" and created["status"] == "draft"
    assert created["amount_cents"] == 120_000 and created["unallocated_cents"] == 120_000
    assert err(seeded, "budget add BUD-02 --year 2026 --amount-usd 10 --site SITE-01") == (
        "duplicate_budget"
    )
    assert err(seeded, "budget add BUD-01 --year 2027 --amount-usd 10 --site SITE-01") == (
        "duplicate_code"
    )
    assert err(seeded, "budget add BUD-02 --year 1999 --amount-usd 10") == "bad_year"
    assert err(seeded, "budget add BUD-02 --year 2027 --amount-usd=-5") == "negative_value"
    assert err(seeded, "budget add BUD-02 --year 2027 --amount-usd 10 --site SITE-99") == (
        "site_not_found"
    )
    # Remainder cents land on the earliest months and sum exactly.
    phased = ok(seeded, "budget phase BUD-01 --category labour --amount-usd 100.01")["budget"]
    assert phased["monthly_cents"] == [834] * 5 + [833] * 7
    assert sum(phased["monthly_cents"]) == 10_001
    assert phased["allocated_cents"] == 10_001
    # Re-phasing a category replaces its twelve cells, not adds to them.
    ok(seeded, "budget phase BUD-01 --category labour --amount-usd 600")
    ok(seeded, "budget phase BUD-01 --category parts --amount-usd 300")
    allocated = ok(
        seeded, "budget allocate BUD-01 --category contractors --month 1 --amount-usd 250"
    )["budget"]
    assert allocated["allocated_cents"] == 115_000
    assert allocated["unallocated_cents"] == 5_000
    # Setting the same cell again replaces the figure.
    allocated = ok(
        seeded, "budget allocate BUD-01 --category contractors --month 1 --amount-usd 300"
    )["budget"]
    assert allocated["unallocated_cents"] == 0
    assert (
        err(seeded, "budget allocate BUD-01 --category parts --month 13 --amount-usd 1")
        == "bad_month"
    )
    assert (
        err(seeded, "budget allocate BUD-01 --category parts --month 0 --amount-usd 1")
        == "bad_month"
    )
    assert (
        err(seeded, "budget allocate BUD-01 --category parts --month 2 --amount-usd=-1")
        == "negative_value"
    )
    assert (
        err(seeded, "budget allocate BUD-99 --category parts --month 2 --amount-usd 1")
        == "budget_not_found"
    )
    assert err(seeded, "budget phase BUD-01 --category land --amount-usd=-1") == "negative_value"
    shown = ok(seeded, "budget show BUD-01")["budget"]
    totals = {item["category"]: item["allocated_cents"] for item in shown["category_totals"]}
    assert totals["labour"] == 60_000 and totals["contractors"] == 30_000
    assert totals["insurance"] == 0
    assert len(shown["allocations"]) == 25
    assert err(seeded, "budget approve BUD-01") == "segregation_of_duties"
    approved = ok(seeded, "budget approve BUD-01", actor="finance.lead")["budget"]
    assert approved["status"] == "approved" and approved["approved_by"] == "finance.lead"
    assert (
        err(seeded, "budget allocate BUD-01 --category parts --month 3 --amount-usd 1")
        == "budget_not_draft"
    )
    assert err(seeded, "budget phase BUD-01 --category parts --amount-usd 1") == (
        "budget_not_draft"
    )
    assert err(seeded, "budget approve BUD-01", actor="finance.lead") == "budget_not_draft"
    locked = ok(seeded, "budget lock BUD-01", actor="finance.lead")["budget"]
    assert locked["status"] == "locked"
    assert err(seeded, "budget lock BUD-01", actor="finance.lead") == "already_in_status"
    listed = ok(seeded, "budget list --site SITE-01 --status locked --year 2026")["budgets"]
    assert [item["code"] for item in listed] == ["BUD-01"]
    assert ok(seeded, "budget list --status draft")["count"] == 0
    assert err(seeded, "budget show BUD-99") == "budget_not_found"
    status, _, text = seeded("budget", "list", as_json=False)
    assert status == 0 and "BUD-01" in text


def test_budget_approve_requires_exact_allocation(seeded: Runner) -> None:
    add_budget(seeded, "BUD-FLEET", amount="1000", extra="")
    fleet = ok(seeded, "budget show BUD-FLEET")["budget"]
    assert fleet["site"] is None
    assert err(seeded, "budget add BUD-OTHER --year 2026 --amount-usd 5") == "duplicate_budget"
    ok(seeded, "budget phase BUD-FLEET --category labour --amount-usd 900")
    status, payload, _ = seeded("budget", "approve", "BUD-FLEET", actor="finance.lead")
    assert status == 1
    assert payload["error"] == "allocation_mismatch"  # type: ignore[index]
    assert "difference -10000" in payload["message"]  # type: ignore[index]
    ok(seeded, "budget allocate BUD-FLEET --category other --month 12 --amount-usd 200")
    status, payload, _ = seeded("budget", "approve", "BUD-FLEET", actor="finance.lead")
    assert status == 1 and "difference +10000" in payload["message"]  # type: ignore[index]
    ok(seeded, "budget allocate BUD-FLEET --category other --month 12 --amount-usd 100")
    assert ok(seeded, "budget approve BUD-FLEET", actor="finance.lead")["budget"]["status"] == (
        "approved"
    )
    # A draft cannot be locked before approval.
    add_budget(seeded, "BUD-NEXT", amount="10", year=2027)
    assert err(seeded, "budget lock BUD-NEXT") == "bad_transition"


def _variance_seed(run: Runner) -> None:
    add_budget(run, amount="4200")
    ok(run, "budget phase BUD-01 --category labour --amount-usd 1200")
    ok(run, "budget phase BUD-01 --category parts --amount-usd 600")
    ok(run, "budget phase BUD-01 --category contractors --amount-usd 1200")
    ok(run, "budget allocate BUD-01 --category insurance --month 1 --amount-usd 1200")
    ok(run, "budget approve BUD-01", actor="finance.lead")
    ok(run, "budget lock BUD-01", actor="finance.lead")
    add_work(run)
    add_contractor(run)
    add_entry(run, "CST-L1", quantity="1", rate="150", on="2026-02-01", extra="--status actual")
    add_entry(
        run,
        "CST-P1",
        kind="parts",
        quantity="1",
        rate="120",
        on="2026-01-15",
        extra="--status actual",
    )
    ok(run, "cost approve CST-P1", actor="finance.lead")
    add_entry(
        run,
        "CST-C1",
        quantity="1",
        rate="250",
        on="2026-02-10",
        extra="--contractor CON-01 --status actual",
    )
    add_entry(
        run,
        "CST-EQ",
        kind="equipment",
        quantity="1",
        rate="30",
        on="2026-01-20",
        extra="--status actual",
    )
    add_entry(run, "CST-EST", quantity="1", rate="999", on="2026-02-05")
    add_entry(
        run,
        "CST-VOID",
        kind="parts",
        quantity="1",
        rate="500",
        on="2026-01-25",
        extra="--status actual",
    )
    ok(run, "cost void CST-VOID")
    add_entry(run, "CST-MAR", quantity="1", rate="500", on="2026-03-15", extra="--status actual")
    add_entry(run, "CST-OLD", quantity="1", rate="700", on="2025-12-15", extra="--status actual")
    ok(run, "site add SITE-02 --name SouthField --kind solar --grid-limit-kw 500")
    ok(run, "asset add PV-02 --site SITE-02 --kind solar_array --name Array2 --rated-kw 100")
    ok(run, "work add WO-02 --asset PV-02 --title InspectSouth")
    add_entry(
        run,
        "CST-S2",
        work_order="WO-02",
        kind="parts",
        quantity="1",
        rate="70",
        on="2026-01-18",
        extra="--status actual",
    )


def test_budget_variance_forecast_and_overspend(seeded: Runner) -> None:
    _variance_seed(seeded)
    status, payload, _ = seeded("budget", "variance", "BUD-01", "--as-of", "2026-02-28")
    assert status == 1  # parts, contractors and other are over allocated-to-date
    variance = payload["variance"]  # type: ignore[index]
    assert variance["through_month"] == 2
    assert variance["allocated_to_date_cents"] == 170_000
    assert variance["actual_cents"] == 55_000
    assert variance["variance_cents"] == 115_000
    assert variance["variance_bp"] == 6765
    assert variance["remaining_cents"] == 365_000
    assert variance["forecast_cents"] == 305_000
    assert variance["overspent_categories"] == ["parts", "contractors", "other"]
    categories = {item["category"]: item for item in variance["categories"]}
    assert categories["labour"]["variance_bp"] == 2500
    assert categories["labour"]["forecast_cents"] == 115_000
    assert categories["parts"]["actual_cents"] == 12_000  # approved counts, site-scoped
    assert categories["parts"]["overspent"] is True
    assert categories["contractors"]["actual_cents"] == 25_000  # contractor labour maps here
    assert categories["insurance"]["actual_cents"] == 0  # no cost-entry source
    assert categories["land"]["variance_bp"] is None
    assert categories["other"]["actual_cents"] == 3_000  # equipment folds into other
    months = {item["month"]: item for item in variance["months"]}
    assert months[1]["allocated_cents"] == 145_000 and months[1]["actual_cents"] == 15_000
    assert months[2]["allocated_cents"] == 25_000 and months[2]["actual_cents"] == 40_000
    assert months[3]["actual_cents"] == 0  # March actual is after the as-of date
    before = ok(seeded, "budget variance BUD-01 --as-of 2025-12-31")["variance"]
    assert before["through_month"] == 0 and before["actual_cents"] == 0
    assert before["overspent"] is False and before["forecast_cents"] == 420_000
    status, payload, _ = seeded("budget", "variance", "BUD-01", "--as-of", "2027-01-31")
    assert status == 1  # other remains overspent against zero allocation
    after = payload["variance"]  # type: ignore[index]
    assert after["through_month"] == 12 and after["actual_cents"] == 105_000
    assert after["forecast_cents"] == 105_000
    assert err(seeded, "budget variance BUD-99 --as-of 2026-02-28") == "budget_not_found"
    status, _, text = seeded("budget", "variance", "BUD-01", "--as-of", "2026-02-28", as_json=False)
    assert status == 1 and "overspent" in text


def test_fleet_budget_and_overspend_report(seeded: Runner) -> None:
    _variance_seed(seeded)
    add_budget(seeded, "BUD-FLEET", amount="48000", extra="")
    for category in ("labour", "parts", "contractors", "other"):
        ok(seeded, f"budget phase BUD-FLEET --category {category} --amount-usd 12000")
    ok(seeded, "budget approve BUD-FLEET", actor="finance.lead")
    fleet = ok(seeded, "budget variance BUD-FLEET --as-of 2026-02-28")["variance"]
    fleet_categories = {item["category"]: item for item in fleet["categories"]}
    assert fleet["site"] is None and fleet["overspent"] is False
    assert fleet_categories["parts"]["actual_cents"] == 19_000  # both sites count
    status, payload, _ = seeded("budget", "overspend", "--year", "2026", "--as-of", "2026-02-28")
    assert status == 1
    report = payload["overspend"]  # type: ignore[index]
    assert report["budgets_checked"] == 2 and report["count"] == 1
    assert report["budgets"][0]["budget"] == "BUD-01"
    assert len(report["budgets"][0]["categories"]) == 3
    calm = ok(seeded, "budget overspend --year 2026 --as-of 2025-12-31")["overspend"]
    assert calm["count"] == 0 and calm["overspent"] is False
    add_budget(seeded, "BUD-DRAFT", amount="10", year=2027)
    draft_year = ok(seeded, "budget overspend --year 2027 --as-of 2027-06-30")["overspend"]
    assert draft_year["budgets_checked"] == 0  # drafts are not a baseline
    draft_variance = ok(seeded, "budget variance BUD-DRAFT --as-of 2027-06-30")["variance"]
    assert draft_variance["status"] == "draft"
    assert err(seeded, "budget overspend --year 1999 --as-of 2026-01-01") == "bad_year"


def test_category_mapping_rules() -> None:
    assert category_for("labour", None) == "labour"
    assert category_for("parts", None) == "parts"
    assert category_for("equipment", None) == "other"
    assert category_for("travel", None) == "other"
    assert category_for("other", None) == "other"
    assert category_for("labour", 7) == "contractors"
    assert category_for("parts", 7) == "contractors"


def test_costing_tables_export_audit_and_viewer_access(seeded: Runner, tmp_path: Path) -> None:
    _variance_seed(seeded)
    export_path = tmp_path / "export.json"
    assert seeded("export", str(export_path))[0] == 0
    tables = json.loads(export_path.read_text())["tables"]
    assert tables["contractors"][0]["code"] == "CON-01"
    assert tables["cost_entries"]
    assert tables["budgets"][0]["code"] == "BUD-01"
    assert len(tables["budget_allocations"]) == 37
    status, payload, _ = seeded("audit", "--entity", "budget", "--code", "BUD-01")
    assert status == 0
    actions = [entry["action"] for entry in payload["audit"]]  # type: ignore[index]
    assert actions == [
        "budget.add",
        "budget.phase",
        "budget.phase",
        "budget.phase",
        "budget.allocate",
        "budget.approve",
        "budget.lock",
    ]
    seeded("user", "add", "ADMIN1", "--name", "Ada", "--role", "admin", actor="ADMIN1")
    seeded("user", "add", "VIEW1", "--name", "Vic", "--role", "viewer", actor="ADMIN1")
    status, payload, _ = seeded(
        "budget",
        "add",
        "BUD-VIEW",
        "--year",
        "2028",
        "--amount-usd",
        "10",
        actor="VIEW1",
    )
    assert status == 1
    assert payload["error"] == "viewer_read_only"  # type: ignore[index]
    status, payload, _ = seeded(
        "cost",
        "add",
        "CST-VIEW",
        "--work-order",
        "WO-01",
        "--kind",
        "labour",
        "--description",
        "Crew",
        "--quantity",
        "1",
        "--unit-rate-usd",
        "10",
        "--incurred-on",
        "2026-02-01",
        actor="VIEW1",
    )
    assert status == 1
    assert payload["error"] == "viewer_read_only"  # type: ignore[index]
    # Reads stay open to viewers.
    status, _, _ = seeded("budget", "variance", "BUD-01", "--as-of", "2025-12-31", actor="VIEW1")
    assert status == 0
