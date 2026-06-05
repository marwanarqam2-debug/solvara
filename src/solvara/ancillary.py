"""Ancillary grid services: products sites can be enrolled to provide.

A product is one purchasable grid service in one region (frequency
response, reserve, reactive power or black start). Sites enrol
capacity against a product for a date window at an availability price
(paid for enrolled kW over time) and a utilisation price (paid for
delivered kW during instructed events), both micro-cents per kW-hour
so revenue arithmetic stays exact integer work. A shortfall against
an instruction attracts a penalty of ``penalty_bp`` of the shortfall
valued at the availability price. Only verified events earn
utilisation revenue or incur penalties; see ``ancillary_reports``.
"""

from __future__ import annotations

from solvara import entity, market, validate
from solvara.entity_lifecycle import transition_binder
from solvara.errors import ConflictError
from solvara.render import Payload
from solvara.store import Row, Store

PRODUCT_KINDS = ("frequency_response", "reserve", "reactive_power", "black_start")
PRODUCT_STATUSES = ("active", "retired")

_PRODUCT_SELECT = (
    "SELECT ancillary_products.*, "
    "(SELECT COUNT(*) FROM service_enrollments"
    " WHERE product_id = ancillary_products.id"
    " AND status IN ('active', 'suspended')) AS live_enrollments, "
    "(SELECT COALESCE(SUM(capacity_w), 0) FROM service_enrollments"
    " WHERE product_id = ancillary_products.id"
    " AND status IN ('active', 'suspended')) AS enrolled_capacity_w"
    " FROM ancillary_products"
)
_PRODUCT_SPEC: entity.Spec = (
    "code",
    "kind",
    "region",
    "name",
    "status",
    "live_enrollments",
    "enrolled_capacity_w",
    entity.kw_field("enrolled_capacity_kw", "enrolled_capacity_w"),
    "created_by",
    "note",
)
product_row = entity.row_lookup(_PRODUCT_SELECT, "ancillary_products", "ancillary product")
_move = transition_binder(
    product_row,
    spec=_PRODUCT_SPEC,
    table="ancillary_products",
    label="ancillary product",
    entity="ancillary_product",
)
get_product = entity.presenter(product_row, _PRODUCT_SPEC)

list_products = entity.lister(
    "list_products",
    _PRODUCT_SELECT,
    _PRODUCT_SPEC,
    "ancillary_products.code",
    (
        ("region", "ancillary_products.region", validate.optional_code),
        ("kind", "ancillary_products.kind", validate.choice_filter(PRODUCT_KINDS, "kind")),
        (
            "status",
            "ancillary_products.status",
            validate.choice_filter(PRODUCT_STATUSES, "status"),
        ),
    ),
)


def add_product(
    store: Store,
    actor: str,
    *,
    code: str,
    kind: str,
    region: str,
    name: str,
    note: str = "",
) -> Payload:
    """Register one ancillary product in a region, active on creation."""
    code = validate.require_code(code)
    kind = validate.require_choice(kind, PRODUCT_KINDS, "kind")
    region = market.require_region(region)
    name = validate.require_name(name)
    note = validate.optional_text(note, "note")
    with store.transaction():
        return entity.create_row(
            store,
            actor,
            table="ancillary_products",
            label="ancillary product",
            values={
                "code": code,
                "kind": kind,
                "region": region,
                "name": name,
                "status": "active",
                "created_by": actor,
                "note": note,
            },
            audit_action="ancillary.add",
            entity="ancillary_product",
            detail=f"{kind} {region}",
            lookup=product_row,
            spec=_PRODUCT_SPEC,
        )


def _require_no_live_enrollment(store: Store, row: Row) -> None:
    """A product with live enrollments cannot be retired under them."""
    blocker = store.fetch_one(
        "SELECT code FROM service_enrollments WHERE product_id = ?"
        " AND status IN ('active', 'suspended') LIMIT 1",
        (row["id"],),
    )
    if blocker is not None:
        raise ConflictError(
            f"ancillary product {row['code']} has live enrollment {blocker['code']}",
            code="product_in_use",
        )


def set_product_status(store: Store, actor: str, code: str, status: str) -> Payload:
    """Retire or reactivate a product; retirement refuses live enrollments."""
    target = validate.require_choice(status, PRODUCT_STATUSES, "status")
    return _move(
        store,
        actor,
        code,
        allowed_from=tuple(s for s in PRODUCT_STATUSES if s != target),
        target=target,
        audit_action="ancillary.status",
        guard=(lambda row: _require_no_live_enrollment(store, row))
        if target == "retired"
        else None,
    )
