"""Islandable microgrid zones and their critical-load tiers.

A zone is a part of a site that can separate from the grid and run
as an island at a stated voltage and frequency, up to a maximum
island load and with a minimum generation floor. Zones are planned,
declared islandable once they can actually carry their tier-1 load
with an available black-start unit on site, islanded during an
event, resynchronised to grid-connected, and finally retired —
never retired while islanded.

Critical loads live in ``islanding_loads`` and are re-exported here;
active demand may never exceed a zone's maximum island load.
"""

from __future__ import annotations

from solvara import entity, sites, validate
from solvara.errors import ConflictError, ValidationError
from solvara.islanding_loads import LOAD_STATUSES as LOAD_STATUSES
from solvara.islanding_loads import LOAD_TIERS as LOAD_TIERS
from solvara.islanding_loads import LOAD_TRANSITIONS as LOAD_TRANSITIONS
from solvara.islanding_loads import add_load as add_load
from solvara.islanding_loads import get_load as get_load
from solvara.islanding_loads import list_loads as list_loads
from solvara.islanding_loads import load_row as load_row
from solvara.islanding_loads import present_load as present_load
from solvara.islanding_loads import set_load_status as set_load_status
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.units import format_kw, format_milliunits, ratio_bp, require_positive

ZONE_KINDS = ("microgrid", "campus", "industrial", "community", "other")
ZONE_STATUSES = ("planned", "islandable", "islanded", "grid_connected", "retired")

ZONE_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "planned": ("islandable", "retired"),
    "islandable": ("islanded", "grid_connected", "retired"),
    "islanded": ("grid_connected",),
    "grid_connected": ("islandable", "islanded", "retired"),
    "retired": (),
}

_ZONE_SELECT = (
    "SELECT island_zones.*, sites.code AS site_code FROM island_zones"
    " JOIN sites ON sites.id = island_zones.site_id"
)
_ZONE_SPEC: entity.Spec = (
    "code",
    ("site", "site_code"),
    "name",
    "zone_kind",
    "nominal_voltage_kv_milli",
    entity.milli_field("nominal_voltage_kv", "nominal_voltage_kv_milli"),
    "frequency_milli_hz",
    entity.milli_field("frequency_hz", "frequency_milli_hz"),
    "max_island_load_w",
    entity.kw_field("max_island_load_kw", "max_island_load_w"),
    "min_generation_w",
    entity.kw_field("min_generation_kw", "min_generation_w"),
    "status",
    "created_by",
    *entity.SPEC_TAIL,
)
zone_row = entity.row_lookup(_ZONE_SELECT, "island_zones", "island zone")


def _sum_w(store: Store, sql: str, params: tuple[object, ...]) -> int:
    """One COALESCE(SUM(...)) watt total; sql is a literal at call sites."""
    return int(entity.require_written(store.fetch_one(sql, params))["total_w"])


def tier_demand_w(store: Store, zone_id: object, tier: int) -> int:
    """Active demand of one tier inside a zone, in watts."""
    return _sum_w(
        store,
        "SELECT COALESCE(SUM(demand_w), 0) AS total_w FROM critical_loads"
        " WHERE zone_id = ? AND tier = ? AND status = 'active'",
        (zone_id, tier),
    )


def active_demand_w(store: Store, zone_id: object) -> int:
    """Active demand of every tier inside a zone, in watts."""
    return _sum_w(
        store,
        "SELECT COALESCE(SUM(demand_w), 0) AS total_w FROM critical_loads"
        " WHERE zone_id = ? AND status = 'active'",
        (zone_id,),
    )


def available_cranking_w(store: Store, site_id: object) -> int:
    """Total cranking power of available units at a site."""
    return _sum_w(
        store,
        "SELECT COALESCE(SUM(cranking_power_w), 0) AS total_w"
        " FROM blackstart_units WHERE site_id = ? AND status = 'available'",
        (site_id,),
    )


def present_zone(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _ZONE_SPEC)
    tiers = {tier: tier_demand_w(store, row["id"], tier) for tier in LOAD_TIERS}
    total = sum(tiers.values())
    ceiling = int(row["max_island_load_w"])
    totals = entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COUNT(*) FROM critical_loads WHERE zone_id = ?"
            "   AND status = 'active') AS active_loads,"
            " (SELECT COUNT(*) FROM islanding_events WHERE zone_id = ?"
            "   AND status = 'islanded') AS open_events,"
            " (SELECT COUNT(*) FROM islanding_events WHERE zone_id = ?)"
            "   AS event_count,"
            " (SELECT COUNT(*) FROM blackstart_units WHERE site_id = ?"
            "   AND status = 'available') AS available_units",
            (row["id"], row["id"], row["id"], row["site_id"]),
        )
    )
    cranking = available_cranking_w(store, row["site_id"])
    for tier in LOAD_TIERS:
        presented[f"tier{tier}_demand_w"] = tiers[tier]
        presented[f"tier{tier}_demand_kw"] = format_kw(tiers[tier])
    presented["active_demand_w"] = total
    presented["active_demand_kw"] = format_kw(total)
    presented["headroom_w"] = ceiling - total
    presented["headroom_kw"] = format_kw(ceiling - total)
    presented["loading_bp"] = ratio_bp(total, ceiling)
    presented["sheddable_w"] = tiers[2] + tiers[3]
    presented["active_load_count"] = int(totals["active_loads"])
    presented["open_event_count"] = int(totals["open_events"])
    presented["event_count"] = int(totals["event_count"])
    presented["available_unit_count"] = int(totals["available_units"])
    presented["available_cranking_w"] = cranking
    presented["available_cranking_kw"] = format_kw(cranking)
    presented["covers_tier1"] = cranking >= tiers[1] and tiers[1] > 0
    presented["meets_min_generation"] = cranking >= int(row["min_generation_w"])
    return presented


get_zone = entity.derived_presenter(zone_row, present_zone)

list_zones = entity.presenting_lister(
    "list_zones",
    _ZONE_SELECT,
    _ZONE_SPEC,
    "island_zones.code",
    (
        ("site_code", "sites.code", validate.optional_code),
        ("status", "island_zones.status", validate.choice_filter(ZONE_STATUSES, "status")),
        (
            "zone_kind",
            "island_zones.zone_kind",
            validate.choice_filter(ZONE_KINDS, "zone_kind"),
        ),
    ),
    get_zone,
)


def add_zone(
    store: Store,
    actor: str,
    *,
    code: str,
    site_code: str,
    name: str,
    zone_kind: str,
    nominal_voltage_kv_milli: int,
    frequency_milli_hz: int,
    max_island_load_w: int,
    min_generation_w: int = 0,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    name = validate.require_name(name)
    zone_kind = validate.require_choice(zone_kind, ZONE_KINDS, "zone_kind")
    require_positive(nominal_voltage_kv_milli, "nominal_voltage_kv")
    if not 45_000 <= frequency_milli_hz <= 65_000:
        raise ValidationError("frequency must be 45..65 Hz", code="frequency_out_of_range")
    require_positive(max_island_load_w, "max_island_load")
    if min_generation_w < 0:
        raise ValidationError("min_generation must not be negative", code="negative_value")
    if min_generation_w > max_island_load_w:
        raise ValidationError(
            f"minimum generation {format_kw(min_generation_w)} kW exceeds"
            f" the maximum island load {format_kw(max_island_load_w)} kW",
            code="min_generation_above_max_load",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        site = sites.require_open_site(store, site_code)
        return entity.create_row(
            store,
            actor,
            table="island_zones",
            label="island zone",
            values={
                "code": code,
                "site_id": site["id"],
                "name": name,
                "zone_kind": zone_kind,
                "nominal_voltage_kv_milli": nominal_voltage_kv_milli,
                "frequency_milli_hz": frequency_milli_hz,
                "max_island_load_w": max_island_load_w,
                "min_generation_w": min_generation_w,
                "status": "planned",
                "created_by": actor,
                "note": note,
            },
            audit_action="islandzone.add",
            entity="island_zone",
            detail=(
                f"{zone_kind} {format_milliunits(nominal_voltage_kv_milli)} kV"
                f" up to {format_kw(max_island_load_w)} kW at {site_code}"
            ),
            present_row=lambda s, c: get_zone(s, c),
        )


def require_live_zone(store: Store, code: str) -> Row:
    """Zone row for new obligations; retired zones take none."""
    zone = zone_row(store, code)
    if zone["status"] == "retired":
        raise ConflictError(f"island zone {code} is retired", code="zone_retired")
    return zone


def set_zone_status(store: Store, actor: str, code: str, status: str) -> Payload:
    target = validate.require_choice(status, ZONE_STATUSES, "status")

    def guard(row: Row) -> None:
        if target == "islandable":
            tier1 = tier_demand_w(store, row["id"], 1)
            if tier1 <= 0:
                raise ConflictError(
                    f"island zone {code} has no active tier-1 critical"
                    " load; it cannot be islandable",
                    code="zone_without_tier1",
                )
            cranking = available_cranking_w(store, row["site_id"])
            if cranking < tier1:
                raise ConflictError(
                    f"available cranking power {format_kw(cranking)} kW at"
                    f" {row['site_code']} cannot carry the"
                    f" {format_kw(tier1)} kW tier-1 load of zone {code}",
                    code="zone_tier1_uncovered",
                )
            if cranking < int(row["min_generation_w"]):
                raise ConflictError(
                    f"available cranking power {format_kw(cranking)} kW is"
                    f" below the {format_kw(int(row['min_generation_w']))} kW"
                    f" minimum generation of zone {code}",
                    code="zone_below_min_generation",
                )
        if target == "islanded":
            open_event = store.fetch_one(
                "SELECT code FROM islanding_events WHERE zone_id = ?"
                " AND status = 'islanded' ORDER BY code LIMIT 1",
                (row["id"],),
            )
            if open_event is None:
                raise ConflictError(
                    f"island zone {code} has no open islanding event;"
                    " start one to island the zone",
                    code="zone_without_event",
                )
        if target == "retired":
            blockers = (
                (
                    "SELECT code FROM islanding_events WHERE zone_id = ?"
                    " AND status = 'islanded' ORDER BY code LIMIT 1",
                    "open islanding event",
                    "zone_islanded",
                ),
                (
                    "SELECT code FROM restoration_sequences"
                    " WHERE zone_id = ? AND status IN ('approved','active')"
                    " ORDER BY code LIMIT 1",
                    "approved restoration sequence",
                    "zone_in_sequence",
                ),
            )
            for sql, label, error in blockers:
                found = store.fetch_one(sql, (row["id"],))
                if found is not None:
                    raise ConflictError(
                        f"island zone {code} still has {label}"
                        f" {found['code']}; close it before retiring",
                        code=error,
                    )

    return entity.lifecycle_status(
        store,
        actor,
        table="island_zones",
        label="island zone",
        lookup=zone_row,
        code=code,
        target=target,
        transitions=ZONE_TRANSITIONS,
        audit_action="islandzone.status",
        entity="island_zone",
        present_row=lambda s, c, _row: get_zone(s, c),
        guard=guard,
    )
