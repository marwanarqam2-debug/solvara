"""Spare-parts stock health lines: balances, dead stock, stockout risk.

Read-only companion to ``part stock`` (current balances) and
``purchase reorder`` (order suggestions for low lines only). Every
tracked part/site line is judged as of a day: the balance is rebuilt
from movements stamped on or before ``--as-of`` (later movements are
counted, never included), compared with the reorder point, aged by
its last movement, and priced at the cheapest active catalogue row --
the reorder report's valuation basis, so both price a part alike.
Unpriced lines keep ``value_cents`` None instead of valuing at zero.
Demand is net outflow (issues minus returns) over the trailing
``--window-days``; cover is how long the balance lasts at that rate,
in milli-days. Dead stock is a positive balance whose last movement
is at least ``--dead-days`` old. Open orders give a projected balance
beside the physical one; catalogue prices and order states are
current records, only the movement ledger is rewound. Aggregation
and the exit contract live in ``stock_health_report``.
"""

from __future__ import annotations

from datetime import date

from solvara.errors import ValidationError
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import parse_day
from solvara.units import ratio_bp

MAX_DAYS = 3650
_MEDIUM_COVER_DAYS = 45  # cover at/under this is medium risk above reorder
_DEFAULT_LEAD_DAYS = 14  # assumed lead when no active supplier catalogues it
STATUS_RANK = {"stockout": 0, "critical": 1, "low": 2, "empty": 3, "healthy": 4}


def require_days(value: int, field: str) -> int:
    if value < 0:
        raise ValidationError(f"{field} must not be negative", code="negative_value")
    if not 1 <= value <= MAX_DAYS:
        raise ValidationError(f"{field} must be 1..{MAX_DAYS}", code="days_out_of_range")
    return value


def _status(balance: int, reorder_point: int) -> str:
    if balance == 0:
        return "stockout" if reorder_point > 0 else "empty"
    if balance < reorder_point:
        return "critical"
    return "low" if balance == reorder_point else "healthy"


def _risk(status: str, cover_milli_days: int | None, lead_days: int) -> str:
    if status == "stockout":
        return "stockout"
    if status == "critical":
        return "high"
    if cover_milli_days is not None and cover_milli_days <= lead_days * 1000:
        return "high"
    if status == "low":
        return "medium"
    if cover_milli_days is not None and cover_milli_days <= _MEDIUM_COVER_DAYS * 1000:
        return "medium"
    return "low"


def line_rows(store: Store, site: str | None, as_of: str, start: str) -> list[Row]:
    """One aggregate row per tracked part/site, movements to as_of only."""
    return store.fetch_all(
        "SELECT spare_parts.id AS part_id, spare_parts.code AS part,"
        " spare_parts.name, spare_parts.unit, spare_parts.reorder_point,"
        " sites.id AS site_id, sites.code AS site,"
        " SUM(stock_movements.quantity_delta) AS balance,"
        " COUNT(stock_movements.id) AS movements,"
        " MIN(substr(stock_movements.created_at, 1, 10)) AS first_movement_on,"
        " MAX(substr(stock_movements.created_at, 1, 10)) AS last_movement_on,"
        " SUM(CASE WHEN stock_movements.kind = 'receipt'"
        "  THEN stock_movements.quantity_delta ELSE 0 END) AS received_quantity,"
        " SUM(CASE WHEN stock_movements.kind = 'issue'"
        "  THEN -stock_movements.quantity_delta ELSE 0 END) AS issued_quantity,"
        " SUM(CASE WHEN stock_movements.kind = 'return'"
        "  THEN stock_movements.quantity_delta ELSE 0 END) AS returned_quantity,"
        " SUM(CASE WHEN stock_movements.kind = 'adjustment'"
        "  THEN stock_movements.quantity_delta ELSE 0 END) AS adjustment_quantity,"
        " SUM(CASE WHEN stock_movements.kind = 'issue'"
        "  AND substr(stock_movements.created_at, 1, 10) > ?"
        "  THEN -stock_movements.quantity_delta ELSE 0 END) AS issued_in_window,"
        " SUM(CASE WHEN stock_movements.kind = 'return'"
        "  AND substr(stock_movements.created_at, 1, 10) > ?"
        "  THEN stock_movements.quantity_delta ELSE 0 END) AS returned_in_window"
        " FROM stock_movements"
        " JOIN spare_parts ON spare_parts.id = stock_movements.part_id"
        " JOIN sites ON sites.id = stock_movements.site_id"
        " WHERE substr(stock_movements.created_at, 1, 10) <= ?"
        " AND (? IS NULL OR sites.code = ?)"
        " GROUP BY spare_parts.id, sites.id"
        " ORDER BY sites.code, spare_parts.code",
        (start, start, as_of, site, site),
    )


def best_catalog(store: Store) -> dict[int, Row]:
    """Cheapest active catalogue row per part, fastest on a tie."""
    best: dict[int, Row] = {}
    for row in store.fetch_all(
        "SELECT supplier_parts.part_id, supplier_parts.unit_price_cents,"
        " COALESCE(supplier_parts.lead_time_days, suppliers.lead_time_days)"
        "  AS lead_time_days, suppliers.code AS supplier"
        " FROM supplier_parts"
        " JOIN suppliers ON suppliers.id = supplier_parts.supplier_id"
        " WHERE suppliers.status = 'active'"
        " ORDER BY supplier_parts.part_id, supplier_parts.unit_price_cents,"
        " COALESCE(supplier_parts.lead_time_days, suppliers.lead_time_days),"
        " suppliers.code"
    ):
        best.setdefault(int(row["part_id"]), row)
    return best


def on_order(store: Store, as_of: str) -> dict[tuple[int, int], int]:
    """Outstanding open-order quantity per (part, site)."""
    return {
        (int(row["part_id"]), int(row["site_id"])): int(row["qty"])
        for row in store.fetch_all(
            "SELECT purchase_lines.part_id, purchase_orders.site_id,"
            " SUM(purchase_lines.quantity - purchase_lines.received_quantity) AS qty"
            " FROM purchase_lines"
            " JOIN purchase_orders ON purchase_orders.id = purchase_lines.po_id"
            " WHERE purchase_orders.status IN ('placed', 'partially_received')"
            " AND purchase_orders.ordered_on <= ?"
            " GROUP BY purchase_lines.part_id, purchase_orders.site_id",
            (as_of,),
        )
    }


def untracked(store: Store, site: str | None, as_of: str) -> list[Payload]:
    """Parts existing by as_of with no movement in scope by then."""
    rows = store.fetch_all(
        "SELECT spare_parts.code AS part, spare_parts.name, spare_parts.unit,"
        " spare_parts.reorder_point FROM spare_parts"
        " WHERE substr(spare_parts.created_at, 1, 10) <= ?"
        " AND NOT EXISTS (SELECT 1 FROM stock_movements"
        "  JOIN sites ON sites.id = stock_movements.site_id"
        "  WHERE stock_movements.part_id = spare_parts.id"
        "  AND substr(stock_movements.created_at, 1, 10) <= ?"
        "  AND (? IS NULL OR sites.code = ?))"
        " ORDER BY spare_parts.code",
        (as_of, as_of, site, site),
    )
    return [dict(row) for row in rows]


def after_as_of(store: Store, site: str | None, as_of: str) -> int:
    row = store.fetch_one(
        "SELECT COUNT(*) AS n FROM stock_movements"
        " JOIN sites ON sites.id = stock_movements.site_id"
        " WHERE substr(stock_movements.created_at, 1, 10) > ?"
        " AND (? IS NULL OR sites.code = ?)",
        (as_of, site, site),
    )
    return int(row["n"]) if row else 0


def build_line(
    row: Row,
    day: date,
    dead_days: int,
    window_days: int,
    catalog: Row | None,
    on_order_quantity: int,
) -> Payload:
    balance = int(row["balance"])
    reorder = int(row["reorder_point"])
    status = _status(balance, reorder)
    days_since = (day - parse_day(str(row["last_movement_on"]), "last_movement_on")).days
    dead = balance > 0 and days_since >= dead_days
    issued = int(row["issued_in_window"])
    returned = int(row["returned_in_window"])
    demand = max(0, issued - returned)
    cover = balance * window_days * 1000 // demand if demand > 0 else None
    price = int(catalog["unit_price_cents"]) if catalog is not None else None
    lead = int(catalog["lead_time_days"]) if catalog is not None else _DEFAULT_LEAD_DAYS
    return {
        "part": row["part"],
        "name": row["name"],
        "site": row["site"],
        "unit": row["unit"],
        "balance": balance,
        "reorder_point": reorder,
        "deficit": max(0, reorder - balance),
        "surplus": max(0, balance - reorder),
        "cover_bp": ratio_bp(balance, reorder),
        "status": status,
        "critical": balance < reorder,
        "low": balance <= reorder,
        "stockout_risk": _risk(status, cover, lead),
        "movements": int(row["movements"]),
        "first_movement_on": row["first_movement_on"],
        "last_movement_on": row["last_movement_on"],
        "days_since_movement": days_since,
        "dead": dead,
        "received_quantity": int(row["received_quantity"]),
        "issued_quantity": int(row["issued_quantity"]),
        "returned_quantity": int(row["returned_quantity"]),
        "adjustment_quantity": int(row["adjustment_quantity"]),
        "issued_in_window": issued,
        "returned_in_window": returned,
        "net_demand_in_window": demand,
        "cover_milli_days": cover,
        "on_order_quantity": on_order_quantity,
        "projected_balance": balance + on_order_quantity,
        "covered_by_open_order": balance < reorder <= balance + on_order_quantity,
        "supplier": catalog["supplier"] if catalog is not None else None,
        "lead_time_days": lead if catalog is not None else None,
        "unit_price_cents": price,
        "value_cents": balance * price if price is not None else None,
        "dead_value_cents": (balance * price if dead else 0) if price is not None else None,
        "excess_value_cents": max(0, balance - reorder) * price if price is not None else None,
    }
