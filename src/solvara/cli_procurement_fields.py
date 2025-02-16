"""Supplier, purchase-order and goods-receipt commands.

Split from ``cli_procurement`` at the head seam: field specs and report-line declarations
live here; mutations stay in ``cli_procurement``, which
import surface.
"""

from __future__ import annotations

from typing import Any

from solvara import procurement_cycle as cycle
from solvara import procurement_reports as reports
from solvara import purchase_lifecycle as lifecycle
from solvara import purchases, receipts, suppliers
from solvara.cli_common import Columns, arg
from solvara.cli_common import entity_handler as entity
from solvara.cli_common import list_handler as listing
from solvara.cli_common import report_handler as report
from solvara.units import parse_money_cents, parse_optional_money_cents, parse_percent_bp

_SUP: Columns = ["code", "name", "kind", "lead_time_days", "status", "rating", "open_orders"]
_PO: Columns = ["code", "supplier", "site", "status", "ordered_on", "expected_on", "total_usd"]
_GR: Columns = ["code", "purchase_order", "site", "received_on", "status", "total_quantity"]
_PART = arg("--part", required=True)
_SUPPLIER = arg("--supplier")
_SITE = arg("--site")


def _rating(a: Any) -> int | None:
    return parse_percent_bp(a.rating_percent, "rating_percent") if a.rating_percent else None


_supplier_add = entity(
    "supplier",
    _SUP,
    lambda a, s, actor: suppliers.add_supplier(
        s,
        actor,
        code=a.code,
        name=a.name,
        kind=a.kind,
        lead_time_days=a.lead_time_days,
        rating_bp=_rating(a),
        contact_email=a.contact_email or "",
        note=a.note or "",
    ),
)
_supplier_list = listing(
    "suppliers", _SUP, lambda a, s: suppliers.list_suppliers(s, status=a.status, kind=a.kind)
)
_supplier_show = entity("supplier", [], lambda a, s, actor: suppliers.get_supplier(s, a.code))
_supplier_status = entity(
    "supplier", _SUP, lambda a, s, actor: suppliers.set_supplier_status(s, actor, a.code, a.status)
)
_catalog_add = entity(
    "catalog_part",
    [],
    lambda a, s, actor: suppliers.set_catalog_part(
        s,
        actor,
        supplier_code=a.code,
        part_code=a.part,
        unit_price_cents=parse_money_cents(a.unit_price_usd, "unit_price_usd"),
        lead_time_days=a.lead_time_days,
        min_order_quantity=a.min_order_quantity,
    ),
)
_catalog_list = listing(
    "catalog",
    ["supplier", "part", "effective_lead_time_days", "unit_price_usd", "min_order_quantity"],
    lambda a, s: suppliers.list_catalog(s, supplier_code=a.supplier, part_code=a.part),
)
_catalog_remove = entity(
    "catalog_part",
    [],
    lambda a, s, actor: suppliers.remove_catalog_part(
        s, actor, supplier_code=a.code, part_code=a.part
    ),
)
_supplier_performance = report(
    "performance",
    lambda a, s: reports.supplier_performance(s, as_of=a.as_of, supplier_code=a.supplier),
)

_purchase_add = entity(
    "purchase_order",
    _PO,
    lambda a, s, actor: purchases.add_purchase(
        s,
        actor,
        code=a.code,
        supplier_code=a.supplier,
        site_code=a.site,
        ordered_on=a.ordered_on,
        note=a.note or "",
    ),
)
_purchase_list = listing(
    "purchase_orders",
    _PO,
    lambda a, s: purchases.list_purchases(
        s, status=a.status, supplier_code=a.supplier, site_code=a.site
    ),
)
_purchase_show = entity("purchase_order", [], lambda a, s, actor: purchases.get_purchase(s, a.code))
_purchase_line_add = entity(
    "purchase_order",
    _PO,
    lambda a, s, actor: purchases.add_line(
        s,
        actor,
        code=a.code,
        part_code=a.part,
        quantity=a.quantity,
        unit_price_cents=parse_optional_money_cents(a.unit_price_usd, "unit_price_usd"),
    ),
)
_purchase_line_remove = entity(
    "purchase_order",
    _PO,
    lambda a, s, actor: purchases.remove_line(s, actor, code=a.code, part_code=a.part),
)
_purchase_approve = entity(
    "purchase_order", _PO, lambda a, s, actor: lifecycle.approve_purchase(s, actor, a.code)
)
_purchase_place = entity(
    "purchase_order",
    _PO,
    lambda a, s, actor: lifecycle.place_purchase(s, actor, a.code, placed_on=a.placed_on),
)
_purchase_cancel = entity(
    "purchase_order",
    _PO,
    lambda a, s, actor: lifecycle.cancel_purchase(s, actor, a.code, reason=a.reason or ""),
)
_purchase_overdue = report(
    "overdue_report",
    lambda a, s: reports.overdue_orders(s, as_of=a.as_of, supplier_code=a.supplier),
    negative="overdue_count",
)
_purchase_reorder = report(
    "reorder_report",
    lambda a, s: reports.reorder_suggestions(s, as_of=a.as_of, site_code=a.site),
    negative="actionable_count",
)
_purchase_cycle = report(
    "cycle_report",
    lambda a, s: cycle.cycle_report(
        s,
        from_on=a.from_on,
        to_on=a.to_on,
        site_code=a.site,
        supplier_code=a.supplier,
        part_code=a.part,
        max_late_bp=parse_percent_bp(a.max_late_percent, "max_late_percent"),
    ),
    negative="late_share_exceeded",
)
_purchase_spend = report(
    "spend_report",
    lambda a, s: reports.spend_summary(
        s, from_on=a.from_on, to_on=a.to_on, supplier_code=a.supplier, site_code=a.site
    ),
)

_receipt_record = entity(
    "receipt",
    _GR,
    lambda a, s, actor: receipts.record_receipt(
        s,
        actor,
        code=a.code,
        purchase_code=a.purchase,
        received_on=a.received_on,
        lines_text=a.lines,
        note=a.note or "",
    ),
)
