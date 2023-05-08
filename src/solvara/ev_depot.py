"""Depot daily energy balance.

One record per site per day reconciles where depot energy came from
and where the fleet took it: solar self-consumed on site, grid
import, grid export of surplus, and fleet consumption. The fleet
cannot consume more than solar self-consumption plus grid import
supplied; the residual is other depot loads and losses. Records move
draft -> confirmed (second person) -> locked, and only confirmed or
locked days count toward self-sufficiency reporting.
"""

from __future__ import annotations

from solvara import entity, sites
from solvara.errors import ConflictError, ValidationError
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import now_utc, parse_day
from solvara.units import ratio_bp, require_non_negative
from solvara.validate import (
    choice_filter,
    optional_code,
    optional_text,
    require_choice,
    require_code,
)

DEPOT_STATUSES = ("draft", "confirmed", "locked")
DEPOT_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("confirmed",),
    "confirmed": ("locked",),
    "locked": (),
}

_SELECT = (
    "SELECT depot_energy.*, sites.code AS site_code FROM depot_energy"
    " JOIN sites ON sites.id = depot_energy.site_id"
)


def _supply_wh(row: Row) -> int:
    return int(row["solar_self_consumed_wh"]) + int(row["grid_import_wh"])


_SPEC: entity.Spec = (
    "code",
    ("site", "site_code"),
    "period_on",
    "solar_self_consumed_wh",
    entity.kwh_field("solar_self_consumed_kwh", "solar_self_consumed_wh"),
    "grid_import_wh",
    entity.kwh_field("grid_import_kwh", "grid_import_wh"),
    "grid_export_wh",
    entity.kwh_field("grid_export_kwh", "grid_export_wh"),
    "fleet_consumption_wh",
    entity.kwh_field("fleet_consumption_kwh", "fleet_consumption_wh"),
    ("supply_wh", _supply_wh),
    (
        "residual_wh",
        lambda row: _supply_wh(row) - int(row["fleet_consumption_wh"]),
    ),
    (
        "self_sufficiency_bp",
        lambda row: ratio_bp(int(row["solar_self_consumed_wh"]), _supply_wh(row)),
    ),
    (
        "solar_share_of_fleet_bp",
        lambda row: ratio_bp(int(row["solar_self_consumed_wh"]), int(row["fleet_consumption_wh"])),
    ),
    (
        "net_grid_wh",
        lambda row: int(row["grid_import_wh"]) - int(row["grid_export_wh"]),
    ),
    "status",
    "created_by",
    "confirmed_by",
    "confirmed_on",
    *entity.SPEC_TAIL,
)
depot_row = entity.row_lookup(_SELECT, "depot_energy", "depot energy")
get_depot_energy = entity.presenter(depot_row, _SPEC)
list_depot_energy = entity.lister(
    "list_depot_energy",
    _SELECT,
    _SPEC,
    "depot_energy.period_on, depot_energy.code",
    (
        ("site_code", "sites.code", optional_code),
        ("status", "depot_energy.status", choice_filter(DEPOT_STATUSES, "status")),
    ),
)


def add_depot_energy(
    store: Store,
    actor: str,
    *,
    code: str,
    site_code: str,
    period_on: str,
    solar_self_consumed_wh: int,
    grid_import_wh: int,
    grid_export_wh: int,
    fleet_consumption_wh: int,
    note: str = "",
) -> Payload:
    code = require_code(code)
    period = parse_day(period_on, "period_on").isoformat()
    for label, value in (
        ("solar_self_consumed", solar_self_consumed_wh),
        ("grid_import", grid_import_wh),
        ("grid_export", grid_export_wh),
        ("fleet_consumption", fleet_consumption_wh),
    ):
        require_non_negative(value, label)
    supply = solar_self_consumed_wh + grid_import_wh
    if fleet_consumption_wh > supply:
        raise ValidationError(
            f"fleet consumption {fleet_consumption_wh} Wh exceeds supply"
            f" {supply} Wh (solar self-consumed plus grid import)",
            code="depot_balance",
        )
    if supply + grid_export_wh == 0:
        raise ValidationError(
            "a depot day with no energy flows at all is not a record",
            code="depot_empty",
        )
    with store.transaction():
        site = sites.require_open_site(store, site_code)
        clash = store.fetch_one(
            "SELECT code FROM depot_energy WHERE site_id = ? AND period_on = ?",
            (site["id"], period),
        )
        if clash is not None:
            raise ConflictError(
                f"site {site_code} already has depot energy {clash['code']} for {period}",
                code="depot_period_exists",
            )
        return entity.create_row(
            store,
            actor,
            table="depot_energy",
            label="depot energy",
            values={
                "code": code,
                "site_id": site["id"],
                "period_on": period,
                "solar_self_consumed_wh": solar_self_consumed_wh,
                "grid_import_wh": grid_import_wh,
                "grid_export_wh": grid_export_wh,
                "fleet_consumption_wh": fleet_consumption_wh,
                "status": "draft",
                "created_by": actor,
                "note": optional_text(note, "note"),
            },
            audit_action="depot.add",
            entity="depot_energy",
            detail=f"{site_code} {period} fleet {fleet_consumption_wh} Wh",
            present_row=lambda s, c: get_depot_energy(s, c),
        )


def set_depot_status(
    store: Store,
    actor: str,
    code: str,
    status: str,
    *,
    on: str | None = None,
) -> Payload:
    """draft -> confirmed (second person) -> locked."""
    target = require_choice(status, DEPOT_STATUSES, "status")
    day = parse_day(on, "confirmed_on").isoformat() if on else now_utc().date().isoformat()
    with store.transaction():
        row = depot_row(store, code)
        entity.check_transition("depot energy", code, str(row["status"]), target, DEPOT_TRANSITIONS)
        extra: dict[str, object] = {}
        if target == "confirmed":
            entity.require_second_person(
                row["created_by"],
                actor,
                f"depot energy {code} was recorded by {actor};" " a second person must confirm it",
            )
            if day < str(row["period_on"]):
                raise ValidationError(
                    f"confirmed_on {day} precedes depot period {row['period_on']}",
                    code="confirmed_before_period",
                )
            extra = {"confirmed_by": actor, "confirmed_on": day}
        entity.apply_status_change(
            store,
            actor,
            table="depot_energy",
            label="depot energy",
            row=row,
            target=target,
            transitions=DEPOT_TRANSITIONS,
            audit_action="depot.status",
            entity="depot_energy",
            extra=extra,
        )
        return get_depot_energy(store, code)
