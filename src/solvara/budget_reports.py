"""Budget versus actual: variance, forecast and overspend reporting.

Actuals are cost entries in status actual or approved incurred in the
budget year on or before ``as_of`` (estimates excluded), mapped to
budget categories by ``budgets.category_for`` and scoped to the
budget's site, or the whole fleet for a fleet budget. Allocated to
date phases allocations through the as-of month. The year-end
forecast is actuals to date plus allocations still to come, so
overspending early pushes the forecast above the budget total.
"""

from __future__ import annotations

from datetime import date

from solvara import entity
from solvara.budgets import (
    BUDGET_CATEGORIES,
    allocations_for,
    budget_row,
    category_for,
    require_year,
)
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import parse_day
from solvara.units import ratio_bp


def _actuals(store: Store, budget: Row, as_of: str) -> list[Row]:
    return store.fetch_all(
        "SELECT cost_entries.kind, cost_entries.contractor_id,"
        " cost_entries.amount_cents, cost_entries.incurred_on"
        " FROM cost_entries"
        " JOIN work_orders ON work_orders.id = cost_entries.work_order_id"
        " JOIN assets ON assets.id = work_orders.asset_id"
        " WHERE cost_entries.status IN ('actual', 'approved')"
        " AND substr(cost_entries.incurred_on, 1, 4) = ?"
        " AND cost_entries.incurred_on <= ?"
        " AND (? IS NULL OR assets.site_id = ?)",
        (str(budget["year"]), as_of, budget["site_id"], budget["site_id"]),
    )


def budget_variance(store: Store, code: str, *, as_of: str) -> Payload:
    """Allocated versus actual by category and month for one budget."""
    day = parse_day(as_of, "as_of")
    budget = budget_row(store, code)
    return _variance(
        budget,
        day,
        allocations_for(store, int(budget["id"])),
        _actuals(store, budget, day.isoformat()),
    )


def _variance(budget: Row, day: date, allocations: list[Row], entries: list[Row]) -> Payload:
    year = int(budget["year"])
    through_month = 0 if day.year < year else 12 if day.year > year else day.month
    allocated = {category: [0] * 13 for category in BUDGET_CATEGORIES}
    for item in allocations:
        allocated[str(item["category"])][int(item["month"])] += int(item["amount_cents"])
    actual = {category: 0 for category in BUDGET_CATEGORIES}
    monthly_actual = [0] * 13
    for entry in entries:
        category = category_for(str(entry["kind"]), entry["contractor_id"])
        cents = int(entry["amount_cents"])
        actual[category] += cents
        monthly_actual[int(str(entry["incurred_on"])[5:7])] += cents
    categories: list[Payload] = []
    for category in BUDGET_CATEGORIES:
        months = allocated[category]
        to_date = sum(months[1 : through_month + 1])
        total = sum(months[1:])
        spent = actual[category]
        categories.append(
            {
                "category": category,
                "allocated_cents": total,
                "allocated_to_date_cents": to_date,
                "actual_cents": spent,
                "variance_cents": to_date - spent,
                "variance_bp": ratio_bp(to_date - spent, to_date),
                "remaining_cents": total - spent,
                "forecast_cents": spent + (total - to_date),
                "overspent": spent > to_date,
            }
        )
    allocated_total = entity.total_of(categories, "allocated_cents")
    allocated_to_date = entity.total_of(categories, "allocated_to_date_cents")
    actual_total = sum(actual.values())
    overspent_categories = [item["category"] for item in categories if item["overspent"]]
    return {
        "budget": budget["code"],
        "site": budget["site_code"],
        "year": year,
        "status": budget["status"],
        "as_of": day.isoformat(),
        "through_month": through_month,
        "amount_cents": int(budget["amount_cents"]),
        "allocated_cents": allocated_total,
        "allocated_to_date_cents": allocated_to_date,
        "actual_cents": actual_total,
        "variance_cents": allocated_to_date - actual_total,
        "variance_bp": ratio_bp(allocated_to_date - actual_total, allocated_to_date),
        "remaining_cents": allocated_total - actual_total,
        "forecast_cents": actual_total + (allocated_total - allocated_to_date),
        "overspent": bool(overspent_categories),
        "overspent_categories": overspent_categories,
        "categories": categories,
        "months": [
            {
                "month": month,
                "allocated_cents": sum(allocated[c][month] for c in BUDGET_CATEGORIES),
                "actual_cents": monthly_actual[month],
            }
            for month in range(1, 13)
        ],
    }


def overspend_report(store: Store, *, year: int, as_of: str) -> Payload:
    """Approved/locked budgets for a year with any overspent category.

    Draft budgets are not a baseline yet, so they never appear here.
    """
    day = parse_day(as_of, "as_of")
    year = require_year(year)
    rows = store.fetch_all(
        "SELECT budgets.*, sites.code AS site_code FROM budgets"
        " LEFT JOIN sites ON sites.id = budgets.site_id"
        " WHERE budgets.year = ?"
        " AND budgets.status IN ('approved', 'locked') ORDER BY budgets.code",
        (year,),
    )
    allocations_by_budget: dict[int, list[Row]] = {int(row["id"]): [] for row in rows}
    if rows:
        for item in store.fetch_all(
            "SELECT budget_id, category, month, amount_cents FROM budget_allocations"
            " ORDER BY budget_id, category, month"
        ):
            if int(item["budget_id"]) in allocations_by_budget:
                allocations_by_budget[int(item["budget_id"])].append(item)
    # One actuals query for the year; each budget filters by its site
    # scope in memory instead of re-querying per budget.
    year_entries = store.fetch_all(
        "SELECT cost_entries.kind, cost_entries.contractor_id,"
        " cost_entries.amount_cents, cost_entries.incurred_on,"
        " assets.site_id AS entry_site_id"
        " FROM cost_entries"
        " JOIN work_orders ON work_orders.id = cost_entries.work_order_id"
        " JOIN assets ON assets.id = work_orders.asset_id"
        " WHERE cost_entries.status IN ('actual', 'approved')"
        " AND substr(cost_entries.incurred_on, 1, 4) = ?"
        " AND cost_entries.incurred_on <= ?",
        (str(year), day.isoformat()),
    )
    items: list[Payload] = []
    for row in rows:
        entries = [
            entry
            for entry in year_entries
            if row["site_id"] is None or entry["entry_site_id"] == row["site_id"]
        ]
        variance = _variance(row, day, allocations_by_budget[int(row["id"])], entries)
        if variance["overspent"]:
            items.append(
                {
                    "budget": variance["budget"],
                    "site": variance["site"],
                    "status": variance["status"],
                    "allocated_to_date_cents": variance["allocated_to_date_cents"],
                    "actual_cents": variance["actual_cents"],
                    "variance_cents": variance["variance_cents"],
                    "forecast_cents": variance["forecast_cents"],
                    "overspent_categories": variance["overspent_categories"],
                    "categories": [item for item in variance["categories"] if item["overspent"]],
                }
            )
    return {
        "year": year,
        "as_of": day.isoformat(),
        "budgets_checked": len(rows),
        "count": len(items),
        "overspent": bool(items),
        "budgets": items,
    }
