"""Islandable microgrid zones and their critical-load tiers.

A zone is a part of a site that can separate from the grid and run
as an island at a stated voltage and frequency, up to a maximum
island load and with a minimum generation floor. Zones are planned,
declared islandable once they can actually carry their tier-1 load
with an available black-start unit on site, islanded during an
event, resynchronised to grid-connected, and finally retired —
never retired while islanded.

Critical loads are the demand inside a zone, tiered by how badly
they must survive: tier 1 is life-safety and process-critical load
that is never shed and never suspended, tier 2 is important load
shed after tier 3, tier 3 is deferrable load shed first. Each load
carries a unique shed priority inside its zone, and the active
demand of a zone may never exceed its maximum island load: adding
or reactivating a load that would breach the ceiling is refused,
never clamped.
"""

from __future__ import annotations

from solvara import entity, sites, validate
from solvara.errors import ConflictError, ValidationError
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.units import format_kw, format_milliunits, ratio_bp, require_positive

ZONE_KINDS = ("microgrid", "campus", "industrial", "community", "other")
ZONE_STATUSES = ("planned", "islandable", "islanded", "grid_connected", "retired")
LOAD_STATUSES = ("active", "suspended", "retired")
LOAD_TIERS = (1, 2, 3)

ZONE_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "planned": ("islandable", "retired"),
    "islandable": ("islanded", "grid_connected", "retired"),
    "islanded": ("grid_connected",),
    "grid_connected": ("islandable", "islanded", "retired"),
    "retired": (),
}
LOAD_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "active": ("suspended", "retired"),
    "suspended": ("active", "retired"),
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


def tier_demand_w(store: Store, zone_id: object, tier: int) -> int:
    """Active demand of one tier inside a zone, in watts."""
    row = entity.require_written(
        store.fetch_one(
            "SELECT COALESCE(SUM(demand_w), 0) AS demand_w"
            " FROM critical_loads WHERE zone_id = ? AND tier = ?"
            " AND status = 'active'",
            (zone_id, tier),
        )
    )
    return int(row["demand_w"])


def active_demand_w(store: Store, zone_id: object) -> int:
    row = entity.require_written(
        store.fetch_one(
            "SELECT COALESCE(SUM(demand_w), 0) AS demand_w"
            " FROM critical_loads WHERE zone_id = ? AND status = 'active'",
            (zone_id,),
        )
    )
    return int(row["demand_w"])


def available_cranking_w(store: Store, site_id: object) -> int:
    """Total cranking power of available units at a site."""
    row = entity.require_written(
        store.fetch_one(
            "SELECT COALESCE(SUM(cranking_power_w), 0) AS power_w"
            " FROM blackstart_units WHERE site_id = ?"
            " AND status = 'available'",
            (site_id,),
        )
    )
    return int(row["power_w"])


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


_LOAD_SELECT = (
    "SELECT critical_loads.*, island_zones.code AS zone_code,"
    " island_zones.max_island_load_w AS zone_max_load_w,"
    " sites.code AS site_code FROM critical_loads"
    " JOIN island_zones ON island_zones.id = critical_loads.zone_id"
    " JOIN sites ON sites.id = island_zones.site_id"
)
_LOAD_SPEC: entity.Spec = (
    "code",
    ("zone", "zone_code"),
    ("site", "site_code"),
    "tier",
    "load_name",
    "demand_w",
    entity.kw_field("demand_kw", "demand_w"),
    "shed_priority",
    "status",
    "created_by",
    *entity.SPEC_TAIL,
)
load_row = entity.row_lookup(_LOAD_SELECT, "critical_loads", "critical load")


def present_load(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _LOAD_SPEC)
    ceiling = int(row["zone_max_load_w"])
    presented["share_of_zone_bp"] = ratio_bp(int(row["demand_w"]), ceiling)
    presented["sheddable"] = int(row["tier"]) > 1
    presented["zone_active_demand_w"] = active_demand_w(store, row["zone_id"])
    return presented


get_load = entity.derived_presenter(load_row, present_load)

list_loads = entity.presenting_lister(
    "list_loads",
    _LOAD_SELECT,
    _LOAD_SPEC,
    "critical_loads.zone_id, critical_loads.shed_priority",
    (
        ("zone_code", "island_zones.code", validate.optional_code),
        ("site_code", "sites.code", validate.optional_code),
        ("status", "critical_loads.status", validate.choice_filter(LOAD_STATUSES, "status")),
    ),
    get_load,
)


def _require_headroom(store: Store, zone: Row, demand_w: int, code: str) -> None:
    active = active_demand_w(store, zone["id"])
    ceiling = int(zone["max_island_load_w"])
    if active + demand_w > ceiling:
        raise ConflictError(
            f"critical load {code} would take zone {zone['code']} to"
            f" {format_kw(active + demand_w)} kW of active demand,"
            f" above its {format_kw(ceiling)} kW maximum island load",
            code="zone_overloaded",
        )


def add_load(
    store: Store,
    actor: str,
    *,
    code: str,
    zone_code: str,
    tier: int,
    load_name: str,
    demand_w: int,
    shed_priority: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    load_name = validate.require_name(load_name, "load_name", max_len=120)
    if tier not in LOAD_TIERS:
        raise ValidationError("tier must be 1, 2 or 3", code="bad_tier")
    require_positive(demand_w, "demand")
    if not 1 <= shed_priority <= 999:
        raise ValidationError("shed_priority must be 1..999", code="shed_priority_out_of_range")
    if tier == 1 and shed_priority < 900:
        raise ValidationError(
            "tier-1 load is shed last; its shed_priority must be 900..999",
            code="tier1_priority",
        )
    if tier == 3 and shed_priority > 499:
        raise ValidationError(
            "tier-3 load is shed first; its shed_priority must be 1..499",
            code="tier3_priority",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        zone = require_live_zone(store, zone_code)
        if zone["status"] == "islanded":
            raise ConflictError(
                f"island zone {zone_code} is islanded; its load register"
                " is frozen until resynchronisation",
                code="zone_islanded",
            )
        clash = store.fetch_one(
            "SELECT code FROM critical_loads WHERE zone_id = ?" " AND shed_priority = ?",
            (zone["id"], shed_priority),
        )
        if clash is not None:
            raise ConflictError(
                f"shed priority {shed_priority} in zone {zone_code} is"
                f" already held by {clash['code']}",
                code="duplicate_shed_priority",
            )
        _require_headroom(store, zone, demand_w, code)
        return entity.create_row(
            store,
            actor,
            table="critical_loads",
            label="critical load",
            values={
                "code": code,
                "zone_id": zone["id"],
                "tier": tier,
                "load_name": load_name,
                "demand_w": demand_w,
                "shed_priority": shed_priority,
                "status": "active",
                "created_by": actor,
                "note": note,
            },
            audit_action="critload.add",
            entity="critical_load",
            detail=(
                f"tier {tier} {format_kw(demand_w)} kW" f" priority {shed_priority} in {zone_code}"
            ),
            present_row=lambda s, c: get_load(s, c),
        )


def set_load_status(store: Store, actor: str, code: str, status: str) -> Payload:
    target = validate.require_choice(status, LOAD_STATUSES, "status")

    def guard(row: Row) -> None:
        if target == "suspended" and int(row["tier"]) == 1:
            raise ConflictError(
                f"tier-1 critical load {code} cannot be suspended",
                code="tier1_suspend",
            )
        if target == "active":
            zone = zone_row(store, str(row["zone_code"]))
            if zone["status"] == "retired":
                raise ConflictError(
                    f"island zone {row['zone_code']} is retired",
                    code="zone_retired",
                )
            _require_headroom(store, zone, int(row["demand_w"]), code)

    return entity.lifecycle_status(
        store,
        actor,
        table="critical_loads",
        label="critical load",
        lookup=load_row,
        code=code,
        target=target,
        transitions=LOAD_TRANSITIONS,
        audit_action="critload.status",
        entity="critical_load",
        present_row=lambda s, c, _row: get_load(s, c),
        guard=guard,
    )
