"""Purchase orders for spare parts.

An order is drafted against one supplier for delivery to one site,
approved by a second person, placed, and then received against (see
receipts.py). Money and dates are never stored twice: the total is
the exact sum of its lines and the expected date is the ordered date
plus the longest effective line lead time, both computed on read so
they cannot drift from the lines they summarise. Line lead times and
prices are snapshotted from the supplier catalogue when the line is
added, so a later catalogue reprice never rewrites an agreed order.
"""

from __future__ import annotations

from datetime import date, timedelta

from solvara import entity, suppliers, validate
from solvara.errors import ConflictError, ValidationError
from solvara.render import Payload
from solvara.sites import get_site_row
from solvara.store import Row, Store
from solvara.timeutil import parse_day
from solvara.units import format_cents

PO_STATUSES = (
    "draft",
    "approved",
    "placed",
    "partially_received",
    "received",
    "cancelled",
)
OPEN_STATUSES = ("placed", "partially_received")

_SELECT = (
    "SELECT purchase_orders.*, suppliers.code AS supplier_code,"
    " suppliers.lead_time_days AS supplier_lead_days,"
    " sites.code AS site_code FROM purchase_orders"
    " JOIN suppliers ON suppliers.id = purchase_orders.supplier_id"
    " JOIN sites ON sites.id = purchase_orders.site_id"
)
_SPEC: entity.Spec = (
    "code",
    ("supplier", "supplier_code"),
    ("site", "site_code"),
    "status",
    "ordered_on",
    "placed_on",
    "created_by",
    "approved_by",
    "note",
)
purchase_row = entity.row_lookup(_SELECT, "purchase_orders", "purchase order")

_LINE_SELECT = (
    "SELECT purchase_lines.*, spare_parts.code AS part_code,"
    " spare_parts.unit AS unit FROM purchase_lines"
    " JOIN spare_parts ON spare_parts.id = purchase_lines.part_id"
)
_LINE_SPEC: entity.Spec = (
    ("part", "part_code"),
    "unit",
    "quantity",
    "unit_price_cents",
    ("unit_price_usd", lambda r: format_cents(int(r["unit_price_cents"]))),
    (
        "line_total_cents",
        lambda r: int(r["quantity"]) * int(r["unit_price_cents"]),
    ),
    "received_quantity",
    (
        "outstanding_quantity",
        lambda r: int(r["quantity"]) - int(r["received_quantity"]),
    ),
    "lead_time_days",
)


def line_rows(store: Store, po_id: int) -> list[Row]:
    return store.fetch_all(
        f"{_LINE_SELECT} WHERE purchase_lines.po_id = ? ORDER BY spare_parts.code",
        (po_id,),
    )


def expected_on(row: Row, lines: list[Row]) -> date:
    """Ordered date plus the longest line lead (supplier default if empty)."""
    lead = max(
        (int(line["lead_time_days"]) for line in lines),
        default=int(row["supplier_lead_days"]),
    )
    try:
        return parse_day(str(row["ordered_on"])) + timedelta(days=lead)
    except OverflowError:
        raise ValidationError("expected date is out of range", code="out_of_range") from None


def present_purchase(store: Store, row: Row, *, with_lines: bool = True) -> Payload:
    lines = line_rows(store, int(row["id"]))
    result = entity.present(row, _SPEC)
    total = sum(int(line["quantity"]) * int(line["unit_price_cents"]) for line in lines)
    received_value = sum(
        int(line["received_quantity"]) * int(line["unit_price_cents"]) for line in lines
    )
    result["expected_on"] = expected_on(row, lines).isoformat()
    result["total_cents"] = total
    result["total_usd"] = format_cents(total)
    result["received_value_cents"] = received_value
    result["outstanding_cents"] = total - received_value
    result["line_count"] = len(lines)
    result["ordered_quantity"] = sum(int(line["quantity"]) for line in lines)
    result["received_quantity"] = sum(int(line["received_quantity"]) for line in lines)
    if with_lines:
        result["lines"] = entity.present_all(lines, _LINE_SPEC)
    return result


def add_purchase(
    store: Store,
    actor: str,
    *,
    code: str,
    supplier_code: str,
    site_code: str,
    ordered_on: str,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    ordered = parse_day(ordered_on, "ordered_on")
    with store.transaction():
        supplier = suppliers.require_active_supplier(
            suppliers.supplier_row(store, supplier_code)
        )
        site = get_site_row(store, site_code)
        if site["status"] == "decommissioned":
            raise ConflictError(f"site {site_code} is decommissioned", code="site_closed")
        entity.require_unique_code(store, "purchase_orders", code, "purchase order")
        entity.insert_coded_row(
            store,
            actor,
            table="purchase_orders",
            values={
                "code": code,
                "supplier_id": supplier["id"],
                "site_id": site["id"],
                "status": "draft",
                "ordered_on": ordered.isoformat(),
                "placed_on": None,
                "created_by": actor,
                "approved_by": "",
                "note": validate.optional_text(note, "note"),
            },
            audit_action="purchase.add",
            entity="purchase_order",
            detail=f"{supplier_code} for {site_code}",
        )
        return present_purchase(store, purchase_row(store, code))


def get_purchase(store: Store, code: str) -> Payload:
    return present_purchase(store, purchase_row(store, code))


def list_purchases(
    store: Store,
    *,
    status: str | None = None,
    supplier_code: str | None = None,
    site_code: str | None = None,
) -> list[Payload]:
    status = validate.optional_choice(status, PO_STATUSES, "status")
    supplier_filter = validate.optional_code(supplier_code, "supplier")
    site_filter = validate.optional_code(site_code, "site")
    rows = store.fetch_all(
        f"{_SELECT} WHERE (? IS NULL OR purchase_orders.status = ?)"
        " AND (? IS NULL OR suppliers.code = ?)"
        " AND (? IS NULL OR sites.code = ?)"
        " ORDER BY purchase_orders.ordered_on, purchase_orders.code",
        (status, status, supplier_filter, supplier_filter, site_filter, site_filter),
    )
    return [present_purchase(store, row, with_lines=False) for row in rows]
