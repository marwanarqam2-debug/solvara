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

from __future__ import annotations

from solvara import entity, errors, sites, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import optional_day
from solvara.units import (
    ceil_div,
    half_up_div,
    ratio_bp,
    require_bp,
    require_non_negative,
    require_positive,
)

GEOLOGIES = ("granite", "basalt", "salt", "limestone", "sandstone", "shale")
CAVERN_STATUSES = ("draft", "active", "suspended", "retired")
CAVERN_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("active", "suspended", "retired"),
    "active": ("suspended", "retired"),
    "suspended": ("active", "retired"),
    "retired": (),
}
# Signed inventory effect of each movement kind on the cavern.
MOVEMENT_SIGNS = {"pump": -1, "generate": 1, "makeup": 1, "drain": -1}

_SELECT = (
    "SELECT phc_caverns.*, sites.code AS site_code FROM phc_caverns"
    " JOIN sites ON sites.id = phc_caverns.site_id"
)
_SPEC: entity.Spec = (
    "code",
    ("site", "site_code"),
    "name",
    "geology",
    "head_milli_m",
    entity.milli_field("head_m", "head_milli_m"),
    "usable_volume_m3",
    "dead_volume_m3",
    "initial_volume_m3",
    "min_level_bp",
    entity.bp_field("min_level_percent", "min_level_bp"),
    "max_level_bp",
    entity.bp_field("max_level_percent", "max_level_bp"),
    "max_flow_milli_m3s",
    entity.milli_field("max_flow_m3s", "max_flow_milli_m3s"),
    "depth_milli_m",
    entity.milli_field("depth_m", "depth_milli_m"),
    "seepage_limit_milli_m3_day",
    entity.milli_field("seepage_limit_m3_day", "seepage_limit_milli_m3_day"),
    "status",
    "commissioned_on",
    "created_by",
    *entity.SPEC_TAIL,
)
cavern_row = entity.row_lookup(
    _SELECT, "phc_caverns", "pumped hydro cavern", "phc_cavern_not_found"
)


def potential_wh(volume_m3: int, head_milli_m: int) -> int:
    """Gravitational potential of a volume under a head, in Wh.

    Water at 1000 kg/m3: Wh = 1000 * 9.81 * V * H / 3600, with H
    in metres; the milli-metre head folds into the constant.
    """
    return half_up_div(volume_m3 * head_milli_m * 2725, 1_000_000)


def level_bounds(row: Row) -> tuple[int, int]:
    """Operating inventory band in m3: floor/ceiling never widen it."""
    usable = int(row["usable_volume_m3"])
    low = ceil_div(usable * int(row["min_level_bp"]), 10_000)
    high = usable * int(row["max_level_bp"]) // 10_000
    return low, high


def current_volume_m3(store: Store, row: Row) -> int:
    """Initial inventory moved only by confirmed movements."""
    totals = entity.require_written(
        store.fetch_one(
            "SELECT COALESCE(SUM(CASE WHEN phc_movements.kind IN"
            " ('generate','makeup') THEN phc_movements.volume_m3"
            " ELSE -phc_movements.volume_m3 END), 0) AS signed_m3"
            " FROM phc_movements"
            " JOIN phc_units ON phc_units.id = phc_movements.unit_id"
            " WHERE phc_units.cavern_id = ?"
            " AND phc_movements.status = 'confirmed'",
            (row["id"],),
        )
    )
    return int(row["initial_volume_m3"]) + int(totals["signed_m3"])


def present_cavern(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    usable = int(row["usable_volume_m3"])
    low, high = level_bounds(row)
    current = current_volume_m3(store, row)
    counts = entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COUNT(*) FROM phc_units WHERE cavern_id = ?"
            "   AND status <> 'retired') AS units,"
            " (SELECT COUNT(*) FROM phc_units WHERE cavern_id = ?"
            "   AND status = 'active') AS active_units,"
            " (SELECT COALESCE(SUM(max_flow_milli_m3s), 0)"
            "   FROM phc_units WHERE cavern_id = ?"
            "   AND status = 'active') AS active_flow_milli_m3s,"
            " (SELECT COUNT(*) FROM phc_movements"
            "   JOIN phc_units ON phc_units.id = phc_movements.unit_id"
            "   WHERE phc_units.cavern_id = ?"
            "   AND phc_movements.status = 'planned') AS planned_movements,"
            " (SELECT COUNT(*) FROM phc_inspections"
            "   WHERE cavern_id = ? AND status = 'recorded')"
            "   AS unverified_inspections",
            (row["id"],) * 5,
        )
    )
    presented.update(
        entity.int_totals(
            counts,
            "units",
            "active_units",
            "active_flow_milli_m3s",
            "planned_movements",
            "unverified_inspections",
        )
    )
    presented["total_volume_m3"] = usable + int(row["dead_volume_m3"])
    presented["operating_volume_m3"] = high - low
    presented["min_volume_m3"] = low
    presented["max_volume_m3"] = high
    presented["current_volume_m3"] = current
    presented["fill_bp"] = ratio_bp(current, usable)
    presented["within_band"] = low <= current <= high
    presented["headroom_m3"] = high - current
    presented["available_m3"] = current - low
    presented["potential_wh"] = potential_wh(current, int(row["head_milli_m"]))
    presented["operating_potential_wh"] = potential_wh(high - low, int(row["head_milli_m"]))
    presented["hydrostatic_kpa"] = half_up_div(int(row["depth_milli_m"]) * 981, 100_000)
    presented["fill_milli_hours"] = half_up_div(
        usable * 1_000_000, int(row["max_flow_milli_m3s"]) * 3600
    )
    return presented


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
            for sql, label, error_code in blockers:
                found = store.fetch_one(sql, (row["id"],))
                if found is not None:
                    raise errors.ConflictError(
                        f"pumped hydro cavern {code} still has {label} {found['code']}",
                        code=error_code,
                    )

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
