"""CLI for agrivoltaics and dual land use.

Split from ``cli_agri`` at the head seam: field specs and report-line declarations
live here; mutations stay in ``cli_agri``, which
import surface.
"""

from __future__ import annotations

from solvara import cli_fields as _cf
from solvara.cli_common import Columns

_E, _L, _R, _F = _cf.entity_command, _cf.list_command, _cf.read_command, _cf.field
REQ = _cf.REQ
milli, money, opt, or_empty, percent = _cf.milli, _cf.money, _cf.opt, _cf.or_empty, _cf.percent
lines_report_command = _cf.lines_report_command

_PLOT: Columns = [
    "code",
    "parcel",
    "site",
    "plot_kind",
    ("area_ha", "area ha"),
    "array_coverage_bp",
    "min_light_bp",
    "landowner",
    "revenue_share_bp",
    "status",
    "live_cycles",
    "landowner_outstanding_cents",
]
_CYCLE: Columns = [
    "code",
    "plot",
    "crop_name",
    "season_year",
    "sown_on",
    "expected_harvest_on",
    ("reference_yield_t_ha", "ref t/ha"),
    ("actual_yield_t_ha", "actual t/ha"),
    "yield_ratio_bp",
    "status",
]
_LIGHT: Columns = [
    "code",
    "plot",
    "starts_on",
    "ends_on",
    "tracker_mode",
    "shade_bp",
    "light_share_bp",
    "meets_min_light",
    "status",
    "approved_by",
]
_SOIL: Columns = [
    "code",
    "plot",
    "recorded_on",
    "moisture_bp",
    "below_target",
    ("irrigation_mm", "irrigation mm"),
    ("rainfall_mm", "rainfall mm"),
    "method",
    "status",
    "verified_by",
]
_ROTATION: Columns = [
    "code",
    "plot",
    "paddock",
    "livestock_type",
    "head_count",
    "starts_on",
    "ends_on",
    "stocking_milli_head_ha",
    "status",
]
_SHARE: Columns = [
    "code",
    "plot",
    "landowner",
    "period_start",
    "period_end",
    ("gross_revenue", "gross"),
    ("crop_revenue", "crop"),
    "share_bp",
    ("landowner_due", "due"),
    "status",
]
_PLOT_REQ, _PLOT_FILTER = _cf.ref_fields("plot")


_compliance_lines = _cf.report_lines(
    "{compliant_count} of {plot_count} active plots compliant as of {as_of};"
    " {violation_count} violations",
    (
        "plots",
        [
            "plot",
            "site",
            "plot_kind",
            "light_share_bp",
            "moisture_bp",
            "yield_ratio_bp",
            "compliant",
        ],
    ),
    extra=lambda report: [
        f"{plot['plot']}: {', '.join(plot['violations'])}"
        for plot in report["plots"]
        if plot["violations"]
    ],
)


_yield_lines = _cf.report_lines(
    "{harvested_cycles} harvested cycles, mean yield ratio {mean_yield_ratio_bp} bp, total "
    "{total_yield_t} t; {below_promise_count} below promise",
    (
        "cycles",
        [
            "cycle",
            "plot",
            "crop_name",
            "actual_yield_t_ha",
            "reference_yield_t_ha",
            "yield_ratio_bp",
        ],
    ),
)


_water_lines = _cf.report_lines(
    "{verified_records} verified soil records, mean moisture {mean_moisture_bp} bp, "
    "irrigation {irrigation_milli_mm} milli-mm, rainfall {rainfall_milli_mm} milli-mm; "
    "{below_target_count} below target",
    (
        "by_plot",
        ["plot", "records", "mean_moisture_bp", "below_target_count", "irrigation_milli_mm"],
    ),
)


_ledger_lines = _cf.report_lines(
    "{count} revenue shares; settled {settled_cents} cents, outstanding {outstanding_cents} "
    "cents ({settled_share_bp} bp settled)",
    ("entries", ["date", "code", "plot", "landowner", "landowner_due", "status"]),
)
