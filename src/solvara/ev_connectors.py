"""Charge-point connectors on EV chargers.

Split from ``ev_hubs`` at the connector seam: a connector is one
charge point with its own standard, rating and lifecycle, capped by
its charger's rating and bidirectional capability. A session may
name the connector it used; then the connector rating caps session
energy and its standard must match the vehicle inlet when known.
"""

from __future__ import annotations

from collections.abc import Callable

from solvara import entity
from solvara.errors import ConflictError, ValidationError
from solvara.ev_fleet import charger_row
from solvara.ev_hubs import CONNECTOR_STATUSES, CONNECTOR_TRANSITIONS, CONNECTOR_TYPES
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.units import format_kw, require_positive
from solvara.validate import (
    choice_filter,
    optional_code,
    optional_text,
    require_choice,
    require_code,
)

_CONNECTOR_SELECT = (
    "SELECT ev_connectors.*, ev_chargers.code AS charger_code,"
    " ev_chargers.site_id AS charger_site_id, sites.code AS site_code,"
    " ev_hubs.code AS hub_code FROM ev_connectors"
    " JOIN ev_chargers ON ev_chargers.id = ev_connectors.charger_id"
    " JOIN sites ON sites.id = ev_chargers.site_id"
    " LEFT JOIN ev_hubs ON ev_hubs.id = ev_chargers.hub_id"
)
_CONNECTOR_SPEC: entity.Spec = (
    "code",
    ("charger", "charger_code"),
    ("site", "site_code"),
    ("hub", "hub_code"),
    "connector_type",
    "max_power_w",
    entity.kw_field("max_power_kw", "max_power_w"),
    entity.bool_field("bidirectional"),
    "status",
    "created_by",
    *entity.SPEC_TAIL,
)
connector_row = entity.row_lookup(_CONNECTOR_SELECT, "ev_connectors", "ev connector")


def _connector_totals(store: Store, connector_id: object) -> Payload:
    totals = entity.require_written(
        store.fetch_one(
            "SELECT COUNT(*) AS sessions,"
            " COALESCE(SUM(CASE WHEN status IN ('completed','interrupted')"
            "   THEN energy_delivered_wh ELSE 0 END), 0) AS delivered_wh,"
            " COALESCE(SUM(CASE WHEN status IN ('completed','interrupted')"
            "   THEN energy_exported_wh ELSE 0 END), 0) AS exported_wh,"
            " COALESCE(SUM(CASE WHEN status = 'active' THEN 1 ELSE 0 END), 0)"
            "   AS active_sessions"
            " FROM charging_sessions WHERE connector_id = ?",
            (connector_id,),
        )
    )
    return {
        "session_count": int(totals["sessions"]),
        "active_sessions": int(totals["active_sessions"]),
        "energy_delivered_wh": int(totals["delivered_wh"]),
        "energy_exported_wh": int(totals["exported_wh"]),
    }


def get_connector(store: Store, code: str) -> Payload:
    row = connector_row(store, code)
    return {**entity.present(row, _CONNECTOR_SPEC), **_connector_totals(store, row["id"])}


list_connectors = entity.presenting_lister(
    "list_connectors",
    _CONNECTOR_SELECT,
    _CONNECTOR_SPEC,
    "ev_connectors.code",
    (
        ("charger_code", "ev_chargers.code", optional_code),
        ("site_code", "sites.code", optional_code),
        ("hub_code", "ev_hubs.code", optional_code),
        ("status", "ev_connectors.status", choice_filter(CONNECTOR_STATUSES, "status")),
        (
            "connector_type",
            "ev_connectors.connector_type",
            choice_filter(CONNECTOR_TYPES, "connector_type"),
        ),
    ),
    get_connector,
)


def add_connector(
    store: Store,
    actor: str,
    *,
    code: str,
    charger_code: str,
    connector_type: str,
    max_power_w: int,
    bidirectional: bool = False,
    note: str = "",
) -> Payload:
    code = require_code(code)
    kind = require_choice(connector_type, CONNECTOR_TYPES, "connector_type")
    require_positive(max_power_w, "max_power")
    with store.transaction():
        charger = charger_row(store, charger_code)
        if charger["status"] == "decommissioned":
            raise ConflictError(
                f"ev charger {charger_code} is decommissioned", code="charger_decommissioned"
            )
        if max_power_w > int(charger["max_power_w"]):
            raise ValidationError(
                f"connector rating {format_kw(max_power_w)} kW exceeds charger"
                f" {charger_code} rating {format_kw(int(charger['max_power_w']))} kW",
                code="connector_above_charger",
            )
        if bidirectional and not charger["bidirectional"]:
            raise ValidationError(
                f"ev charger {charger_code} is not bidirectional;" " its connectors cannot export",
                code="connector_not_bidirectional",
            )
        return entity.create_row(
            store,
            actor,
            table="ev_connectors",
            label="ev connector",
            values={
                "code": code,
                "charger_id": charger["id"],
                "connector_type": kind,
                "max_power_w": max_power_w,
                "bidirectional": 1 if bidirectional else 0,
                "status": "planned",
                "created_by": actor,
                "note": optional_text(note, "note"),
            },
            audit_action="evconnector.add",
            entity="ev_connector",
            detail=f"{kind} {max_power_w} W on {charger_code}",
            present_row=lambda s, c: get_connector(s, c),
        )


def _connector_status_guard(store: Store, code: str, target: str) -> Callable[[Row], None]:
    def guard(row: Row) -> None:
        if target in ("maintenance", "retired", "faulted"):
            live = store.fetch_one(
                "SELECT code FROM charging_sessions WHERE connector_id = ?"
                " AND status = 'active' ORDER BY code LIMIT 1",
                (row["id"],),
            )
            if live is not None:
                raise ConflictError(
                    f"ev connector {code} has live session {live['code']}",
                    code="connector_busy",
                )
        if target == "available":
            charger = charger_row(store, str(row["charger_code"]))
            if charger["status"] == "decommissioned":
                raise ConflictError(
                    f"ev charger {row['charger_code']} is decommissioned",
                    code="charger_decommissioned",
                )

    return guard


set_connector_status = entity.status_setter(
    CONNECTOR_STATUSES,
    table="ev_connectors",
    label="ev connector",
    lookup=connector_row,
    transitions=CONNECTOR_TRANSITIONS,
    audit_action="evconnector.status",
    entity="ev_connector",
    get_one=get_connector,
    guard_factory=_connector_status_guard,
)
