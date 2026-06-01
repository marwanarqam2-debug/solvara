"""Source and sink loops: the circuits either side of a unit.

A loop is one unit's one live source or sink circuit: the
medium it carries, design flow, design supply and return
temperatures, pressure rating and pipe size. Delta-T, thermal
capacity and flow velocity are derived, never typed. The
medium agrees with the side -- brine and glycol are source
antifreeze circuits, steam is a sink delivery, water and oil
serve either -- and the supply temperature sits inside the
unit's own envelope for that side, so a loop cannot be
registered delivering hotter than the machine can make or
drawing colder than it can swallow. Sink capacity must cover
the unit's rated heat without being wildly oversized, source
capacity must cover the heat the evaporator has to extract,
and velocity is capped where erosion and pump energy start to
dominate. One live loop per side per unit; replacing a loop
retires the old one first. Approval and retirement are
second-person.
"""

from __future__ import annotations

from solvara import entity, errors, validate
from solvara import ihp_units as units
from solvara.ihp_units import require_range
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day
from solvara.units import half_up_div, ratio_bp

LOOP_KINDS = ("source", "sink")
MEDIA = ("water", "glycol", "brine", "steam", "oil")
LOOP_STATUSES = ("draft", "active", "retired")
LOOP_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("active", "retired"),
    "active": ("retired",),
    "retired": (),
}
# Volumetric heat capacity factor per medium, milli-kJ per
# litre per kelvin: water 4.186, glycol/brine mixes lower,
# thermal oil lower still, steam approximated as condensate.
MEDIUM_FACTOR = {
    "water": 4_186,
    "glycol": 3_800,
    "brine": 3_600,
    "steam": 4_186,
    "oil": 2_000,
}
MAX_VELOCITY_MILLI_M_S = 3_000
# Sink capacity as bp of rated heat: at least half, at most
# double. Source capacity covers extracted heat, roughly
# three quarters of delivered heat at a COP near four.
SINK_CAPACITY_BP = (5_000, 20_000)
SOURCE_CAPACITY_BP = (3_000, 20_000)

_SELECT = (
    "SELECT ihp_loops.*, ihp_units.code AS unit_code,"
    " ihp_units.rated_heat_kw AS rated_heat_kw,"
    " sites.code AS site_code"
    " FROM ihp_loops"
    " JOIN ihp_units ON ihp_units.id = ihp_loops.unit_id"
    " JOIN sites ON sites.id = ihp_units.site_id"
)
_SPEC: entity.Spec = (
    "code",
    ("unit", "unit_code"),
    ("site", "site_code"),
    "loop_kind",
    "medium",
    "status",
    "commissioned_on",
    "design_flow_milli_l_s",
    entity.milli_field("design_flow_l_s", "design_flow_milli_l_s"),
    "supply_temp_milli_c",
    entity.milli_field("supply_temp_c", "supply_temp_milli_c"),
    "return_temp_milli_c",
    entity.milli_field("return_temp_c", "return_temp_milli_c"),
    "max_pressure_milli_bar",
    "pipe_dn_mm",
    "created_by",
    "approved_by",
    "approved_on",
    "retired_by",
    "retired_on",
    *entity.SPEC_TAIL,
)
loop_row = entity.row_lookup(_SELECT, "ihp_loops", "heat-pump loop", "ihp_loop_not_found")


def delta_t_milli_c(supply_temp_milli_c: int, return_temp_milli_c: int) -> int:
    """Design temperature drop across the loop, milli-C."""
    return supply_temp_milli_c - return_temp_milli_c


def capacity_milli_kw(
    medium: str, design_flow_milli_l_s: int, supply_temp_milli_c: int, return_temp_milli_c: int
) -> int:
    """Thermal capacity at design flow and delta-T, milli-kW."""
    factor = MEDIUM_FACTOR[validate.require_choice(medium, MEDIA, "medium")]
    delta = delta_t_milli_c(supply_temp_milli_c, return_temp_milli_c)
    return half_up_div(design_flow_milli_l_s * delta * factor, 1_000_000)


def velocity_milli_m_s(design_flow_milli_l_s: int, pipe_dn_mm: int) -> int:
    """Mean flow velocity in the pipe, milli-metres per second."""
    return half_up_div(design_flow_milli_l_s * 4_000_000, 3_142 * pipe_dn_mm * pipe_dn_mm)


def capacity_bp(capacity_milli_kw_value: int, rated_heat_kw: int) -> int | None:
    """Loop capacity as bp of the unit's rated heat."""
    return ratio_bp(capacity_milli_kw_value, rated_heat_kw * 1_000)


def medium_allowed(loop_kind: str, medium: str) -> bool:
    """Whether a medium may serve a loop side."""
    validate.require_choice(loop_kind, LOOP_KINDS, "loop_kind")
    validate.require_choice(medium, MEDIA, "medium")
    if medium in ("glycol", "brine"):
        return loop_kind == "source"
    if medium == "steam":
        return loop_kind == "sink"
    return True


def present_loop(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    capacity = capacity_milli_kw(
        str(row["medium"]),
        int(row["design_flow_milli_l_s"]),
        int(row["supply_temp_milli_c"]),
        int(row["return_temp_milli_c"]),
    )
    presented["delta_t_milli_c"] = delta_t_milli_c(
        int(row["supply_temp_milli_c"]), int(row["return_temp_milli_c"])
    )
    presented["capacity_milli_kw"] = capacity
    presented["capacity_bp"] = capacity_bp(capacity, int(row["rated_heat_kw"]))
    presented["velocity_milli_m_s"] = velocity_milli_m_s(
        int(row["design_flow_milli_l_s"]), int(row["pipe_dn_mm"])
    )
    return presented


get_loop = entity.derived_presenter(loop_row, present_loop)
list_loops = entity.presenting_lister(
    "list_loops",
    _SELECT,
    _SPEC,
    "ihp_loops.loop_kind, ihp_loops.code",
    (
        ("unit_code", "ihp_units.code", validate.optional_code),
        ("site_code", "sites.code", validate.optional_code),
        (
            "loop_kind",
            "ihp_loops.loop_kind",
            validate.choice_filter(LOOP_KINDS, "loop_kind"),
        ),
        (
            "medium",
            "ihp_loops.medium",
            validate.choice_filter(MEDIA, "medium"),
        ),
        (
            "status",
            "ihp_loops.status",
            validate.choice_filter(LOOP_STATUSES, "status"),
        ),
    ),
    get_loop,
)


def add_loop(
    store: Store,
    actor: str,
    *,
    code: str,
    unit_code: str,
    loop_kind: str,
    medium: str,
    commissioned_on: str,
    design_flow_milli_l_s: int,
    supply_temp_milli_c: int,
    return_temp_milli_c: int,
    max_pressure_milli_bar: int,
    pipe_dn_mm: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    loop_kind = validate.require_choice(loop_kind, LOOP_KINDS, "loop_kind")
    medium = validate.require_choice(medium, MEDIA, "medium")
    commissioned = parse_day(commissioned_on, "commissioned_on").isoformat()
    require_range("design_flow_milli_l_s", design_flow_milli_l_s, 100, 10_000_000)
    require_range("supply_temp_milli_c", supply_temp_milli_c, -20_000, 200_000)
    require_range("return_temp_milli_c", return_temp_milli_c, -20_000, 200_000)
    require_range("max_pressure_milli_bar", max_pressure_milli_bar, 100, 100_000)
    require_range("pipe_dn_mm", pipe_dn_mm, 15, 2_000)
    if supply_temp_milli_c <= return_temp_milli_c:
        raise errors.ValidationError(
            "supply_temp_milli_c must exceed return_temp_milli_c",
            code="ihp_loop_delta_t_inverted",
        )
    if not medium_allowed(loop_kind, medium):
        raise errors.ValidationError(
            f"{medium} does not serve a {loop_kind} loop",
            code="ihp_loop_medium_mismatch",
        )
    if medium == "steam" and supply_temp_milli_c < 100_000:
        raise errors.ValidationError(
            "a steam sink loop supplies at or above 100000 milli-C",
            code="ihp_loop_steam_too_cold",
        )
    velocity = velocity_milli_m_s(design_flow_milli_l_s, pipe_dn_mm)
    if design_flow_milli_l_s * 4_000_000 > MAX_VELOCITY_MILLI_M_S * 3_142 * pipe_dn_mm**2:
        raise errors.ValidationError(
            f"flow velocity {velocity} milli-m/s is above the"
            f" {MAX_VELOCITY_MILLI_M_S} milli-m/s cap",
            code="ihp_loop_velocity_high",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        unit = units.require_open_unit(store, unit_code)
        if commissioned < str(unit["commissioned_on"]):
            raise errors.ValidationError(
                f"commissioned_on {commissioned} precedes unit"
                f" {unit_code}'s commissioned_on {unit['commissioned_on']}",
                code="ihp_loop_before_unit",
            )
        if loop_kind == "source" and not (
            int(unit["source_temp_min_milli_c"])
            <= supply_temp_milli_c
            <= int(unit["source_temp_max_milli_c"])
        ):
            raise errors.ValidationError(
                f"source supply {supply_temp_milli_c} milli-C is outside"
                f" unit {unit_code}'s source envelope",
                code="ihp_loop_source_outside_envelope",
            )
        if loop_kind == "sink" and not (
            int(unit["sink_temp_min_milli_c"])
            <= supply_temp_milli_c
            <= int(unit["sink_temp_max_milli_c"])
        ):
            raise errors.ValidationError(
                f"sink supply {supply_temp_milli_c} milli-C is outside"
                f" unit {unit_code}'s sink envelope",
                code="ihp_loop_sink_outside_envelope",
            )
        capacity = capacity_milli_kw(
            medium, design_flow_milli_l_s, supply_temp_milli_c, return_temp_milli_c
        )
        low_bp, high_bp = SINK_CAPACITY_BP if loop_kind == "sink" else SOURCE_CAPACITY_BP
        rated_milli = int(unit["rated_heat_kw"]) * 1_000
        exact = design_flow_milli_l_s * (supply_temp_milli_c - return_temp_milli_c)
        exact *= MEDIUM_FACTOR[medium]
        if exact * 10_000 < low_bp * rated_milli * 1_000_000 or (
            exact * 10_000 > high_bp * rated_milli * 1_000_000
        ):
            raise errors.ValidationError(
                f"{loop_kind} capacity {capacity} milli-kW is outside"
                f" {low_bp} to {high_bp} bp of rated heat",
                code="ihp_loop_capacity_mismatch",
            )
        clash = store.fetch_one(
            "SELECT code FROM ihp_loops WHERE unit_id = ?"
            " AND loop_kind = ? AND status <> 'retired'",
            (unit["id"], loop_kind),
        )
        if clash is not None:
            raise errors.ConflictError(
                f"unit {unit_code} already has live {loop_kind} loop {clash['code']}",
                code="ihp_loop_duplicate_kind",
            )
        return entity.create_row(
            store,
            actor,
            table="ihp_loops",
            label="heat-pump loop",
            values={
                "code": code,
                "unit_id": unit["id"],
                "loop_kind": loop_kind,
                "medium": medium,
                "status": "draft",
                "commissioned_on": commissioned,
                "design_flow_milli_l_s": design_flow_milli_l_s,
                "supply_temp_milli_c": supply_temp_milli_c,
                "return_temp_milli_c": return_temp_milli_c,
                "max_pressure_milli_bar": max_pressure_milli_bar,
                "pipe_dn_mm": pipe_dn_mm,
                "created_by": actor,
                "approved_by": None,
                "approved_on": None,
                "retired_by": None,
                "retired_on": None,
                "note": note,
            },
            audit_action="ihploop.add",
            entity="ihp_loop",
            detail=f"{unit_code} {loop_kind} {medium}",
            present_row=lambda s, c: get_loop(s, c),
        )


def set_loop_status(
    store: Store, actor: str, code: str, status: str, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, LOOP_STATUSES, "status")
    day = day_or_today(on, "on")
    with store.transaction():
        row = loop_row(store, code)
        entity.check_transition(
            "heat-pump loop", code, str(row["status"]), target, LOOP_TRANSITIONS
        )
        extra: dict[str, object] = {}
        if day < str(row["commissioned_on"]):
            raise errors.ValidationError(
                f"status change on {day} precedes commissioned_on {row['commissioned_on']}",
                code="ihp_loop_status_before_commissioned",
            )
        entity.second_person(
            row, "created_by", actor, "heat-pump loop", code, "registered", "change it"
        )
        if target == "active":
            extra = {"approved_by": actor, "approved_on": day}
        if target == "retired":
            extra = {"retired_by": actor, "retired_on": day}
        entity.apply_status_change(
            store,
            actor,
            table="ihp_loops",
            label="heat-pump loop",
            row=row,
            target=target,
            transitions=LOOP_TRANSITIONS,
            audit_action="ihploop.status",
            entity="ihp_loop",
            extra=extra,
        )
        return get_loop(store, code)


def active_share_bp(loops: list[Payload]) -> int | None:
    """Share of listed loops currently active, in bp."""
    active = sum(1 for row in loops if row["status"] == "active")
    return ratio_bp(active, len(loops))
