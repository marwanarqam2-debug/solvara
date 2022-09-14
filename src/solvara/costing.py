"""Work-order costing: estimated, actual and approved cost entries.

Every entry prices a quantity (milli-units, so 2.500 hours or tonnes)
at a unit rate in USD cents. The amount must land on whole cents
exactly — quantity times rate divisible by 1000 — because fractional
cents are refused everywhere in Solvara, never rounded silently.
Estimates become actuals (optionally repriced), actuals are approved
by a second person, and approved entries are immutable: corrections
are new entries, so the audit trail keeps the original figure.
Suspended or terminated contractors cannot incur actual costs.
"""

from __future__ import annotations

from solvara import entity, validate
from solvara.contractors import contractor_row
from solvara.errors import ConflictError, ValidationError
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import format_instant, now_utc, parse_day
from solvara.units import (
    MAX_STORED_INT,
    format_cents,
    format_milliunits,
    ratio_bp,
    require_non_negative,
    require_positive,
)

COST_KINDS = ("labour", "parts", "equipment", "travel", "other")
COST_STATUSES = ("estimated", "actual", "approved", "void")

_SELECT = (
    "SELECT cost_entries.*, work_orders.code AS work_order_code,"
    " contractors.code AS contractor_code, assets.code AS asset_code,"
    " sites.code AS site_code FROM cost_entries"
    " JOIN work_orders ON work_orders.id = cost_entries.work_order_id"
    " LEFT JOIN contractors ON contractors.id = cost_entries.contractor_id"
    " JOIN assets ON assets.id = work_orders.asset_id"
    " JOIN sites ON sites.id = assets.site_id"
)
_SPEC: entity.Spec = (
    "code",
    ("work_order", "work_order_code"),
    ("contractor", "contractor_code"),
    ("asset", "asset_code"),
    ("site", "site_code"),
    "kind",
    "description",
    "quantity_milli",
    ("quantity", lambda r: format_milliunits(int(r["quantity_milli"]))),
    "unit_rate_cents",
    ("unit_rate_usd", lambda r: format_cents(int(r["unit_rate_cents"]))),
    "amount_cents",
    ("amount_usd", lambda r: format_cents(int(r["amount_cents"]))),
    "status",
    "incurred_on",
    "created_by",
    "approved_by",
)
cost_row = entity.row_lookup(_SELECT, "cost_entries", "cost entry")


def exact_amount_cents(quantity_milli: int, unit_rate_cents: int) -> int:
    """Quantity x rate in whole cents, refusing fractional cents."""
    require_positive(quantity_milli, "quantity")
    require_non_negative(unit_rate_cents, "unit_rate")
    product = quantity_milli * unit_rate_cents
    if product % 1000:
        raise ValidationError(
            f"quantity {format_milliunits(quantity_milli)} at"
            f" {format_cents(unit_rate_cents)} USD is not a whole number of cents",
            code="inexact_amount",
        )
    amount = product // 1000
    if amount > MAX_STORED_INT:
        raise ValidationError("amount is out of range", code="out_of_range")
    return amount


def _contractor_for_cost(store: Store, code: str | None, status: str) -> Row | None:
    if code is None:
        return None
    contractor = contractor_row(store, code)
    if contractor["status"] == "terminated":
        raise ConflictError(f"contractor {code} is terminated", code="contractor_terminated")
    if status == "actual" and contractor["status"] == "suspended":
        raise ConflictError(
            f"contractor {code} is suspended and cannot incur actual costs",
            code="contractor_suspended",
        )
    return contractor


def add_cost(
    store: Store,
    actor: str,
    *,
    code: str,
    work_order_code: str,
    kind: str,
    description: str,
    quantity_milli: int,
    unit_rate_cents: int,
    incurred_on: str,
    contractor_code: str | None = None,
    status: str = "estimated",
) -> Payload:
    code = validate.require_code(code)
    kind = validate.require_choice(kind, COST_KINDS, "kind")
    status = validate.require_choice(status, ("estimated", "actual"), "status")
    description = validate.require_name(description, "description", max_len=200)
    amount = exact_amount_cents(quantity_milli, unit_rate_cents)
    incurred = parse_day(incurred_on, "incurred_on")
    stamp = format_instant(now_utc())
    with store.transaction():
        work = entity.asset_entity_row(store, "work_orders", work_order_code, "work_order")
        if work["status"] == "cancelled":
            raise ConflictError(f"work order {work_order_code} is cancelled", code="work_closed")
        contractor = _contractor_for_cost(store, contractor_code, status)
        entity.require_unique_code(store, "cost_entries", code, "cost entry")
        store.execute(
            "INSERT INTO cost_entries(code, work_order_id, contractor_id, kind,"
            " description, quantity_milli, unit_rate_cents, amount_cents, status,"
            " incurred_on, created_by, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                work["id"],
                contractor["id"] if contractor else None,
                kind,
                description,
                quantity_milli,
                unit_rate_cents,
                amount,
                status,
                incurred.isoformat(),
                actor,
                stamp,
                stamp,
            ),
        )
        store.audit(actor, "cost.add", "cost_entry", code, f"{status} on {work_order_code}")
        return entity.present(cost_row(store, code), _SPEC)


def get_cost(store: Store, code: str) -> Payload:
    return entity.present(cost_row(store, code), _SPEC)


list_costs = entity.lister(
    "list_costs",
    _SELECT,
    _SPEC,
    "cost_entries.incurred_on, cost_entries.code",
    (
        ("work_order_code", "work_orders.code", validate.optional_code),
        ("contractor_code", "contractors.code", validate.optional_code),
        ("status", "cost_entries.status", validate.choice_filter(COST_STATUSES, "status")),
        ("kind", "cost_entries.kind", validate.choice_filter(COST_KINDS, "kind")),
    ),
)


def actualize_cost(
    store: Store,
    actor: str,
    code: str,
    *,
    quantity_milli: int | None = None,
    unit_rate_cents: int | None = None,
    incurred_on: str | None = None,
) -> Payload:
    """Turn an estimate into an actual, optionally repricing it exactly."""
    with store.transaction():
        row = cost_row(store, code)
        if row["status"] != "estimated":
            raise ConflictError(
                f"cost entry {code} is {row['status']}, not estimated", code="bad_transition"
            )
        if row["contractor_code"] is not None:
            _contractor_for_cost(store, str(row["contractor_code"]), "actual")
        quantity = quantity_milli if quantity_milli is not None else int(row["quantity_milli"])
        rate = unit_rate_cents if unit_rate_cents is not None else int(row["unit_rate_cents"])
        amount = exact_amount_cents(quantity, rate)
        incurred = (
            parse_day(incurred_on, "incurred_on").isoformat()
            if incurred_on
            else str(row["incurred_on"])
        )
        store.execute(
            "UPDATE cost_entries SET status = 'actual', quantity_milli = ?,"
            " unit_rate_cents = ?, amount_cents = ?, incurred_on = ?,"
            " updated_at = ? WHERE id = ?",
            (quantity, rate, amount, incurred, format_instant(now_utc()), row["id"]),
        )
        store.audit(actor, "cost.actualize", "cost_entry", code, f"{amount} cents")
        return entity.present(cost_row(store, code), _SPEC)


def approve_cost(store: Store, actor: str, code: str) -> Payload:
    """Approve an actual; the creator cannot approve their own entry."""
    with store.transaction():
        row = cost_row(store, code)
        if row["status"] != "actual":
            raise ConflictError(
                f"cost entry {code} is {row['status']}, not actual", code="bad_transition"
            )
        if row["created_by"] == actor:
            raise ConflictError(
                "the creator cannot approve their own cost entry",
                code="segregation_of_duties",
            )
        store.execute(
            "UPDATE cost_entries SET status = 'approved', approved_by = ?,"
            " updated_at = ? WHERE id = ?",
            (actor, format_instant(now_utc()), row["id"]),
        )
        store.audit(actor, "cost.approve", "cost_entry", code)
        return entity.present(cost_row(store, code), _SPEC)


def void_cost(store: Store, actor: str, code: str) -> Payload:
    """Void an estimated or actual entry; approved entries are immutable."""
    with store.transaction():
        row = cost_row(store, code)
        if row["status"] == "approved":
            raise ConflictError(
                f"cost entry {code} is approved and immutable; add a correcting entry",
                code="cost_approved_immutable",
            )
        entity.set_status(
            store,
            actor,
            table="cost_entries",
            label="cost entry",
            current_row=row,
            allowed_from=("estimated", "actual"),
            target="void",
            entity="cost_entry",
            audit_action="cost.void",
        )
        return entity.present(cost_row(store, code), _SPEC)


def work_order_costs(store: Store, work_order_code: str) -> Payload:
    """Estimated vs actual vs approved rollup for one work order.

    Actual means actual plus approved (approved entries were actuals
    first); void entries count only in ``void_count``. Variance is
    actual minus estimated, in cents and basis points of estimate.
    """
    work = entity.asset_entity_row(store, "work_orders", work_order_code, "work_order")
    rows = store.fetch_all(
        "SELECT kind, status, amount_cents, contractor_id FROM cost_entries"
        " WHERE work_order_id = ? ORDER BY id",
        (work["id"],),
    )
    totals = {status: 0 for status in COST_STATUSES}
    kinds: dict[str, dict[str, int]] = {
        kind: {"estimated_cents": 0, "actual_cents": 0, "approved_cents": 0} for kind in COST_KINDS
    }
    contractor_cents = 0
    for row in rows:
        amount = int(row["amount_cents"])
        status = str(row["status"])
        totals[status] += amount
        bucket = kinds[str(row["kind"])]
        if status == "estimated":
            bucket["estimated_cents"] += amount
        elif status in ("actual", "approved"):
            bucket["actual_cents"] += amount
            if status == "approved":
                bucket["approved_cents"] += amount
            if row["contractor_id"] is not None:
                contractor_cents += amount
    actual_total = totals["actual"] + totals["approved"]
    variance = actual_total - totals["estimated"]
    return {
        "work_order": work["code"],
        "asset": work["asset_code"],
        "work_status": work["status"],
        "estimated_cents": totals["estimated"],
        "actual_cents": actual_total,
        "approved_cents": totals["approved"],
        "unapproved_cents": totals["actual"],
        "void_cents": totals["void"],
        "variance_cents": variance,
        "variance_bp": ratio_bp(variance, totals["estimated"]),
        "contractor_cents": contractor_cents,
        "internal_cents": actual_total - contractor_cents,
        "contractor_share_bp": ratio_bp(contractor_cents, actual_total),
        "entries": sum(1 for row in rows if row["status"] != "void"),
        "void_count": sum(1 for row in rows if row["status"] == "void"),
        "by_kind": [{"kind": kind, **kinds[kind]} for kind in COST_KINDS],
    }
