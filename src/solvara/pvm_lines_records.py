"""PV module production lines and their process stations.

Split from ``pvm_lines`` at the head seam: register constants, spec and read helpers
live here; mutations stay in ``pvm_lines``, which
import surface.
"""

from __future__ import annotations

from solvara import entity, validate
from solvara.entity_lifecycle import (
    DRAFT_ACTIVE_LIFECYCLE,
    PLANNED_ACTIVE_LIFECYCLE,
)
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.units import ratio_bp

TECHNOLOGIES = ("mono_perc", "topcon", "hjt", "backcontact", "thin_film")
LINE_STATUSES = entity.DRAFT_ACTIVE_STATUSES
LINE_TRANSITIONS = DRAFT_ACTIVE_LIFECYCLE
STATION_KINDS = (
    "cell_sorting",
    "stringer",
    "layup",
    "laminator",
    "framing",
    "junction_box",
    "flash_test",
    "el_inspection",
    "packing",
)
STATION_STATUSES = entity.PLANNED_STATUSES
STATION_TRANSITIONS = PLANNED_ACTIVE_LIFECYCLE

_LINE_SELECT = (
    "SELECT pvm_lines.*, sites.code AS site_code FROM pvm_lines"
    " JOIN sites ON sites.id = pvm_lines.site_id"
)
_LINE_SPEC: entity.Spec = (
    "code",
    ("site", "site_code"),
    "name",
    "technology",
    "capacity_modules_per_day",
    "target_yield_bp",
    entity.bp_field("target_yield_percent", "target_yield_bp"),
    "status",
    "opened_on",
    "created_by",
    *entity.SPEC_TAIL,
)
line_row = entity.row_lookup(_LINE_SELECT, "pvm_lines", "production line")

_STATION_SELECT = (
    "SELECT pvm_stations.*, pvm_lines.code AS line_code,"
    " pvm_lines.status AS line_status, sites.code AS site_code"
    " FROM pvm_stations"
    " JOIN pvm_lines ON pvm_lines.id = pvm_stations.line_id"
    " JOIN sites ON sites.id = pvm_lines.site_id"
)
_STATION_SPEC: entity.Spec = (
    "code",
    ("line", "line_code"),
    ("site", "site_code"),
    "name",
    "kind",
    "sequence",
    "throughput_per_hour",
    "status",
    "created_by",
    *entity.SPEC_TAIL,
)
station_row = entity.row_lookup(_STATION_SELECT, "pvm_stations", "station")

require_active_line = entity.status_guard(
    line_row,
    "production line",
    forbidden={"retired": ("line_retired", "is retired")},
    required=("active", "line_not_active", "; production needs an active line"),
)
require_live_station = entity.status_guard(
    station_row,
    "station",
    forbidden={"retired": ("station_retired", "is retired")},
)


def present_line(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _LINE_SPEC)
    totals = entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COUNT(*) FROM pvm_stations WHERE line_id = ?"
            "   AND status != 'retired') AS stations,"
            " (SELECT COUNT(*) FROM pvm_stations WHERE line_id = ?"
            "   AND status = 'active') AS active_stations,"
            " (SELECT COUNT(*) FROM pvm_batches WHERE line_id = ?)"
            "   AS batches,"
            " (SELECT COUNT(*) FROM pvm_batches WHERE line_id = ?"
            "   AND status IN ('in_production','qc_hold')) AS open_batches,"
            " (SELECT COALESCE(SUM(planned_modules), 0) FROM pvm_batches"
            "   WHERE line_id = ? AND status != 'cancelled')"
            "   AS planned_modules,"
            " (SELECT COALESCE(SUM(passed_modules), 0) FROM pvm_flash_tests"
            "   JOIN pvm_batches ON pvm_batches.id = pvm_flash_tests.batch_id"
            "   WHERE pvm_batches.line_id = ?"
            "   AND pvm_flash_tests.status = 'verified') AS passed_modules,"
            " (SELECT COALESCE(SUM(sample_modules), 0) FROM pvm_flash_tests"
            "   JOIN pvm_batches ON pvm_batches.id = pvm_flash_tests.batch_id"
            "   WHERE pvm_batches.line_id = ?"
            "   AND pvm_flash_tests.status = 'verified') AS tested_modules",
            (row["id"],) * 7,
        )
    )
    presented.update(
        entity.int_totals(
            totals,
            "stations",
            "active_stations",
            "batches",
            "open_batches",
            "planned_modules",
            "passed_modules",
            "tested_modules",
        )
    )
    presented["yield_bp"] = ratio_bp(presented["passed_modules"], presented["tested_modules"])
    presented["yield_below_target"] = bool(
        presented["yield_bp"] is not None and presented["yield_bp"] < int(row["target_yield_bp"])
    )
    return presented


get_line = entity.derived_presenter(line_row, present_line)
list_lines = entity.presenting_lister(
    "list_lines",
    _LINE_SELECT,
    _LINE_SPEC,
    "pvm_lines.code",
    (
        ("site_code", "sites.code", validate.optional_code),
        ("status", "pvm_lines.status", validate.choice_filter(LINE_STATUSES, "status")),
        (
            "technology",
            "pvm_lines.technology",
            validate.choice_filter(TECHNOLOGIES, "technology"),
        ),
    ),
    get_line,
)
