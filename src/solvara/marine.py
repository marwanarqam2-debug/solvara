"""Offshore marine operations: the vessel register.

A vessel is the marine half of an offshore wind site: crew transfer
vessels (CTV) running technicians to turbines, service operation
vessels (SOV) housing them offshore, jackups, guard and supply
vessels. The vessel register stores the promises every later marine
decision is judged against — persons-on-board (POB) capacity, deck
and crane capacity, and the sea-state limits (significant wave
height, wind speed, minimum visibility) a weather window may never
relax. Vessels are drafted, activated, taken into maintenance or
suspended, and finally retired; a retired vessel takes no new
charters, transfers, port calls, permits, incidents or fuel logs.

Charters live in ``marine_charters``.
"""

from __future__ import annotations

from solvara import entity, errors, sites, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.units import (
    format_milliunits,
    ratio_bp,
    require_non_negative,
    require_positive,
)

VESSEL_KINDS = ("ctv", "sov", "jackup", "guard", "supply")
VESSEL_STATUSES = ("draft", "active", "maintenance", "suspended", "retired")
VESSEL_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("active", "retired"),
    "active": ("maintenance", "suspended", "retired"),
    "maintenance": ("active", "suspended", "retired"),
    "suspended": ("active", "maintenance", "retired"),
    "retired": (),
}
# A CTV is a fast day boat; beyond this POB it is not a CTV.
CTV_MAX_POB = 60
# An SOV houses technicians offshore; a smaller complement is a CTV.
SOV_MIN_POB = 12

_VESSEL_SELECT = (
    "SELECT marine_vessels.*, sites.code AS site_code,"
    " sites.status AS site_status FROM marine_vessels"
    " JOIN sites ON sites.id = marine_vessels.site_id"
)
_VESSEL_SPEC: entity.Spec = (
    "code",
    ("site", "site_code"),
    "name",
    "vessel_kind",
    "operator",
    "pob_capacity",
    "deck_area_milli_m2",
    entity.milli_field("deck_area_m2", "deck_area_milli_m2"),
    "crane_capacity_kg",
    "max_wave_milli_m",
    entity.milli_field("max_wave_m", "max_wave_milli_m"),
    "max_wind_tenths_ms",
    entity.tenths_field("max_wind_ms", "max_wind_tenths_ms"),
    "min_visibility_milli_km",
    entity.milli_field("min_visibility_km", "min_visibility_milli_km"),
    "fuel_capacity_milli_l",
    entity.milli_field("fuel_capacity_l", "fuel_capacity_milli_l"),
    "status",
    "created_by",
    *entity.SPEC_TAIL,
)
vessel_row = entity.row_lookup(_VESSEL_SELECT, "marine_vessels", "vessel")


def require_live_vessel(store: Store, code: str) -> Row:
    """Vessel row for new obligations; retired vessels take none."""
    vessel = vessel_row(store, code)
    if vessel["status"] == "retired":
        raise errors.ConflictError(f"vessel {code} is retired", code="vessel_retired")
    return vessel


def require_active_vessel(store: Store, code: str) -> Row:
    """Vessel row for work at sea; only active vessels sail."""
    vessel = require_live_vessel(store, code)
    if vessel["status"] != "active":
        raise errors.ConflictError(
            f"vessel {code} is {vessel['status']}; work at sea needs an active vessel",
            code="vessel_not_active",
        )
    return vessel


def pob_count(store: Store, vessel_id: object) -> int:
    """Persons on board, derived from completed transfers.

    Completed embarkations minus completed disembarkations; the
    transfer guards keep this inside ``0..pob_capacity`` at every
    boarding and completion, so the derived figure is the manifest.
    """
    row = entity.require_written(
        store.fetch_one(
            "SELECT COALESCE(SUM(CASE direction WHEN 'embark' THEN 1 ELSE -1 END), 0)"
            " AS pob FROM marine_transfers"
            " WHERE vessel_id = ? AND status = 'completed'",
            (vessel_id,),
        )
    )
    return int(row["pob"])


def present_vessel(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _VESSEL_SPEC)
    totals = entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COUNT(*) FROM marine_charters WHERE vessel_id = ?"
            "   AND status IN ('active','suspended')) AS live_charters,"
            " (SELECT COUNT(*) FROM marine_transfers WHERE vessel_id = ?"
            "   AND status IN ('planned','boarded')) AS live_transfers,"
            " (SELECT COUNT(*) FROM marine_incidents WHERE vessel_id = ?"
            "   AND status != 'closed') AS open_incidents,"
            " (SELECT COUNT(*) FROM marine_port_calls WHERE vessel_id = ?"
            "   AND status IN ('scheduled','berthed')) AS live_port_calls,"
            " (SELECT COALESCE(SUM(settled_amount_cents), 0)"
            "   FROM marine_charters WHERE vessel_id = ?"
            "   AND status = 'settled') AS settled_cents",
            (row["id"],) * 5,
        )
    )
    pob = pob_count(store, row["id"])
    presented["pob"] = pob
    presented["pob_utilisation_bp"] = ratio_bp(pob, int(row["pob_capacity"]))
    presented["live_charters"] = int(totals["live_charters"])
    presented["live_transfers"] = int(totals["live_transfers"])
    presented["open_incidents"] = int(totals["open_incidents"])
    presented["live_port_calls"] = int(totals["live_port_calls"])
    presented["charter_settled_cents"] = int(totals["settled_cents"])
    return presented


get_vessel = entity.derived_presenter(vessel_row, present_vessel)

list_vessels = entity.presenting_lister(
    "list_vessels",
    _VESSEL_SELECT,
    _VESSEL_SPEC,
    "marine_vessels.code",
    (
        ("site_code", "sites.code", validate.optional_code),
        ("status", "marine_vessels.status", validate.choice_filter(VESSEL_STATUSES, "status")),
        (
            "vessel_kind",
            "marine_vessels.vessel_kind",
            validate.choice_filter(VESSEL_KINDS, "vessel_kind"),
        ),
        ("operator", "marine_vessels.operator", validate.name_filter("operator")),
    ),
    get_vessel,
)


def add_vessel(
    store: Store,
    actor: str,
    *,
    code: str,
    site_code: str,
    name: str,
    vessel_kind: str,
    operator: str,
    pob_capacity: int,
    deck_area_milli_m2: int,
    crane_capacity_kg: int,
    max_wave_milli_m: int,
    max_wind_tenths_ms: int,
    min_visibility_milli_km: int,
    fuel_capacity_milli_l: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    vessel_kind = validate.require_choice(vessel_kind, VESSEL_KINDS, "vessel_kind")
    name = validate.require_name(name, "name", max_len=120)
    operator = validate.require_name(operator, "operator", max_len=120)
    require_positive(pob_capacity, "pob_capacity")
    require_non_negative(deck_area_milli_m2, "deck_area_m2")
    require_non_negative(crane_capacity_kg, "crane_capacity_kg")
    require_positive(max_wave_milli_m, "max_wave_m")
    require_positive(max_wind_tenths_ms, "max_wind_ms")
    require_non_negative(min_visibility_milli_km, "min_visibility_km")
    require_positive(fuel_capacity_milli_l, "fuel_capacity_l")
    if vessel_kind == "ctv" and pob_capacity > CTV_MAX_POB:
        raise errors.ValidationError(
            f"a CTV carries at most {CTV_MAX_POB} persons on board;"
            f" {pob_capacity} is an SOV complement",
            code="ctv_pob_too_large",
        )
    if vessel_kind == "sov" and pob_capacity < SOV_MIN_POB:
        raise errors.ValidationError(
            f"an SOV houses at least {SOV_MIN_POB} persons on board;"
            f" {pob_capacity} is a CTV complement",
            code="sov_pob_too_small",
        )
    if vessel_kind in ("jackup", "supply") and crane_capacity_kg == 0:
        raise errors.ValidationError(
            f"a {vessel_kind} vessel works cargo by crane;" " crane_capacity_kg must be positive",
            code="crane_required",
        )
    if max_wave_milli_m > 20_000:
        raise errors.ValidationError(
            "max_wave_m above 20 m is not a working sea-state limit",
            code="wave_limit_out_of_range",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        site = sites.require_open_site(store, site_code)
        return entity.create_row(
            store,
            actor,
            table="marine_vessels",
            label="vessel",
            values={
                "code": code,
                "site_id": site["id"],
                "name": name,
                "vessel_kind": vessel_kind,
                "operator": operator,
                "pob_capacity": pob_capacity,
                "deck_area_milli_m2": deck_area_milli_m2,
                "crane_capacity_kg": crane_capacity_kg,
                "max_wave_milli_m": max_wave_milli_m,
                "max_wind_tenths_ms": max_wind_tenths_ms,
                "min_visibility_milli_km": min_visibility_milli_km,
                "fuel_capacity_milli_l": fuel_capacity_milli_l,
                "status": "draft",
                "created_by": actor,
                "note": note,
            },
            audit_action="vessel.add",
            entity="marine_vessel",
            detail=(
                f"{vessel_kind} {name} for {operator} at {site_code},"
                f" POB {pob_capacity}, wave limit"
                f" {format_milliunits(max_wave_milli_m)} m"
            ),
            present_row=lambda s, c: get_vessel(s, c),
        )


def set_vessel_status(store: Store, actor: str, code: str, status: str) -> Payload:
    target = validate.require_choice(status, VESSEL_STATUSES, "status")

    def guard(row: Row) -> None:
        if target == "active" and row["site_status"] == "decommissioned":
            raise errors.ConflictError(
                f"site {row['site_code']} is decommissioned", code="site_closed"
            )
        if target in ("maintenance", "suspended", "retired"):
            pob = pob_count(store, row["id"])
            if pob > 0:
                raise errors.ConflictError(
                    f"vessel {code} still has {pob} persons on board;"
                    " disembark them before standing the vessel down",
                    code="vessel_pob_aboard",
                )
        if target == "retired":
            for sql, label, error in (
                (
                    "SELECT code FROM marine_charters WHERE vessel_id = ?"
                    " AND status IN ('draft','active','suspended','completed')"
                    " ORDER BY code LIMIT 1",
                    "open charter",
                    "vessel_charters_open",
                ),
                (
                    "SELECT code FROM marine_transfers WHERE vessel_id = ?"
                    " AND status IN ('planned','boarded') ORDER BY code LIMIT 1",
                    "live transfer",
                    "vessel_transfers_live",
                ),
                (
                    "SELECT code FROM marine_incidents WHERE vessel_id = ?"
                    " AND status != 'closed' ORDER BY code LIMIT 1",
                    "open incident",
                    "vessel_incidents_open",
                ),
            ):
                found = store.fetch_one(sql, (row["id"],))
                if found is not None:
                    raise errors.ConflictError(
                        f"vessel {code} still has {label} {found['code']}",
                        code=error,
                    )

    return entity.lifecycle_status(
        store,
        actor,
        table="marine_vessels",
        label="vessel",
        lookup=vessel_row,
        code=code,
        target=target,
        transitions=VESSEL_TRANSITIONS,
        audit_action="vessel.status",
        entity="marine_vessel",
        present_row=lambda s, c, _row: get_vessel(s, c),
        guard=guard,
    )
