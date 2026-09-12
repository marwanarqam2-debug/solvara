"""Enhanced geothermal wells: the stimulation envelope.

Split from ``egs_wells`` at the head seam: register constants, spec and read helpers
live here; mutations stay in ``egs_wells``, which
import surface.
"""

from __future__ import annotations

from solvara import entity, errors, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.units import ratio_bp

WELL_ROLES = ("injector", "producer", "monitor")
WELL_STATUSES = ("draft", "active", "suspended", "retired")
WELL_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("active", "retired"),
    "active": ("suspended", "retired"),
    "suspended": ("active", "retired"),
    "retired": (),
}
OPEN_STATUSES = ("draft", "active", "suspended")

_SELECT = (
    "SELECT egs_wells.*, sites.code AS site_code"
    " FROM egs_wells"
    " JOIN sites ON sites.id = egs_wells.site_id"
)
_SPEC: entity.Spec = (
    "code",
    ("site", "site_code"),
    "role",
    "status",
    "pad_ref",
    "wellbore_ref",
    "drilled_on",
    "depth_milli_m",
    entity.milli_field("depth_m", "depth_milli_m"),
    "reservoir_top_milli_m",
    "reservoir_bottom_milli_m",
    "target_temp_milli_c",
    entity.milli_field("target_temp_c", "target_temp_milli_c"),
    "max_pressure_milli_bar",
    entity.milli_field("max_pressure_bar", "max_pressure_milli_bar"),
    "max_rate_milli_l_s",
    entity.milli_field("max_rate_l_s", "max_rate_milli_l_s"),
    "created_by",
    "approved_by",
    "approved_on",
    "retired_by",
    "retired_on",
    *entity.SPEC_TAIL,
)
well_row = entity.row_lookup(_SELECT, "egs_wells", "enhanced geothermal well", "egs_well_not_found")


def well_totals(store: Store, well_id: object) -> Row:
    """Child-record figures derived from stage/event/test rows."""
    return entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COUNT(*) FROM egs_stages"
            "   WHERE well_id = ? AND status <> 'void') AS stages,"
            " (SELECT COUNT(*) FROM egs_stages"
            "   WHERE well_id = ? AND status = 'completed')"
            "   AS completed_stages,"
            " (SELECT COUNT(*) FROM egs_stages"
            "   WHERE well_id = ? AND status = 'pumping')"
            "   AS pumping_stages,"
            " (SELECT COALESCE(SUM(planned_fluid_milli_m3), 0)"
            "   FROM egs_stages WHERE well_id = ?"
            "   AND status = 'completed') AS fluid_milli_m3_total,"
            " (SELECT COALESCE(SUM(planned_proppant_kg), 0)"
            "   FROM egs_stages WHERE well_id = ?"
            "   AND status = 'completed') AS proppant_kg_total,"
            " (SELECT COUNT(*) FROM egs_seismic_events"
            "   WHERE well_id = ? AND status <> 'void')"
            "   AS seismic_events,"
            " (SELECT COUNT(*) FROM egs_seismic_events"
            "   WHERE well_id = ? AND status = 'recorded')"
            "   AS unverified_events,"
            " (SELECT COUNT(*) FROM egs_seismic_events"
            "   WHERE well_id = ? AND status <> 'void'"
            "   AND magnitude_milli >= 2000) AS red_events,"
            " (SELECT COUNT(*) FROM egs_seismic_events"
            "   WHERE well_id = ? AND status <> 'void'"
            "   AND magnitude_milli >= 1000"
            "   AND magnitude_milli < 2000) AS amber_events,"
            " (SELECT MAX(magnitude_milli) FROM egs_seismic_events"
            "   WHERE well_id = ? AND status <> 'void')"
            "   AS max_magnitude_milli,"
            " (SELECT COUNT(*) FROM egs_flow_tests"
            "   WHERE well_id = ? AND status <> 'void')"
            "   AS flow_tests,"
            " (SELECT COUNT(*) FROM egs_flow_tests"
            "   WHERE well_id = ? AND status = 'verified')"
            "   AS verified_flow_tests,"
            " (SELECT rate_milli_l_s FROM egs_flow_tests"
            "   WHERE well_id = ? AND status = 'verified'"
            "   ORDER BY tested_on DESC, id DESC LIMIT 1)"
            "   AS latest_verified_rate_milli_l_s",
            (well_id,) * 13,
        )
    )


def present_well(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    totals = well_totals(store, row["id"])
    presented.update(
        entity.int_totals(
            totals,
            "stages",
            "completed_stages",
            "pumping_stages",
            "fluid_milli_m3_total",
            "proppant_kg_total",
            "seismic_events",
            "unverified_events",
            "red_events",
            "amber_events",
            "flow_tests",
            "verified_flow_tests",
        )
    )
    presented["max_magnitude_milli"] = totals["max_magnitude_milli"]
    presented["latest_verified_rate_milli_l_s"] = totals["latest_verified_rate_milli_l_s"]
    interval = int(row["reservoir_bottom_milli_m"]) - int(row["reservoir_top_milli_m"])
    presented["reservoir_interval_milli_m"] = interval
    presented["reservoir_share_bp"] = ratio_bp(interval, int(row["depth_milli_m"]))
    return presented


get_well = entity.derived_presenter(well_row, present_well)
list_wells = entity.presenting_lister(
    "list_wells",
    _SELECT,
    _SPEC,
    "egs_wells.drilled_on, egs_wells.code",
    (
        ("site_code", "sites.code", validate.optional_code),
        (
            "role",
            "egs_wells.role",
            validate.choice_filter(WELL_ROLES, "role"),
        ),
        (
            "status",
            "egs_wells.status",
            validate.choice_filter(WELL_STATUSES, "status"),
        ),
        ("pad_ref", "egs_wells.pad_ref", validate.optional_code),
    ),
    get_well,
)


def require_open_well(store: Store, code: str) -> Row:
    """Well row for child records; retired wells take none."""
    row = well_row(store, code)
    if row["status"] not in OPEN_STATUSES:
        raise errors.ConflictError(
            f"enhanced geothermal well {code} is {row['status']}",
            code="egs_well_retired",
        )
    return row
