"""Ageing racks: where formed cells rest before grading.

Split from ``giga_racks`` at the head seam: register constants, spec and read helpers
live here; mutations stay in ``giga_racks``, which
import surface.
"""

from __future__ import annotations

from solvara import entity, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.units import ratio_bp

RACK_KINDS = ("high_temp", "ambient", "low_temp")
RACK_STATUSES = ("draft", "active", "suspended", "retired")
RACK_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("active", "retired"),
    "active": ("suspended", "retired"),
    "suspended": ("active", "retired"),
    "retired": (),
}
OPEN_STATUSES = ("draft", "active", "suspended")
# Setpoint bands per kind, milli-degrees C: low below 15, ambient
# 15 to 35 inclusive, high above 35.
AMBIENT_LOW_MILLI_C = 15_000
AMBIENT_HIGH_MILLI_C = 35_000

_SELECT = (
    "SELECT giga_racks.*, sites.code AS site_code"
    " FROM giga_racks"
    " JOIN sites ON sites.id = giga_racks.site_id"
)
_SPEC: entity.Spec = (
    "code",
    ("site", "site_code"),
    "rack_ref",
    "kind",
    "status",
    "commissioned_on",
    "capacity_cells",
    "setpoint_temp_milli_c",
    entity.milli_field("setpoint_temp_c", "setpoint_temp_milli_c"),
    "tolerance_milli_c",
    "min_ageing_hours",
    "created_by",
    "approved_by",
    "approved_on",
    "retired_by",
    "retired_on",
    *entity.SPEC_TAIL,
)
rack_row = entity.row_lookup(_SELECT, "giga_racks", "ageing rack", "giga_rack_not_found")


def kind_for_setpoint(setpoint_temp_milli_c: int) -> str:
    """Rack kind a setpoint belongs to, by the band it falls in."""
    if setpoint_temp_milli_c < AMBIENT_LOW_MILLI_C:
        return "low_temp"
    if setpoint_temp_milli_c > AMBIENT_HIGH_MILLI_C:
        return "high_temp"
    return "ambient"


def setpoint_band_milli_c(kind: str) -> tuple[int, int]:
    """Inclusive setpoint band a rack kind may be registered at."""
    chosen = validate.require_choice(kind, RACK_KINDS, "kind")
    if chosen == "low_temp":
        return (-10_000, AMBIENT_LOW_MILLI_C - 1)
    if chosen == "high_temp":
        return (AMBIENT_HIGH_MILLI_C + 1, 70_000)
    return (AMBIENT_LOW_MILLI_C, AMBIENT_HIGH_MILLI_C)


def rack_totals(store: Store, rack_id: object) -> Row:
    """Child-record figures derived from grade and safety rows."""
    return entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COUNT(*) FROM giga_grades"
            "   WHERE rack_id = ? AND status <> 'void') AS batches,"
            " (SELECT COUNT(*) FROM giga_grades"
            "   WHERE rack_id = ? AND status = 'verified')"
            "   AS verified_batches,"
            " (SELECT COUNT(*) FROM giga_grades"
            "   WHERE rack_id = ? AND status = 'recorded')"
            "   AS unverified_batches,"
            " (SELECT COALESCE(SUM(cells_count), 0) FROM giga_grades"
            "   WHERE rack_id = ? AND status <> 'void')"
            "   AS cells_aged,"
            " (SELECT COALESCE(MAX(cells_count), 0) FROM giga_grades"
            "   WHERE rack_id = ? AND status <> 'void')"
            "   AS largest_batch_cells,"
            " (SELECT COALESCE(AVG(aged_hours), 0) FROM giga_grades"
            "   WHERE rack_id = ? AND status = 'verified')"
            "   AS mean_aged_hours,"
            " (SELECT COUNT(*) FROM giga_safety_checks"
            "   WHERE rack_id = ? AND status <> 'void')"
            "   AS safety_checks,"
            " (SELECT COUNT(*) FROM giga_safety_checks"
            "   WHERE rack_id = ? AND status <> 'void'"
            "   AND result = 'fail') AS failed_checks",
            (rack_id,) * 8,
        )
    )


def present_rack(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    totals = rack_totals(store, row["id"])
    presented.update(
        entity.int_totals(
            totals,
            "batches",
            "verified_batches",
            "unverified_batches",
            "cells_aged",
            "largest_batch_cells",
            "safety_checks",
            "failed_checks",
        )
    )
    presented["mean_aged_hours"] = float(totals["mean_aged_hours"])
    presented["band_low_milli_c"] = int(row["setpoint_temp_milli_c"]) - int(
        row["tolerance_milli_c"]
    )
    presented["band_high_milli_c"] = int(row["setpoint_temp_milli_c"]) + int(
        row["tolerance_milli_c"]
    )
    presented["largest_batch_bp"] = ratio_bp(
        int(totals["largest_batch_cells"]), int(row["capacity_cells"])
    )
    return presented


get_rack = entity.derived_presenter(rack_row, present_rack)
