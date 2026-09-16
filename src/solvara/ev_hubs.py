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

from __future__ import annotations  # noqa: I001

# Load caps live in ev_load_caps; re-exported here so existing
# callers keep one import surface.
from solvara.ev_load_caps import (
    LOAD_CAP_STATUSES as LOAD_CAP_STATUSES,
    LOAD_CAP_TRANSITIONS as LOAD_CAP_TRANSITIONS,
    add_load_cap as add_load_cap,
    get_load_cap as get_load_cap,
    list_load_caps as list_load_caps,
    load_cap_row as load_cap_row,
    set_load_cap_status as set_load_cap_status,
)

from collections.abc import Callable

from solvara import entity
from solvara.entity_lifecycle import update_row
from solvara.errors import ConflictError, ValidationError
from solvara.ev_fleet import charger_row
from solvara.render import Payload
from solvara.sites import require_open_site
from solvara.store import Row, Store
from solvara.timeutil import parse_day
from solvara.units import format_kw, require_positive
from solvara.validate import (
    choice_filter,
    optional_code,
    optional_text,
    require_code,
    require_name,
)

from solvara.ev_hubs_records import (
    CONNECTOR_TYPES as CONNECTOR_TYPES,
    HUB_STATUSES as HUB_STATUSES,
    CONNECTOR_STATUSES as CONNECTOR_STATUSES,
    HUB_TRANSITIONS as HUB_TRANSITIONS,
    CONNECTOR_TRANSITIONS as CONNECTOR_TRANSITIONS,
    _HUB_SELECT as _HUB_SELECT,
    _HUB_SPEC as _HUB_SPEC,
    hub_row as hub_row,
    assigned_rating_w as assigned_rating_w,
    live_load_w as live_load_w,
    effective_cap_w as effective_cap_w,
    require_hub_headroom as require_hub_headroom,
    _hub_totals as _hub_totals,
)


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


def assign_charger(store: Store, actor: str, code: str, *, hub_code: str | None = None) -> Payload:
    """Assign a charger to a hub, or unassign it with no charger hub.

    ``code`` is the charger; ``hub_code`` is the hub to assign to,
    or None to unassign. Assignment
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
        if hub_code is not None:
            hub = hub_row(store, hub_code)
            if hub["status"] == "closed":
                raise ConflictError(f"ev hub {hub_code} is closed", code="hub_closed")
            if int(hub["site_id"]) != int(charger["site_id"]):
                raise ValidationError(
                    f"ev hub {hub_code} is at {hub['site_code']},"
                    f" not the charger site {charger['site_code']}",
                    code="hub_wrong_site",
                )
            already = int(charger["hub_id"] or 0) == int(hub["id"])
            rating = assigned_rating_w(store, hub["id"]) + (
                0 if already else int(charger["max_power_w"])
            )
            if rating > int(hub["grid_connection_w"]):
                raise ConflictError(
                    f"assigning {code} would rate ev hub {hub_code} at"
                    f" {format_kw(rating)} kW over its"
                    f" {format_kw(int(hub['grid_connection_w']))} kW connection",
                    code="hub_capacity_exceeded",
                )
            hub_id = hub["id"]
            detail = f"assigned to hub {hub_code}"
        update_row(store, "ev_chargers", charger["id"], {"hub_id": hub_id})
        store.audit(actor, "evcharger.hub", "ev_charger", code, detail)
        from solvara.ev_fleet import get_charger

        return get_charger(store, code)


__all__ = [
    "CONNECTOR_STATUSES",
    "CONNECTOR_TRANSITIONS",
    "CONNECTOR_TYPES",
    "HUB_STATUSES",
    "HUB_TRANSITIONS",
    "LOAD_CAP_STATUSES",
    "LOAD_CAP_TRANSITIONS",
    "add_load_cap",
    "get_load_cap",
    "list_load_caps",
    "load_cap_row",
    "set_load_cap_status",
]
