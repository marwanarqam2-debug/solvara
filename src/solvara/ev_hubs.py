"""Charging hubs, charge-point connectors and load management.

A hub groups the chargers behind one grid connection at a site: the
sum of assigned charger ratings may not exceed the connection, and
the live charging load of its active sessions may not exceed the
connection or any approved load cap covering the moment a session
starts. A connector is one charge point on a charger, with its own
standard, rating and lifecycle; a session may name the connector it
used, and then the connector rating caps the session energy and the
connector standard must match the vehicle inlet when one is known.

Load caps are the load-management instrument: a draft cap approved
second-person bounds hub load over its window (a demand-response or
connection-agreement limit), and the effective cap at any instant is
the smallest of the grid connection and every active cap covering
that instant. Caps are never silently clamped to fit: a cap above
the grid connection is refused, and a session that would breach the
effective cap is refused rather than throttled on paper.
"""

from __future__ import annotations

from collections.abc import Callable

from solvara import entity
from solvara.errors import ConflictError, ValidationError
from solvara.ev_fleet import charger_row
from solvara.render import Payload
from solvara.sites import require_open_site
from solvara.store import Row, Store
from solvara.timeutil import format_instant, parse_day, parse_instant
from solvara.units import format_kw, ratio_bp, require_positive
from solvara.validate import (
    choice_filter,
    optional_code,
    optional_text,
    require_choice,
    require_code,
    require_name,
)

CONNECTOR_TYPES = ("ccs", "chademo", "type2", "type1", "nacs")
HUB_STATUSES = ("planned", "active", "suspended", "closed")
CONNECTOR_STATUSES = ("planned", "available", "faulted", "maintenance", "retired")
LOAD_CAP_STATUSES = ("draft", "active", "cancelled")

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
LOAD_CAP_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("active", "cancelled"),
    "active": ("cancelled",),
    "cancelled": (),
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


def get_hub(store: Store, code: str) -> Payload:
    row = hub_row(store, code)
    return {**entity.present(row, _HUB_SPEC), **_hub_totals(store, row)}


list_hubs = entity.presenting_lister(
    "list_hubs",
    _HUB_SELECT,
    _HUB_SPEC,
    "ev_hubs.code",
    (
        ("site_code", "sites.code", optional_code),
        ("status", "ev_hubs.status", choice_filter(HUB_STATUSES, "status")),
    ),
    get_hub,
)


def add_hub(
    store: Store,
    actor: str,
    *,
    code: str,
    site_code: str,
    name: str,
    grid_connection_w: int,
    opened_on: str | None = None,
    note: str = "",
) -> Payload:
    code = require_code(code)
    name = require_name(name)
    require_positive(grid_connection_w, "grid_connection")
    opened = parse_day(opened_on, "opened_on").isoformat() if opened_on else None
    with store.transaction():
        site = require_open_site(store, site_code)
        return entity.create_row(
            store,
            actor,
            table="ev_hubs",
            label="ev hub",
            values={
                "code": code,
                "site_id": site["id"],
                "name": name,
                "grid_connection_w": grid_connection_w,
                "status": "planned",
                "opened_on": opened,
                "created_by": actor,
                "note": optional_text(note, "note"),
            },
            audit_action="evhub.add",
            entity="ev_hub",
            detail=f"{name} {grid_connection_w} W at {site_code}",
            present_row=lambda s, c: get_hub(s, c),
        )


def _hub_status_guard(store: Store, code: str, target: str) -> Callable[[Row], None]:
    def guard(row: Row) -> None:
        if target == "active" and not row["opened_on"]:
            raise ConflictError(
                f"ev hub {code} has no opening date; it cannot serve sessions",
                code="opened_date_required",
            )
        if target in ("suspended", "closed"):
            live = store.fetch_one(
                "SELECT charging_sessions.code AS code FROM charging_sessions"
                " JOIN ev_chargers ON ev_chargers.id = charging_sessions.charger_id"
                " WHERE ev_chargers.hub_id = ? AND charging_sessions.status = 'active'"
                " ORDER BY charging_sessions.code LIMIT 1",
                (row["id"],),
            )
            if live is not None:
                raise ConflictError(
                    f"ev hub {code} has live session {live['code']}",
                    code="hub_busy",
                )
        if target == "closed":
            assigned = store.fetch_one(
                "SELECT code FROM ev_chargers WHERE hub_id = ?"
                " AND status != 'decommissioned' ORDER BY code LIMIT 1",
                (row["id"],),
            )
            if assigned is not None:
                raise ConflictError(
                    f"ev hub {code} still has assigned charger {assigned['code']};"
                    " unassign or decommission it before closing",
                    code="hub_has_chargers",
                )

    return guard


set_hub_status = entity.status_setter(
    HUB_STATUSES,
    table="ev_hubs",
    label="ev hub",
    lookup=hub_row,
    transitions=HUB_TRANSITIONS,
    audit_action="evhub.status",
    entity="ev_hub",
    get_one=get_hub,
    guard_factory=_hub_status_guard,
)


def assign_charger(
    store: Store, actor: str, code: str, *, charger_code: str | None = None
) -> Payload:
    """Assign a charger to a hub, or unassign it with no charger hub.

    ``code`` is the charger; ``charger_code`` carries the hub code
    (the CLI names it ``--hub``) or None to unassign. Assignment
    requires the same site and rating headroom under the grid
    connection, and refuses while the charger has a live session.
    """
    with store.transaction():
        charger = charger_row(store, code)
        live = store.fetch_one(
            "SELECT code FROM charging_sessions WHERE charger_id = ?"
            " AND status = 'active' ORDER BY code LIMIT 1",
            (charger["id"],),
        )
        if live is not None:
            raise ConflictError(
                f"ev charger {code} has live session {live['code']};"
                " hub assignment cannot change mid-session",
                code="charger_busy",
            )
        hub_id: object = None
        detail = "unassigned from hub"
        if charger_code is not None:
            hub = hub_row(store, charger_code)
            if hub["status"] == "closed":
                raise ConflictError(f"ev hub {charger_code} is closed", code="hub_closed")
            if int(hub["site_id"]) != int(charger["site_id"]):
                raise ValidationError(
                    f"ev hub {charger_code} is at {hub['site_code']},"
                    f" not the charger site {charger['site_code']}",
                    code="hub_wrong_site",
                )
            already = int(charger["hub_id"] or 0) == int(hub["id"])
            rating = assigned_rating_w(store, hub["id"]) + (
                0 if already else int(charger["max_power_w"])
            )
            if rating > int(hub["grid_connection_w"]):
                raise ConflictError(
                    f"assigning {code} would rate ev hub {charger_code} at"
                    f" {format_kw(rating)} kW over its"
                    f" {format_kw(int(hub['grid_connection_w']))} kW connection",
                    code="hub_capacity_exceeded",
                )
            hub_id = hub["id"]
            detail = f"assigned to hub {charger_code}"
        entity.update_row(store, "ev_chargers", charger["id"], {"hub_id": hub_id})
        store.audit(actor, "evcharger.hub", "ev_charger", code, detail)
        from solvara.ev_fleet import get_charger

        return get_charger(store, code)


_LOAD_CAP_SELECT = (
    "SELECT ev_load_caps.*, ev_hubs.code AS hub_code,"
    " sites.code AS site_code FROM ev_load_caps"
    " JOIN ev_hubs ON ev_hubs.id = ev_load_caps.hub_id"
    " JOIN sites ON sites.id = ev_hubs.site_id"
)
_LOAD_CAP_SPEC: entity.Spec = (
    "code",
    ("hub", "hub_code"),
    ("site", "site_code"),
    "cap_w",
    entity.kw_field("cap_kw", "cap_w"),
    "starts_at",
    "ends_at",
    "reason",
    "status",
    "created_by",
    "approved_by",
    "approved_at",
    *entity.SPEC_TAIL,
)
load_cap_row = entity.row_lookup(_LOAD_CAP_SELECT, "ev_load_caps", "ev load cap")
get_load_cap = entity.presenter(load_cap_row, _LOAD_CAP_SPEC)
list_load_caps = entity.lister(
    "list_load_caps",
    _LOAD_CAP_SELECT,
    _LOAD_CAP_SPEC,
    "ev_load_caps.starts_at, ev_load_caps.code",
    (
        ("hub_code", "ev_hubs.code", optional_code),
        ("site_code", "sites.code", optional_code),
        ("status", "ev_load_caps.status", choice_filter(LOAD_CAP_STATUSES, "status")),
    ),
)


def add_load_cap(
    store: Store,
    actor: str,
    *,
    code: str,
    hub_code: str,
    cap_w: int,
    starts_at: str,
    ends_at: str,
    reason: str,
    note: str = "",
) -> Payload:
    code = require_code(code)
    require_positive(cap_w, "cap")
    reason = require_name(reason, "reason")
    starts = parse_instant(starts_at, "starts_at")
    ends = parse_instant(ends_at, "ends_at")
    if ends <= starts:
        raise ValidationError("ends_at must be after starts_at", code="bad_period")
    with store.transaction():
        hub = hub_row(store, hub_code)
        if hub["status"] == "closed":
            raise ConflictError(f"ev hub {hub_code} is closed", code="hub_closed")
        if cap_w > int(hub["grid_connection_w"]):
            raise ValidationError(
                f"cap {format_kw(cap_w)} kW exceeds hub {hub_code} connection"
                f" {format_kw(int(hub['grid_connection_w']))} kW;"
                " a cap above the connection manages nothing",
                code="cap_above_connection",
            )
        return entity.create_row(
            store,
            actor,
            table="ev_load_caps",
            label="ev load cap",
            values={
                "code": code,
                "hub_id": hub["id"],
                "cap_w": cap_w,
                "starts_at": format_instant(starts),
                "ends_at": format_instant(ends),
                "reason": reason,
                "status": "draft",
                "created_by": actor,
                "note": optional_text(note, "note"),
            },
            audit_action="evloadcap.add",
            entity="ev_load_cap",
            detail=f"{cap_w} W on {hub_code} {format_instant(starts)}..{format_instant(ends)}",
            present_row=lambda s, c: get_load_cap(s, c),
        )


def set_load_cap_status(
    store: Store, actor: str, code: str, status: str, *, at: str | None = None
) -> Payload:
    """Approve a cap second-person, or cancel it.

    Activation is the decision: the creator cannot approve their own
    cap, and approval cannot precede the cap window opening minus
    the planning horizon the operator chose by drafting early, so
    any approval instant is accepted and recorded exactly.
    """
    target = require_choice(status, LOAD_CAP_STATUSES, "status")
    stamp = format_instant(parse_instant(at, "at")) if at else None
    with store.transaction():
        row = load_cap_row(store, code)
        entity.check_transition(
            "ev load cap", code, str(row["status"]), target, LOAD_CAP_TRANSITIONS
        )
        extra: dict[str, object] = {}
        if target == "active":
            entity.require_second_person(
                row["created_by"],
                actor,
                f"ev load cap {code} was drafted by {actor};" " a second person must approve it",
            )
            from solvara.timeutil import now_stamp

            extra = {"approved_by": actor, "approved_at": stamp or now_stamp()}
        entity.apply_status_change(
            store,
            actor,
            table="ev_load_caps",
            label="ev load cap",
            row=row,
            target=target,
            transitions=LOAD_CAP_TRANSITIONS,
            audit_action="evloadcap.status",
            entity="ev_load_cap",
            extra=extra,
        )
        return get_load_cap(store, code)
