"""Supplier, purchase-order and goods-receipt commands."""

from __future__ import annotations

from typing import Any

from solvara import procurement_reports, purchase_lifecycle, purchases, receipts, suppliers
from solvara.cli_common import (
    AS_OF_ARG,
    CODE_ARG,
    NOTE_ARG,
    arg,
    command_group,
    entity_handler,
    list_handler,
    report_handler,
)
from solvara.units import parse_money_cents, parse_optional_money_cents, parse_percent_bp

_SUPPLIER_COLUMNS = ["code", "name", "kind", "lead_time_days", "status", "rating", "open_orders"]

_supplier_add = entity_handler(
    "supplier",
    _SUPPLIER_COLUMNS,
    lambda a, s, actor: suppliers.add_supplier(
        s,
        actor,
        code=a.code,
        name=a.name,
        kind=a.kind,
        lead_time_days=a.lead_time_days,
        rating_bp=parse_percent_bp(a.rating_percent, "rating_percent")
        if a.rating_percent
        else None,
        contact_email=a.contact_email or "",
        note=a.note or "",
    ),
)
_supplier_list = list_handler(
    "suppliers",
    _SUPPLIER_COLUMNS,
    lambda a, s: suppliers.list_suppliers(s, status=a.status, kind=a.kind),
)
_supplier_show = entity_handler(
    "supplier", [], lambda a, s, actor: suppliers.get_supplier(s, a.code)
)
_supplier_status = entity_handler(
    "supplier",
    _SUPPLIER_COLUMNS,
    lambda a, s, actor: suppliers.set_supplier_status(s, actor, a.code, a.status),
)


_catalog_add = entity_handler(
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
_catalog_list = list_handler(
    "catalog",
    ["supplier", "part", "effective_lead_time_days", "unit_price_usd", "min_order_quantity"],
    lambda a, s: suppliers.list_catalog(s, supplier_code=a.supplier, part_code=a.part),
)
_catalog_remove = entity_handler(
    "catalog_part",
    [],
    lambda a, s, actor: suppliers.remove_catalog_part(
        s, actor, supplier_code=a.code, part_code=a.part
    ),
)


_supplier_performance = report_handler(
    "performance",
    lambda a, s: procurement_reports.supplier_performance(
        s, as_of=a.as_of, supplier_code=a.supplier
    ),
)


def _supplier_commands() -> tuple[Any, ...]:
    return (
        (
            "add",
            "register a spare-part supplier",
            _supplier_add,
            (
                CODE_ARG,
                arg("--name", required=True),
                arg("--kind", required=True, choices=suppliers.SUPPLIER_KINDS),
                arg("--lead-time-days", type=int, required=True),
                arg("--rating-percent"),
                arg("--contact-email"),
                NOTE_ARG,
            ),
        ),
        (
            "list",
            "list suppliers",
            _supplier_list,
            (
                arg("--status", choices=suppliers.SUPPLIER_STATUSES),
                arg("--kind", choices=suppliers.SUPPLIER_KINDS),
            ),
        ),
        ("show", "show one supplier", _supplier_show, (CODE_ARG,)),
        (
            "status",
            "move a supplier through its lifecycle",
            _supplier_status,
            (CODE_ARG, arg("status", choices=suppliers.SUPPLIER_STATUSES)),
        ),
        (
            "catalog-add",
            "catalogue a part for a supplier, or reprice it",
            _catalog_add,
            (
                CODE_ARG,
                arg("--part", required=True),
                arg("--unit-price-usd", required=True),
                arg("--lead-time-days", type=int),
                arg("--min-order-quantity", type=int, default=1),
            ),
        ),
        (
            "catalog-list",
            "list supplier part catalogues",
            _catalog_list,
            (arg("--supplier"), arg("--part")),
        ),
        (
            "catalog-remove",
            "remove a part from a supplier catalogue",
            _catalog_remove,
            (CODE_ARG, arg("--part", required=True)),
        ),
        (
            "performance",
            "promised versus actual lead time by supplier",
            _supplier_performance,
            (AS_OF_ARG, arg("--supplier")),
        ),
    )


_PO_COLUMNS = ["code", "supplier", "site", "status", "ordered_on", "expected_on", "total_usd"]
_purchase_add = entity_handler(
    "purchase_order",
    _PO_COLUMNS,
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
_purchase_list = list_handler(
    "purchase_orders",
    _PO_COLUMNS,
    lambda a, s: purchases.list_purchases(
        s, status=a.status, supplier_code=a.supplier, site_code=a.site
    ),
)
_purchase_show = entity_handler(
    "purchase_order", [], lambda a, s, actor: purchases.get_purchase(s, a.code)
)


_purchase_line_add = entity_handler(
    "purchase_order",
    _PO_COLUMNS,
    lambda a, s, actor: purchases.add_line(
        s,
        actor,
        code=a.code,
        part_code=a.part,
        quantity=a.quantity,
        unit_price_cents=parse_optional_money_cents(a.unit_price_usd, "unit_price_usd"),
    ),
)
_purchase_line_remove = entity_handler(
    "purchase_order",
    _PO_COLUMNS,
    lambda a, s, actor: purchases.remove_line(s, actor, code=a.code, part_code=a.part),
)


_purchase_approve = entity_handler(
    "purchase_order",
    _PO_COLUMNS,
    lambda a, s, actor: purchase_lifecycle.approve_purchase(s, actor, a.code),
)
_purchase_place = entity_handler(
    "purchase_order",
    _PO_COLUMNS,
    lambda a, s, actor: purchase_lifecycle.place_purchase(s, actor, a.code, placed_on=a.placed_on),
)
_purchase_cancel = entity_handler(
    "purchase_order",
    _PO_COLUMNS,
    lambda a, s, actor: purchase_lifecycle.cancel_purchase(s, actor, a.code, reason=a.reason or ""),
)


_purchase_overdue = report_handler(
    "overdue_report",
    lambda a, s: procurement_reports.overdue_orders(s, as_of=a.as_of, supplier_code=a.supplier),
    negative="overdue_count",
)


_purchase_reorder = report_handler(
    "reorder_report",
    lambda a, s: procurement_reports.reorder_suggestions(s, as_of=a.as_of, site_code=a.site),
    negative="actionable_count",
)


_purchase_spend = report_handler(
    "spend_report",
    lambda a, s: procurement_reports.spend_summary(
        s, from_on=a.from_on, to_on=a.to_on, supplier_code=a.supplier, site_code=a.site
    ),
)


def _purchase_commands() -> tuple[Any, ...]:
    return (
        (
            "add",
            "draft a purchase order",
            _purchase_add,
            (
                CODE_ARG,
                arg("--supplier", required=True),
                arg("--site", required=True),
                arg("--ordered-on", required=True),
                NOTE_ARG,
            ),
        ),
        (
            "list",
            "list purchase orders",
            _purchase_list,
            (
                arg("--status", choices=purchases.PO_STATUSES),
                arg("--supplier"),
                arg("--site"),
            ),
        ),
        ("show", "show one purchase order with its lines", _purchase_show, (CODE_ARG,)),
        (
            "line-add",
            "add a part line to a draft order",
            _purchase_line_add,
            (
                CODE_ARG,
                arg("--part", required=True),
                arg("--quantity", type=int, required=True),
                arg("--unit-price-usd"),
            ),
        ),
        (
            "line-remove",
            "remove a part line from a draft order",
            _purchase_line_remove,
            (CODE_ARG, arg("--part", required=True)),
        ),
        ("approve", "approve a draft order (second person)", _purchase_approve, (CODE_ARG,)),
        (
            "place",
            "place an approved order with the supplier",
            _purchase_place,
            (CODE_ARG, arg("--placed-on")),
        ),
        (
            "cancel",
            "cancel an order with nothing received",
            _purchase_cancel,
            (CODE_ARG, arg("--reason")),
        ),
        (
            "overdue",
            "placed orders past their expected date; exits 1 when any",
            _purchase_overdue,
            (AS_OF_ARG, arg("--supplier")),
        ),
        (
            "reorder",
            "reorder suggestions for low stock; exits 1 when actionable",
            _purchase_reorder,
            (AS_OF_ARG, arg("--site")),
        ),
        (
            "spend",
            "committed and received order value in a window",
            _purchase_spend,
            (
                arg("--from", dest="from_on", required=True),
                arg("--to", dest="to_on", required=True),
                arg("--supplier"),
                arg("--site"),
            ),
        ),
    )


_RECEIPT_COLUMNS = ["code", "purchase_order", "site", "received_on", "status", "total_quantity"]
_receipt_record = entity_handler(
    "receipt",
    _RECEIPT_COLUMNS,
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
_receipt_list = list_handler(
    "receipts",
    _RECEIPT_COLUMNS,
    lambda a, s: receipts.list_receipts(
        s, purchase_code=a.purchase, status=a.status, site_code=a.site
    ),
)
_receipt_show = entity_handler("receipt", [], lambda a, s, actor: receipts.get_receipt(s, a.code))


_receipt_void = entity_handler(
    "receipt",
    _RECEIPT_COLUMNS,
    lambda a, s, actor: receipts.void_receipt(s, actor, a.code, reason=a.reason),
)


def _receipt_commands() -> tuple[Any, ...]:
    return (
        (
            "record",
            "record a delivery against a placed order into stock",
            _receipt_record,
            (
                CODE_ARG,
                arg("--purchase", required=True),
                arg("--received-on", required=True),
                arg("--lines", required=True, help="PART:QTY,PART:QTY"),
                NOTE_ARG,
            ),
        ),
        (
            "list",
            "list goods receipts",
            _receipt_list,
            (
                arg("--purchase"),
                arg("--status", choices=receipts.RECEIPT_STATUSES),
                arg("--site"),
            ),
        ),
        ("show", "show one goods receipt", _receipt_show, (CODE_ARG,)),
        (
            "void",
            "void a receipt, reversing its stock (second person)",
            _receipt_void,
            (CODE_ARG, arg("--reason", required=True)),
        ),
    )


def register(sub: Any) -> None:
    command_group(sub, "supplier", "spare-part suppliers", _supplier_commands())
    command_group(sub, "purchase", "spare-part purchase orders", _purchase_commands())
    command_group(sub, "receipt", "goods receipts into stock", _receipt_commands())
