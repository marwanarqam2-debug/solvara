"""PV recycling plants: the recovery envelope itself.

Split from ``pvre_plants`` at the head seam: register constants, spec and read helpers
live here; mutations stay in ``pvre_plants``, which
import surface.
"""

from __future__ import annotations

from solvara import entity
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.units import ratio_bp

PLANT_STATUSES = ("draft", "approved", "operating", "suspended", "retired")
PLANT_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("approved", "retired"),
    "approved": ("operating", "retired"),
    "operating": ("suspended", "retired"),
    "suspended": ("operating", "retired"),
    "retired": (),
}
OPEN_STATUSES = ("draft", "approved", "operating", "suspended")

_SELECT = (
    "SELECT pvre_plants.*, sites.code AS site_code,"
    " sites.status AS site_status FROM pvre_plants"
    " JOIN sites ON sites.id = pvre_plants.site_id"
)
_SPEC: entity.Spec = (
    "code",
    ("site", "site_code"),
    "name",
    "status",
    "permit_ref",
    "design_intake_g_day",
    entity.tonnes_field("design_intake_tonnes_day", "design_intake_g_day"),
    "storage_capacity_g",
    entity.tonnes_field("storage_capacity_tonnes", "storage_capacity_g"),
    "recovery_target_bp",
    entity.bp_field("recovery_target_percent", "recovery_target_bp"),
    "hazardous_cap_bp",
    entity.bp_field("hazardous_cap_percent", "hazardous_cap_bp"),
    "starts_on",
    "created_by",
    "approved_by",
    "approved_on",
    "retired_by",
    "retired_on",
    *entity.SPEC_TAIL,
)
plant_row = entity.row_lookup(_SELECT, "pvre_plants", "PV recycling plant", "pvre_plant_not_found")


def line_totals(store: Store, plant_id: object) -> Row:
    """Line counts and capacity from live rows."""
    return entity.require_written(
        store.fetch_one(
            "SELECT"
            " COALESCE(SUM(status <> 'void'), 0) AS lines,"
            " COALESCE(SUM(status = 'operating'), 0) AS operating_lines,"
            " COALESCE(SUM(status = 'maintenance'), 0) AS maintenance_lines,"
            " COALESCE(SUM(CASE WHEN status NOT IN ('void','retired')"
            "   THEN capacity_g_day END), 0) AS line_capacity_g_day,"
            " COALESCE(SUM(CASE WHEN status = 'operating'"
            "   THEN capacity_g_day END), 0) AS operating_capacity_g_day"
            " FROM pvre_lines WHERE plant_id = ?",
            (plant_id,),
        )
    )


def present_plant(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    lines = line_totals(store, row["id"])
    counts = entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COUNT(*) FROM pvre_batches WHERE plant_id = ?"
            "   AND status <> 'rejected') AS batches,"
            " (SELECT COUNT(*) FROM pvre_batches WHERE plant_id = ?"
            "   AND status = 'quarantined') AS quarantined_batches,"
            " (SELECT COALESCE(SUM(intake_g), 0) FROM pvre_batches"
            "   WHERE plant_id = ? AND status <> 'rejected') AS intake_g,"
            " (SELECT COUNT(*) FROM pvre_runs r JOIN pvre_batches b"
            "   ON b.id = r.batch_id WHERE b.plant_id = ?"
            "   AND r.status = 'verified') AS verified_runs,"
            " (SELECT COUNT(*) FROM pvre_runs r JOIN pvre_batches b"
            "   ON b.id = r.batch_id WHERE b.plant_id = ?"
            "   AND r.status = 'recorded') AS unverified_runs,"
            " (SELECT COALESCE(SUM(r.input_g), 0) FROM pvre_runs r"
            "   JOIN pvre_batches b ON b.id = r.batch_id"
            "   WHERE b.plant_id = ? AND r.status = 'verified')"
            "   AS verified_input_g,"
            " (SELECT COALESCE(SUM(r.glass_g + r.silicon_g + r.silver_g"
            "   + r.copper_g), 0) FROM pvre_runs r"
            "   JOIN pvre_batches b ON b.id = r.batch_id"
            "   WHERE b.plant_id = ? AND r.status = 'verified')"
            "   AS recovered_g,"
            " (SELECT COALESCE(SUM(r.hazardous_g), 0) FROM pvre_runs r"
            "   JOIN pvre_batches b ON b.id = r.batch_id"
            "   WHERE b.plant_id = ? AND r.status = 'verified')"
            "   AS hazardous_g,"
            " (SELECT COUNT(*) FROM pvre_certs WHERE plant_id = ?"
            "   AND status = 'issued') AS issued_certs,"
            " (SELECT COALESCE(SUM(mass_g), 0) FROM pvre_certs"
            "   WHERE plant_id = ? AND status = 'confirmed')"
            "   AS certified_g",
            (row["id"],) * 10,
        )
    )
    presented.update(
        entity.int_totals(
            lines,
            "lines",
            "operating_lines",
            "maintenance_lines",
            "line_capacity_g_day",
            "operating_capacity_g_day",
        )
    )
    presented.update(
        entity.int_totals(
            counts,
            "batches",
            "quarantined_batches",
            "intake_g",
            "verified_runs",
            "unverified_runs",
            "verified_input_g",
            "recovered_g",
            "hazardous_g",
            "issued_certs",
            "certified_g",
        )
    )
    design = int(row["design_intake_g_day"])
    presented["operating_cover_bp"] = ratio_bp(int(lines["operating_capacity_g_day"]), design)
    presented["storage_days_milli"] = int(row["storage_capacity_g"]) * 1000 // design
    presented["recovery_bp"] = ratio_bp(int(counts["recovered_g"]), int(counts["verified_input_g"]))
    presented["hazardous_bp"] = ratio_bp(
        int(counts["hazardous_g"]), int(counts["verified_input_g"])
    )
    return presented
