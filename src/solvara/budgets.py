"""O&M budgets: annual totals phased by category and month.

A budget is one site's (or the fleet's) O&M total for a year, phased
into allocations per category and month. Allocations must sum to the
budget amount exactly before a second person can approve it; locking
then freezes the phasing. Variance reporting (below) compares
allocated-to-date with actual cost entries — status actual or
approved, estimates excluded. Contractor-attributed entries count
under ``contractors`` whatever their kind; other entries map by kind,
with equipment and travel folding into ``other``. Insurance and land
allocations have no cost-entry source yet, so their actuals read zero
rather than pretending lease or premium records were included.
"""

from __future__ import annotations

from solvara import entity, validate
from solvara.errors import ConflictError, ValidationError
from solvara.render import Payload
from solvara.sites import get_site_row
from solvara.store import Row, Store
from solvara.timeutil import format_instant, now_utc
from solvara.units import format_cents, require_non_negative

BUDGET_CATEGORIES = ("labour", "parts", "contractors", "insurance", "land", "other")
BUDGET_STATUSES = ("draft", "approved", "locked")
_KIND_CATEGORY = {"labour": "labour", "parts": "parts"}

_SELECT = (
    "SELECT budgets.*, sites.code AS site_code FROM budgets"
    " LEFT JOIN sites ON sites.id = budgets.site_id"
)
_SPEC: entity.Spec = (
    "code",
    ("site", "site_code"),
    "year",
    "amount_cents",
    ("amount_usd", lambda r: format_cents(int(r["amount_cents"]))),
    "status",
    "created_by",
    "approved_by",
)
budget_row = entity.row_lookup(_SELECT, "budgets", "budget")


def category_for(kind: str, contractor_id: object) -> str:
    """Budget category one cost entry counts against (see module note)."""
    if contractor_id is not None:
        return "contractors"
    return _KIND_CATEGORY.get(kind, "other")


def require_year(year: int) -> int:
    if not 2000 <= year <= 2100:
        raise ValidationError(f"year must be between 2000 and 2100: {year}", code="bad_year")
    return year


def allocations_for(store: Store, budget_id: int) -> list[Row]:
    return store.fetch_all(
        "SELECT category, month, amount_cents FROM budget_allocations"
        " WHERE budget_id = ? ORDER BY category, month",
        (budget_id,),
    )


def _present(store: Store, row: Row, *, detail: bool = False) -> Payload:
    result = entity.present(row, _SPEC)
    allocations = allocations_for(store, int(row["id"]))
    allocated = sum(int(item["amount_cents"]) for item in allocations)
    result["allocated_cents"] = allocated
    result["unallocated_cents"] = int(row["amount_cents"]) - allocated
    if detail:
        result["allocations"] = [dict(item) for item in allocations]
        result["category_totals"] = [
            {
                "category": category,
                "allocated_cents": sum(
                    int(item["amount_cents"])
                    for item in allocations
                    if item["category"] == category
                ),
            }
            for category in BUDGET_CATEGORIES
        ]
    return result


def add_budget(
    store: Store,
    actor: str,
    *,
    code: str,
    year: int,
    amount_cents: int,
    site_code: str | None = None,
) -> Payload:
    code = validate.require_code(code)
    year = require_year(year)
    require_non_negative(amount_cents, "amount")
    stamp = format_instant(now_utc())
    with store.transaction():
        site = get_site_row(store, site_code) if site_code else None
        site_id = site["id"] if site else None
        duplicate = store.fetch_one(
            "SELECT code FROM budgets WHERE year = ? AND site_id IS ? LIMIT 1",
            (year, site_id),
        )
        if duplicate is not None:
            scope = site_code or "fleet"
            raise ConflictError(
                f"budget {duplicate['code']} already covers {scope} for {year}",
                code="duplicate_budget",
            )
        entity.require_unique_code(store, "budgets", code, "budget")
        store.execute(
            "INSERT INTO budgets(code, site_id, year, amount_cents, status,"
            " created_by, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, 'draft', ?, ?, ?)",
            (code, site_id, year, amount_cents, actor, stamp, stamp),
        )
        store.audit(actor, "budget.add", "budget", code, f"{site_code or 'fleet'} {year}")
        return _present(store, budget_row(store, code), detail=True)


def get_budget(store: Store, code: str) -> Payload:
    return _present(store, budget_row(store, code), detail=True)


def list_budgets(
    store: Store,
    *,
    site_code: str | None = None,
    status: str | None = None,
    year: int | None = None,
) -> list[Payload]:
    site_filter = validate.optional_code(site_code, "site")
    status_filter = validate.optional_choice(status, BUDGET_STATUSES, "status")
    year_filter = require_year(year) if year is not None else None
    rows = store.fetch_all(
        f"{_SELECT} WHERE (? IS NULL OR sites.code = ?)"
        " AND (? IS NULL OR budgets.status = ?)"
        " AND (? IS NULL OR budgets.year = ?) ORDER BY budgets.year, budgets.code",
        (site_filter, site_filter, status_filter, status_filter, year_filter, year_filter),
    )
    return [_present(store, row) for row in rows]


def _draft_budget(store: Store, code: str) -> Row:
    row = budget_row(store, code)
    if row["status"] != "draft":
        raise ConflictError(
            f"budget {code} is {row['status']}; allocations are frozen",
            code="budget_not_draft",
        )
    return row


def allocate_budget(
    store: Store,
    actor: str,
    code: str,
    *,
    category: str,
    month: int,
    amount_cents: int,
) -> Payload:
    """Set one category/month allocation, replacing any previous figure."""
    category = validate.require_choice(category, BUDGET_CATEGORIES, "category")
    if not 1 <= month <= 12:
        raise ValidationError(f"month must be between 1 and 12: {month}", code="bad_month")
    require_non_negative(amount_cents, "amount")
    stamp = format_instant(now_utc())
    with store.transaction():
        row = _draft_budget(store, code)
        store.execute(
            "INSERT INTO budget_allocations(budget_id, category, month,"
            " amount_cents, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?)"
            " ON CONFLICT(budget_id, category, month) DO UPDATE SET"
            " amount_cents = excluded.amount_cents, updated_at = excluded.updated_at",
            (row["id"], category, month, amount_cents, stamp, stamp),
        )
        store.audit(actor, "budget.allocate", "budget", code, f"{category} {month}")
        return _present(store, budget_row(store, code), detail=True)


def phase_budget(
    store: Store, actor: str, code: str, *, category: str, amount_cents: int
) -> Payload:
    """Phase a category total evenly over 12 months, remainder earliest.

    Remainder cents go one each to the earliest months, so the twelve
    allocations always sum to the category total exactly.
    """
    category = validate.require_choice(category, BUDGET_CATEGORIES, "category")
    require_non_negative(amount_cents, "amount")
    base, remainder = divmod(amount_cents, 12)
    monthly = [base + 1 if month <= remainder else base for month in range(1, 13)]
    stamp = format_instant(now_utc())
    with store.transaction():
        row = _draft_budget(store, code)
        store.execute(
            "DELETE FROM budget_allocations WHERE budget_id = ? AND category = ?",
            (row["id"], category),
        )
        for month, cents in enumerate(monthly, start=1):
            store.execute(
                "INSERT INTO budget_allocations(budget_id, category, month,"
                " amount_cents, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?)",
                (row["id"], category, month, cents, stamp, stamp),
            )
        store.audit(actor, "budget.phase", "budget", code, f"{category} {amount_cents}")
        result = _present(store, budget_row(store, code), detail=True)
    result["phased_category"] = category
    result["monthly_cents"] = monthly
    return result


def approve_budget(store: Store, actor: str, code: str) -> Payload:
    """Approve a fully allocated draft; creator cannot approve their own."""
    with store.transaction():
        row = _draft_budget(store, code)
        if row["created_by"] == actor:
            raise ConflictError(
                "the creator cannot approve their own budget",
                code="segregation_of_duties",
            )
        allocated = sum(
            int(item["amount_cents"]) for item in allocations_for(store, int(row["id"]))
        )
        difference = allocated - int(row["amount_cents"])
        if difference:
            raise ConflictError(
                f"allocations sum to {allocated} cents, budget is"
                f" {row['amount_cents']} cents (difference {difference:+d})",
                code="allocation_mismatch",
            )
        store.execute(
            "UPDATE budgets SET status = 'approved', approved_by = ?,"
            " updated_at = ? WHERE id = ?",
            (actor, format_instant(now_utc()), row["id"]),
        )
        store.audit(actor, "budget.approve", "budget", code)
        return _present(store, budget_row(store, code), detail=True)


def lock_budget(store: Store, actor: str, code: str) -> Payload:
    """Lock an approved budget, freezing its phasing for the year."""
    with store.transaction():
        entity.set_status(
            store,
            actor,
            table="budgets",
            label="budget",
            current_row=budget_row(store, code),
            allowed_from=("approved",),
            target="locked",
            entity="budget",
            audit_action="budget.lock",
        )
        return _present(store, budget_row(store, code), detail=True)
