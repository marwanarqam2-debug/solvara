"""Procurement reports: overdue orders, lead-time performance, reorder.

Reports read the same computed totals and expected dates the order
presenter uses, so a report can never disagree with ``purchase
show``. Overdue and reorder reports carry a count field the CLI
turns into exit 1, matching the other negative-answer reports.
"""

from __future__ import annotations

from solvara import purchases, validate
from solvara.errors import ValidationError
from solvara.render import Payload
from solvara.store import Store
from solvara.timeutil import parse_day
from solvara.units import half_up_div, ratio_bp


def overdue_orders(store: Store, *, as_of: str, supplier_code: str | None = None) -> Payload:
    """Placed orders past their expected date with units outstanding."""
    day = parse_day(as_of, "as_of")
    supplier_filter = validate.optional_code(supplier_code, "supplier")
    rows = store.fetch_all(
        f"{purchases.ORDER_SELECT} WHERE purchase_orders.status IN"
        " ('placed','partially_received')"
        " AND (? IS NULL OR suppliers.code = ?)"
        " ORDER BY purchase_orders.ordered_on, purchase_orders.code",
        (supplier_filter, supplier_filter),
    )
    overdue: list[Payload] = []
    for row in rows:
        presented = purchases.present_purchase(store, row, with_lines=False)
        expected = parse_day(str(presented["expected_on"]))
        if expected >= day:
            continue
        presented["days_overdue"] = (day - expected).days
        presented["outstanding_quantity"] = int(presented["ordered_quantity"]) - int(
            presented["received_quantity"]
        )
        overdue.append(presented)
    overdue.sort(key=lambda item: (-int(item["days_overdue"]), str(item["code"])))  # type: ignore[arg-type]
    return {
        "as_of": day.isoformat(),
        "overdue": overdue,
        "overdue_count": len(overdue),
        "outstanding_cents": sum(int(item["outstanding_cents"]) for item in overdue),  # type: ignore[arg-type]
        "outstanding_quantity": sum(int(item["outstanding_quantity"]) for item in overdue),  # type: ignore[arg-type]
    }


def supplier_performance(store: Store, *, as_of: str, supplier_code: str | None = None) -> Payload:
    """Promised versus actual lead time per supplier.

    Promised lead is the computed expected date minus the ordered
    date; actual lead for a completed order is its last recorded
    receipt date minus the ordered date. Averages are milli-days so
    no float touches the report.
    """
    day = parse_day(as_of, "as_of")
    supplier_filter = validate.optional_code(supplier_code, "supplier")
    supplier_rows = store.fetch_all(
        "SELECT * FROM suppliers WHERE (? IS NULL OR code = ?) ORDER BY code",
        (supplier_filter, supplier_filter),
    )
    performance: list[Payload] = []
    for supplier in supplier_rows:
        orders = store.fetch_all(
            f"{purchases.ORDER_SELECT} WHERE purchase_orders.supplier_id = ?"
            " AND purchase_orders.status IN"
            " ('placed','partially_received','received')",
            (supplier["id"],),
        )
        promised: list[int] = []
        actual: list[int] = []
        late_days: list[int] = []
        on_time = 0
        open_overdue = 0
        for order in orders:
            lines = purchases.line_rows(store, int(order["id"]))
            expected = purchases.expected_on(order, lines)
            ordered = parse_day(str(order["ordered_on"]))
            promised.append((expected - ordered).days)
            if order["status"] in purchases.OPEN_STATUSES and expected < day:
                open_overdue += 1
            if order["status"] != "received":
                continue
            last = store.fetch_one(
                "SELECT MAX(received_on) AS last_on FROM goods_receipts"
                " WHERE po_id = ? AND status = 'recorded'",
                (order["id"],),
            )
            if last is None or last["last_on"] is None:
                continue
            delivered = parse_day(str(last["last_on"]))
            actual.append((delivered - ordered).days)
            if delivered <= expected:
                on_time += 1
            else:
                late_days.append((delivered - expected).days)
        completed = len(actual)
        performance.append(
            {
                "supplier": supplier["code"],
                "status": supplier["status"],
                "orders_placed": len(orders),
                "orders_received": completed,
                "open_overdue": open_overdue,
                "promised_lead_milli_days": (
                    half_up_div(sum(promised) * 1000, len(promised)) if promised else None
                ),
                "actual_lead_milli_days": (
                    half_up_div(sum(actual) * 1000, completed) if completed else None
                ),
                "on_time_bp": ratio_bp(on_time, completed),
                "late_orders": len(late_days),
                "avg_lateness_milli_days": (
                    half_up_div(sum(late_days) * 1000, len(late_days)) if late_days else None
                ),
                "worst_lateness_days": max(late_days) if late_days else 0,
            }
        )
    return {"as_of": day.isoformat(), "suppliers": performance, "count": len(performance)}


def _ceil_div(numerator: int, denominator: int) -> int:
    return -(-numerator // denominator)


def reorder_suggestions(store: Store, *, as_of: str, site_code: str | None = None) -> Payload:
    """Order suggestions for tracked stock at or below reorder point.

    The reorder point is treated as thirty days of cover, so lead
    demand is ``ceil(reorder_point * lead_days / 30)`` for the
    suggested supplier (cheapest active catalogue row, fastest on a
    tie). The suggested quantity restores the balance to reorder
    point plus lead demand, less units already on open orders for
    the site, rounded up to the supplier's minimum order quantity.
    """
    day = parse_day(as_of, "as_of")
    site_filter = validate.optional_code(site_code, "site")
    low_rows = store.fetch_all(
        "SELECT spare_parts.id AS part_id, spare_parts.code AS part,"
        " spare_parts.unit, spare_parts.reorder_point, sites.id AS site_id,"
        " sites.code AS site, SUM(stock_movements.quantity_delta) AS balance"
        " FROM stock_movements"
        " JOIN spare_parts ON spare_parts.id = stock_movements.part_id"
        " JOIN sites ON sites.id = stock_movements.site_id"
        " WHERE (? IS NULL OR sites.code = ?)"
        " GROUP BY spare_parts.id, sites.id"
        " HAVING balance <= spare_parts.reorder_point"
        " ORDER BY sites.code, spare_parts.code",
        (site_filter, site_filter),
    )
    suggestions: list[Payload] = []
    for row in low_rows:
        catalog = store.fetch_one(
            "SELECT supplier_parts.*, suppliers.code AS supplier_code,"
            " suppliers.lead_time_days AS supplier_lead_days"
            " FROM supplier_parts"
            " JOIN suppliers ON suppliers.id = supplier_parts.supplier_id"
            " WHERE supplier_parts.part_id = ? AND suppliers.status = 'active'"
            " ORDER BY supplier_parts.unit_price_cents,"
            " COALESCE(supplier_parts.lead_time_days, suppliers.lead_time_days),"
            " suppliers.code LIMIT 1",
            (row["part_id"],),
        )
        lead = 0
        if catalog is not None:
            lead = int(
                catalog["lead_time_days"]
                if catalog["lead_time_days"] is not None
                else catalog["supplier_lead_days"]
            )
        on_order_row = store.fetch_one(
            "SELECT COALESCE(SUM(purchase_lines.quantity"
            " - purchase_lines.received_quantity), 0) AS qty"
            " FROM purchase_lines"
            " JOIN purchase_orders ON purchase_orders.id = purchase_lines.po_id"
            " WHERE purchase_lines.part_id = ? AND purchase_orders.site_id = ?"
            " AND purchase_orders.status IN ('placed','partially_received')",
            (row["part_id"], row["site_id"]),
        )
        on_order = int(on_order_row["qty"]) if on_order_row else 0
        balance = int(row["balance"])
        reorder_point = int(row["reorder_point"])
        lead_demand = _ceil_div(reorder_point * lead, 30)
        gross = max(0, reorder_point + lead_demand - balance)
        net = max(0, gross - on_order)
        minimum = int(catalog["min_order_quantity"]) if catalog is not None else 1
        suggested = _ceil_div(net, minimum) * minimum if net > 0 else 0
        suggestions.append(
            {
                "part": row["part"],
                "site": row["site"],
                "unit": row["unit"],
                "balance": balance,
                "reorder_point": reorder_point,
                "deficit": max(0, reorder_point - balance),
                "lead_time_days": lead if catalog is not None else None,
                "lead_demand": lead_demand,
                "on_order_quantity": on_order,
                "suggested_supplier": catalog["supplier_code"] if catalog else None,
                "suggested_quantity": suggested,
                "unit_price_cents": int(catalog["unit_price_cents"]) if catalog else None,
                "estimated_cost_cents": (
                    suggested * int(catalog["unit_price_cents"]) if catalog else None
                ),
                "covered_by_open_order": net == 0 and on_order > 0,
            }
        )
    actionable = [item for item in suggestions if int(item["suggested_quantity"]) > 0]  # type: ignore[arg-type]
    return {
        "as_of": day.isoformat(),
        "suggestions": suggestions,
        "suggestion_count": len(suggestions),
        "actionable_count": len(actionable),
        "estimated_cost_cents": sum(
            int(item["estimated_cost_cents"] or 0)
            for item in actionable  # type: ignore[arg-type]
        ),
    }


def spend_summary(
    store: Store,
    *,
    from_on: str,
    to_on: str,
    supplier_code: str | None = None,
    site_code: str | None = None,
) -> Payload:
    """Order value by status and supplier for orders in a window.

    Committed value counts approved and later states; cancelled and
    draft orders are reported but never committed. Received value is
    the received share of line totals at snapshotted prices.
    """
    start = parse_day(from_on, "from")
    end = parse_day(to_on, "to")
    if end < start:
        raise ValidationError("to must not be before from", code="bad_period")
    supplier_filter = validate.optional_code(supplier_code, "supplier")
    site_filter = validate.optional_code(site_code, "site")
    rows = store.fetch_all(
        f"{purchases.ORDER_SELECT} WHERE purchase_orders.ordered_on >= ?"
        " AND purchase_orders.ordered_on <= ?"
        " AND (? IS NULL OR suppliers.code = ?)"
        " AND (? IS NULL OR sites.code = ?)"
        " ORDER BY purchase_orders.ordered_on, purchase_orders.code",
        (
            start.isoformat(),
            end.isoformat(),
            supplier_filter,
            supplier_filter,
            site_filter,
            site_filter,
        ),
    )
    by_status: dict[str, Payload] = {}
    by_supplier: dict[str, Payload] = {}
    committed = 0
    received_value = 0
    for row in rows:
        presented = purchases.present_purchase(store, row, with_lines=False)
        total = int(presented["total_cents"])  # type: ignore[arg-type]
        status_bucket = by_status.setdefault(
            str(row["status"]), {"status": row["status"], "orders": 0, "total_cents": 0}
        )
        status_bucket["orders"] = int(status_bucket["orders"]) + 1  # type: ignore[arg-type]
        status_bucket["total_cents"] = int(status_bucket["total_cents"]) + total  # type: ignore[arg-type]
        supplier_bucket = by_supplier.setdefault(
            str(row["supplier_code"]),
            {
                "supplier": row["supplier_code"],
                "orders": 0,
                "total_cents": 0,
                "received_value_cents": 0,
            },
        )
        supplier_bucket["orders"] = int(supplier_bucket["orders"]) + 1  # type: ignore[arg-type]
        supplier_bucket["total_cents"] = int(supplier_bucket["total_cents"]) + total  # type: ignore[arg-type]
        supplier_bucket["received_value_cents"] = int(
            supplier_bucket["received_value_cents"]  # type: ignore[arg-type]
        ) + int(presented["received_value_cents"])  # type: ignore[arg-type]
        if row["status"] not in ("draft", "cancelled"):
            committed += total
            received_value += int(presented["received_value_cents"])  # type: ignore[arg-type]
    return {
        "from": start.isoformat(),
        "to": end.isoformat(),
        "orders": len(rows),
        "committed_cents": committed,
        "received_value_cents": received_value,
        "outstanding_cents": committed - received_value,
        "by_status": [by_status[key] for key in sorted(by_status)],
        "by_supplier": [by_supplier[key] for key in sorted(by_supplier)],
    }
