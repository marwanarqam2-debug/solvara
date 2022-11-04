"""Spare-part suppliers and their part catalogues.

A supplier carries a default lead time; a catalogue row for one part
may override that lead time and fixes the unit price and minimum
order quantity procurement plans against. Suspended or terminated
suppliers keep their history but refuse new purchase orders, so a
lapsed relationship cannot quietly keep buying.
"""

from __future__ import annotations

from solvara import entity, validate
from solvara.errors import ConflictError, ValidationError
from solvara.render import Payload
from solvara.stock import part_row
from solvara.store import Row, Store
from solvara.timeutil import format_instant, now_utc
from solvara.units import format_bp, format_cents, require_non_negative, require_positive

SUPPLIER_KINDS = ("oem", "distributor", "manufacturer")
SUPPLIER_STATUSES = ("active", "suspended", "terminated")
SUPPLIER_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "active": ("suspended", "terminated"),
    "suspended": ("active", "terminated"),
    "terminated": (),
}
MAX_LEAD_DAYS = 3650

_SELECT = "SELECT suppliers.* FROM suppliers"
_SPEC: entity.Spec = (
    "code",
    "name",
    "kind",
    "lead_time_days",
    "status",
    "rating_bp",
    ("rating", lambda r: format_bp(r["rating_bp"]) if r["rating_bp"] is not None else None),
    "contact_email",
    "created_by",
    "note",
)
supplier_row = entity.row_lookup(_SELECT, "suppliers", "supplier")


def require_lead_days(days: int, field: str = "lead_time_days") -> int:
    require_non_negative(days, field)
    if days > MAX_LEAD_DAYS:
        raise ValidationError(
            f"{field} must not exceed {MAX_LEAD_DAYS} days", code="lead_out_of_range"
        )
    return days


def _present(store: Store, row: Row) -> Payload:
    result = entity.present(row, _SPEC)
    counts = store.fetch_one(
        "SELECT (SELECT COUNT(*) FROM supplier_parts WHERE supplier_id = ?) AS catalog_parts,"
        " (SELECT COUNT(*) FROM purchase_orders WHERE supplier_id = ?) AS purchase_orders,"
        " (SELECT COUNT(*) FROM purchase_orders WHERE supplier_id = ?"
        "  AND status IN ('placed','partially_received')) AS open_orders",
        (row["id"], row["id"], row["id"]),
    )
    for key in ("catalog_parts", "purchase_orders", "open_orders"):
        result[key] = int(counts[key]) if counts else 0
    return result


def add_supplier(
    store: Store,
    actor: str,
    *,
    code: str,
    name: str,
    kind: str,
    lead_time_days: int,
    rating_bp: int | None = None,
    contact_email: str = "",
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    name = validate.require_name(name, max_len=120)
    kind = validate.require_choice(kind, SUPPLIER_KINDS, "kind")
    require_lead_days(lead_time_days)
    if rating_bp is not None and not 0 <= rating_bp <= 10_000:
        raise ValidationError("rating must be between 0 and 100 percent", code="rating_range")
    email = validate.optional_text(contact_email, "contact_email", max_len=160)
    if email and "@" not in email:
        raise ValidationError(f"contact_email is not an address: {email!r}", code="bad_email")
    with store.transaction():
        entity.require_unique_code(store, "suppliers", code, "supplier")
        entity.insert_coded_row(
            store,
            actor,
            table="suppliers",
            values={
                "code": code,
                "name": name,
                "kind": kind,
                "lead_time_days": lead_time_days,
                "status": "active",
                "rating_bp": rating_bp,
                "contact_email": email,
                "created_by": actor,
                "note": validate.optional_text(note, "note"),
            },
            audit_action="supplier.add",
            entity="supplier",
            detail=f"{kind} lead {lead_time_days}d",
        )
        return _present(store, supplier_row(store, code))


def get_supplier(store: Store, code: str) -> Payload:
    return _present(store, supplier_row(store, code))


def list_suppliers(
    store: Store, *, status: str | None = None, kind: str | None = None
) -> list[Payload]:
    status = validate.optional_choice(status, SUPPLIER_STATUSES, "status")
    kind = validate.optional_choice(kind, SUPPLIER_KINDS, "kind")
    rows = store.fetch_all(
        "SELECT * FROM suppliers WHERE (? IS NULL OR status = ?)"
        " AND (? IS NULL OR kind = ?) ORDER BY code",
        (status, status, kind, kind),
    )
    return [_present(store, row) for row in rows]


def require_active_supplier(row: Row) -> Row:
    if row["status"] != "active":
        raise ConflictError(
            f"supplier {row['code']} is {row['status']} and cannot take orders",
            code="supplier_not_active",
        )
    return row


def set_supplier_status(store: Store, actor: str, code: str, status: str) -> Payload:
    status = validate.require_choice(status, SUPPLIER_STATUSES, "status")
    with store.transaction():
        row = supplier_row(store, code)

        def guard() -> None:
            if status == "terminated":
                open_row = store.fetch_one(
                    "SELECT code FROM purchase_orders WHERE supplier_id = ?"
                    " AND status IN ('placed','partially_received') ORDER BY code LIMIT 1",
                    (row["id"],),
                )
                if open_row is not None:
                    raise ConflictError(
                        f"supplier {code} has open order {open_row['code']};"
                        " receive or cancel it before terminating",
                        code="supplier_has_open_orders",
                    )

        entity.apply_status_change(
            store,
            actor,
            table="suppliers",
            label="supplier",
            row=row,
            target=status,
            transitions=SUPPLIER_TRANSITIONS,
            audit_action="supplier.status",
            entity="supplier",
            guard=guard,
        )
        return _present(store, supplier_row(store, code))


_CATALOG_SELECT = (
    "SELECT supplier_parts.*, suppliers.code AS supplier_code,"
    " suppliers.lead_time_days AS supplier_lead_days,"
    " suppliers.status AS supplier_status, spare_parts.code AS part_code,"
    " spare_parts.unit AS unit FROM supplier_parts"
    " JOIN suppliers ON suppliers.id = supplier_parts.supplier_id"
    " JOIN spare_parts ON spare_parts.id = supplier_parts.part_id"
)
_CATALOG_SPEC: entity.Spec = (
    ("supplier", "supplier_code"),
    ("part", "part_code"),
    "unit",
    "lead_time_days",
    (
        "effective_lead_time_days",
        lambda r: r["lead_time_days"]
        if r["lead_time_days"] is not None
        else r["supplier_lead_days"],
    ),
    "unit_price_cents",
    ("unit_price_usd", lambda r: format_cents(int(r["unit_price_cents"]))),
    "min_order_quantity",
    "supplier_status",
)


def catalog_row(store: Store, supplier_id: int, part_id: int) -> Row | None:
    return store.fetch_one(
        f"{_CATALOG_SELECT} WHERE supplier_parts.supplier_id = ?"
        " AND supplier_parts.part_id = ?",
        (supplier_id, part_id),
    )


def effective_lead_days(catalog: Row | None, supplier: Row) -> int:
    """Catalogue override when present, else the supplier default."""
    if catalog is not None and catalog["lead_time_days"] is not None:
        return int(catalog["lead_time_days"])
    return int(supplier["lead_time_days"])


def set_catalog_part(
    store: Store,
    actor: str,
    *,
    supplier_code: str,
    part_code: str,
    unit_price_cents: int,
    lead_time_days: int | None = None,
    min_order_quantity: int = 1,
) -> Payload:
    """Insert or reprice one catalogue row; repricing is audited."""
    require_non_negative(unit_price_cents, "unit_price")
    require_positive(min_order_quantity, "min_order_quantity")
    if lead_time_days is not None:
        require_lead_days(lead_time_days)
    with store.transaction():
        supplier = require_active_supplier(supplier_row(store, supplier_code))
        part = part_row(store, part_code)
        stamp = format_instant(now_utc())
        existing = catalog_row(store, int(supplier["id"]), int(part["id"]))
        if existing is None:
            store.execute(
                "INSERT INTO supplier_parts(supplier_id, part_id, lead_time_days,"
                " unit_price_cents, min_order_quantity, created_at, updated_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    supplier["id"],
                    part["id"],
                    lead_time_days,
                    unit_price_cents,
                    min_order_quantity,
                    stamp,
                    stamp,
                ),
            )
            action = "supplier.catalog_add"
        else:
            store.execute(
                "UPDATE supplier_parts SET lead_time_days = ?, unit_price_cents = ?,"
                " min_order_quantity = ?, updated_at = ? WHERE id = ?",
                (lead_time_days, unit_price_cents, min_order_quantity, stamp, existing["id"]),
            )
            action = "supplier.catalog_update"
        store.audit(
            actor,
            action,
            "supplier",
            supplier_code,
            f"{part_code} at {format_cents(unit_price_cents)} USD",
        )
        written = catalog_row(store, int(supplier["id"]), int(part["id"]))
        return entity.present(entity.require_written(written), _CATALOG_SPEC)


def list_catalog(
    store: Store, *, supplier_code: str | None = None, part_code: str | None = None
) -> list[Payload]:
    supplier_filter = validate.optional_code(supplier_code, "supplier")
    part_filter = validate.optional_code(part_code, "part")
    rows = store.fetch_all(
        f"{_CATALOG_SELECT} WHERE (? IS NULL OR suppliers.code = ?)"
        " AND (? IS NULL OR spare_parts.code = ?)"
        " ORDER BY suppliers.code, spare_parts.code",
        (supplier_filter, supplier_filter, part_filter, part_filter),
    )
    return entity.present_all(rows, _CATALOG_SPEC)


def remove_catalog_part(
    store: Store, actor: str, *, supplier_code: str, part_code: str
) -> Payload:
    with store.transaction():
        supplier = supplier_row(store, supplier_code)
        part = part_row(store, part_code)
        existing = catalog_row(store, int(supplier["id"]), int(part["id"]))
        if existing is None:
            raise ConflictError(
                f"supplier {supplier_code} does not catalogue {part_code}",
                code="catalog_not_found",
            )
        presented = entity.present(existing, _CATALOG_SPEC)
        store.execute("DELETE FROM supplier_parts WHERE id = ?", (existing["id"],))
        store.audit(actor, "supplier.catalog_remove", "supplier", supplier_code, part_code)
        presented["removed"] = True
        return presented
