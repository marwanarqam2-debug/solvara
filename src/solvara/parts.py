"""Spare parts and their consumption against work orders.

Consumption is recorded against a work order and draws down tracked
site stock when the part is stocked at the asset's site (see
stock.py); untracked parts keep a consumption ledger only. Split
from crew.py, where parts had grown alongside crew scheduling.
"""

from __future__ import annotations

from solvara import entity, stock, validate
from solvara.errors import ConflictError, NotFoundError, ValidationError
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import format_instant, now_utc
from solvara.units import require_positive


def _must(row: Row | None) -> Row:
    if row is None:  # pragma: no cover - row was just written in this transaction
        raise NotFoundError("record vanished after write", code="not_found")
    return row


_PART_SPEC: entity.Spec = (
    "code",
    "name",
    "unit",
    "reorder_point",
)


def add_part(
    store: Store,
    actor: str,
    *,
    code: str,
    name: str,
    unit: str = "each",
    reorder_point: int = 0,
) -> Payload:
    code = validate.require_code(code)
    name = validate.require_name(name)
    unit = validate.require_name(unit, "unit", max_len=32)
    if reorder_point < 0:
        raise ValidationError("reorder_point must not be negative", code="bad_quantity")
    with store.transaction():
        entity.require_unique_code(store, "spare_parts", code, "part")
        store.execute(
            "INSERT INTO spare_parts(code, name, unit, reorder_point, created_at)"
            " VALUES (?, ?, ?, ?, ?)",
            (code, name, unit, reorder_point, format_instant(now_utc())),
        )
        store.audit(actor, "part.add", "part", code, name)
        row = store.fetch_one("SELECT * FROM spare_parts WHERE code = ?", (code,))
        return entity.present(_must(row), _PART_SPEC)


def list_parts(store: Store) -> list[Payload]:
    return entity.present_all(
        store.fetch_all("SELECT * FROM spare_parts ORDER BY code"), _PART_SPEC
    )


def consume_part(
    store: Store,
    actor: str,
    *,
    work_order_code: str,
    part_code: str,
    quantity: int,
    note: str = "",
) -> Payload:
    require_positive(quantity, "quantity")
    with store.transaction():
        work = store.fetch_one(
            "SELECT work_orders.*, assets.code AS asset_code,"
            " assets.id AS asset_id, assets.site_id AS site_id FROM work_orders"
            " JOIN assets ON assets.id = work_orders.asset_id WHERE work_orders.code = ?",
            (validate.require_code(work_order_code),),
        )
        work = entity.require_row(work, "work order", work_order_code, "work_order_not_found")
        if work["status"] in ("completed", "cancelled"):
            raise ConflictError(
                f"work order {work_order_code} is {work['status']}", code="work_closed"
            )
        part = stock.part_row(store, part_code)
        consumption_id = store.execute(
            "INSERT INTO part_consumption(work_order_id, part_id, quantity, note, actor,"
            " created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (
                work["id"],
                part["id"],
                quantity,
                validate.optional_text(note, "note"),
                actor,
                format_instant(now_utc()),
            ),
        )
        store.audit(
            actor,
            "part.consume",
            "work_order",
            work_order_code,
            f"{quantity} x {part_code}",
        )
        balance_after: int | None = None
        if stock.is_tracked(store, int(part["id"]), int(work["site_id"])):
            site = entity.require_row(
                store.fetch_one("SELECT * FROM sites WHERE id = ?", (work["site_id"],)),
                "site",
                str(work["site_id"]),
            )
            movement = stock.record_movement(
                store,
                actor,
                code=f"ISSUE-{consumption_id}",
                part=part,
                site=site,
                kind="issue",
                quantity_delta=-quantity,
                work_order_id=int(work["id"]),
                asset_id=int(work["asset_id"]),
                note=validate.optional_text(note, "note"),
            )
            balance_after = int(movement["balance_after"])
        return {
            "work_order": work_order_code,
            "asset": work["asset_code"],
            "part": part_code,
            "quantity": quantity,
            "unit": part["unit"],
            "stock_balance_after": balance_after,
        }


def consumption_report(store: Store, *, work_order_code: str | None = None) -> list[Payload]:
    """Net consumption per work order/part: consumed minus returned."""
    work_order_code = (
        validate.require_code(work_order_code) if work_order_code is not None else None
    )
    rows = store.fetch_all(
        "WITH consumed AS ("
        " SELECT work_order_id, part_id, SUM(quantity) AS qty FROM part_consumption"
        " GROUP BY work_order_id, part_id),"
        " returned AS ("
        " SELECT work_order_id, part_id, SUM(quantity_delta) AS qty FROM stock_movements"
        " WHERE kind = 'return' AND work_order_id IS NOT NULL"
        " GROUP BY work_order_id, part_id)"
        " SELECT work_orders.code AS work_order, assets.code AS asset,"
        " spare_parts.code AS part, spare_parts.unit AS unit,"
        " consumed.qty AS consumed,"
        " COALESCE(returned.qty, 0) AS returned,"
        " consumed.qty - COALESCE(returned.qty, 0) AS quantity"
        " FROM consumed"
        " JOIN work_orders ON work_orders.id = consumed.work_order_id"
        " JOIN assets ON assets.id = work_orders.asset_id"
        " JOIN spare_parts ON spare_parts.id = consumed.part_id"
        " LEFT JOIN returned ON returned.work_order_id = consumed.work_order_id"
        " AND returned.part_id = consumed.part_id"
        " WHERE (? IS NULL OR work_orders.code = ?)"
        " ORDER BY work_orders.code, spare_parts.code",
        (work_order_code, work_order_code),
    )
    return [dict(row) for row in rows]
