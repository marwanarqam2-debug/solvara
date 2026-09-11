"""Heat-pump units: the machines that lift low-grade heat.

Split from ``ihp_units`` at the head seam: register constants, spec and read helpers
live here; mutations stay in ``ihp_units``, which
import surface.
"""

from __future__ import annotations

from solvara import entity, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.units import half_up_div

SOURCE_KINDS = ("waste_heat", "river", "seawater", "ground", "air", "sewage")
REFRIGERANTS = ("r717_ammonia", "r744_co2", "r1234ze", "r290_propane")
COMPRESSOR_KINDS = ("screw", "centrifugal", "reciprocating", "scroll")
UNIT_STATUSES = ("draft", "active", "suspended", "retired")
UNIT_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("active", "retired"),
    "active": ("suspended", "retired"),
    "suspended": ("active", "retired"),
    "retired": (),
}
OPEN_STATUSES = ("draft", "active", "suspended")
# Highest sink temperature each refrigerant credibly delivers.
MAX_SINK_TEMP_MILLI_C = {
    "r717_ammonia": 120_000,
    "r744_co2": 150_000,
    "r1234ze": 95_000,
    "r290_propane": 85_000,
}
# Worst-case lift cap: beyond 110 K a single-stage machine is
# not a credible register entry.
MAX_LIFT_MILLI_C = 110_000
# Rated COP above 8 is not credible for an industrial machine
# lifting across a real temperature difference.
MAX_RATED_COP_MILLI = 8_000

_SELECT = (
    "SELECT ihp_units.*, sites.code AS site_code"
    " FROM ihp_units"
    " JOIN sites ON sites.id = ihp_units.site_id"
)
_SPEC: entity.Spec = (
    "code",
    ("site", "site_code"),
    "plant_ref",
    "unit_ref",
    "source_kind",
    "refrigerant",
    "compressor_kind",
    "status",
    "commissioned_on",
    "rated_heat_kw",
    "rated_power_kw",
    "source_temp_min_milli_c",
    entity.milli_field("source_temp_min_c", "source_temp_min_milli_c"),
    "source_temp_max_milli_c",
    entity.milli_field("source_temp_max_c", "source_temp_max_milli_c"),
    "sink_temp_min_milli_c",
    entity.milli_field("sink_temp_min_c", "sink_temp_min_milli_c"),
    "sink_temp_max_milli_c",
    entity.milli_field("sink_temp_max_c", "sink_temp_max_milli_c"),
    "min_cop_milli",
    entity.milli_field("min_cop", "min_cop_milli"),
    "design_life_years",
    "created_by",
    "approved_by",
    "approved_on",
    "retired_by",
    "retired_on",
    *entity.SPEC_TAIL,
)
unit_row = entity.row_lookup(_SELECT, "ihp_units", "heat-pump unit", "ihp_unit_not_found")


require_range = validate.range_checker("ihp")


def rated_cop_milli(rated_heat_kw: int, rated_power_kw: int) -> int:
    """Rated heat over rated power, milli-COP."""
    return half_up_div(rated_heat_kw * 1_000, rated_power_kw)


def envelope_lift_milli_c(source_temp_min_milli_c: int, sink_temp_max_milli_c: int) -> int:
    """Worst-case lift: hottest sink over coldest source."""
    return sink_temp_max_milli_c - source_temp_min_milli_c


def sink_ceiling_milli_c(refrigerant: str) -> int:
    """Highest sink temperature the refrigerant delivers."""
    return MAX_SINK_TEMP_MILLI_C[validate.require_choice(refrigerant, REFRIGERANTS, "refrigerant")]


def unit_totals(store: Store, unit_id: object) -> Row:
    """Child-record figures derived from loop, run and check rows."""
    return entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COUNT(*) FROM ihp_loops"
            "   WHERE unit_id = ? AND status = 'active')"
            "   AS active_loops,"
            " (SELECT COUNT(*) FROM ihp_runs"
            "   WHERE unit_id = ? AND status <> 'void') AS runs,"
            " (SELECT COUNT(*) FROM ihp_runs"
            "   WHERE unit_id = ? AND status = 'verified')"
            "   AS verified_runs,"
            " (SELECT COUNT(*) FROM ihp_runs"
            "   WHERE unit_id = ? AND status = 'recorded')"
            "   AS unverified_runs,"
            " (SELECT COALESCE(SUM(heat_kwh_milli), 0)"
            "   FROM ihp_runs"
            "   WHERE unit_id = ? AND status = 'verified')"
            "   AS verified_heat_kwh_milli,"
            " (SELECT COALESCE(SUM(electricity_kwh_milli"
            "   + aux_kwh_milli), 0) FROM ihp_runs"
            "   WHERE unit_id = ? AND status = 'verified')"
            "   AS verified_input_kwh_milli,"
            " (SELECT COUNT(*) FROM ihp_runs"
            "   WHERE unit_id = ? AND status <> 'void'"
            "   AND result = 'fail') AS failed_runs,"
            " (SELECT MAX(run_on) FROM ihp_runs"
            "   WHERE unit_id = ? AND status <> 'void')"
            "   AS last_run_on,"
            " (SELECT COUNT(*) FROM ihp_refrigerant_checks"
            "   WHERE unit_id = ? AND status <> 'void')"
            "   AS refrigerant_checks,"
            " (SELECT COUNT(*) FROM ihp_refrigerant_checks"
            "   WHERE unit_id = ? AND status = 'recorded')"
            "   AS unverified_checks,"
            " (SELECT COUNT(*) FROM ihp_refrigerant_checks"
            "   WHERE unit_id = ? AND status <> 'void'"
            "   AND result = 'fail') AS failed_checks",
            (unit_id,) * 11,
        )
    )


def present_unit(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    totals = unit_totals(store, row["id"])
    presented.update(
        entity.int_totals(
            totals,
            "active_loops",
            "runs",
            "verified_runs",
            "unverified_runs",
            "verified_heat_kwh_milli",
            "verified_input_kwh_milli",
            "failed_runs",
            "refrigerant_checks",
            "unverified_checks",
            "failed_checks",
        )
    )
    presented["last_run_on"] = totals["last_run_on"]
    presented["rated_cop_milli"] = rated_cop_milli(
        int(row["rated_heat_kw"]), int(row["rated_power_kw"])
    )
    presented["envelope_lift_milli_c"] = envelope_lift_milli_c(
        int(row["source_temp_min_milli_c"]), int(row["sink_temp_max_milli_c"])
    )
    heat = int(totals["verified_heat_kwh_milli"])
    drawn = int(totals["verified_input_kwh_milli"])
    presented["seasonal_cop_milli"] = half_up_div(heat * 1_000, drawn) if drawn else None
    presented["unverified_count"] = int(totals["unverified_runs"]) + int(
        totals["unverified_checks"]
    )
    return presented


get_unit = entity.derived_presenter(unit_row, present_unit)
list_units = entity.presenting_lister(
    "list_units",
    _SELECT,
    _SPEC,
    "ihp_units.plant_ref, ihp_units.unit_ref, ihp_units.code",
    (
        ("site_code", "sites.code", validate.optional_code),
        (
            "source_kind",
            "ihp_units.source_kind",
            validate.choice_filter(SOURCE_KINDS, "source_kind"),
        ),
        (
            "refrigerant",
            "ihp_units.refrigerant",
            validate.choice_filter(REFRIGERANTS, "refrigerant"),
        ),
        (
            "status",
            "ihp_units.status",
            validate.choice_filter(UNIT_STATUSES, "status"),
        ),
        ("plant_ref", "ihp_units.plant_ref", validate.optional_code),
    ),
    get_unit,
)
