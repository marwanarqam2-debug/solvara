"""Supplier, purchase-order and goods-receipt commands."""

from __future__ import annotations  # noqa: I001

from typing import Any

from solvara import purchases, receipts, suppliers
from solvara.cli_common import AS_OF_ARG, CODE_ARG, NOTE_ARG, arg, command_group
from solvara.cli_common import entity_handler as entity
from solvara.cli_common import list_handler as listing

from solvara.cli_procurement_fields import (
    _SUP as _SUP,
    _PO as _PO,
    _GR as _GR,
    _PART as _PART,
    _SUPPLIER as _SUPPLIER,
    _SITE as _SITE,
    _rating as _rating,
    _supplier_add as _supplier_add,
    _supplier_list as _supplier_list,
    _supplier_show as _supplier_show,
    _supplier_status as _supplier_status,
    _catalog_add as _catalog_add,
    _catalog_list as _catalog_list,
    _catalog_remove as _catalog_remove,
    _supplier_performance as _supplier_performance,
    _purchase_add as _purchase_add,
    _purchase_list as _purchase_list,
    _purchase_show as _purchase_show,
    _purchase_line_add as _purchase_line_add,
    _purchase_line_remove as _purchase_line_remove,
    _purchase_approve as _purchase_approve,
    _purchase_place as _purchase_place,
    _purchase_cancel as _purchase_cancel,
    _purchase_overdue as _purchase_overdue,
    _purchase_reorder as _purchase_reorder,
    _purchase_spend as _purchase_spend,
    _purchase_cycle as _purchase_cycle,
    _receipt_record as _receipt_record,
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
            "cycle",
            "requisition-to-receipt cycle times; exits 1 above late threshold",
            _purchase_cycle,
            (
                arg("--from", dest="from_on", required=True),
                arg("--to", dest="to_on", required=True),
                _SITE,
                _SUPPLIER,
                arg("--part"),
                arg("--max-late-percent", default="20"),
            ),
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
