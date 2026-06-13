"""Vehicle-to-grid dispatches, split from ``ev_charging``.

A V2G dispatch commits a vehicle/charger pair to export at a stated
power over a window; a second person dispatches it, and completion
records delivered energy (never above the commitment) and revenue.
Charging sessions stay in ``ev_charging``; the exact milli-cent
energy valuation is shared from there.
"""

from __future__ import annotations

from solvara import entity
from solvara.entity_lifecycle import transition_binder
from solvara.errors import ConflictError, ValidationError
from solvara.ev_charging import energy_value_milli_cents
from solvara.ev_fleet import charger_row, vehicle_row
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import format_instant, parse_instant
from solvara.units import format_cents, half_up_div, require_non_negative
from solvara.validate import choice_filter, optional_code, optional_text, require_code

DISPATCH_STATUSES = ("scheduled", "dispatched", "completed", "failed", "cancelled")


_DISPATCH_SELECT = (
    "SELECT v2g_dispatches.*, ev_vehicles.code AS vehicle_code,"
    " ev_vehicles.fleet_name AS fleet_name, ev_chargers.code AS charger_code,"
    " sites.code AS site_code FROM v2g_dispatches"
    " JOIN ev_vehicles ON ev_vehicles.id = v2g_dispatches.vehicle_id"
    " JOIN ev_chargers ON ev_chargers.id = v2g_dispatches.charger_id"
    " JOIN sites ON sites.id = ev_chargers.site_id"
)


def _committed_wh(row: Row) -> int:
    start = parse_instant(str(row["starts_at"]), "starts_at")
    end = parse_instant(str(row["ends_at"]), "ends_at")
    return half_up_div(int(row["committed_w"]) * int((end - start).total_seconds()), 3_600)


_DISPATCH_SPEC: entity.Spec = (
    "code",
    ("vehicle", "vehicle_code"),
    ("charger", "charger_code"),
    ("site", "site_code"),
    "fleet_name",
    "starts_at",
    "ends_at",
    "committed_w",
    entity.kw_field("committed_kw", "committed_w"),
    ("committed_wh", _committed_wh),
    "delivered_wh",
    entity.kwh_field("delivered_kwh", "delivered_wh"),
    (
        "fulfilment_bp",
        lambda row: (
            half_up_div(int(row["delivered_wh"]) * 10_000, _committed_wh(row))
            if row["status"] == "completed" and _committed_wh(row)
            else None
        ),
    ),
    "price_micro_cents_per_kwh",
    entity.price_field("price_usd_per_kwh", "price_micro_cents_per_kwh"),
    "revenue_milli_cents",
    (
        "revenue_cents",
        lambda row: half_up_div(int(row["revenue_milli_cents"]), 1_000),
    ),
    (
        "revenue_usd",
        lambda row: format_cents(half_up_div(int(row["revenue_milli_cents"]), 1_000)),
    ),
    "status",
    "created_by",
    "approved_by",
    "approved_at",
    "closed_by",
    *entity.SPEC_TAIL,
)
dispatch_row = entity.row_lookup(_DISPATCH_SELECT, "v2g_dispatches", "v2g dispatch")
get_dispatch = entity.presenter(dispatch_row, _DISPATCH_SPEC)
list_dispatches = entity.lister(
    "list_dispatches",
    _DISPATCH_SELECT,
    _DISPATCH_SPEC,
    "v2g_dispatches.starts_at, v2g_dispatches.code",
    (
        ("vehicle_code", "ev_vehicles.code", optional_code),
        ("charger_code", "ev_chargers.code", optional_code),
        ("site_code", "sites.code", optional_code),
        ("status", "v2g_dispatches.status", choice_filter(DISPATCH_STATUSES, "status")),
    ),
)


def add_dispatch(
    store: Store,
    actor: str,
    *,
    code: str,
    vehicle_code: str,
    charger_code: str,
    starts_at: str,
    ends_at: str,
    committed_w: int,
    price_micro_cents_per_kwh: int,
    note: str = "",
) -> Payload:
    code = require_code(code)
    starts = parse_instant(starts_at, "starts_at")
    ends = parse_instant(ends_at, "ends_at")
    if ends <= starts:
        raise ValidationError("dispatch window end must be after its start", code="bad_period")
    if committed_w <= 0:
        raise ValidationError("committed power must be positive", code="non_positive_value")
    require_non_negative(price_micro_cents_per_kwh, "price")
    with store.transaction():
        vehicle = vehicle_row(store, vehicle_code)
        charger = charger_row(store, charger_code)
        if not vehicle["v2g_capable"]:
            raise ConflictError(
                f"ev vehicle {vehicle_code} is not v2g-capable", code="vehicle_not_v2g"
            )
        if not charger["bidirectional"]:
            raise ConflictError(
                f"ev charger {charger_code} is not bidirectional",
                code="charger_not_bidirectional",
            )
        if vehicle["status"] != "active":
            raise ConflictError(
                f"ev vehicle {vehicle_code} is {vehicle['status']}",
                code="vehicle_not_active",
            )
        if charger["status"] in ("faulted", "maintenance", "decommissioned"):
            raise ConflictError(
                f"ev charger {charger_code} is {charger['status']}",
                code="charger_not_available",
            )
        ceiling = min(int(charger["max_power_w"]), int(vehicle["max_discharge_w"]))
        if committed_w > ceiling:
            raise ValidationError(
                f"committed {committed_w} W exceeds the pair ceiling {ceiling} W",
                code="commitment_above_ceiling",
            )
        clash = store.fetch_one(
            "SELECT code FROM v2g_dispatches"
            " WHERE status IN ('scheduled','dispatched')"
            " AND starts_at < ? AND ? < ends_at"
            " AND (vehicle_id = ? OR charger_id = ?) ORDER BY code LIMIT 1",
            (
                format_instant(ends),
                format_instant(starts),
                vehicle["id"],
                charger["id"],
            ),
        )
        if clash is not None:
            raise ConflictError(
                f"dispatch window overlaps live dispatch {clash['code']}",
                code="dispatch_overlap",
            )
        return entity.create_row(
            store,
            actor,
            table="v2g_dispatches",
            label="v2g dispatch",
            values={
                "code": code,
                "vehicle_id": vehicle["id"],
                "charger_id": charger["id"],
                "starts_at": format_instant(starts),
                "ends_at": format_instant(ends),
                "committed_w": committed_w,
                "price_micro_cents_per_kwh": price_micro_cents_per_kwh,
                "status": "scheduled",
                "created_by": actor,
                "note": optional_text(note, "note"),
            },
            audit_action="v2g.add",
            entity="v2g_dispatch",
            detail=(
                f"{vehicle_code} via {charger_code} {committed_w} W"
                f" {format_instant(starts)}..{format_instant(ends)}"
            ),
            present_row=lambda s, c: get_dispatch(s, c),
        )


_dispatch_move = transition_binder(
    dispatch_row,
    spec=_DISPATCH_SPEC,
    table="v2g_dispatches",
    label="v2g dispatch",
    entity="v2g_dispatch",
)


def dispatch_dispatch(store: Store, actor: str, code: str, *, at: str | None = None) -> Payload:
    """Approve and dispatch: the scheduler cannot approve their own."""
    from solvara.timeutil import now_stamp

    stamp = format_instant(parse_instant(at, "at")) if at else now_stamp()

    def guard(row: Row) -> None:
        entity.require_second_person(
            row["created_by"],
            actor,
            f"v2g dispatch {code} was scheduled by {actor}; a second person must dispatch it",
        )
        charger = charger_row(store, str(row["charger_code"]))
        vehicle = vehicle_row(store, str(row["vehicle_code"]))
        if charger["status"] != "available":
            raise ConflictError(
                f"ev charger {row['charger_code']} is {charger['status']} at dispatch",
                code="charger_not_available",
            )
        if vehicle["status"] != "active":
            raise ConflictError(
                f"ev vehicle {row['vehicle_code']} is {vehicle['status']} at dispatch",
                code="vehicle_not_active",
            )

    return _dispatch_move(
        store,
        actor,
        code,
        allowed_from=("scheduled",),
        target="dispatched",
        audit_action="v2g.dispatch",
        guard=guard,
        extra={"approved_by": actor, "approved_at": stamp},
    )


def complete_dispatch(store: Store, actor: str, code: str, *, delivered_wh: int) -> Payload:
    require_non_negative(delivered_wh, "delivered")

    def guard(row: Row) -> None:
        committed = _committed_wh(row)
        if delivered_wh > committed:
            raise ValidationError(
                f"delivered {delivered_wh} Wh exceeds the committed {committed} Wh",
                code="delivery_above_commitment",
            )
        vehicle = vehicle_row(store, str(row["vehicle_code"]))
        if delivered_wh > int(vehicle["battery_capacity_wh"]):
            raise ValidationError(
                f"delivered {delivered_wh} Wh exceeds the vehicle pack"
                f" {vehicle['battery_capacity_wh']} Wh",
                code="delivery_above_capacity",
            )

    def extra(row: Row) -> dict[str, object]:
        return {
            "delivered_wh": delivered_wh,
            "revenue_milli_cents": energy_value_milli_cents(
                delivered_wh, int(row["price_micro_cents_per_kwh"])
            ),
            "closed_by": actor,
        }

    return _dispatch_move(
        store,
        actor,
        code,
        allowed_from=("dispatched",),
        target="completed",
        audit_action="v2g.completed",
        guard=guard,
        extra=extra,
        audit_detail=f"delivered {delivered_wh} Wh",
    )


def fail_dispatch(store: Store, actor: str, code: str) -> Payload:
    return _dispatch_move(
        store,
        actor,
        code,
        allowed_from=("dispatched",),
        target="failed",
        audit_action="v2g.failed",
        extra={"closed_by": actor},
    )


def cancel_dispatch(store: Store, actor: str, code: str) -> Payload:
    return _dispatch_move(
        store,
        actor,
        code,
        allowed_from=("scheduled", "dispatched"),
        target="cancelled",
        audit_action="v2g.cancelled",
        extra={"closed_by": actor},
    )
