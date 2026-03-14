"""Rock placements: the remediation campaign that refills the pit.

A placement is one planned campaign of rock dumped over one
foundation's scour protection: the vessel, the median stone
size, the tonnage, the footprint it must cover, the layer
thickness it must leave and the tidal current the stone must
withstand without rolling away. The figures must agree with
each other before a vessel sails: mass over footprint and
thickness implies a placed density inside what dumped rock
achieves, the layer is at least two stones thick or it is a
veneer the next tide strips, and the stone is large enough
for the current it sits in. One placement under way per
foundation at a time, so two vessels never claim the same
pit. Closure (completed or aborted) is second-person and
dated no earlier than the scheduled day; a planned campaign
may be voided, one under way may not simply vanish. Placed
density, mass per area and stone stability margin are
derived, never typed.
"""

from __future__ import annotations

from solvara import entity, errors, validate
from solvara import ofs_foundations as foundations
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day
from solvara.units import ratio_bp

PLACEMENT_STATUSES = ("planned", "placing", "completed", "aborted", "void")
PLACEMENT_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "planned": ("placing", "void"),
    "placing": ("completed", "aborted"),
    "completed": (),
    "aborted": (),
    "void": (),
}
# Placed rock density band, kg per m3: loose-dumped graded rock
# bulks well below solid stone and never floats.
MIN_DENSITY_KG_M3 = 900
MAX_DENSITY_KG_M3 = 2_200
# A protection layer thinner than two median stones is a veneer.
MIN_LAYER_STONES = 2

_SELECT = (
    "SELECT ofs_rock_placements.*, ofs_foundations.code"
    "   AS foundation_code,"
    " sites.code AS site_code"
    " FROM ofs_rock_placements"
    " JOIN ofs_foundations"
    "   ON ofs_foundations.id = ofs_rock_placements.foundation_id"
    " JOIN sites ON sites.id = ofs_foundations.site_id"
)
_SPEC: entity.Spec = (
    "code",
    ("foundation", "foundation_code"),
    ("site", "site_code"),
    "status",
    "scheduled_on",
    "vessel_ref",
    "d50_milli_m",
    entity.milli_field("d50_m", "d50_milli_m"),
    "mass_kg",
    "area_milli_m2",
    "layer_milli_m",
    entity.milli_field("layer_m", "layer_milli_m"),
    "current_milli_m_s",
    "created_by",
    "closed_by",
    "closed_on",
    *entity.SPEC_TAIL,
)
placement_row = entity.row_lookup(
    _SELECT, "ofs_rock_placements", "rock placement", "ofs_placement_not_found"
)


def placed_density_kg_m3(mass_kg: int, area_milli_m2: int, layer_milli_m: int) -> int:
    """Implied placed density: mass over footprint times thickness."""
    volume_milli_m3 = area_milli_m2 * layer_milli_m // 1_000
    return mass_kg * 1_000 // volume_milli_m3


def mass_per_area_milli_kg_m2(mass_kg: int, area_milli_m2: int) -> int:
    """Rock mass per covered area, milli-kg per m2."""
    return mass_kg * 1_000_000 // area_milli_m2


def layer_stones_bp(layer_milli_m: int, d50_milli_m: int) -> int | None:
    """Layer thickness in median stones, basis points of one stone."""
    return ratio_bp(layer_milli_m, d50_milli_m)


def required_d50_milli_m(current_milli_m_s: int) -> int:
    """Smallest stable median stone for a tidal current.

    Rule of the register: 50 mm of stone per 0.5 m/s of current
    above slack water, rounded up to whole 10 mm steps, with a
    50 mm floor for filter rock in still water.
    """
    steps = (current_milli_m_s + 499) // 500
    return max(50, steps * 50)


def stability_margin_bp(d50_milli_m: int, current_milli_m_s: int) -> int | None:
    """Stone size as a share of the size the current demands, bp."""
    return ratio_bp(d50_milli_m, required_d50_milli_m(current_milli_m_s))


def density_grade(density_kg_m3: int) -> str:
    """Placed-density band for a completed layer."""
    if density_kg_m3 < MIN_DENSITY_KG_M3:
        return "sparse"
    if density_kg_m3 <= 1_600:
        return "placed"
    if density_kg_m3 <= MAX_DENSITY_KG_M3:
        return "dense"
    return "impossible"


def present_placement(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    density = placed_density_kg_m3(
        int(row["mass_kg"]), int(row["area_milli_m2"]), int(row["layer_milli_m"])
    )
    presented["placed_density_kg_m3"] = density
    presented["density_grade"] = density_grade(density)
    presented["mass_per_area_milli_kg_m2"] = mass_per_area_milli_kg_m2(
        int(row["mass_kg"]), int(row["area_milli_m2"])
    )
    presented["layer_stones_bp"] = layer_stones_bp(
        int(row["layer_milli_m"]), int(row["d50_milli_m"])
    )
    presented["required_d50_milli_m"] = required_d50_milli_m(
        int(row["current_milli_m_s"])
    )
    presented["stability_margin_bp"] = stability_margin_bp(
        int(row["d50_milli_m"]), int(row["current_milli_m_s"])
    )
    return presented


get_placement = entity.derived_presenter(placement_row, present_placement)
list_placements = entity.presenting_lister(
    "list_placements",
    _SELECT,
    _SPEC,
    "ofs_rock_placements.scheduled_on, ofs_rock_placements.code",
    (
        ("foundation_code", "ofs_foundations.code", validate.optional_code),
        ("site_code", "sites.code", validate.optional_code),
        (
            "status",
            "ofs_rock_placements.status",
            validate.choice_filter(PLACEMENT_STATUSES, "status"),
        ),
        ("vessel_ref", "ofs_rock_placements.vessel_ref", validate.optional_code),
    ),
    get_placement,
)


def _require_range(label: str, value: int, low: int, high: int) -> None:
    if not low <= value <= high:
        raise errors.ValidationError(
            f"{label} must be between {low} and {high}",
            code=f"ofs_{label}_out_of_range",
        )


def add_placement(
    store: Store,
    actor: str,
    *,
    code: str,
    foundation_code: str,
    scheduled_on: str,
    vessel_ref: str,
    d50_milli_m: int,
    mass_kg: int,
    area_milli_m2: int,
    layer_milli_m: int,
    current_milli_m_s: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    vessel_ref = validate.require_code(vessel_ref, "vessel_ref")
    scheduled = parse_day(scheduled_on, "scheduled_on").isoformat()
    _require_range("d50_milli_m", d50_milli_m, 50, 1_000)
    _require_range("mass_kg", mass_kg, 1_000, 20_000_000)
    _require_range("area_milli_m2", area_milli_m2, 10_000, 20_000_000)
    _require_range("layer_milli_m", layer_milli_m, 100, 3_000)
    _require_range("current_milli_m_s", current_milli_m_s, 0, 4_000)
    density = placed_density_kg_m3(mass_kg, area_milli_m2, layer_milli_m)
    if not MIN_DENSITY_KG_M3 <= density <= MAX_DENSITY_KG_M3:
        raise errors.ValidationError(
            f"implied placed density {density} kg/m3 is outside"
            f" the dumped-rock band {MIN_DENSITY_KG_M3}"
            f"-{MAX_DENSITY_KG_M3}; mass, area and layer disagree",
            code="ofs_placement_density",
        )
    if layer_milli_m < d50_milli_m * MIN_LAYER_STONES:
        raise errors.ValidationError(
            "layer_milli_m must be at least two median stones thick"
            f" ({d50_milli_m * MIN_LAYER_STONES} milli-m for this d50)",
            code="ofs_placement_layer_thin",
        )
    required = required_d50_milli_m(current_milli_m_s)
    if d50_milli_m < required:
        raise errors.ValidationError(
            f"d50_milli_m {d50_milli_m} rolls in a"
            f" {current_milli_m_s} milli-m/s current;"
            f" at least {required} is required",
            code="ofs_placement_stone_unstable",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        foundation = foundations.require_active_foundation(store, foundation_code)
        if scheduled < str(foundation["installed_on"]):
            raise errors.ValidationError(
                f"scheduled_on {scheduled} precedes the foundation's"
                f" installed_on {foundation['installed_on']}",
                code="ofs_placement_before_installed",
            )
        return entity.create_row(
            store,
            actor,
            table="ofs_rock_placements",
            label="rock placement",
            values={
                "code": code,
                "foundation_id": foundation["id"],
                "status": "planned",
                "scheduled_on": scheduled,
                "vessel_ref": vessel_ref,
                "d50_milli_m": d50_milli_m,
                "mass_kg": mass_kg,
                "area_milli_m2": area_milli_m2,
                "layer_milli_m": layer_milli_m,
                "current_milli_m_s": current_milli_m_s,
                "created_by": actor,
                "closed_by": None,
                "closed_on": None,
                "note": note,
            },
            audit_action="ofsrock.add",
            entity="ofs_rock_placement",
            detail=f"{foundation_code} {vessel_ref} {scheduled}",
            present_row=lambda s, c: get_placement(s, c),
        )


def set_placement_status(
    store: Store, actor: str, code: str, status: str, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, PLACEMENT_STATUSES, "status")
    day = day_or_today(on, "on")
    with store.transaction():
        row = placement_row(store, code)
        entity.check_transition(
            "rock placement",
            code,
            str(row["status"]),
            target,
            PLACEMENT_TRANSITIONS,
        )
        extra: dict[str, object] = {}
        if target == "placing":
            if day < str(row["scheduled_on"]):
                raise errors.ValidationError(
                    f"placing on {day} precedes scheduled_on"
                    f" {row['scheduled_on']}",
                    code="ofs_placement_before_scheduled",
                )
            foundation = foundations.foundation_row(
                store, str(row["foundation_code"])
            )
            if foundation["status"] != "active":
                raise errors.ConflictError(
                    f"foundation {row['foundation_code']} is"
                    f" {foundation['status']}; placing needs an"
                    " active foundation",
                    code="ofs_foundation_not_active",
                )
            placing = store.fetch_one(
                "SELECT code FROM ofs_rock_placements"
                " WHERE foundation_id = ? AND status = 'placing'"
                " AND code <> ?",
                (row["foundation_id"], code),
            )
            if placing is not None:
                raise errors.ConflictError(
                    f"foundation {row['foundation_code']} already has"
                    f" placement {placing['code']} under way; one"
                    " vessel works a pit at a time",
                    code="ofs_placement_already_placing",
                )
        if target in ("completed", "aborted"):
            entity.second_person(
                row,
                "created_by",
                actor,
                "rock placement",
                code,
                "planned",
                "close it",
            )
            if day < str(row["scheduled_on"]):
                raise errors.ValidationError(
                    f"closed_on {day} precedes scheduled_on"
                    f" {row['scheduled_on']}",
                    code="ofs_placement_closed_before_scheduled",
                )
            extra = {"closed_by": actor, "closed_on": day}
        entity.apply_status_change(
            store,
            actor,
            table="ofs_rock_placements",
            label="rock placement",
            row=row,
            target=target,
            transitions=PLACEMENT_TRANSITIONS,
            audit_action="ofsrock.status",
            entity="ofs_rock_placement",
            extra=extra,
        )
        return get_placement(store, code)
