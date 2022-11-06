"""Goods receipts: deliveries against placed purchase orders.

Recording a receipt is the moment ordered parts become stock: each
receipt line posts a ``receipt`` stock movement at the order's site
through the shared stock ledger, so balances, reorder flags and
consumption all see the delivery immediately. Cumulative received
quantity per part may never exceed the ordered quantity; partial
deliveries move the order to ``partially_received`` until the last
unit lands. Voiding reverses the movements and the received counts
together, and is refused when the stock has already been consumed.
"""

from __future__ import annotations

from solvara import entity, purchases, stock, validate
from solvara.errors import ConflictError, ValidationError
from solvara.render import Payload
from solvara.sites import get_site_row
from solvara.store import Row, Store
from solvara.timeutil import format_instant, now_utc, parse_day
from solvara.units import require_positive

RECEIPT_STATUSES = ("recorded", "void")

_SELECT = (
    "SELECT goods_receipts.*, purchase_orders.code AS purchase_code,"
    " purchase_orders.site_id AS site_id, sites.code AS site_code,"
    " suppliers.code AS supplier_code FROM goods_receipts"
    " JOIN purchase_orders ON purchase_orders.id = goods_receipts.po_id"
    " JOIN sites ON sites.id = purchase_orders.site_id"
    " JOIN suppliers ON suppliers.id = purchase_orders.supplier_id"
)
_SPEC: entity.Spec = (
    "code",
    ("purchase_order", "purchase_code"),
    ("supplier", "supplier_code"),
    ("site", "site_code"),
    "received_on",
    "received_by",
    "status",
    "voided_by",
    "void_reason",
    "note",
)
receipt_row = entity.row_lookup(_SELECT, "goods_receipts", "goods receipt")


def parse_receipt_lines(text: str) -> list[tuple[str, int]]:
    """Parse ``PART:QTY,PART:QTY`` into validated (part, quantity) pairs."""
    pairs: list[tuple[str, int]] = []
    seen: set[str] = set()
    for chunk in text.split(","):
        part_code, sep, quantity_text = chunk.strip().partition(":")
        if not sep or not quantity_text.strip():
            raise ValidationError(
                f"receipt line must be PART:QUANTITY: {chunk!r}", code="bad_receipt_line"
            )
        part_code = validate.require_code(part_code.strip(), "part")
        if part_code in seen:
            raise ValidationError(
                f"part {part_code} appears twice in one receipt", code="duplicate_receipt_line"
            )
        seen.add(part_code)
        try:
            quantity = int(quantity_text.strip())
        except ValueError:
            raise ValidationError(
                f"receipt quantity is not a whole number: {quantity_text!r}",
                code="bad_quantity",
            ) from None
        pairs.append((part_code, require_positive(quantity, "quantity")))
    if not pairs:
        raise ValidationError("a receipt needs at least one line", code="bad_receipt_line")
    return pairs


def _receipt_lines(store: Store, receipt_id: int) -> list[Payload]:
    rows = store.fetch_all(
        "SELECT receipt_lines.*, spare_parts.code AS part_code,"
        " spare_parts.unit AS unit FROM receipt_lines"
        " JOIN spare_parts ON spare_parts.id = receipt_lines.part_id"
        " WHERE receipt_lines.receipt_id = ? ORDER BY spare_parts.code",
        (receipt_id,),
    )
    return [
        {
            "part": row["part_code"],
            "unit": row["unit"],
            "quantity": int(row["quantity"]),
            "movement": row["movement_code"],
        }
        for row in rows
    ]


def present_receipt(store: Store, row: Row) -> Payload:
    result = entity.present(row, _SPEC)
    result["lines"] = _receipt_lines(store, int(row["id"]))
    result["total_quantity"] = sum(int(line["quantity"]) for line in result["lines"])  # type: ignore[arg-type]
    return result


def _refresh_order_status(store: Store, po_id: int) -> str:
    lines = purchases.line_rows(store, po_id)
    received = sum(int(line["received_quantity"]) for line in lines)
    ordered = sum(int(line["quantity"]) for line in lines)
    status = "received" if received >= ordered else "partially_received"
    if received == 0:
        status = "placed"
    store.execute(
        "UPDATE purchase_orders SET status = ?, updated_at = ? WHERE id = ?",
        (status, format_instant(now_utc()), po_id),
    )
    return status


def record_receipt(
    store: Store,
    actor: str,
    *,
    code: str,
    purchase_code: str,
    received_on: str,
    lines_text: str,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    received = parse_day(received_on, "received_on")
    pairs = parse_receipt_lines(lines_text)
    with store.transaction():
        order = purchases.purchase_row(store, purchase_code)
        if order["status"] not in purchases.OPEN_STATUSES:
            raise ConflictError(
                f"purchase order {purchase_code} is {order['status']};"
                " only placed orders can be received against",
                code="purchase_not_open",
            )
        if received < parse_day(str(order["ordered_on"])):
            raise ValidationError(
                "received_on must not be before the order date", code="bad_period"
            )
        entity.require_unique_code(store, "goods_receipts", code, "goods receipt")
        order_lines = {
            str(line["part_code"]): line
            for line in purchases.line_rows(store, int(order["id"]))
        }
        for part_code, quantity in pairs:
            line = order_lines.get(part_code)
            if line is None:
                raise ConflictError(
                    f"part {part_code} is not on purchase order {purchase_code}",
                    code="part_not_on_order",
                )
            outstanding = int(line["quantity"]) - int(line["received_quantity"])
            if quantity > outstanding:
                raise ConflictError(
                    f"receiving {quantity} of {part_code} exceeds the"
                    f" {outstanding} still outstanding on {purchase_code}",
                    code="over_receipt",
                )
        entity.insert_coded_row(
            store,
            actor,
            table="goods_receipts",
            values={
                "code": code,
                "po_id": order["id"],
                "received_on": received.isoformat(),
                "received_by": actor,
                "status": "recorded",
                "voided_by": "",
                "void_reason": "",
                "note": validate.optional_text(note, "note"),
            },
            audit_action="receipt.record",
            entity="goods_receipt",
            detail=f"against {purchase_code}",
        )
        receipt = receipt_row(store, code)
        site = get_site_row(store, str(order["site_code"]))
        stamp = format_instant(now_utc())
        balances: dict[str, int] = {}
        for part_code, quantity in pairs:
            part = stock.part_row(store, part_code)
            movement_code = f"{code}-{part_code}"
            movement = stock.record_movement(
                store,
                actor,
                code=movement_code,
                part=part,
                site=site,
                kind="receipt",
                quantity_delta=quantity,
                note=f"goods receipt {code} against {purchase_code}",
            )
            balances[part_code] = int(movement["balance_after"])
            store.execute(
                "INSERT INTO receipt_lines(receipt_id, part_id, quantity,"
                " movement_code, created_at) VALUES (?, ?, ?, ?, ?)",
                (receipt["id"], part["id"], quantity, movement_code, stamp),
            )
            store.execute(
                "UPDATE purchase_lines SET received_quantity = received_quantity + ?,"
                " updated_at = ? WHERE po_id = ? AND part_id = ?",
                (quantity, stamp, order["id"], part["id"]),
            )
        order_status = _refresh_order_status(store, int(order["id"]))
        result = present_receipt(store, receipt_row(store, code))
        result["purchase_status"] = order_status
        result["stock_balances"] = balances
        return result


def get_receipt(store: Store, code: str) -> Payload:
    return present_receipt(store, receipt_row(store, code))


def list_receipts(
    store: Store,
    *,
    purchase_code: str | None = None,
    status: str | None = None,
    site_code: str | None = None,
) -> list[Payload]:
    purchase_filter = validate.optional_code(purchase_code, "purchase_order")
    status = validate.optional_choice(status, RECEIPT_STATUSES, "status")
    site_filter = validate.optional_code(site_code, "site")
    rows = store.fetch_all(
        f"{_SELECT} WHERE (? IS NULL OR purchase_orders.code = ?)"
        " AND (? IS NULL OR goods_receipts.status = ?)"
        " AND (? IS NULL OR sites.code = ?)"
        " ORDER BY goods_receipts.received_on, goods_receipts.code",
        (
            purchase_filter,
            purchase_filter,
            status,
            status,
            site_filter,
            site_filter,
        ),
    )
    return [present_receipt(store, row) for row in rows]


def void_receipt(store: Store, actor: str, code: str, *, reason: str) -> Payload:
    """Reverse a receipt: stock out, counts down, order status refreshed."""
    reason = validate.optional_text(reason, "reason")
    if not reason:
        raise ValidationError("voiding a receipt requires a reason", code="note_required")
    with store.transaction():
        row = receipt_row(store, code)
        if row["status"] == "void":
            raise ConflictError(f"goods receipt {code} is already void", code="already_in_status")
        entity.require_second_person(
            row["received_by"], actor, f"{actor} recorded {code} and cannot void it"
        )
        site = get_site_row(store, str(row["site_code"]))
        stamp = format_instant(now_utc())
        for line in _receipt_lines(store, int(row["id"])):
            part = stock.part_row(store, str(line["part"]))
            stock.record_movement(
                store,
                actor,
                code=f"VOID-{code}-{line['part']}",
                part=part,
                site=site,
                kind="adjustment",
                quantity_delta=-int(line["quantity"]),
                note=f"void of goods receipt {code}: {reason}",
            )
            store.execute(
                "UPDATE purchase_lines SET received_quantity = received_quantity - ?,"
                " updated_at = ? WHERE po_id = ? AND part_id = ?",
                (line["quantity"], stamp, row["po_id"], part["id"]),
            )
        store.execute(
            "UPDATE goods_receipts SET status = 'void', voided_by = ?,"
            " void_reason = ?, updated_at = ? WHERE id = ?",
            (actor, reason, stamp, row["id"]),
        )
        store.audit(actor, "receipt.void", "goods_receipt", code, reason)
        order_status = _refresh_order_status(store, int(row["po_id"]))
        result = present_receipt(store, receipt_row(store, code))
        result["purchase_status"] = order_status
        return result
