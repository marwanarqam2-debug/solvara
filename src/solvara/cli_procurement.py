"""Supplier, purchase-order and goods-receipt commands."""

from __future__ import annotations

from typing import Any

from solvara import procurement_reports as reports
from solvara import purchase_lifecycle as lifecycle
from solvara import purchases, receipts, suppliers
from solvara.cli_common import AS_OF_ARG, CODE_ARG, NOTE_ARG, Columns, arg, command_group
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
_receipt_list = listing(
    "receipts",
    _GR,
    lambda a, s: receipts.list_receipts(
        s, purchase_code=a.purchase, status=a.status, site_code=a.site
    ),
)
_receipt_show = entity("receipt", [], lambda a, s, actor: receipts.get_receipt(s, a.code))
_receipt_void = entity(
    "receipt", _GR, lambda a, s, actor: receipts.void_receipt(s, actor, a.code, reason=a.reason)
)


def _supplier_commands() -> tuple[Any, ...]:
    kinds, statuses = suppliers.SUPPLIER_KINDS, suppliers.SUPPLIER_STATUSES
    return (
        (
            "add",
            "register a spare-part supplier",
            _supplier_add,
            (
                CODE_ARG,
                arg("--name", required=True),
                arg("--kind", required=True, choices=kinds),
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
            (arg("--status", choices=statuses), arg("--kind", choices=kinds)),
        ),
        ("show", "show one supplier", _supplier_show, (CODE_ARG,)),
        (
            "status",
            "move a supplier through its lifecycle",
            _supplier_status,
            (CODE_ARG, arg("status", choices=statuses)),
        ),
        (
            "catalog-add",
            "catalogue a part for a supplier, or reprice it",
            _catalog_add,
            (
                CODE_ARG,
                _PART,
                arg("--unit-price-usd", required=True),
                arg("--lead-time-days", type=int),
                arg("--min-order-quantity", type=int, default=1),
            ),
        ),
        (
            "catalog-list",
            "list supplier part catalogues",
            _catalog_list,
            (_SUPPLIER, arg("--part")),
        ),
        (
            "catalog-remove",
            "remove a part from a supplier catalogue",
            _catalog_remove,
            (CODE_ARG, _PART),
        ),
        (
            "performance",
            "promised versus actual lead time by supplier",
            _supplier_performance,
            (AS_OF_ARG, _SUPPLIER),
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
            (arg("--status", choices=purchases.PO_STATUSES), _SUPPLIER, _SITE),
        ),
        ("show", "show one purchase order with its lines", _purchase_show, (CODE_ARG,)),
        (
            "line-add",
            "add a part line to a draft order",
            _purchase_line_add,
            (CODE_ARG, _PART, arg("--quantity", type=int, required=True), arg("--unit-price-usd")),
        ),
        (
            "line-remove",
            "remove a part line from a draft order",
            _purchase_line_remove,
            (CODE_ARG, _PART),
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
            (AS_OF_ARG, _SUPPLIER),
        ),
        (
            "reorder",
            "reorder suggestions for low stock; exits 1 when actionable",
            _purchase_reorder,
            (AS_OF_ARG, _SITE),
        ),
        (
            "spend",
            "committed and received order value in a window",
            _purchase_spend,
            (
                arg("--from", dest="from_on", required=True),
                arg("--to", dest="to_on", required=True),
                _SUPPLIER,
                _SITE,
            ),
        ),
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
            (arg("--purchase"), arg("--status", choices=receipts.RECEIPT_STATUSES), _SITE),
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
