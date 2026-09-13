"""Charging hubs, charge-point connectors and load management.

Split from ``ev_hubs`` at the head seam: register constants, spec and read helpers
live here; mutations stay in ``ev_hubs``, which
import surface.
"""

from __future__ import annotations

from solvara import entity
from solvara.errors import ConflictError
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.units import format_kw, ratio_bp

CONNECTOR_TYPES = ("ccs", "chademo", "type2", "type1", "nacs")
HUB_STATUSES = ("planned", "active", "suspended", "closed")
CONNECTOR_STATUSES = ("planned", "available", "faulted", "maintenance", "retired")

HUB_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "planned": ("active", "closed"),
    "active": ("suspended", "closed"),
    "suspended": ("active", "closed"),
    "closed": (),
}
CONNECTOR_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "planned": ("available", "maintenance", "retired"),
    "available": ("faulted", "maintenance", "retired"),
    "faulted": ("available", "maintenance", "retired"),
    "maintenance": ("available", "faulted", "retired"),
    "retired": (),
}

_HUB_SELECT = (
    "SELECT ev_hubs.*, sites.code AS site_code FROM ev_hubs"
    " JOIN sites ON sites.id = ev_hubs.site_id"
)
_HUB_SPEC: entity.Spec = (
    "code",
    ("site", "site_code"),
    "name",
    "grid_connection_w",
    entity.kw_field("grid_connection_kw", "grid_connection_w"),
    "status",
    "opened_on",
    "created_by",
    *entity.SPEC_TAIL,
)
hub_row = entity.row_lookup(_HUB_SELECT, "ev_hubs", "ev hub")


def assigned_rating_w(store: Store, hub_id: object) -> int:
    """Summed rating of live chargers assigned to one hub."""
    row = entity.require_written(
        store.fetch_one(
            "SELECT COALESCE(SUM(max_power_w), 0) AS rating_w FROM ev_chargers"
            " WHERE hub_id = ? AND status != 'decommissioned'",
            (hub_id,),
        )
    )
    return int(row["rating_w"])


def live_load_w(store: Store, hub_id: object) -> int:
    """Committed charging power of active sessions at one hub.

    Each active session commits the weaker of its charger, connector
    (when named) and vehicle charge ratings, which is the most it
    can draw; load management judges the hub against that promise,
    not against hoped-for average draw.
    """
    row = entity.require_written(
        store.fetch_one(
            "SELECT COALESCE(SUM(MIN(ev_chargers.max_power_w,"
            " COALESCE(ev_connectors.max_power_w, ev_chargers.max_power_w),"
            " ev_vehicles.max_charge_w)), 0) AS load_w"
            " FROM charging_sessions"
            " JOIN ev_chargers ON ev_chargers.id = charging_sessions.charger_id"
            " JOIN ev_vehicles ON ev_vehicles.id = charging_sessions.vehicle_id"
            " LEFT JOIN ev_connectors"
            " ON ev_connectors.id = charging_sessions.connector_id"
            " WHERE ev_chargers.hub_id = ? AND charging_sessions.status = 'active'",
            (hub_id,),
        )
    )
    return int(row["load_w"])


def effective_cap_w(store: Store, hub: Row, at_stamp: str) -> int:
    """Smallest of grid connection and active caps covering ``at_stamp``."""
    row = entity.require_written(
        store.fetch_one(
            "SELECT MIN(cap_w) AS cap_w FROM ev_load_caps WHERE hub_id = ?"
            " AND status = 'active' AND starts_at <= ? AND ? < ends_at",
            (hub["id"], at_stamp, at_stamp),
        )
    )
    caps = [int(hub["grid_connection_w"])]
    if row["cap_w"] is not None:
        caps.append(int(row["cap_w"]))
    return min(caps)


def require_hub_headroom(store: Store, hub: Row, *, at_stamp: str, additional_w: int) -> None:
    """Refuse a new session that would breach the effective cap."""
    if hub["status"] != "active":
        raise ConflictError(
            f"ev hub {hub['code']} is {hub['status']}; only active hubs start sessions",
            code="hub_not_active",
        )
    cap = effective_cap_w(store, hub, at_stamp)
    load = live_load_w(store, hub["id"])
    if load + additional_w > cap:
        raise ConflictError(
            f"ev hub {hub['code']} load {format_kw(load)} kW plus"
            f" {format_kw(additional_w)} kW exceeds the effective cap"
            f" {format_kw(cap)} kW at {at_stamp}",
            code="hub_load_cap_exceeded",
        )


def _hub_totals(store: Store, row: Row) -> Payload:
    counts = entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COUNT(*) FROM ev_chargers WHERE hub_id = ?"
            "   AND status != 'decommissioned') AS chargers,"
            " (SELECT COUNT(*) FROM ev_chargers WHERE hub_id = ?"
            "   AND status = 'available') AS available_chargers,"
            " (SELECT COUNT(*) FROM ev_connectors"
            "   JOIN ev_chargers ON ev_chargers.id = ev_connectors.charger_id"
            "   WHERE ev_chargers.hub_id = ?"
            "   AND ev_connectors.status = 'available') AS available_connectors,"
            " (SELECT COUNT(*) FROM ev_connectors"
            "   JOIN ev_chargers ON ev_chargers.id = ev_connectors.charger_id"
            "   WHERE ev_chargers.hub_id = ?"
            "   AND ev_connectors.status = 'faulted') AS faulted_connectors,"
            " (SELECT COUNT(*) FROM ev_load_caps WHERE hub_id = ?"
            "   AND status = 'active') AS active_load_caps",
            (row["id"],) * 5,
        )
    )
    rating = assigned_rating_w(store, row["id"])
    load = live_load_w(store, row["id"])
    connection = int(row["grid_connection_w"])
    return {
        "charger_count": int(counts["chargers"]),
        "available_chargers": int(counts["available_chargers"]),
        "available_connectors": int(counts["available_connectors"]),
        "faulted_connectors": int(counts["faulted_connectors"]),
        "active_load_caps": int(counts["active_load_caps"]),
        "assigned_rating_w": rating,
        "assigned_rating_kw": format_kw(rating),
        "rating_headroom_w": connection - rating,
        "live_load_w": load,
        "live_load_kw": format_kw(load),
        "load_headroom_w": connection - load,
        "load_utilisation_bp": ratio_bp(load, connection),
    }
