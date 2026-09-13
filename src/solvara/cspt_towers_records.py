"""CSP towers: the structure every receiver ledger hangs from.

Split from ``cspt_towers`` at the head seam: register constants, spec and read helpers
live here; mutations stay in ``cspt_towers``, which
import surface.
"""

from __future__ import annotations

from solvara import entity, errors, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.units import ratio_bp

TOWER_STATUSES = ("draft", "active", "suspended", "retired")
TOWER_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("active", "retired"),
    "active": ("suspended", "retired"),
    "suspended": ("active", "retired"),
    "retired": (),
}
OPEN_STATUSES = ("draft", "active", "suspended")

_SELECT = (
    "SELECT cspt_towers.*, csp_plants.code AS plant_code,"
    " heliostat_fields.code AS field_code,"
    " heliostat_fields.mirror_count AS mirror_count,"
    " csp_receivers.code AS receiver_code, sites.code AS site_code"
    " FROM cspt_towers"
    " JOIN csp_plants ON csp_plants.id = cspt_towers.plant_id"
    " JOIN heliostat_fields ON heliostat_fields.id = cspt_towers.field_id"
    " JOIN csp_receivers ON csp_receivers.id = cspt_towers.receiver_id"
    " JOIN sites ON sites.id = csp_plants.site_id"
)
_SPEC: entity.Spec = (
    "code",
    ("plant", "plant_code"),
    ("field", "field_code"),
    ("receiver", "receiver_code"),
    ("site", "site_code"),
    "status",
    "commissioned_on",
    "height_m",
    "receiver_elevation_m",
    "aim_point_count",
    "design_flux_kw_m2",
    "max_flux_kw_m2",
    "calibration_interval_days",
    "stress_interval_days",
    "created_by",
    "approved_by",
    "approved_on",
    "retired_by",
    "retired_on",
    *entity.SPEC_TAIL,
)
tower_row = entity.row_lookup(_SELECT, "cspt_towers", "csp tower", "cspt_tower_not_found")


def tower_totals(store: Store, tower_id: object) -> Row:
    """Child-record figures derived from the three tower ledgers."""
    return entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COUNT(*) FROM cspt_calibrations"
            "   WHERE tower_id = ? AND status <> 'void')"
            "   AS calibrations,"
            " (SELECT COUNT(*) FROM cspt_calibrations"
            "   WHERE tower_id = ? AND status = 'verified'"
            "   AND result IN ('pass','conditional'))"
            "   AS verified_calibrations,"
            " (SELECT COUNT(DISTINCT heliostat_ref)"
            "   FROM cspt_calibrations WHERE tower_id = ?"
            "   AND status = 'verified'"
            "   AND result IN ('pass','conditional'))"
            "   AS calibrated_heliostats,"
            " (SELECT MAX(expires_on) FROM cspt_calibrations"
            "   WHERE tower_id = ? AND status = 'verified'"
            "   AND result IN ('pass','conditional'))"
            "   AS calibration_expires_on,"
            " (SELECT COUNT(*) FROM cspt_stress_checks"
            "   WHERE tower_id = ? AND status <> 'void')"
            "   AS stress_checks,"
            " (SELECT MAX(next_due_on) FROM cspt_stress_checks"
            "   WHERE tower_id = ? AND status = 'verified'"
            "   AND result IN ('pass','conditional'))"
            "   AS stress_next_due_on,"
            " (SELECT COUNT(*) FROM cspt_flux_maps"
            "   WHERE tower_id = ? AND status <> 'void') AS flux_maps,"
            " (SELECT MAX(expires_on) FROM cspt_flux_maps"
            "   WHERE tower_id = ? AND status = 'verified'"
            "   AND result = 'pass') AS flux_expires_on,"
            " (SELECT COUNT(*) FROM cspt_calibrations"
            "   WHERE tower_id = ? AND status = 'recorded')"
            "  + (SELECT COUNT(*) FROM cspt_stress_checks"
            "   WHERE tower_id = ? AND status = 'recorded')"
            "  + (SELECT COUNT(*) FROM cspt_flux_maps"
            "   WHERE tower_id = ? AND status = 'recorded')"
            "   AS unverified_records",
            (tower_id,) * 11,
        )
    )


def present_tower(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    totals = tower_totals(store, row["id"])
    presented.update(
        entity.int_totals(
            totals,
            "calibrations",
            "verified_calibrations",
            "calibrated_heliostats",
            "stress_checks",
            "flux_maps",
            "unverified_records",
        )
    )
    presented["calibration_expires_on"] = totals["calibration_expires_on"]
    presented["stress_next_due_on"] = totals["stress_next_due_on"]
    presented["flux_expires_on"] = totals["flux_expires_on"]
    presented["mirror_count"] = int(row["mirror_count"])
    presented["calibrated_bp"] = ratio_bp(
        int(totals["calibrated_heliostats"]), int(row["mirror_count"])
    )
    presented["flux_headroom_kw_m2"] = int(row["max_flux_kw_m2"]) - int(row["design_flux_kw_m2"])
    return presented


get_tower = entity.derived_presenter(tower_row, present_tower)
list_towers = entity.presenting_lister(
    "list_towers",
    _SELECT,
    _SPEC,
    "cspt_towers.commissioned_on, cspt_towers.code",
    (
        ("plant_code", "csp_plants.code", validate.optional_code),
        ("field_code", "heliostat_fields.code", validate.optional_code),
        ("receiver_code", "csp_receivers.code", validate.optional_code),
        ("site_code", "sites.code", validate.optional_code),
        ("status", "cspt_towers.status", validate.choice_filter(TOWER_STATUSES, "status")),
    ),
    get_tower,
)


def require_open_tower(store: Store, code: str) -> Row:
    """Tower row for a child record; retired towers take none."""
    row = tower_row(store, code)
    if row["status"] not in OPEN_STATUSES:
        raise errors.ConflictError(
            f"csp tower {code} is {row['status']}",
            code="cspt_tower_retired",
        )
    return row
