"""Supplier, purchase-order and goods-receipt commands."""

from __future__ import annotations

from typing import Any

from solvara import suppliers
from solvara.cli_common import CODE_ARG, NOTE_ARG, arg, command_group, entity_handler, list_handler
from solvara.units import parse_money_cents, parse_percent_bp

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
    )


def register(sub: Any) -> None:
    command_group(sub, "supplier", "spare-part suppliers", _supplier_commands())
