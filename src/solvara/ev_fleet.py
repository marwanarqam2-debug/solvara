"""EV fleet registers: depot chargers (vehicles in ev_vehicles).

A charger sits at one site with a connector standard, a power rating
and an optional bidirectional (vehicle-to-grid) capability; it is
commissioned, then available for sessions, and may be faulted, taken
into maintenance, or decommissioned for good. A vehicle belongs to a
named fleet/depot, carries a battery capacity with charge and
discharge power limits, and moves active <-> maintenance -> retired.
Discharge power exists exactly when the vehicle is V2G-capable, so a
dispatch can never be promised against a one-way vehicle.

Session, dispatch and fault totals are derived at presentation time
from the child registers, never stored redundantly on the parent.
"""

from __future__ import annotations

from collections.abc import Callable

from solvara import entity
from solvara.errors import ConflictError, ValidationError
from solvara.render import Payload
from solvara.sites import require_open_site
from solvara.store import Row, Store
from solvara.timeutil import optional_day
from solvara.units import format_kwh, require_positive
from solvara.validate import (
    choice_filter,
    optional_code,
    optional_text,
    require_choice,
    require_code,
)

CONNECTOR_TYPES = ("ccs", "chademo", "type2")
CHARGER_STATUSES = ("commissioning", "available", "faulted", "maintenance", "decommissioned")

CHARGER_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "commissioning": ("available", "maintenance", "decommissioned"),
    "available": ("faulted", "maintenance", "decommissioned"),
    "faulted": ("available", "maintenance", "decommissioned"),
    "maintenance": ("available", "faulted", "decommissioned"),
    "decommissioned": (),
}

_CHARGER_SELECT = (
    "SELECT ev_chargers.*, sites.code AS site_code,"
    " ev_hubs.code AS hub_code FROM ev_chargers"
    " JOIN sites ON sites.id = ev_chargers.site_id"
    " LEFT JOIN ev_hubs ON ev_hubs.id = ev_chargers.hub_id"
)
_CHARGER_SPEC: entity.Spec = (
    "code",
    ("site", "site_code"),
    ("hub", "hub_code"),
    "connector_type",
    "max_power_w",
    entity.kw_field("max_power_kw", "max_power_w"),
    entity.bool_field("bidirectional"),
    "status",
    "installed_on",
    "created_by",
    *entity.SPEC_TAIL,
)
charger_row = entity.row_lookup(_CHARGER_SELECT, "ev_chargers", "ev charger")


def live_blocker(store: Store, column: str, row_id: object) -> str | None:
    """Code of a live session/dispatch pinning one charger or vehicle.

    ``column`` is a call-site literal naming the foreign key shared by
    both child tables; anything else is refused before it reaches SQL.
    """
    if column not in ("charger_id", "vehicle_id"):
        raise ValidationError(f"unknown commitment column: {column}", code="unknown_column")
    found = store.fetch_one(
        f"SELECT code FROM charging_sessions WHERE {column} = ?"  # noqa: S608
        " AND status = 'active'"
        f" UNION ALL SELECT code FROM v2g_dispatches WHERE {column} = ?"
        " AND status IN ('scheduled','dispatched') ORDER BY code LIMIT 1",
        (row_id, row_id),
    )
    return str(found["code"]) if found is not None else None


def session_aggregates(store: Store, column: str, row_id: object) -> Row:
    """Counted-session aggregates for one charger or vehicle."""
    if column not in ("charger_id", "vehicle_id"):
        raise ValidationError(f"unknown totals column: {column}", code="unknown_column")
    return entity.require_written(
        store.fetch_one(
            "SELECT COUNT(*) AS sessions,"  # noqa: S608
            " COALESCE(SUM(CASE WHEN status IN ('completed','interrupted')"
            "   THEN energy_delivered_wh ELSE 0 END), 0) AS delivered_wh,"
            " COALESCE(SUM(CASE WHEN status IN ('completed','interrupted')"
            "   THEN energy_exported_wh ELSE 0 END), 0) AS exported_wh,"
            " COALESCE(SUM(CASE WHEN status IN ('completed','interrupted')"
            "   THEN cost_milli_cents ELSE 0 END), 0) AS cost_milli_cents,"
            " COALESCE(SUM(CASE WHEN status = 'active' THEN 1 ELSE 0 END), 0)"
            "   AS active_sessions"
            f" FROM charging_sessions WHERE {column} = ?",
            (row_id,),
        )
    )


def _charger_totals(store: Store, charger_id: object) -> Payload:
    totals = session_aggregates(store, "charger_id", charger_id)
    faults = entity.require_written(
        store.fetch_one(
            "SELECT COUNT(*) AS faults,"
            " COALESCE(SUM(CASE WHEN status != 'resolved' THEN 1 ELSE 0 END), 0)"
            "   AS open_faults"
            " FROM charger_faults WHERE charger_id = ?",
            (charger_id,),
        )
    )
    delivered = int(totals["delivered_wh"])
    exported = int(totals["exported_wh"])
    return {
        "session_count": int(totals["sessions"]),
        "active_sessions": int(totals["active_sessions"]),
        "energy_delivered_wh": delivered,
        "energy_delivered_kwh": format_kwh(delivered),
        "energy_exported_wh": exported,
        "energy_exported_kwh": format_kwh(exported),
        "net_energy_wh": delivered - exported,
        "fault_count": int(faults["faults"]),
        "open_faults": int(faults["open_faults"]),
    }


def get_charger(store: Store, code: str) -> Payload:
    row = charger_row(store, code)
    return {**entity.present(row, _CHARGER_SPEC), **_charger_totals(store, row["id"])}


list_chargers = entity.presenting_lister(
    "list_chargers",
    _CHARGER_SELECT,
    _CHARGER_SPEC,
    "ev_chargers.code",
    (
        ("site_code", "sites.code", optional_code),
        ("hub_code", "ev_hubs.code", optional_code),
        ("status", "ev_chargers.status", choice_filter(CHARGER_STATUSES, "status")),
        (
            "connector_type",
            "ev_chargers.connector_type",
            choice_filter(CONNECTOR_TYPES, "connector_type"),
        ),
    ),
    get_charger,
)


def add_charger(
    store: Store,
    actor: str,
    *,
    code: str,
    site_code: str,
    connector_type: str,
    max_power_w: int,
    bidirectional: bool = False,
    installed_on: str | None = None,
    hub_code: str | None = None,
    note: str = "",
) -> Payload:
    code = require_code(code)
    connector = require_choice(connector_type, CONNECTOR_TYPES, "connector_type")
    require_positive(max_power_w, "max_power")
    installed = optional_day(installed_on, "installed_on")
    with store.transaction():
        site = require_open_site(store, site_code)
        hub_id = None
        if hub_code is not None:
            from solvara.ev_hubs import assigned_rating_w, hub_row

            hub = hub_row(store, hub_code)
            if hub["status"] == "closed":
                raise ConflictError(f"ev hub {hub_code} is closed", code="hub_closed")
            if int(hub["site_id"]) != int(site["id"]):
                raise ValidationError(
                    f"ev hub {hub_code} is at {hub['site_code']}, not {site_code}",
                    code="hub_wrong_site",
                )
            if assigned_rating_w(store, hub["id"]) + max_power_w > int(hub["grid_connection_w"]):
                raise ConflictError(
                    f"charger rating would exceed ev hub {hub_code} connection",
                    code="hub_capacity_exceeded",
                )
            hub_id = hub["id"]
        return entity.create_row(
            store,
            actor,
            table="ev_chargers",
            label="ev charger",
            values={
                "code": code,
                "site_id": site["id"],
                "hub_id": hub_id,
                "connector_type": connector,
                "max_power_w": max_power_w,
                "bidirectional": 1 if bidirectional else 0,
                "status": "commissioning",
                "installed_on": installed,
                "created_by": actor,
                "note": optional_text(note, "note"),
            },
            audit_action="evcharger.add",
            entity="ev_charger",
            detail=(
                f"{connector} {max_power_w} W"
                f"{' bidirectional' if bidirectional else ''} at {site_code}"
            ),
            present_row=lambda s, c: get_charger(s, c),
        )


def _set_charger_status_guard(store: Store, code: str, target: str) -> Callable[[Row], None]:
    def guard(row: Row) -> None:
        if target == "available" and not row["installed_on"]:
            raise ConflictError(
                f"ev charger {code} has no installation date; it cannot serve sessions",
                code="installed_date_required",
            )
        if target == "available":
            open_fault = store.fetch_one(
                "SELECT code FROM charger_faults WHERE charger_id = ?"
                " AND status != 'resolved' ORDER BY code LIMIT 1",
                (row["id"],),
            )
            if open_fault is not None:
                raise ConflictError(
                    f"ev charger {code} still has open fault {open_fault['code']};"
                    " resolve it before returning to service",
                    code="open_fault_blocks",
                )
        if target in ("maintenance", "decommissioned"):
            blocker = live_blocker(store, "charger_id", row["id"])
            if blocker is not None:
                raise ConflictError(
                    f"ev charger {code} is pinned by live commitment {blocker}",
                    code="charger_busy",
                )

    return guard


set_charger_status = entity.status_setter(
    CHARGER_STATUSES,
    table="ev_chargers",
    label="ev charger",
    lookup=charger_row,
    transitions=CHARGER_TRANSITIONS,
    audit_action="evcharger.status",
    entity="ev_charger",
    get_one=get_charger,
    guard_factory=_set_charger_status_guard,
)


# Vehicles and charger faults, split into ev_vehicles.py and
# ev_faults.py; re-exported so callers keep the single ``ev_fleet``
# import surface they already use.
from solvara.ev_faults import (  # noqa: E402, I001
    FAULT_SEVERITIES as FAULT_SEVERITIES,
    FAULT_STATUSES as FAULT_STATUSES,
    FAULT_TRANSITIONS as FAULT_TRANSITIONS,
    fault_row as fault_row,
    get_fault as get_fault,
    list_faults as list_faults,
    report_fault as report_fault,
    set_fault_status as set_fault_status,
)
from solvara.ev_vehicles import (  # noqa: E402
    VEHICLE_STATUSES as VEHICLE_STATUSES,
    VEHICLE_TRANSITIONS as VEHICLE_TRANSITIONS,
    add_vehicle as add_vehicle,
    get_vehicle as get_vehicle,
    list_vehicles as list_vehicles,
    record_odometer as record_odometer,
    set_vehicle_status as set_vehicle_status,
    vehicle_row as vehicle_row,
)

__all__ = [
    "FAULT_SEVERITIES",
    "FAULT_STATUSES",
    "FAULT_TRANSITIONS",
    "VEHICLE_STATUSES",
    "VEHICLE_TRANSITIONS",
    "add_vehicle",
    "fault_row",
    "get_fault",
    "get_vehicle",
    "list_faults",
    "list_vehicles",
    "record_odometer",
    "report_fault",
    "set_fault_status",
    "set_vehicle_status",
    "vehicle_row",
]
