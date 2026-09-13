"""Pumped-hydro caverns: the underground water inventory itself.

A cavern fixes what every unit, movement and inspection is judged
against: geology, gross head, usable volume above dead storage,
the operating level band inside that usable volume, maximum flow,
depth and a daily seepage limit. The initial inventory must start
inside the band; from then on current inventory is derived, never
stored -- initial volume plus the signed volume of confirmed
movements (generate and makeup fill the cavern, pump and drain
empty it towards the upper reservoir or out of the system).
Potential energy derives from volume and head at water density,
so a cavern's stored energy can never be typed into existence.
Activation needs a commissioned date, and retirement is refused
while a unit is active, a movement is still planned or an
inspection is unverified.
"""

from __future__ import annotations  # noqa: I001

from solvara import entity, errors, sites, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import optional_day
from solvara.units import (
    require_bp,
    require_non_negative,
    require_positive,
)

from solvara.phc_caverns_records import (
    GEOLOGIES as GEOLOGIES,
    CAVERN_STATUSES as CAVERN_STATUSES,
    CAVERN_TRANSITIONS as CAVERN_TRANSITIONS,
    MOVEMENT_SIGNS as MOVEMENT_SIGNS,
    _SELECT as _SELECT,
    _SPEC as _SPEC,
    cavern_row as cavern_row,
    potential_wh as potential_wh,
    level_bounds as level_bounds,
    current_volume_m3 as current_volume_m3,
    present_cavern as present_cavern,
)


get_cavern = entity.derived_presenter(cavern_row, present_cavern)
list_caverns = entity.presenting_lister(
    "list_caverns",
    _SELECT,
    _SPEC,
    "phc_caverns.code",
    (
        ("site_code", "sites.code", validate.optional_code),
        ("status", "phc_caverns.status", validate.choice_filter(CAVERN_STATUSES, "status")),
        ("geology", "phc_caverns.geology", validate.choice_filter(GEOLOGIES, "geology")),
    ),
    get_cavern,
)


def require_live_cavern(store: Store, code: str) -> Row:
    """Cavern row for a child record; retired caverns take none."""
    row = cavern_row(store, code)
    if row["status"] == "retired":
        raise errors.ConflictError(
            f"pumped hydro cavern {code} is retired", code="phc_cavern_retired"
        )
    return row


def require_active_cavern(store: Store, code: str) -> Row:
    row = cavern_row(store, code)
    if row["status"] != "active":
        raise errors.ConflictError(
            f"pumped hydro cavern {code} is {row['status']}, not active",
            code="phc_cavern_not_active",
        )
    return row


def add_cavern(
    store: Store,
    actor: str,
    *,
    code: str,
    site_code: str,
    name: str,
    geology: str,
    head_milli_m: int,
    usable_volume_m3: int,
    dead_volume_m3: int,
    initial_volume_m3: int,
    min_level_bp: int,
    max_level_bp: int,
    max_flow_milli_m3s: int,
    depth_milli_m: int,
    seepage_limit_milli_m3_day: int,
    commissioned_on: str | None = None,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    name = validate.require_name(name)
    geology = validate.require_choice(geology, GEOLOGIES, "geology")
    require_positive(head_milli_m, "head")
    require_positive(usable_volume_m3, "usable_volume")
    require_non_negative(dead_volume_m3, "dead_volume")
    require_non_negative(initial_volume_m3, "initial_volume")
    require_bp(min_level_bp, "min_level")
    require_bp(max_level_bp, "max_level", positive=True)
    require_positive(max_flow_milli_m3s, "max_flow")
    require_positive(depth_milli_m, "depth")
    require_positive(seepage_limit_milli_m3_day, "seepage_limit")
    if min_level_bp >= max_level_bp:
        raise errors.ValidationError(
            "min_level must sit below max_level", code="phc_level_band_inverted"
        )
    if dead_volume_m3 > usable_volume_m3:
        raise errors.ValidationError(
            "dead volume exceeds usable volume", code="phc_dead_above_usable"
        )
    if not (
        usable_volume_m3 * min_level_bp
        <= initial_volume_m3 * 10_000
        <= usable_volume_m3 * max_level_bp
    ):
        raise errors.ValidationError(
            "initial volume starts outside the operating level band",
            code="phc_initial_outside_band",
        )
    if seepage_limit_milli_m3_day > usable_volume_m3 * 10:
        raise errors.ValidationError(
            "seepage limit exceeds one percent of usable volume per day",
            code="phc_seepage_limit_too_wide",
        )
    if usable_volume_m3 * 1000 < max_flow_milli_m3s * 3600:
        raise errors.ValidationError(
            "maximum flow would fill the usable volume in under an hour",
            code="phc_flow_too_wide_for_volume",
        )
    commissioned = optional_day(commissioned_on, "commissioned_on")
    note = validate.optional_text(note, "note")
    with store.transaction():
        site = sites.require_open_site(store, site_code)
        return entity.create_row(
            store,
            actor,
            table="phc_caverns",
            label="pumped hydro cavern",
            values={
                "code": code,
                "site_id": site["id"],
                "name": name,
                "geology": geology,
                "head_milli_m": head_milli_m,
                "usable_volume_m3": usable_volume_m3,
                "dead_volume_m3": dead_volume_m3,
                "initial_volume_m3": initial_volume_m3,
                "min_level_bp": min_level_bp,
                "max_level_bp": max_level_bp,
                "max_flow_milli_m3s": max_flow_milli_m3s,
                "depth_milli_m": depth_milli_m,
                "seepage_limit_milli_m3_day": seepage_limit_milli_m3_day,
                "status": "draft",
                "commissioned_on": commissioned,
                "created_by": actor,
                "note": note,
            },
            audit_action="phccavern.add",
            entity="phc_cavern",
            detail=f"{geology} head {head_milli_m}mm usable {usable_volume_m3}m3",
            present_row=lambda s, c: get_cavern(s, c),
        )


def set_cavern_status(store: Store, actor: str, code: str, status: str) -> Payload:
    target = validate.require_choice(status, CAVERN_STATUSES, "status")

    def guard(row: Row) -> None:
        if target == "active" and row["commissioned_on"] is None:
            raise errors.ConflictError(
                f"pumped hydro cavern {code} has no commissioned_on date",
                code="phc_cavern_not_commissioned",
            )
        if target == "retired":
            blockers = (
                (
                    "SELECT code FROM phc_units WHERE cavern_id = ?"
                    " AND status = 'active' ORDER BY code LIMIT 1",
                    "active unit",
                    "phc_cavern_units_active",
                ),
                (
                    "SELECT phc_movements.code FROM phc_movements"
                    " JOIN phc_units ON phc_units.id = phc_movements.unit_id"
                    " WHERE phc_units.cavern_id = ?"
                    " AND phc_movements.status = 'planned'"
                    " ORDER BY phc_movements.code LIMIT 1",
                    "planned movement",
                    "phc_cavern_movements_planned",
                ),
                (
                    "SELECT code FROM phc_inspections WHERE cavern_id = ?"
                    " AND status = 'recorded' ORDER BY code LIMIT 1",
                    "unverified inspection",
                    "phc_cavern_inspections_unverified",
                ),
            )
            entity.require_no_blockers(store, row, "pumped hydro cavern", blockers)

    entity.lifecycle_status(
        store,
        actor,
        table="phc_caverns",
        label="pumped hydro cavern",
        lookup=cavern_row,
        code=code,
        target=target,
        transitions=CAVERN_TRANSITIONS,
        audit_action="phccavern.status",
        entity="phc_cavern",
        spec=_SPEC,
        guard=guard,
    )
    return get_cavern(store, code)
