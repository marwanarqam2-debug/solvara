"""Procurement reports: overdue orders, lead-time performance, reorder.

Reports read the same computed totals and expected dates the order
presenter uses, so a report can never disagree with ``purchase
show``. Overdue and reorder reports carry a count field the CLI
turns into exit 1, matching the other negative-answer reports.
"""

from __future__ import annotations

from solvara import entity, purchases, validate
from solvara.errors import ValidationError
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import parse_day
from solvara.units import ceil_div, mean_int, ratio_bp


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
    lines_by_order = purchases.line_rows_for_orders(store, [int(row["id"]) for row in rows])
    overdue: list[Payload] = []
    for row in rows:
        presented = purchases.present_purchase(
            store, row, with_lines=False, lines=lines_by_order[int(row["id"])]
        )
        expected = parse_day(str(presented["expected_on"]))
        if expected >= day:
            continue
        presented["days_overdue"] = (day - expected).days
        presented["outstanding_quantity"] = int(presented["ordered_quantity"]) - int(
            presented["received_quantity"]
        )
        overdue.append(presented)
    overdue.sort(key=lambda item: (-int(item["days_overdue"]), str(item["code"])))
    return {
        "as_of": day.isoformat(),
        "overdue": overdue,
        "overdue_count": len(overdue),
        "outstanding_cents": entity.total_of(overdue, "outstanding_cents"),
        "outstanding_quantity": entity.total_of(overdue, "outstanding_quantity"),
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
    all_orders = store.fetch_all(
        f"{purchases.ORDER_SELECT} WHERE purchase_orders.status IN"
        " ('placed','partially_received','received')"
        " AND (? IS NULL OR suppliers.code = ?)"
        " ORDER BY purchase_orders.id",
        (supplier_filter, supplier_filter),
    )
    orders_by_supplier: dict[int, list[Row]] = {}
    for order in all_orders:
        orders_by_supplier.setdefault(int(order["supplier_id"]), []).append(order)
    lines_by_order = purchases.line_rows_for_orders(
        store, [int(order["id"]) for order in all_orders]
    )
    last_receipt: dict[int, str] = {}
    for receipt in store.fetch_all(
        "SELECT po_id, MAX(received_on) AS last_on FROM goods_receipts"
        " WHERE status = 'recorded' GROUP BY po_id"
    ):
        if receipt["last_on"] is not None:
            last_receipt[int(receipt["po_id"])] = str(receipt["last_on"])
    performance: list[Payload] = []
    for supplier in supplier_rows:
        orders = orders_by_supplier.get(int(supplier["id"]), [])
        promised: list[int] = []
        actual: list[int] = []
        late_days: list[int] = []
        on_time = 0
        open_overdue = 0
        for order in orders:
            lines = lines_by_order[int(order["id"])]
            expected = purchases.expected_on(order, lines)
            ordered = parse_day(str(order["ordered_on"]))
            promised.append((expected - ordered).days)
            if order["status"] in purchases.OPEN_STATUSES and expected < day:
                open_overdue += 1
            if order["status"] != "received":
                continue
            last_on = last_receipt.get(int(order["id"]))
            if last_on is None:
                continue
            delivered = parse_day(last_on)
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
                "promised_lead_milli_days": (mean_int([days * 1000 for days in promised])),
                "actual_lead_milli_days": (mean_int([days * 1000 for days in actual])),
                "on_time_bp": ratio_bp(on_time, completed),
                "late_orders": len(late_days),
                "avg_lateness_milli_days": (mean_int([days * 1000 for days in late_days])),
                "worst_lateness_days": max(late_days) if late_days else 0,
            }
        )
    return {"as_of": day.isoformat(), "suppliers": performance, "count": len(performance)}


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
    # Best catalogue row per part (cheapest, then fastest, then code)
    # and open-order quantity per (part, site), each in one query
    # instead of two queries per low-stock row.
    best_catalog: dict[int, Row] = {}
    for catalog_row in store.fetch_all(
        "SELECT supplier_parts.*, suppliers.code AS supplier_code,"
        " suppliers.lead_time_days AS supplier_lead_days"
        " FROM supplier_parts"
        " JOIN suppliers ON suppliers.id = supplier_parts.supplier_id"
        " WHERE suppliers.status = 'active'"
        " ORDER BY supplier_parts.part_id, supplier_parts.unit_price_cents,"
        " COALESCE(supplier_parts.lead_time_days, suppliers.lead_time_days),"
        " suppliers.code"
    ):
        best_catalog.setdefault(int(catalog_row["part_id"]), catalog_row)
    on_order_by_key: dict[tuple[int, int], int] = {}
    for qty_row in store.fetch_all(
        "SELECT purchase_lines.part_id AS part_id,"
        " purchase_orders.site_id AS site_id,"
        " COALESCE(SUM(purchase_lines.quantity"
        " - purchase_lines.received_quantity), 0) AS qty"
        " FROM purchase_lines"
        " JOIN purchase_orders ON purchase_orders.id = purchase_lines.po_id"
        " WHERE purchase_orders.status IN ('placed','partially_received')"
        " GROUP BY purchase_lines.part_id, purchase_orders.site_id"
    ):
        on_order_by_key[(int(qty_row["part_id"]), int(qty_row["site_id"]))] = int(qty_row["qty"])
    suggestions: list[Payload] = []
    for row in low_rows:
        catalog = best_catalog.get(int(row["part_id"]))
        lead = 0
        if catalog is not None:
            lead = int(
                catalog["lead_time_days"]
                if catalog["lead_time_days"] is not None
                else catalog["supplier_lead_days"]
            )
        on_order = on_order_by_key.get((int(row["part_id"]), int(row["site_id"])), 0)
        balance = int(row["balance"])
        reorder_point = int(row["reorder_point"])
        lead_demand = ceil_div(reorder_point * lead, 30)
        gross = max(0, reorder_point + lead_demand - balance)
        net = max(0, gross - on_order)
        minimum = int(catalog["min_order_quantity"]) if catalog is not None else 1
        suggested = ceil_div(net, minimum) * minimum if net > 0 else 0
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
    actionable = [item for item in suggestions if int(item["suggested_quantity"]) > 0]
    return {
        "as_of": day.isoformat(),
        "suggestions": suggestions,
        "suggestion_count": len(suggestions),
        "actionable_count": len(actionable),
        "estimated_cost_cents": entity.total_of(actionable, "estimated_cost_cents"),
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
        total = int(presented["total_cents"])
        status_bucket = by_status.setdefault(
            str(row["status"]), {"status": row["status"], "orders": 0, "total_cents": 0}
        )
        status_bucket["orders"] = int(status_bucket["orders"]) + 1
        status_bucket["total_cents"] = int(status_bucket["total_cents"]) + total
        supplier_bucket = by_supplier.setdefault(
            str(row["supplier_code"]),
            {
                "supplier": row["supplier_code"],
                "orders": 0,
                "total_cents": 0,
                "received_value_cents": 0,
            },
        )
        supplier_bucket["orders"] = int(supplier_bucket["orders"]) + 1
        supplier_bucket["total_cents"] = int(supplier_bucket["total_cents"]) + total
        supplier_bucket["received_value_cents"] = int(
            supplier_bucket["received_value_cents"]
        ) + int(presented["received_value_cents"])
        if row["status"] not in ("draft", "cancelled"):
            committed += total
            received_value += int(presented["received_value_cents"])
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
