"""Retrofit buildings and their energy audits.

Split from ``retrofit_buildings`` at the head seam: register constants, spec and read helpers
live here; mutations stay in ``retrofit_buildings``, which
import surface.
"""

from __future__ import annotations

from solvara import entity, validate
from solvara.entity_lifecycle import DRAFT_ACTIVE_LIFECYCLE
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.units import half_up_div, ratio_bp

BUILDING_KINDS = (
    "office",
    "retail",
    "warehouse",
    "school",
    "hospital",
    "residential",
    "industrial",
    "mixed_use",
    "other",
)
HEATING_FUELS = (
    "gas",
    "electric",
    "oil",
    "district_heat",
    "heat_pump",
    "biomass",
    "other",
)
BUILDING_STATUSES = entity.DRAFT_ACTIVE_STATUSES
BUILDING_TRANSITIONS = DRAFT_ACTIVE_LIFECYCLE
AUDIT_LEVELS = ("walkthrough", "detailed", "investment_grade")
AUDIT_STATUSES = entity.RECORDED_VERIFIED_STATUSES
AUDIT_TRANSITIONS = entity.RECORDED_VERIFIED_LIFECYCLE

_BUILDING_SELECT = (
    "SELECT retrofit_buildings.*, sites.code AS site_code"
    " FROM retrofit_buildings"
    " JOIN sites ON sites.id = retrofit_buildings.site_id"
)
_BUILDING_SPEC: entity.Spec = (
    "code",
    ("site", "site_code"),
    "name",
    "kind",
    "floor_area_m2",
    "year_built",
    "baseline_energy_wh",
    entity.kwh_field("baseline_energy_kwh", "baseline_energy_wh"),
    "baseline_year",
    "heating_fuel",
    "status",
    "opened_on",
    "created_by",
    *entity.SPEC_TAIL,
)
building_row = entity.row_lookup(_BUILDING_SELECT, "retrofit_buildings", "building")

require_live_building = entity.status_guard(
    building_row,
    "building",
    forbidden={"retired": ("building_retired", "is retired")},
)
require_active_building = entity.status_guard(
    building_row,
    "building",
    forbidden={"retired": ("building_retired", "is retired")},
    required=("active", "building_not_active", "; retrofit work needs an active building"),
)


def present_building(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _BUILDING_SPEC)
    totals = entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COUNT(*) FROM retrofit_audits WHERE building_id = ?"
            "   AND status = 'verified') AS verified_audits,"
            " (SELECT COUNT(*) FROM retrofit_measures WHERE building_id = ?"
            "   AND status = 'proposed') AS proposed_measures,"
            " (SELECT COUNT(*) FROM retrofit_measures WHERE building_id = ?"
            "   AND status = 'approved') AS approved_measures,"
            " (SELECT COUNT(*) FROM retrofit_measures WHERE building_id = ?"
            "   AND status = 'installed') AS installed_measures,"
            " (SELECT COALESCE(SUM(est_annual_saving_wh), 0)"
            "   FROM retrofit_measures WHERE building_id = ?"
            "   AND status IN ('approved','installed'))"
            "   AS committed_saving_wh,"
            " (SELECT COUNT(*) FROM retrofit_packages WHERE building_id = ?"
            "   AND status IN ('draft','approved','in_progress'))"
            "   AS open_packages,"
            " (SELECT COALESCE(SUM(actual_cost_cents), 0)"
            "   FROM retrofit_installations"
            "   JOIN retrofit_packages"
            "     ON retrofit_packages.id = retrofit_installations.package_id"
            "   WHERE retrofit_packages.building_id = ?"
            "   AND retrofit_installations.status IN ('completed','verified'))"
            "   AS invested_cents,"
            " (SELECT COALESCE(SUM(baseline_wh + adjustment_wh - actual_wh), 0)"
            "   FROM retrofit_mv_records WHERE building_id = ?"
            "   AND status = 'verified') AS verified_saving_wh,"
            " (SELECT COALESCE(SUM(paid_cents), 0) FROM retrofit_incentives"
            "   WHERE building_id = ? AND status = 'paid')"
            "   AS incentives_paid_cents,"
            " (SELECT COUNT(*) FROM retrofit_complaints"
            "   WHERE building_id = ?"
            "   AND status IN ('open','investigating'))"
            "   AS open_complaints",
            (row["id"],) * 10,
        )
    )
    for key in (
        "verified_audits",
        "proposed_measures",
        "approved_measures",
        "installed_measures",
        "committed_saving_wh",
        "open_packages",
        "invested_cents",
        "verified_saving_wh",
        "incentives_paid_cents",
        "open_complaints",
    ):
        presented[key] = int(totals[key])
    baseline = int(row["baseline_energy_wh"])
    presented["baseline_intensity_wh_per_m2"] = half_up_div(baseline, int(row["floor_area_m2"]))
    presented["committed_saving_bp"] = ratio_bp(presented["committed_saving_wh"], baseline)
    presented["verified_saving_bp"] = ratio_bp(presented["verified_saving_wh"], baseline)
    presented["net_invested_cents"] = (
        presented["invested_cents"] - presented["incentives_paid_cents"]
    )
    return presented


get_building = entity.derived_presenter(building_row, present_building)
list_buildings = entity.presenting_lister(
    "list_buildings",
    _BUILDING_SELECT,
    _BUILDING_SPEC,
    "retrofit_buildings.code",
    (
        ("site_code", "sites.code", validate.optional_code),
        (
            "status",
            "retrofit_buildings.status",
            validate.choice_filter(BUILDING_STATUSES, "status"),
        ),
        ("kind", "retrofit_buildings.kind", validate.choice_filter(BUILDING_KINDS, "kind")),
    ),
    get_building,
)
