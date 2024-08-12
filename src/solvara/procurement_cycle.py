"""Procurement cycle-time report: requisition to receipt, by line.

Deepens order-level ``supplier performance``: for orders ordered in a
window, each completed line is split into placement lag and fulfilment
and judged late against its own snapshotted lead time. Open lines count
toward the cohort but never averages or the late share (completed lines
are its denominator). Durations are integer/milli-days; no float.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from solvara import purchases, validate
from solvara.errors import ValidationError
from solvara.render import Payload
from solvara.sqlident import in_list_sql
from solvara.store import Store
from solvara.timeutil import parse_day, shifted_day
from solvara.units import format_bp, mean_int, median_int, ratio_bp, require_bp

_SAMPLES = ["cycle", "placement", "fulfilment", "promised", "variance", "first", "receipts"]
_COUNTERS = [
    "lines",
    "completed",
    "late",
    "ordered_quantity",
    "received_quantity",
    "completed_value_cents",
    "late_value_cents",
]
_AVERAGES = ["cycle", "placement", "fulfilment", "promised", "variance", "lateness"]
_COPIED = [
    "lines",
    "ordered_quantity",
    "received_quantity",
    "completed_value_cents",
    "late_value_cents",
]


def _bucket() -> dict[str, Any]:
    bucket: dict[str, Any] = dict.fromkeys(_COUNTERS, 0)
    bucket.update(orders=set(), lateness=[], **{name: [] for name in _SAMPLES})
    return bucket


def _milli(values: list[int]) -> int | None:
    return mean_int([value * 1000 for value in values])


def _present(bucket: dict[str, Any]) -> Payload:
    completed, late, cycles = bucket["completed"], bucket["late"], bucket["cycle"]
    result: Payload = dict.fromkeys(_COPIED)
    result.update({name: bucket[name] for name in _COPIED})
    result.update(orders=len(bucket["orders"]), completed_lines=completed)
    result.update(open_lines=bucket["lines"] - completed, late_lines=late)
    result.update(on_time_lines=completed - late, late_share_bp=ratio_bp(late, completed))
    result["outstanding_quantity"] = bucket["ordered_quantity"] - bucket["received_quantity"]
    result["median_cycle_milli_days"] = median_int([days * 1000 for days in cycles])
    result.update(min_cycle_days=min(cycles) if cycles else None)
    result.update(max_cycle_days=max(cycles) if cycles else None)
    result.update({f"avg_{name}_milli_days": _milli(bucket[name]) for name in _AVERAGES})
    result["avg_first_receipt_milli_days"] = _milli(bucket["first"])
    result["avg_receipts_per_line_milli"] = _milli(bucket["receipts"])
    result["worst_lateness_days"] = max(bucket["lateness"], default=0)
    return result


def _receipt_marks(store: Store, po_ids: list[int]) -> dict[tuple[int, int], dict[str, Any]]:
    """Receipt trail per (order, part), fetched in one batched query."""
    marks: dict[tuple[int, int], dict[str, Any]] = {}
    if not po_ids:
        return marks
    select = (
        "SELECT goods_receipts.po_id, receipt_lines.part_id, receipt_lines.quantity,"
        " goods_receipts.received_on FROM receipt_lines"
        " JOIN goods_receipts ON goods_receipts.id = receipt_lines.receipt_id"
        " WHERE goods_receipts.status = 'recorded' AND goods_receipts.po_id"
    )
    tail = " ORDER BY goods_receipts.received_on, goods_receipts.code"
    rows = store.fetch_all(in_list_sql(select, len(po_ids), tail), tuple(po_ids))
    for row in rows:
        key = (int(row["po_id"]), int(row["part_id"]))
        mark = marks.setdefault(key, {"first_on": str(row["received_on"]), "trail": []})
        mark["trail"].append((str(row["received_on"]), int(row["quantity"])))
    return marks


def _completion(mark: dict[str, Any] | None, quantity: int) -> date | None:
    running = 0
    for received_on, qty in (mark or {}).get("trail", []):
        running += qty
        if running >= quantity:
            return parse_day(received_on)
    return None


def _orders(store: Store, start: date, end: date, filters: tuple[str | None, ...]) -> list[Any]:
    site, supplier = filters
    where = (
        " WHERE purchase_orders.ordered_on >= ? AND purchase_orders.ordered_on <= ?"
        " AND purchase_orders.status IN ('placed','partially_received','received')"
        " AND (? IS NULL OR sites.code = ?) AND (? IS NULL OR suppliers.code = ?)"
        " ORDER BY purchase_orders.ordered_on, purchase_orders.code"
    )
    params = (start.isoformat(), end.isoformat(), site, site, supplier, supplier)
    return store.fetch_all(f"{purchases.ORDER_SELECT}{where}", params)


def cycle_report(
    store: Store,
    *,
    from_on: str,
    to_on: str,
    site_code: str | None = None,
    supplier_code: str | None = None,
    part_code: str | None = None,
    max_late_bp: int = 2000,
) -> Payload:
    """Line-level cycle times for orders ordered in ``[from, to]``."""
    start, end = parse_day(from_on, "from"), parse_day(to_on, "to")
    if end < start:
        raise ValidationError("to must not be before from", code="bad_period")
    threshold = require_bp(max_late_bp, "max_late_percent")
    site_filter = validate.optional_code(site_code, "site")
    supplier_filter = validate.optional_code(supplier_code, "supplier")
    part_filter = validate.optional_code(part_code, "part")
    orders = _orders(store, start, end, (site_filter, supplier_filter))
    po_ids = [int(order["id"]) for order in orders]
    lines_by_order = purchases.line_rows_for_orders(store, po_ids)
    marks = _receipt_marks(store, po_ids)
    total = _bucket()
    by_supplier: dict[str, dict[str, Any]] = {}
    by_pair: dict[tuple[str, str], dict[str, Any]] = {}
    deliveries: list[Payload] = []
    orders_open = before_placed = 0
    for order in orders:
        all_lines = lines_by_order[int(order["id"])]
        lines = [line for line in all_lines if part_filter in (None, line["part_code"])]
        if not lines:
            continue
        ordered = parse_day(str(order["ordered_on"]))
        placed = parse_day(str(order["placed_on"])) if order["placed_on"] else ordered
        order_complete = True
        for line in lines:
            supplier, part = str(order["supplier_code"]), str(line["part_code"])
            buckets = [total, by_supplier.setdefault(supplier, _bucket())]
            buckets.append(by_pair.setdefault((supplier, part), _bucket()))
            quantity, received_qty = int(line["quantity"]), int(line["received_quantity"])
            mark = marks.get((int(order["id"]), int(line["part_id"])))
            completed_on = _completion(mark, quantity)
            for bucket in buckets:
                bucket["orders"].add(str(order["code"]))
                bucket["lines"] += 1
                bucket["ordered_quantity"] += quantity
                bucket["received_quantity"] += received_qty
            if completed_on is None or mark is None:
                order_complete = False
                continue
            promised, cycle = int(line["lead_time_days"]), (completed_on - ordered).days
            variance, late = cycle - promised, cycle > promised
            before_placed += completed_on < placed
            value = quantity * int(line["unit_price_cents"])
            samples = dict(cycle=cycle, promised=promised, variance=variance)
            samples.update(placement=(placed - ordered).days, receipts=len(mark["trail"]))
            samples.update(fulfilment=(completed_on - placed).days)
            samples["first"] = (parse_day(str(mark["first_on"])) - ordered).days
            for bucket in buckets:
                bucket["completed"] += 1
                bucket["completed_value_cents"] += value
                for name, sample in samples.items():
                    bucket[name].append(sample)
                if late:
                    bucket["late"] += 1
                    bucket["late_value_cents"] += value
                    bucket["lateness"].append(variance)
            delivery: Payload = {"purchase_order": order["code"], "supplier": supplier}
            delivery.update(site=order["site_code"], part=part, quantity=quantity)
            delivery.update(ordered_on=ordered.isoformat(), placed_on=placed.isoformat())
            expected = shifted_day(ordered, promised, "expected_on")
            delivery.update(expected_on=expected.isoformat(), first_received_on=mark["first_on"])
            delivery.update(completed_on=completed_on.isoformat(), receipts=len(mark["trail"]))
            delivery.update(unit_price_cents=int(line["unit_price_cents"]), value_cents=value)
            delivery.update(promised_lead_days=promised, placement_days=samples["placement"])
            delivery.update(fulfilment_days=samples["fulfilment"], cycle_days=cycle)
            delivery.update(first_receipt_days=samples["first"], variance_days=variance)
            delivery.update(late_days=max(0, variance))
            delivery["classification"] = "late" if late else "on_time"
            deliveries.append(delivery)
        orders_open += not order_complete
    deliveries.sort(key=lambda d: (str(d["supplier"]), str(d["part"]), str(d["purchase_order"])))
    late_deliveries = [d for d in deliveries if d["classification"] == "late"]
    late_deliveries.sort(key=lambda d: (-int(d["late_days"]), str(d["completed_on"])))
    summary = _present(total)
    late_share = summary["late_share_bp"]
    result: Payload = {"from": start.isoformat(), "to": end.isoformat(), "site": site_filter}
    result.update(supplier=supplier_filter, part=part_filter, max_late_bp=threshold)
    result.update(max_late_percent=format_bp(threshold), orders_open=orders_open)
    result["late_share_percent"] = format_bp(late_share)
    result["late_share_exceeded"] = late_share is not None and int(late_share) > threshold
    result["orders_completed"] = int(summary["orders"]) - orders_open
    result["received_before_placed_lines"] = before_placed
    result["completion_bp"] = ratio_bp(int(summary["completed_lines"]), int(summary["lines"]))
    received, ordered_qty = int(summary["received_quantity"]), int(summary["ordered_quantity"])
    result["quantity_completion_bp"] = ratio_bp(received, ordered_qty)
    result.update(summary)
    result["by_supplier"] = [
        {"supplier": code, **_present(by_supplier[code])} for code in sorted(by_supplier)
    ]
    result["by_supplier_part"] = [
        {"supplier": sup, "part": part, **_present(by_pair[(sup, part)])}
        for sup, part in sorted(by_pair)
    ]
    result.update(deliveries=deliveries, late_deliveries=late_deliveries)
    result["late_delivery_count"] = len(late_deliveries)
    return result
