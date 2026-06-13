"""Islanding events with load-shed accounting.

An event is one separation of a zone from the grid: it starts when
the zone islands (planned, drilled, or because the grid failed) and
ends at resynchronisation or failure. Starting an event islands the
zone in the same transaction; closing it returns the zone to
grid-connected. A zone carries at most one open event.

The accounting is exact and ordered. Load is shed tier 3 first,
then tier 2; tier 1 is never shed. The shed watts must therefore
fit inside the tiers declared shed, must exceed the tier below when
a higher tier is claimed, and must at least cover any peak load
above the zone ceiling. Served and unserved energy close the event:
their ratio is the island's served share, reported in basis points
and never stored.
"""

from __future__ import annotations

from solvara import entity, islanding, validate
from solvara.entity_lifecycle import update_row
from solvara.errors import ConflictError, ValidationError
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import format_instant, now_utc, parse_instant
from solvara.units import format_kw, format_kwh, ratio_bp, require_non_negative

EVENT_CAUSES = ("grid_fault", "planned", "drill", "storm", "other")
EVENT_STATUSES = ("islanded", "resynchronised", "failed")
EVENT_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "islanded": ("resynchronised", "failed"),
    "resynchronised": (),
    "failed": (),
}

_EVENT_SELECT = (
    "SELECT islanding_events.*, island_zones.code AS zone_code,"
    " island_zones.max_island_load_w AS zone_max_load_w,"
    " sites.code AS site_code FROM islanding_events"
    " JOIN island_zones ON island_zones.id = islanding_events.zone_id"
    " JOIN sites ON sites.id = island_zones.site_id"
)
_EVENT_SPEC: entity.Spec = (
    "code",
    ("zone", "zone_code"),
    ("site", "site_code"),
    "cause",
    "started_at",
    "ended_at",
    "peak_load_w",
    entity.kw_field("peak_load_kw", "peak_load_w"),
    "served_energy_wh",
    entity.kwh_field("served_kwh", "served_energy_wh"),
    "unserved_energy_wh",
    entity.kwh_field("unserved_kwh", "unserved_energy_wh"),
    "load_shed_w",
    entity.kw_field("load_shed_kw", "load_shed_w"),
    "tiers_shed",
    "status",
    "created_by",
    "closed_by",
    *entity.SPEC_TAIL,
)
event_row = entity.row_lookup(_EVENT_SELECT, "islanding_events", "islanding event")


def present_event(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _EVENT_SPEC)
    served = int(row["served_energy_wh"])
    unserved = int(row["unserved_energy_wh"])
    presented["zone_max_load_w"] = int(row["zone_max_load_w"])
    presented["served_share_bp"] = ratio_bp(served, served + unserved)
    presented["shed_share_of_peak_bp"] = ratio_bp(int(row["load_shed_w"]), int(row["peak_load_w"]))
    presented["tier1_demand_w"] = islanding.tier_demand_w(store, row["zone_id"], 1)
    presented["open"] = row["status"] == "islanded"
    if row["ended_at"]:
        elapsed = parse_instant(str(row["ended_at"])) - parse_instant(str(row["started_at"]))
        presented["duration_seconds"] = int(elapsed.total_seconds())
    else:
        presented["duration_seconds"] = None
    return presented


get_event = entity.derived_presenter(event_row, present_event)

list_events = entity.presenting_lister(
    "list_events",
    _EVENT_SELECT,
    _EVENT_SPEC,
    "islanding_events.started_at, islanding_events.code",
    (
        ("zone_code", "island_zones.code", validate.optional_code),
        ("site_code", "sites.code", validate.optional_code),
        (
            "status",
            "islanding_events.status",
            validate.choice_filter(EVENT_STATUSES, "status"),
        ),
        (
            "cause",
            "islanding_events.cause",
            validate.choice_filter(EVENT_CAUSES, "cause"),
        ),
    ),
    get_event,
)


def _require_shed_accounting(
    store: Store,
    zone: Row,
    *,
    peak_load_w: int,
    load_shed_w: int,
    tiers_shed: int,
) -> None:
    """Shed watts must match the tier order and cover any overload."""
    tier2 = islanding.tier_demand_w(store, zone["id"], 2)
    tier3 = islanding.tier_demand_w(store, zone["id"], 3)
    if tiers_shed not in (0, 2, 3):
        raise ValidationError(
            "tiers_shed must be 0, 2 or 3; tier 1 is never shed",
            code="tier1_shed",
        )
    if (load_shed_w == 0) != (tiers_shed == 0):
        raise ValidationError(
            "load_shed and tiers_shed must agree: shed watts need a"
            " tier, and a shed tier needs watts",
            code="shed_accounting_mismatch",
        )
    if tiers_shed == 3 and load_shed_w > tier3:
        raise ConflictError(
            f"shedding {format_kw(load_shed_w)} kW exceeds the"
            f" {format_kw(tier3)} kW tier-3 demand of zone {zone['code']};"
            " tier 2 must be shed as well",
            code="shed_above_tier3",
        )
    if tiers_shed == 2:
        if load_shed_w > tier2 + tier3:
            raise ConflictError(
                f"shedding {format_kw(load_shed_w)} kW exceeds the"
                f" {format_kw(tier2 + tier3)} kW sheddable demand of"
                f" zone {zone['code']}; tier 1 is never shed",
                code="shed_above_sheddable",
            )
        if load_shed_w <= tier3:
            raise ConflictError(
                f"shedding {format_kw(load_shed_w)} kW fits inside the"
                f" {format_kw(tier3)} kW tier-3 demand of zone"
                f" {zone['code']}; tier 2 was not reached",
                code="shed_tier_overstated",
            )
    ceiling = int(zone["max_island_load_w"])
    overload = peak_load_w - ceiling
    if overload > load_shed_w:
        raise ConflictError(
            f"peak load {format_kw(peak_load_w)} kW exceeds the"
            f" {format_kw(ceiling)} kW ceiling of zone {zone['code']}"
            f" by {format_kw(overload)} kW, but only"
            f" {format_kw(load_shed_w)} kW was shed",
            code="shed_below_overload",
        )


def add_event(
    store: Store,
    actor: str,
    *,
    code: str,
    zone_code: str,
    cause: str,
    started_at: str,
    peak_load_w: int,
    load_shed_w: int = 0,
    tiers_shed: int = 0,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    cause = validate.require_choice(cause, EVENT_CAUSES, "cause")
    started = format_instant(parse_instant(started_at, "started_at"))
    require_non_negative(peak_load_w, "peak_load")
    require_non_negative(load_shed_w, "load_shed")
    note = validate.optional_text(note, "note")
    with store.transaction():
        zone = islanding.require_live_zone(store, zone_code)
        if zone["status"] not in ("islandable", "grid_connected"):
            raise ConflictError(
                f"island zone {zone_code} is {zone['status']}; only an"
                " islandable or grid-connected zone can island",
                code="zone_not_islandable",
            )
        open_event = store.fetch_one(
            "SELECT code FROM islanding_events WHERE zone_id = ?"
            " AND status = 'islanded' ORDER BY code LIMIT 1",
            (zone["id"],),
        )
        if open_event is not None:
            raise ConflictError(
                f"island zone {zone_code} already has open event" f" {open_event['code']}",
                code="zone_already_islanded",
            )
        _require_shed_accounting(
            store,
            zone,
            peak_load_w=peak_load_w,
            load_shed_w=load_shed_w,
            tiers_shed=tiers_shed,
        )
        created = entity.create_row(
            store,
            actor,
            table="islanding_events",
            label="islanding event",
            values={
                "code": code,
                "zone_id": zone["id"],
                "cause": cause,
                "started_at": started,
                "peak_load_w": peak_load_w,
                "served_energy_wh": 0,
                "unserved_energy_wh": 0,
                "load_shed_w": load_shed_w,
                "tiers_shed": tiers_shed,
                "status": "islanded",
                "created_by": actor,
                "note": note,
            },
            audit_action="islandevent.add",
            entity="islanding_event",
            detail=(
                f"{cause} islanding of {zone_code} peak"
                f" {format_kw(peak_load_w)} kW shed"
                f" {format_kw(load_shed_w)} kW"
            ),
            present_row=lambda s, c: get_event(s, c),
        )
        update_row(store, "island_zones", zone["id"], {"status": "islanded"})
        store.audit(actor, "islandzone.status", "island_zone", zone_code, "->islanded")
        return created


def set_event_status(
    store: Store,
    actor: str,
    code: str,
    status: str,
    *,
    at: str | None = None,
    served_energy_wh: int = 0,
    unserved_energy_wh: int = 0,
    load_shed_w: int | None = None,
    tiers_shed: int | None = None,
) -> Payload:
    """islanded -> resynchronised/failed, closing the energy account."""
    target = validate.require_choice(status, EVENT_STATUSES, "status")
    ended = format_instant(parse_instant(at, "at")) if at else format_instant(now_utc())
    require_non_negative(served_energy_wh, "served_energy")
    require_non_negative(unserved_energy_wh, "unserved_energy")
    if load_shed_w is not None:
        require_non_negative(load_shed_w, "load_shed")
    with store.transaction():
        row = event_row(store, code)
        entity.check_transition(
            "islanding event", code, str(row["status"]), target, EVENT_TRANSITIONS
        )
        if ended <= str(row["started_at"]):
            raise ValidationError("event end must be after its start", code="bad_period")
        zone = islanding.zone_row(store, str(row["zone_code"]))
        shed_w = int(row["load_shed_w"]) if load_shed_w is None else load_shed_w
        shed_tiers = int(row["tiers_shed"]) if tiers_shed is None else tiers_shed
        _require_shed_accounting(
            store,
            zone,
            peak_load_w=int(row["peak_load_w"]),
            load_shed_w=shed_w,
            tiers_shed=shed_tiers,
        )
        if target == "resynchronised" and unserved_energy_wh > 0 and shed_w == 0:
            raise ConflictError(
                f"event {code} left {format_kwh(unserved_energy_wh)} kWh"
                " unserved without shedding load; the account does"
                " not balance",
                code="unserved_without_shed",
            )
        entity.apply_status_change(
            store,
            actor,
            table="islanding_events",
            label="islanding event",
            row=row,
            target=target,
            transitions=EVENT_TRANSITIONS,
            audit_action="islandevent.status",
            entity="islanding_event",
            extra={
                "ended_at": ended,
                "closed_by": actor,
                "served_energy_wh": served_energy_wh,
                "unserved_energy_wh": unserved_energy_wh,
                "load_shed_w": shed_w,
                "tiers_shed": shed_tiers,
            },
            audit_detail=(
                f"islanded->{target} served"
                f" {format_kwh(served_energy_wh)} kWh unserved"
                f" {format_kwh(unserved_energy_wh)} kWh"
            ),
        )
        update_row(store, "island_zones", zone["id"], {"status": "grid_connected"})
        store.audit(
            actor,
            "islandzone.status",
            "island_zone",
            str(row["zone_code"]),
            "islanded->grid_connected",
        )
        return get_event(store, code)
