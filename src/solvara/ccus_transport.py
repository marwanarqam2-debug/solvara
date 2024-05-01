"""CO2 transport routes and shipments (pipeline, ship, rail, truck).

A route links an optional capture unit to a storage site with a
maximum consignment, a per-tonne tariff and a loss target.
Shipments move planned -> dispatched -> in_transit -> delivered
(or rejected/cancelled); delivery records the exact delivered
grams, so transport loss is derived and never clamped, and the
tariff value of a delivered consignment is exact cents.
"""

from __future__ import annotations

from collections.abc import Callable

from solvara import entity, errors, validate
from solvara.ccus_capture import PLANNED_STATUSES, PLANNED_TRANSITIONS, require_live_unit
from solvara.ccus_storage import require_live_storage
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today
from solvara.units import (
    format_tonnes,
    mass_value_cents,
    ratio_bp,
    require_non_negative,
    require_positive,
)

ROUTE_KINDS = ("pipeline", "ship", "rail", "truck")
SHIPMENT_STATUSES = (
    "planned",
    "dispatched",
    "in_transit",
    "delivered",
    "rejected",
    "cancelled",
)
SHIPMENT_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "planned": ("dispatched", "cancelled"),
    "dispatched": ("in_transit", "delivered", "rejected"),
    "in_transit": ("delivered", "rejected"),
    "delivered": (),
    "rejected": (),
    "cancelled": (),
}

_ROUTE_SELECT = (
    "SELECT ccus_transport_routes.*, ccus_capture_units.code AS unit_code,"
    " ccus_storage_sites.code AS storage_code,"
    " ccus_storage_sites.status AS storage_status"
    " FROM ccus_transport_routes"
    " LEFT JOIN ccus_capture_units"
    "   ON ccus_capture_units.id = ccus_transport_routes.unit_id"
    " JOIN ccus_storage_sites"
    "   ON ccus_storage_sites.id = ccus_transport_routes.storage_id"
)
_ROUTE_SPEC: entity.Spec = (
    "code",
    ("unit", "unit_code"),
    ("storage", "storage_code"),
    "name",
    "kind",
    "max_consignment_grams",
    entity.tonnes_field("max_consignment_tonnes", "max_consignment_grams"),
    "length_milli_km",
    entity.milli_field("length_km", "length_milli_km"),
    "tariff_cents_per_tonne",
    "loss_target_bp",
    entity.bp_field("loss_target_percent", "loss_target_bp"),
    "status",
    "created_by",
    *entity.SPEC_TAIL,
)
route_row = entity.row_lookup(_ROUTE_SELECT, "ccus_transport_routes", "transport route")
require_active_route = entity.status_guard(
    route_row,
    "transport route",
    forbidden={"retired": ("transport_route_retired", "is retired")},
    required=("active", "transport_route_not_active", "; shipments need an active route"),
)


def present_route(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _ROUTE_SPEC)
    totals = entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COALESCE(SUM(quantity_grams), 0) FROM ccus_shipments"
            "   WHERE route_id = ? AND status = 'delivered') AS shipped,"
            " (SELECT COALESCE(SUM(delivered_grams), 0) FROM ccus_shipments"
            "   WHERE route_id = ? AND status = 'delivered') AS delivered,"
            " (SELECT COUNT(*) FROM ccus_shipments WHERE route_id = ?"
            "   AND status IN ('dispatched','in_transit')) AS in_transit,"
            " (SELECT COUNT(*) FROM ccus_shipments WHERE route_id = ?"
            "   AND status = 'rejected') AS rejected",
            (row["id"],) * 4,
        )
    )
    shipped, delivered = int(totals["shipped"]), int(totals["delivered"])
    loss = shipped - delivered
    presented["shipped_grams"] = shipped
    presented["delivered_grams"] = delivered
    presented["delivered_tonnes"] = format_tonnes(delivered)
    presented["loss_grams"] = loss
    presented["loss_bp"] = ratio_bp(loss, shipped)
    loss_bp = presented["loss_bp"]
    presented["loss_above_target"] = isinstance(loss_bp, int) and loss_bp > int(
        row["loss_target_bp"]
    )
    presented["in_transit_count"] = int(totals["in_transit"])
    presented["rejected_count"] = int(totals["rejected"])
    presented["tariff_value_cents"] = mass_value_cents(
        delivered, int(row["tariff_cents_per_tonne"])
    )
    return presented


get_route = entity.derived_presenter(route_row, present_route)
list_routes = entity.presenting_lister(
    "list_routes",
    _ROUTE_SELECT,
    _ROUTE_SPEC,
    "ccus_transport_routes.code",
    (
        ("unit_code", "ccus_capture_units.code", validate.optional_code),
        ("storage_code", "ccus_storage_sites.code", validate.optional_code),
        (
            "status",
            "ccus_transport_routes.status",
            validate.choice_filter(PLANNED_STATUSES, "status"),
        ),
        ("kind", "ccus_transport_routes.kind", validate.choice_filter(ROUTE_KINDS, "kind")),
    ),
    get_route,
)


def add_route(
    store: Store,
    actor: str,
    *,
    code: str,
    unit_code: str | None,
    storage_code: str,
    name: str,
    kind: str,
    max_consignment_grams: int,
    length_milli_km: int,
    tariff_cents_per_tonne: int,
    loss_target_bp: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    name = validate.require_name(name)
    kind = validate.require_choice(kind, ROUTE_KINDS, "kind")
    require_positive(max_consignment_grams, "max_consignment")
    require_non_negative(length_milli_km, "length")
    require_non_negative(tariff_cents_per_tonne, "tariff")
    if not 0 <= loss_target_bp <= 5000:
        raise errors.ValidationError(
            "loss_target must be between 0% and 50%", code="loss_target_out_of_range"
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        unit = require_live_unit(store, unit_code) if unit_code else None
        storage = require_live_storage(store, storage_code)
        return entity.create_row(
            store,
            actor,
            table="ccus_transport_routes",
            label="transport route",
            values={
                "code": code,
                "unit_id": unit["id"] if unit else None,
                "storage_id": storage["id"],
                "name": name,
                "kind": kind,
                "max_consignment_grams": max_consignment_grams,
                "length_milli_km": length_milli_km,
                "tariff_cents_per_tonne": tariff_cents_per_tonne,
                "loss_target_bp": loss_target_bp,
                "status": "planned",
                "created_by": actor,
                "note": note,
            },
            audit_action="ccusroute.add",
            entity="ccus_transport_route",
            detail=f"{kind} route to {storage_code}",
            present_row=lambda s, c: get_route(s, c),
        )


def _route_guard(store: Store, code: str, target: str) -> Callable[[Row], None]:
    def guard(row: Row) -> None:
        if target == "active" and row["storage_status"] == "retired":
            raise errors.ConflictError(
                f"storage site {row['storage_code']} is retired", code="storage_site_retired"
            )
        if target == "retired":
            found = store.fetch_one(
                "SELECT code FROM ccus_shipments WHERE route_id = ?"
                " AND status IN ('planned','dispatched','in_transit')"
                " ORDER BY code LIMIT 1",
                (row["id"],),
            )
            if found is not None:
                raise errors.ConflictError(
                    f"transport route {code} still has open shipment {found['code']}",
                    code="route_shipments_open",
                )

    return guard


set_route_status = entity.status_setter(
    PLANNED_STATUSES,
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
