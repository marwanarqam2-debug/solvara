"""Procurement reports: overdue orders, lead-time performance, reorder.

Reports read the same computed totals and expected dates the order
presenter uses, so a report can never disagree with ``purchase
show``. Overdue and reorder reports carry a count field the CLI
turns into exit 1, matching the other negative-answer reports.
"""

from __future__ import annotations

from solvara import purchases, validate
from solvara.render import Payload
from solvara.store import Store
from solvara.timeutil import parse_day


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
