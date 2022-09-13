"""O&M budgets: phasing, approval, variance, forecast and overspend."""

from tests.conftest import Runner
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
