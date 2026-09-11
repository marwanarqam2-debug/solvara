"""Pilot lines: where a perovskite top cell meets its bottom cell.

Split from ``ptan_lines`` at the head seam: register constants, spec and read helpers
live here; mutations stay in ``ptan_lines``, which
import surface.
"""

from __future__ import annotations

from solvara import entity, validate
from solvara.render import Payload
from solvara.store import Row, Store

BOTTOM_CELLS = ("silicon_heterojunction", "silicon_topcon", "cigs")
COATING_METHODS = ("slot_die", "blade", "vapour", "hybrid")
LINE_STATUSES = ("draft", "active", "suspended", "retired")
LINE_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("active", "retired"),
    "active": ("suspended", "retired"),
    "suspended": ("active", "retired"),
    "retired": (),
}
OPEN_STATUSES = ("draft", "active", "suspended")
# Widest substrate each coating method credibly coats, mm.
MAX_WIDTH_MM = {"slot_die": 1_200, "blade": 600, "vapour": 800, "hybrid": 1_000}
# Most substrates each method credibly coats per day.
MAX_THROUGHPUT = {"slot_die": 2_000, "blade": 500, "vapour": 800, "hybrid": 1_500}
# Tightest uniformity ceiling each method may promise, bp: a
# blade dragged over a wide substrate does not hold slot-die
# thickness control, whatever the brochure says.
MAX_UNIFORMITY_BP = {"slot_die": 300, "blade": 600, "vapour": 400, "hybrid": 350}
# Yield floor a line must demand per method, bp.
MIN_YIELD_FLOOR_BP = {"slot_die": 8_000, "blade": 7_000, "vapour": 7_500, "hybrid": 8_000}
# Efficiency target floor per bottom cell, bp: the tandem must
# beat what its bottom cell already does alone.
MIN_TARGET_EFFICIENCY_BP = {
    "silicon_heterojunction": 2_700,
    "silicon_topcon": 2_600,
    "cigs": 2_200,
}
# Widest absorber thickness window a line may declare, nm: a
# window that admits anything judges nothing.
MAX_THICKNESS_WINDOW_NM = 800

require_range = validate.range_checker("ptan")

_SELECT = (
    "SELECT ptan_lines.*, sites.code AS site_code"
    " FROM ptan_lines"
    " JOIN sites ON sites.id = ptan_lines.site_id"
)
_SPEC: entity.Spec = (
    "code",
    ("site", "site_code"),
    "programme_ref",
    "line_ref",
    "bottom_cell",
    "coating_method",
    "status",
    "commissioned_on",
    "substrate_width_mm",
    "throughput_wafers_day",
    "target_efficiency_bp",
    "min_yield_bp",
    "max_uniformity_bp",
    "min_thickness_nm",
    "max_thickness_nm",
    "created_by",
    "approved_by",
    "approved_on",
    "retired_by",
    "retired_on",
    *entity.SPEC_TAIL,
)
line_row = entity.row_lookup(_SELECT, "ptan_lines", "pilot line", "ptan_line_not_found")


def width_cap_mm(coating_method: str) -> int:
    """Widest substrate the coating method credibly coats."""
    return MAX_WIDTH_MM[validate.require_choice(coating_method, COATING_METHODS, "coating_method")]


def throughput_cap(coating_method: str) -> int:
    """Most substrates the method credibly coats per day."""
    return MAX_THROUGHPUT[
        validate.require_choice(coating_method, COATING_METHODS, "coating_method")
    ]


def uniformity_cap_bp(coating_method: str) -> int:
    """Tightest uniformity ceiling the method may promise."""
    return MAX_UNIFORMITY_BP[
        validate.require_choice(coating_method, COATING_METHODS, "coating_method")
    ]


def yield_floor_bp(coating_method: str) -> int:
    """Yield floor a line using the method must demand."""
    return MIN_YIELD_FLOOR_BP[
        validate.require_choice(coating_method, COATING_METHODS, "coating_method")
    ]


def target_floor_bp(bottom_cell: str) -> int:
    """Efficiency target floor for the bottom cell."""
    return MIN_TARGET_EFFICIENCY_BP[
        validate.require_choice(bottom_cell, BOTTOM_CELLS, "bottom_cell")
    ]


def line_totals(store: Store, line_id: object) -> Row:
    """Child-record figures derived from run, batch, check rows."""
    return entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COUNT(*) FROM ptan_coating_runs"
            "   WHERE line_id = ? AND status <> 'void') AS runs,"
            " (SELECT COUNT(*) FROM ptan_coating_runs"
            "   WHERE line_id = ? AND status = 'verified')"
            "   AS verified_runs,"
            " (SELECT COUNT(*) FROM ptan_coating_runs"
            "   WHERE line_id = ? AND status = 'recorded')"
            "   AS unverified_runs,"
            " (SELECT COUNT(*) FROM ptan_coating_runs"
            "   WHERE line_id = ? AND status <> 'void'"
            "   AND result = 'fail') AS failed_runs,"
            " (SELECT MAX(coated_on) FROM ptan_coating_runs"
            "   WHERE line_id = ? AND status <> 'void')"
            "   AS last_run_on,"
            " (SELECT COUNT(*) FROM ptan_batches"
            "   WHERE line_id = ? AND status = 'approved')"
            "   AS approved_batches,"
            " (SELECT COUNT(*) FROM ptan_batches"
            "   WHERE line_id = ? AND status <> 'rejected')"
            "   AS batches,"
            " (SELECT COUNT(*) FROM ptan_batches"
            "   WHERE line_id = ? AND status <> 'rejected'"
            "   AND result = 'fail') AS failed_batches,"
            " (SELECT MAX(efficiency_bp) FROM ptan_batches"
            "   WHERE line_id = ? AND status = 'approved')"
            "   AS best_efficiency_bp,"
            " (SELECT COUNT(*) FROM ptan_stability_checks"
            "   WHERE line_id = ? AND status <> 'void') AS checks,"
            " (SELECT COUNT(*) FROM ptan_stability_checks"
            "   WHERE line_id = ? AND status = 'recorded')"
            "   AS unverified_checks,"
            " (SELECT COUNT(*) FROM ptan_stability_checks"
            "   WHERE line_id = ? AND status <> 'void'"
            "   AND result = 'fail') AS failed_checks",
            (line_id,) * 12,
        )
    )


def present_line(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    totals = line_totals(store, row["id"])
    presented.update(
        entity.int_totals(
            totals,
            "runs",
            "verified_runs",
            "unverified_runs",
            "failed_runs",
            "approved_batches",
            "batches",
            "failed_batches",
            "checks",
            "unverified_checks",
            "failed_checks",
        )
    )
    presented["last_run_on"] = totals["last_run_on"]
    presented["best_efficiency_bp"] = totals["best_efficiency_bp"]
    presented["unverified_count"] = int(totals["unverified_runs"]) + int(
        totals["unverified_checks"]
    )
    return presented


get_line = entity.derived_presenter(line_row, present_line)
