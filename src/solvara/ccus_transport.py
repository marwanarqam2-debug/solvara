"""CO2 transport routes and shipments (pipeline, ship, rail, truck).

A route links an optional capture unit to a storage site with a
maximum consignment, a per-tonne tariff and a loss target.
Shipments move planned -> dispatched -> in_transit -> delivered
(or rejected/cancelled); delivery records the exact delivered
grams, so transport loss is derived and never clamped, and the
tariff value of a delivered consignment is exact cents.
"""

from __future__ import annotations  # noqa: I001

from solvara import entity, errors, validate
from solvara.entity_decisions import retirement_guard
from solvara.entity_lifecycle import PLANNED_TRANSITIONS
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today
from solvara.units import (
    mass_value_cents,
    ratio_bp,
    require_non_negative,
    require_positive,
)

from solvara.ccus_transport_records import (
    ROUTE_KINDS as ROUTE_KINDS,
    SHIPMENT_STATUSES as SHIPMENT_STATUSES,
    SHIPMENT_TRANSITIONS as SHIPMENT_TRANSITIONS,
    _ROUTE_SELECT as _ROUTE_SELECT,
    _ROUTE_SPEC as _ROUTE_SPEC,
    route_row as route_row,
    require_active_route as require_active_route,
    present_route as present_route,
    get_route as get_route,
    list_routes as list_routes,
    add_route as add_route,
)


_route_guard = retirement_guard(
    parent_status_column="storage_status",
    parent_code_column="storage_code",
    parent_label="storage site",
    parent_terminal_status="retired",
    parent_error_code="storage_site_retired",
    blocker_sql=(
        "SELECT code FROM ccus_shipments WHERE route_id = ?"
        " AND status IN ('planned','dispatched','in_transit')"
        " ORDER BY code LIMIT 1"
    ),
    blocker_message="transport route {code} still has open shipment {blocker}",
    blocker_error_code="route_shipments_open",
)


set_route_status = entity.status_setter(
    entity.PLANNED_STATUSES,
    table="ccus_transport_routes",
    label="transport route",
    lookup=route_row,
    transitions=PLANNED_TRANSITIONS,
    audit_action="ccusroute.status",
    entity="ccus_transport_route",
    get_one=get_route,
    guard_factory=_route_guard,
)

_SHIPMENT_SELECT = (
    "SELECT ccus_shipments.*, ccus_transport_routes.code AS route_code,"
    " ccus_transport_routes.kind AS route_kind,"
    " ccus_transport_routes.tariff_cents_per_tonne AS tariff_cents_per_tonne,"
    " ccus_storage_sites.code AS storage_code"
    " FROM ccus_shipments"
    " JOIN ccus_transport_routes ON ccus_transport_routes.id = ccus_shipments.route_id"
    " JOIN ccus_storage_sites"
    "   ON ccus_storage_sites.id = ccus_transport_routes.storage_id"
)
_SHIPMENT_SPEC: entity.Spec = (
    "code",
    ("route", "route_code"),
    ("storage", "storage_code"),
    "quantity_grams",
    entity.tonnes_field("quantity_tonnes", "quantity_grams"),
    "delivered_grams",
    entity.tonnes_field("delivered_tonnes", "delivered_grams", optional=True),
    "status",
    "shipped_on",
    "delivered_on",
    "created_by",
    *entity.SPEC_TAIL,
)
shipment_row = entity.row_lookup(_SHIPMENT_SELECT, "ccus_shipments", "CO2 shipment")


def present_shipment(_store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SHIPMENT_SPEC)
    if row["delivered_grams"] is None:
        presented["loss_grams"] = None
        presented["loss_bp"] = None
        presented["tariff_value_cents"] = None
    else:
        loss = int(row["quantity_grams"]) - int(row["delivered_grams"])
        presented["loss_grams"] = loss
        presented["loss_bp"] = ratio_bp(loss, int(row["quantity_grams"]))
        presented["tariff_value_cents"] = mass_value_cents(
            int(row["delivered_grams"]), int(row["tariff_cents_per_tonne"])
        )
    return presented


get_shipment = entity.derived_presenter(shipment_row, present_shipment)
list_shipments = entity.presenting_lister(
    "list_shipments",
    _SHIPMENT_SELECT,
    _SHIPMENT_SPEC,
    "ccus_shipments.code",
    (
        ("route_code", "ccus_transport_routes.code", validate.optional_code),
        ("storage_code", "ccus_storage_sites.code", validate.optional_code),
        (
            "status",
            "ccus_shipments.status",
            validate.choice_filter(SHIPMENT_STATUSES, "status"),
        ),
    ),
    get_shipment,
)


def add_shipment(
    store: Store,
    actor: str,
    *,
    code: str,
    route_code: str,
    quantity_grams: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    require_positive(quantity_grams, "quantity")
    note = validate.optional_text(note, "note")
    with store.transaction():
        route = require_active_route(store, route_code)
        if quantity_grams > int(route["max_consignment_grams"]):
            raise errors.ValidationError(
                f"quantity {quantity_grams} g exceeds route {route_code}"
                f" max consignment {route['max_consignment_grams']} g",
                code="shipment_exceeds_consignment",
            )
        return entity.create_row(
            store,
            actor,
            table="ccus_shipments",
            label="CO2 shipment",
            values={
                "code": code,
                "route_id": route["id"],
                "quantity_grams": quantity_grams,
                "delivered_grams": None,
                "status": "planned",
                "shipped_on": None,
                "delivered_on": None,
                "created_by": actor,
                "note": note,
            },
            audit_action="ccusshipment.add",
            entity="ccus_shipment",
            detail=f"{quantity_grams} g on {route_code}",
            present_row=lambda s, c: get_shipment(s, c),
        )


def set_shipment_status(
    store: Store,
    actor: str,
    code: str,
    status: str,
    *,
    on: str | None = None,
    delivered_grams: int | None = None,
) -> Payload:
    target = validate.require_choice(status, SHIPMENT_STATUSES, "status")
    day = day_or_today(on, "on")
    if target != "delivered" and delivered_grams is not None:
        raise errors.ValidationError(
            "delivered quantity is recorded on delivery only",
            code="delivered_not_on_delivery",
        )
    with store.transaction():
        row = shipment_row(store, code)
        entity.check_transition(
            "CO2 shipment", code, str(row["status"]), target, SHIPMENT_TRANSITIONS
        )
        extra: dict[str, object] = {}
        if target == "dispatched":
            require_active_route(store, str(row["route_code"]))
            extra = {"shipped_on": day}
        if target in ("delivered", "rejected"):
            if row["shipped_on"] is not None and day < str(row["shipped_on"]):
                raise errors.ValidationError(
                    f"delivered_on {day} precedes shipped_on {row['shipped_on']}",
                    code="delivered_before_shipped",
                )
            extra = {"delivered_on": day}
        if target == "delivered":
            if delivered_grams is None:
                raise errors.ValidationError(
                    "delivery needs the exact delivered quantity",
                    code="delivered_required",
                )
            require_non_negative(delivered_grams, "delivered")
            if delivered_grams > int(row["quantity_grams"]):
                raise errors.ValidationError(
                    f"delivered {delivered_grams} g exceeds shipped" f" {row['quantity_grams']} g",
                    code="delivered_exceeds_shipped",
                )
            extra["delivered_grams"] = delivered_grams
        entity.apply_status_change(
            store,
            actor,
            table="ccus_shipments",
            label="CO2 shipment",
            row=row,
            target=target,
            transitions=SHIPMENT_TRANSITIONS,
            audit_action="ccusshipment.status",
            entity="ccus_shipment",
            extra=extra,
        )
        return get_shipment(store, code)
