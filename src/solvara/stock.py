"""Site spare-part stock: a movement ledger, never a stored balance.

Every receipt, issue, return and adjustment is a coded movement row;
the balance at a site is the sum of its deltas, so the ledger and the
balance cannot disagree. Stock is tracked per part per site because
a fuse at one plant does not help a crew at another. Consumption
against a work order draws stock down when the part is tracked at
the asset's site (see ``crew.consume_part``); untracked parts keep
the old consumption-only behaviour so existing records stay valid.
Adjustments require a reason and may not drive a balance negative.
"""

from __future__ import annotations

from solvara.entity import Spec, present, present_all, require_row, require_unique_code
from solvara.errors import ConflictError, ValidationError
from solvara.render import Payload
from solvara.sites import get_site_row
from solvara.store import Row, Store
from solvara.timeutil import format_instant, now_utc
from solvara.units import require_non_negative, require_positive
from solvara.validate import optional_code, optional_text, require_code

MOVEMENT_KINDS = ("receipt", "issue", "return", "adjustment")

_MOVEMENT_SPEC: Spec = (
    ("code", "code"),
    ("part", "part_code"),
    ("site", "site_code"),
    ("kind", "kind"),
    ("quantity_delta", "quantity_delta"),
    ("work_order", "work_order_code"),
    ("asset", "asset_code"),
    ("note", "note"),
    ("actor", "actor"),
    ("created_at", "created_at"),
)
_MOVEMENT_SELECT = (
    "SELECT stock_movements.*, spare_parts.code AS part_code,"
    " sites.code AS site_code, work_orders.code AS work_order_code,"
    " assets.code AS asset_code FROM stock_movements"
    " JOIN spare_parts ON spare_parts.id = stock_movements.part_id"
    " JOIN sites ON sites.id = stock_movements.site_id"
    " LEFT JOIN work_orders ON work_orders.id = stock_movements.work_order_id"
    " LEFT JOIN assets ON assets.id = stock_movements.asset_id"
)


def part_row(store: Store, code: str) -> Row:
    row = store.fetch_one("SELECT * FROM spare_parts WHERE code = ?", (require_code(code),))
    return require_row(row, "part", code)


def balance(store: Store, part_id: int, site_id: int) -> int:
    row = store.fetch_one(
        "SELECT COALESCE(SUM(quantity_delta), 0) AS balance FROM stock_movements"
        " WHERE part_id = ? AND site_id = ?",
        (part_id, site_id),
    )
    return int(row["balance"]) if row else 0


def is_tracked(store: Store, part_id: int, site_id: int) -> bool:
    """True once any movement exists for the part at the site."""
    row = store.fetch_one(
        "SELECT id FROM stock_movements WHERE part_id = ? AND site_id = ? LIMIT 1",
        (part_id, site_id),
    )
    return row is not None


def record_movement(
    store: Store,
    actor: str,
    *,
    code: str,
    part: Row,
    site: Row,
    kind: str,
    quantity_delta: int,
    work_order_id: int | None = None,
    asset_id: int | None = None,
    note: str = "",
) -> Payload:
    """Insert one movement inside the caller's transaction.

    The resulting balance is checked here, once, so no caller can
    drive stock negative by forgetting the rule.
    """
    if quantity_delta == 0:
        raise ValidationError("stock movement quantity must not be zero", code="bad_quantity")
    require_unique_code(store, "stock_movements", code, "stock movement")
    new_balance = balance(store, int(part["id"]), int(site["id"])) + quantity_delta
    if new_balance < 0:
        raise ConflictError(
            f"insufficient stock of {part['code']} at {site['code']}:"
            f" balance would become {new_balance}",
            code="insufficient_stock",
        )
    store.execute(
        "INSERT INTO stock_movements(code, part_id, site_id, kind, quantity_delta,"
        " work_order_id, asset_id, note, actor, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            code,
            part["id"],
            site["id"],
            kind,
            quantity_delta,
            work_order_id,
            asset_id,
            note,
            actor,
            format_instant(now_utc()),
        ),
    )
    store.audit(
        actor, f"part.{kind}", "part", str(part["code"]), f"{quantity_delta:+d} at {site['code']}"
    )
    row = store.fetch_one(f"{_MOVEMENT_SELECT} WHERE stock_movements.code = ?", (code,))
    presented = present(require_row(row, "stock movement", code), _MOVEMENT_SPEC)
    presented["balance_after"] = new_balance
    presented["unit"] = part["unit"]
    return presented


def _site_movement(
    store: Store,
    actor: str,
    *,
    code: str,
    part_code: str,
    site_code: str,
    kind: str,
    quantity_delta: int,
    note: str,
) -> Payload:
    with store.transaction():
        return record_movement(
            store,
            actor,
            code=require_code(code),
            part=part_row(store, part_code),
            site=get_site_row(store, site_code),
            kind=kind,
            quantity_delta=quantity_delta,
            note=note,
        )


def receive_part(
    store: Store,
    actor: str,
    *,
    code: str,
    part_code: str,
    site_code: str,
    quantity: int,
    note: str = "",
) -> Payload:
    require_positive(quantity, "quantity")
    return _site_movement(
        store,
        actor,
        code=code,
        part_code=part_code,
        site_code=site_code,
        kind="receipt",
        quantity_delta=quantity,
        note=optional_text(note, "note"),
    )


def return_part(
    store: Store,
    actor: str,
    *,
    code: str,
    work_order_code: str,
    part_code: str,
    quantity: int,
    note: str = "",
) -> Payload:
    """Return unused parts from a work order to its asset's site stock."""
    require_positive(quantity, "quantity")
    with store.transaction():
        work = store.fetch_one(
            "SELECT work_orders.id, assets.id AS asset_id, assets.site_id"
            " FROM work_orders JOIN assets ON assets.id = work_orders.asset_id"
            " WHERE work_orders.code = ?",
            (require_code(work_order_code),),
        )
        work = require_row(work, "work order", work_order_code, "work_order_not_found")
        part = part_row(store, part_code)
        consumed = store.fetch_one(
            "SELECT COALESCE(SUM(quantity), 0) AS qty FROM part_consumption"
            " WHERE work_order_id = ? AND part_id = ?",
            (work["id"], part["id"]),
        )
        returned = store.fetch_one(
            "SELECT COALESCE(SUM(quantity_delta), 0) AS qty FROM stock_movements"
            " WHERE work_order_id = ? AND part_id = ? AND kind = 'return'",
            (work["id"], part["id"]),
        )
        net_consumed = int(consumed["qty"]) - int(returned["qty"]) if consumed and returned else 0
        if quantity > net_consumed:
            raise ConflictError(
                f"cannot return {quantity} of {part_code}: only {net_consumed}"
                f" net consumed on {work_order_code}",
                code="return_exceeds_consumption",
            )
        site = require_row(
            store.fetch_one("SELECT * FROM sites WHERE id = ?", (work["site_id"],)),
            "site",
            str(work["site_id"]),
        )
        return record_movement(
            store,
            actor,
            code=require_code(code),
            part=part,
            site=site,
            kind="return",
            quantity_delta=quantity,
            work_order_id=int(work["id"]),
            asset_id=int(work["asset_id"]),
            note=optional_text(note, "note"),
        )


def adjust_stock(
    store: Store,
    actor: str,
    *,
    code: str,
    part_code: str,
    site_code: str,
    quantity_delta: int,
    reason: str,
) -> Payload:
    """Signed correction (damage, count fix); a reason is mandatory."""
    reason = optional_text(reason, "reason")
    if not reason:
        raise ValidationError("stock adjustment requires a reason", code="note_required")
    return _site_movement(
        store,
        actor,
        code=code,
        part_code=part_code,
        site_code=site_code,
        kind="adjustment",
        quantity_delta=quantity_delta,
        note=reason,
    )


def set_reorder_point(store: Store, actor: str, *, part_code: str, reorder_point: int) -> Payload:
    require_non_negative(reorder_point, "reorder_point")
    with store.transaction():
        part = part_row(store, part_code)
        store.execute(
            "UPDATE spare_parts SET reorder_point = ? WHERE id = ?",
            (reorder_point, part["id"]),
        )
        store.audit(actor, "part.reorder_point", "part", part_code, str(reorder_point))
        updated = part_row(store, part_code)
        return {
            "code": updated["code"],
            "name": updated["name"],
            "unit": updated["unit"],
            "reorder_point": int(updated["reorder_point"]),
        }


def stock_levels(
    store: Store,
    *,
    site_code: str | None = None,
    part_code: str | None = None,
    low_only: bool = False,
) -> list[Payload]:
    """Balance per tracked part/site, with reorder-point flagging."""
    site_code = optional_code(site_code) if site_code is not None else None
    part_code = optional_code(part_code) if part_code is not None else None
    rows = store.fetch_all(
        "SELECT spare_parts.code AS part, spare_parts.name, spare_parts.unit,"
        " spare_parts.reorder_point, sites.code AS site,"
        " SUM(stock_movements.quantity_delta) AS balance,"
        " COUNT(stock_movements.id) AS movements"
        " FROM stock_movements"
        " JOIN spare_parts ON spare_parts.id = stock_movements.part_id"
        " JOIN sites ON sites.id = stock_movements.site_id"
        " WHERE (? IS NULL OR sites.code = ?) AND (? IS NULL OR spare_parts.code = ?)"
        " GROUP BY spare_parts.code, sites.code"
        " ORDER BY sites.code, spare_parts.code",
        (site_code, site_code, part_code, part_code),
    )
    levels: list[Payload] = []
    for row in rows:
        level = dict(row)
        level["low"] = int(row["balance"]) <= int(row["reorder_point"])
        if not low_only or level["low"]:
            levels.append(level)
    return levels


def list_movements(
    store: Store,
    *,
    site_code: str | None = None,
    part_code: str | None = None,
    kind: str | None = None,
) -> list[Payload]:
    site_code = optional_code(site_code) if site_code is not None else None
    part_code = optional_code(part_code) if part_code is not None else None
    if kind is not None and kind not in MOVEMENT_KINDS:
        raise ValidationError(f"unknown movement kind: {kind}", code="bad_choice")
    rows = store.fetch_all(
        f"{_MOVEMENT_SELECT} WHERE (? IS NULL OR sites.code = ?)"
        " AND (? IS NULL OR spare_parts.code = ?)"
        " AND (? IS NULL OR stock_movements.kind = ?)"
        " ORDER BY stock_movements.id",
        (site_code, site_code, part_code, part_code, kind, kind),
    )
    return present_all(rows, _MOVEMENT_SPEC)
