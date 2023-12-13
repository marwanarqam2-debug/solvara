"""Contractor performance and period cost reporting.

Performance joins assignments, work-order completion and attributed
cost entries: how much assigned work finished, whether it finished by
its scheduled end, and how actual attributed cost compares with the
estimate for the same contractor. The period report aggregates cost
entries by kind, status and contractor for one site or the fleet.
"""

from __future__ import annotations

from solvara import entity, validate
from solvara.contractors import contractor_row
from solvara.costing import COST_KINDS, COST_STATUSES
from solvara.errors import ValidationError
from solvara.render import Payload
from solvara.sites import get_site_row
from solvara.store import Row, Store
from solvara.timeutil import parse_day, parse_instant
from solvara.units import ratio_bp


def contractor_performance(store: Store, code: str, *, as_of: str) -> Payload:
    day = parse_day(as_of, "as_of")
    contractor = contractor_row(store, code)
    assignments = store.fetch_all(
        "SELECT work_assignments.status AS assignment_status,"
        " work_orders.id AS work_id, work_orders.status AS work_status,"
        " work_orders.scheduled_end, work_orders.completed_at"
        " FROM work_assignments"
        " JOIN work_orders ON work_orders.id = work_assignments.work_order_id"
        " WHERE work_assignments.contractor_id = ?",
        (contractor["id"],),
    )
    completed_works: dict[int, Row] = {}
    for row in assignments:
        if row["work_status"] == "completed":
            completed_works[int(row["work_id"])] = row
    assessed = [
        row for row in completed_works.values() if row["scheduled_end"] and row["completed_at"]
    ]
    on_time = sum(
        1
        for row in assessed
        if parse_instant(str(row["completed_at"])) <= parse_instant(str(row["scheduled_end"]))
    )
    costs = store.fetch_one(
        "SELECT COALESCE(SUM(CASE WHEN status = 'estimated'"
        " THEN amount_cents END), 0) AS estimated_cents,"
        " COALESCE(SUM(CASE WHEN status IN ('actual', 'approved')"
        " THEN amount_cents END), 0) AS actual_cents,"
        " COALESCE(SUM(CASE WHEN status = 'approved'"
        " THEN amount_cents END), 0) AS approved_cents"
        " FROM cost_entries WHERE contractor_id = ?",
        (contractor["id"],),
    )
    estimated = int(costs["estimated_cents"]) if costs else 0
    actual = int(costs["actual_cents"]) if costs else 0
    expiry = contractor["insurance_expiry_on"]
    return {
        "contractor": contractor["code"],
        "name": contractor["name"],
        "kind": contractor["kind"],
        "status": contractor["status"],
        "as_of": day.isoformat(),
        "rating_bp": contractor["rating_bp"],
        "insurance_expiry_on": expiry,
        "insurance_expired": bool(expiry) and parse_day(str(expiry)) < day,
        "assignments": len(assignments),
        "open_assignments": entity.count_where(assignments, "assignment_status", "active"),
        "completed_assignments": sum(
            1 for r in assignments if r["assignment_status"] == "completed"
        ),
        "cancelled_assignments": sum(
            1 for r in assignments if r["assignment_status"] == "cancelled"
        ),
        "completed_work_orders": len(completed_works),
        "on_time_assessed": len(assessed),
        "on_time": on_time,
        "on_time_bp": ratio_bp(on_time, len(assessed)),
        "estimated_cents": estimated,
        "actual_cents": actual,
        "approved_cents": int(costs["approved_cents"]) if costs else 0,
        "cost_variance_cents": actual - estimated,
        "cost_variance_bp": ratio_bp(actual - estimated, estimated),
    }


def cost_report(store: Store, *, from_on: str, to_on: str, site_code: str | None = None) -> Payload:
    """Cost entries incurred in a date window, by kind/status/contractor."""
    start = parse_day(from_on, "from")
    end = parse_day(to_on, "to")
    if end < start:
        raise ValidationError("to must not be before from", code="bad_period")
    site = get_site_row(store, site_code) if site_code else None
    rows = store.fetch_all(
        "SELECT cost_entries.kind, cost_entries.status, cost_entries.amount_cents,"
        " contractors.code AS contractor_code FROM cost_entries"
        " JOIN work_orders ON work_orders.id = cost_entries.work_order_id"
        " JOIN assets ON assets.id = work_orders.asset_id"
        " LEFT JOIN contractors ON contractors.id = cost_entries.contractor_id"
        " WHERE cost_entries.incurred_on BETWEEN ? AND ?"
        " AND (? IS NULL OR assets.site_id = ?)",
        (
            start.isoformat(),
            end.isoformat(),
            site["id"] if site else None,
            site["id"] if site else None,
        ),
    )
    by_status = {status: 0 for status in COST_STATUSES}
    by_kind = {kind: 0 for kind in COST_KINDS}
    by_contractor: dict[str, int] = {}
    internal = 0
    for row in rows:
        amount = int(row["amount_cents"])
        by_status[str(row["status"])] += amount
        if row["status"] in ("actual", "approved"):
            by_kind[str(row["kind"])] += amount
            if row["contractor_code"] is None:
                internal += amount
            else:
                key = str(row["contractor_code"])
                by_contractor[key] = by_contractor.get(key, 0) + amount
    actual_total = by_status["actual"] + by_status["approved"]
    contractors = [
        {
            "contractor": code,
            "actual_cents": cents,
            "share_bp": ratio_bp(cents, actual_total),
        }
        for code, cents in sorted(by_contractor.items(), key=lambda item: (-item[1], item[0]))
    ]
    return {
        "from": start.isoformat(),
        "to": end.isoformat(),
        "site": validate.require_code(site_code, "site") if site_code else None,
        "entries": len(rows),
        "estimated_cents": by_status["estimated"],
        "actual_cents": actual_total,
        "approved_cents": by_status["approved"],
        "unapproved_cents": by_status["actual"],
        "void_cents": by_status["void"],
        "internal_cents": internal,
        "contractor_cents": actual_total - internal,
        "by_kind": [{"kind": kind, "actual_cents": by_kind[kind]} for kind in COST_KINDS],
        "contractors": contractors,
    }
