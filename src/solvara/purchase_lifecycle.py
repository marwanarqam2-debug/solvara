"""Purchase-order lifecycle: approve, place, cancel.

Approval is a second person's decision on a non-empty draft.
Placing freezes the order for receipt; cancelling is refused once
anything has been received, because stock already on the shelf
cannot be un-bought by cancelling paperwork.
"""

from __future__ import annotations

from solvara import entity, purchases, suppliers, validate
from solvara.errors import ConflictError, ValidationError
from solvara.render import Payload
from solvara.store import Store
from solvara.timeutil import format_instant, now_utc, parse_day


def approve_purchase(store: Store, actor: str, code: str) -> Payload:
    with store.transaction():
        row = purchases.purchase_row(store, code)
        if row["status"] != "draft":
            raise ConflictError(
                f"purchase order {code} is {row['status']}; only drafts can be approved",
                code="bad_transition",
            )
        if not purchases.line_rows(store, int(row["id"])):
            raise ConflictError(
                f"purchase order {code} has no lines and cannot be approved",
                code="empty_purchase_order",
            )
        suppliers.require_active_supplier(suppliers.supplier_row(store, row["supplier_code"]))
        entity.approve_row(
            store,
            actor,
            table="purchase_orders",
            row=row,
            entity="purchase_order",
            audit_action="purchase.approve",
            segregation_message=f"{actor} created {code} and cannot approve it",
        )
        return purchases.present_purchase(store, purchases.purchase_row(store, code))


def place_purchase(
    store: Store, actor: str, code: str, *, placed_on: str | None = None
) -> Payload:
    with store.transaction():
        row = purchases.purchase_row(store, code)
        if row["status"] != "approved":
            raise ConflictError(
                f"purchase order {code} is {row['status']}; only approved orders"
                " can be placed",
                code="bad_transition",
            )
        suppliers.require_active_supplier(suppliers.supplier_row(store, row["supplier_code"]))
        placed = parse_day(placed_on, "placed_on") if placed_on else parse_day(row["ordered_on"])
        if placed < parse_day(row["ordered_on"]):
            raise ValidationError(
                "placed_on must not be before ordered_on", code="bad_period"
            )
        store.execute(
            "UPDATE purchase_orders SET status = 'placed', placed_on = ?,"
            " updated_at = ? WHERE id = ?",
            (placed.isoformat(), format_instant(now_utc()), row["id"]),
        )
        store.audit(actor, "purchase.place", "purchase_order", code, placed.isoformat())
        return purchases.present_purchase(store, purchases.purchase_row(store, code))


def cancel_purchase(store: Store, actor: str, code: str, *, reason: str = "") -> Payload:
    reason = validate.optional_text(reason, "reason")
    with store.transaction():
        row = purchases.purchase_row(store, code)
        if row["status"] == "cancelled":
            raise ConflictError(
                f"purchase order {code} is already cancelled", code="already_in_status"
            )
        received = sum(
            int(line["received_quantity"])
            for line in purchases.line_rows(store, int(row["id"]))
        )
        if received > 0 or row["status"] in ("partially_received", "received"):
            raise ConflictError(
                f"purchase order {code} has {received} received units and"
                " cannot be cancelled",
                code="purchase_has_receipts",
            )
        entity.set_status(
            store,
            actor,
            table="purchase_orders",
            label="purchase order",
            current_row=row,
            allowed_from=("draft", "approved", "placed"),
            target="cancelled",
            entity="purchase_order",
            audit_action="purchase.cancel",
        )
        if reason:
            store.audit(actor, "purchase.cancel_reason", "purchase_order", code, reason)
        return purchases.present_purchase(store, purchases.purchase_row(store, code))
