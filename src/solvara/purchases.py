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

from datetime import date

from solvara import entity, suppliers, validate
from solvara.entity_present import present_all
from solvara.errors import ConflictError, ValidationError
from solvara.render import Payload
from solvara.sites import check_site_open, get_site_row
from solvara.sqlident import in_list_sql
from solvara.stock import part_row
from solvara.store import Row, Store
from solvara.timeutil import now_stamp, parse_day, shifted_day
from solvara.units import format_cents, require_non_negative, require_positive

PO_STATUSES = (
    "draft",
    "approved",
    "placed",
    "partially_received",
    "received",
    "cancelled",
)
OPEN_STATUSES = ("placed", "partially_received")

ORDER_SELECT = (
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
purchase_row = entity.row_lookup(ORDER_SELECT, "purchase_orders", "purchase order")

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
    entity.cents_field("unit_price_usd", "unit_price_cents"),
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


def line_rows_for_orders(store: Store, po_ids: list[int]) -> dict[int, list[Row]]:
    """Lines for many orders in one query, grouped by order id.

    Reports iterate orders; fetching lines per order is an N+1.
    The grouped result preserves each order's part-code ordering.
    """
    grouped: dict[int, list[Row]] = {po_id: [] for po_id in po_ids}
    if not po_ids:
        return grouped
    rows = store.fetch_all(
        in_list_sql(
            f"{_LINE_SELECT} WHERE purchase_lines.po_id",
            len(po_ids),
            " ORDER BY purchase_lines.po_id, spare_parts.code",
        ),
        tuple(po_ids),
    )
    for row in rows:
        grouped[int(row["po_id"])].append(row)
    return grouped


def expected_on(row: Row, lines: list[Row]) -> date:
    """Ordered date plus the longest line lead (supplier default if empty)."""
    lead = max(
        (int(line["lead_time_days"]) for line in lines),
        default=int(row["supplier_lead_days"]),
    )
    return shifted_day(parse_day(str(row["ordered_on"])), lead, "expected_on")


def present_purchase(
    store: Store, row: Row, *, with_lines: bool = True, lines: list[Row] | None = None
) -> Payload:
    if lines is None:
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
        result["lines"] = present_all(lines, _LINE_SPEC)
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
        supplier = suppliers.require_active_supplier(suppliers.supplier_row(store, supplier_code))
        site = get_site_row(store, site_code)
        check_site_open(site["status"], site_code)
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
        f"{ORDER_SELECT} WHERE (? IS NULL OR purchase_orders.status = ?)"
        " AND (? IS NULL OR suppliers.code = ?)"
        " AND (? IS NULL OR sites.code = ?)"
        " ORDER BY purchase_orders.ordered_on, purchase_orders.code",
        (status, status, supplier_filter, supplier_filter, site_filter, site_filter),
    )
    return [present_purchase(store, row, with_lines=False) for row in rows]


def _require_draft(row: Row, action: str) -> None:
    if row["status"] != "draft":
        raise ConflictError(
            f"purchase order {row['code']} is {row['status']}; {action} needs a draft",
            code="purchase_not_draft",
        )


def add_line(
    store: Store,
    actor: str,
    *,
    code: str,
    part_code: str,
    quantity: int,
    unit_price_cents: int | None = None,
) -> Payload:
    """Add (or top up) a draft line, snapshotting catalogue terms."""
    require_positive(quantity, "quantity")
    if unit_price_cents is not None:
        require_non_negative(unit_price_cents, "unit_price")
    with store.transaction():
        row = purchase_row(store, code)
        _require_draft(row, "adding lines")
        part = part_row(store, part_code)
        catalog = suppliers.catalog_row(store, int(row["supplier_id"]), int(part["id"]))
        if catalog is None and unit_price_cents is None:
            raise ValidationError(
                f"supplier {row['supplier_code']} does not catalogue {part_code};"
                " pass --unit-price-usd to order it off-catalogue",
                code="not_catalogued",
            )
        price = (
            unit_price_cents if unit_price_cents is not None else int(catalog["unit_price_cents"])  # type: ignore[index]
        )
        minimum = int(catalog["min_order_quantity"]) if catalog is not None else 1
        existing = store.fetch_one(
            "SELECT * FROM purchase_lines WHERE po_id = ? AND part_id = ?",
            (row["id"], part["id"]),
        )
        combined = quantity + (int(existing["quantity"]) if existing else 0)
        if combined < minimum:
            raise ConflictError(
                f"{part_code} has a minimum order quantity of {minimum}"
                f" from {row['supplier_code']}",
                code="below_minimum_order",
            )
        stamp = now_stamp()
        if existing is None:
            store.execute(
                "INSERT INTO purchase_lines(po_id, part_id, quantity, unit_price_cents,"
                " received_quantity, lead_time_days, created_at, updated_at)"
                " VALUES (?, ?, ?, ?, 0, ?, ?, ?)",
                (
                    row["id"],
                    part["id"],
                    quantity,
                    price,
                    suppliers.effective_lead_days(
                        catalog, {"lead_time_days": row["supplier_lead_days"]}
                    ),
                    stamp,
                    stamp,
                ),
            )
        else:
            if int(existing["unit_price_cents"]) != price:
                raise ConflictError(
                    f"{part_code} is already on {code} at"
                    f" {format_cents(int(existing['unit_price_cents']))} USD;"
                    " remove the line before repricing it",
                    code="line_price_conflict",
                )
            store.execute(
                "UPDATE purchase_lines SET quantity = ?, updated_at = ? WHERE id = ?",
                (combined, stamp, existing["id"]),
            )
        store.audit(actor, "purchase.line_add", "purchase_order", code, f"{quantity} x {part_code}")
        return present_purchase(store, purchase_row(store, code))


def remove_line(store: Store, actor: str, *, code: str, part_code: str) -> Payload:
    with store.transaction():
        row = purchase_row(store, code)
        _require_draft(row, "removing lines")
        part = part_row(store, part_code)
        existing = store.fetch_one(
            "SELECT id FROM purchase_lines WHERE po_id = ? AND part_id = ?",
            (row["id"], part["id"]),
        )
        if existing is None:
            raise ConflictError(
                f"purchase order {code} has no line for {part_code}", code="line_not_found"
            )
        store.execute("DELETE FROM purchase_lines WHERE id = ?", (existing["id"],))
        store.audit(actor, "purchase.line_remove", "purchase_order", code, part_code)
        return present_purchase(store, purchase_row(store, code))
