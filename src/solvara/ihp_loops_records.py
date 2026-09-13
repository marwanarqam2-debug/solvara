"""Source and sink loops: the circuits either side of a unit.

Split from ``ihp_loops`` at the head seam: register constants, spec and read helpers
live here; mutations stay in ``ihp_loops``, which
import surface.
"""

from __future__ import annotations

from solvara import entity, validate
from solvara.render import Payload
from solvara.store import Row, Store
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
