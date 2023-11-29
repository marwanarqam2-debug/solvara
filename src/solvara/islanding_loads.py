"""Critical loads inside islandable zones.

Split from ``islanding`` (zones) at the load seam: loads are tiered
by how badly they must survive islanding — tier 1 is never shed and
never suspended, tier 3 is shed first — each carries a unique shed
priority inside its zone, and active demand may never exceed the
zone's maximum island load: adding or reactivating a load that
would breach the ceiling is refused, never clamped.
"""

from __future__ import annotations

from solvara import entity, islanding, validate
from solvara.errors import ConflictError, ValidationError
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.units import format_kw, ratio_bp, require_positive

LOAD_STATUSES = ("active", "suspended", "retired")
LOAD_TIERS = (1, 2, 3)
LOAD_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "active": ("suspended", "retired"),
    "suspended": ("active", "retired"),
    "retired": (),
}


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
    presented["zone_active_demand_w"] = islanding.active_demand_w(store, row["zone_id"])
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
    active = islanding.active_demand_w(store, zone["id"])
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
        zone = islanding.require_live_zone(store, zone_code)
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
            zone = islanding.zone_row(store, str(row["zone_code"]))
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
