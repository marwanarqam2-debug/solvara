"""Offshore hydrogen platforms: where hydrogen is made at sea.

Split from ``ohp_platforms`` at the head seam: register constants, spec and read helpers
live here; mutations stay in ``ohp_platforms``, which
import surface.
"""

from __future__ import annotations

from solvara import entity, validate
from solvara.render import Payload
from solvara.store import Row, Store

PLATFORM_KINDS = ("fixed_jacket", "semi_submersible", "spar", "tension_leg")
FLOATING_KINDS = ("semi_submersible", "spar", "tension_leg")
POWER_SOURCES = ("offshore_wind", "wind_wave", "grid_cable")
PLATFORM_STATUSES = ("draft", "active", "suspended", "retired")
PLATFORM_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("active", "retired"),
    "active": ("suspended", "retired"),
    "suspended": ("active", "retired"),
    "retired": (),
}
OPEN_STATUSES = ("draft", "active", "suspended")
# Deepest water each kind credibly stands or floats in, milli-m:
# a jacket is a shallow-water structure, a tension-leg platform
# is moored in deep water.
MAX_DEPTH_M_MILLI = {
    "fixed_jacket": 60_000,
    "semi_submersible": 1_000_000,
    "spar": 1_500_000,
    "tension_leg": 2_000_000,
}
# Largest deck electrical load each kind credibly carries,
# milli-MW (numerically kW): deck weight and stability, not
# ambition, set the electrolyser hall size.
MAX_DECK_POWER_MW_MILLI = {
    "fixed_jacket": 500_000,
    "semi_submersible": 200_000,
    "spar": 100_000,
    "tension_leg": 300_000,
}
# Highest export pressure each kind credibly holds, milli-bar:
# only a fixed platform feeds a high-pressure pipeline directly;
# floaters load a shuttle or a flexible riser.
MAX_EXPORT_PRESSURE_BAR_MILLI = {
    "fixed_jacket": 200_000,
    "semi_submersible": 100_000,
    "spar": 100_000,
    "tension_leg": 150_000,
}
# Efficiency floor a platform must promise per power source, bp
# LHV: curtailed wind may run a tired stack, grid power may not.
MIN_EFFICIENCY_FLOOR_BP = {
    "offshore_wind": 6_000,
    "wind_wave": 5_800,
    "grid_cable": 6_500,
}
# Credible promise bounds: efficiency above 85% LHV is not
# electrolysis, and export hydrogen below 99% purity is not
# export grade.
MAX_EFFICIENCY_PROMISE_BP = 8_500
MIN_PURITY_PROMISE_BP = 9_900

require_range = validate.range_checker("ohp")

_SELECT = (
    "SELECT ohp_platforms.*, sites.code AS site_code"
    " FROM ohp_platforms"
    " JOIN sites ON sites.id = ohp_platforms.site_id"
)
_SPEC: entity.Spec = (
    "code",
    ("site", "site_code"),
    "field_ref",
    "platform_ref",
    "platform_kind",
    "power_source",
    "status",
    "commissioned_on",
    "water_depth_m_milli",
    "deck_power_mw_milli",
    "max_h2_rate_kg_day_milli",
    "max_export_pressure_bar_milli",
    "min_efficiency_bp",
    "min_purity_bp",
    "created_by",
    "approved_by",
    "approved_on",
    "retired_by",
    "retired_on",
    *entity.SPEC_TAIL,
)
platform_row = entity.row_lookup(
    _SELECT, "ohp_platforms", "offshore hydrogen platform", "ohp_platform_not_found"
)


def depth_cap_m_milli(platform_kind: str) -> int:
    """Deepest water the platform kind credibly works in."""
    return MAX_DEPTH_M_MILLI[
        validate.require_choice(platform_kind, PLATFORM_KINDS, "platform_kind")
    ]


def deck_power_cap_mw_milli(platform_kind: str) -> int:
    """Largest deck electrical load the platform kind carries."""
    return MAX_DECK_POWER_MW_MILLI[
        validate.require_choice(platform_kind, PLATFORM_KINDS, "platform_kind")
    ]


def export_pressure_cap_bar_milli(platform_kind: str) -> int:
    """Highest export pressure the platform kind credibly holds."""
    return MAX_EXPORT_PRESSURE_BAR_MILLI[
        validate.require_choice(platform_kind, PLATFORM_KINDS, "platform_kind")
    ]


def efficiency_floor_bp(power_source: str) -> int:
    """Efficiency promise floor for the platform's power source."""
    return MIN_EFFICIENCY_FLOOR_BP[
        validate.require_choice(power_source, POWER_SOURCES, "power_source")
    ]


def platform_totals(store: Store, platform_id: object) -> Row:
    """Child-record figures derived from stack, run, check rows."""
    return entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COUNT(*) FROM ohp_stacks"
            "   WHERE platform_id = ? AND status = 'approved')"
            "   AS approved_stacks,"
            " (SELECT COUNT(*) FROM ohp_stacks"
            "   WHERE platform_id = ? AND status <> 'rejected')"
            "   AS stacks,"
            " (SELECT COUNT(*) FROM ohp_runs"
            "   WHERE platform_id = ? AND status <> 'void')"
            "   AS runs,"
            " (SELECT COUNT(*) FROM ohp_runs"
            "   WHERE platform_id = ? AND status = 'verified')"
            "   AS verified_runs,"
            " (SELECT COUNT(*) FROM ohp_runs"
            "   WHERE platform_id = ? AND status = 'recorded')"
            "   AS unverified_runs,"
            " (SELECT COALESCE(SUM(h2_produced_kg_milli), 0)"
            "   FROM ohp_runs"
            "   WHERE platform_id = ? AND status = 'verified')"
            "   AS verified_h2_kg_milli,"
            " (SELECT COALESCE(SUM(h2_exported_kg_milli), 0)"
            "   FROM ohp_runs"
            "   WHERE platform_id = ? AND status = 'verified')"
            "   AS verified_exported_kg_milli,"
            " (SELECT COUNT(*) FROM ohp_runs"
            "   WHERE platform_id = ? AND status <> 'void'"
            "   AND result = 'fail') AS failed_runs,"
            " (SELECT MAX(produced_on) FROM ohp_runs"
            "   WHERE platform_id = ? AND status <> 'void')"
            "   AS last_run_on,"
            " (SELECT COUNT(*) FROM ohp_marine_checks"
            "   WHERE platform_id = ? AND status <> 'void')"
            "   AS marine_checks,"
            " (SELECT COUNT(*) FROM ohp_marine_checks"
            "   WHERE platform_id = ? AND status = 'recorded')"
            "   AS unverified_checks,"
            " (SELECT COUNT(*) FROM ohp_marine_checks"
            "   WHERE platform_id = ? AND status <> 'void'"
            "   AND result = 'fail') AS failed_checks",
            (platform_id,) * 12,
        )
    )


def present_platform(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    totals = platform_totals(store, row["id"])
    presented.update(
        entity.int_totals(
            totals,
            "approved_stacks",
            "stacks",
            "runs",
            "verified_runs",
            "unverified_runs",
            "verified_h2_kg_milli",
            "verified_exported_kg_milli",
            "failed_runs",
            "marine_checks",
            "unverified_checks",
            "failed_checks",
        )
    )
    presented["last_run_on"] = totals["last_run_on"]
    presented["unverified_count"] = int(totals["unverified_runs"]) + int(
        totals["unverified_checks"]
    )
    return presented


get_platform = entity.derived_presenter(platform_row, present_platform)
