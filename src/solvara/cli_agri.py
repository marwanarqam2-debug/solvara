"""CLI for agrivoltaics and dual land use."""

from __future__ import annotations

from solvara import agri_cycles, agri_ops, agri_reports, agrivoltaics
from solvara import cli_fields as _cf
from solvara.cli_common import Columns, SubParsers, command_group
from solvara.render import Payload

_E, _L, _R, _F = _cf.entity_command, _cf.list_command, _cf.read_command, _cf.field
REQ = _cf.REQ
milli, money, opt, or_empty, percent = _cf.milli, _cf.money, _cf.opt, _cf.or_empty, _cf.percent
lines_report_command = _cf.lines_report_command
headline_lines = _cf.headline_lines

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
_NOTE = _F("--note", conv=or_empty)
_ON = _F("--on")
_CODE_ONLY = (_F("code"),)
_SITE_FILTER = _F("--site", kw="site_code")
_PLOT_REQ = _F("--plot", kw="plot_code", **REQ)
_PLOT_FILTER = _F("--plot", kw="plot_code")


def _compliance_lines(report: Payload) -> list[str]:
    lines = headline_lines(
        f"{report['compliant_count']} of {report['plot_count']} active plots compliant"
        f" as of {report['as_of']}; {report['violation_count']} violations",
        (
            list(report["plots"]),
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
    )
    lines += [
        f"{plot['plot']}: {', '.join(plot['violations'])}"
        for plot in report["plots"]
        if plot["violations"]
    ]
    return lines


def _yield_lines(report: Payload) -> list[str]:
    return headline_lines(
        f"{report['harvested_cycles']} harvested cycles, mean yield ratio"
        f" {report['mean_yield_ratio_bp']} bp, total {report['total_yield_t']} t;"
        f" {report['below_promise_count']} below promise",
        (
            list(report["cycles"]),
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


def _water_lines(report: Payload) -> list[str]:
    return headline_lines(
        f"{report['verified_records']} verified soil records, mean moisture"
        f" {report['mean_moisture_bp']} bp, irrigation"
        f" {report['irrigation_milli_mm']} milli-mm, rainfall"
        f" {report['rainfall_milli_mm']} milli-mm;"
        f" {report['below_target_count']} below target",
        (
            list(report["by_plot"]),
            ["plot", "records", "mean_moisture_bp", "below_target_count", "irrigation_milli_mm"],
        ),
    )


def _ledger_lines(report: Payload) -> list[str]:
    return headline_lines(
        f"{report['count']} revenue shares; settled {report['settled_cents']} cents,"
        f" outstanding {report['outstanding_cents']} cents"
        f" ({report['settled_share_bp']} bp settled)",
        (
            list(report["entries"]),
            ["date", "code", "plot", "landowner", "landowner_due", "status"],
        ),
    )


def _plot_group(sub: SubParsers) -> None:
    unit = ("dual_use_plot", _PLOT)
    command_group(
        sub,
        "dualplot",
        "dual-use agrivoltaic plot register and compliance",
        (
            _E(
                "add",
                "register a dual-use plot on a parcel",
                *unit,
                agrivoltaics.add_plot,
                (
                    _F("code"),
                    _F("--parcel", kw="parcel_code", **REQ),
                    _F("--kind", kw="plot_kind", choices=agrivoltaics.PLOT_KINDS, **REQ),
                    _F("--area-ha", kw="area_milli_ha", conv=milli("area_ha"), **REQ),
                    _F(
                        "--array-coverage-percent",
                        kw="array_coverage_bp",
                        conv=percent("array_coverage"),
                        **REQ,
                    ),
                    _F(
                        "--panel-height-m",
                        kw="panel_height_milli_m",
                        conv=milli("panel_height_m"),
                        **REQ,
                    ),
                    _F("--min-light-percent", kw="min_light_bp", conv=percent("min_light"), **REQ),
                    _F(
                        "--target-moisture-percent",
                        kw="target_moisture_bp",
                        conv=percent("target_moisture"),
                        **REQ,
                    ),
                    _F(
                        "--min-yield-ratio-percent",
                        kw="min_yield_ratio_bp",
                        conv=percent("min_yield_ratio"),
                        **REQ,
                    ),
                    _F("--landowner", **REQ),
                    _F(
                        "--revenue-share-percent",
                        kw="revenue_share_bp",
                        conv=percent("revenue_share"),
                        **REQ,
                    ),
                    _F("--asset", kw="asset_code"),
                    _NOTE,
                ),
            ),
            _L(
                "list",
                "list dual-use plots with activity rollups",
                "dual_use_plots",
                _PLOT,
                agrivoltaics.list_plots,
                (
                    _F("--parcel", kw="parcel_code"),
                    _SITE_FILTER,
                    _F("--status", choices=agrivoltaics.PLOT_STATUSES),
                    _F("--kind", kw="plot_kind", choices=agrivoltaics.PLOT_KINDS),
                ),
            ),
            _R("show", "show one dual-use plot", *unit, agrivoltaics.get_plot, _CODE_ONLY),
            _cf.status_leaf(
                "status",
                "draft/active/suspended/retired",
                "dual_use_plot",
                agrivoltaics.set_plot_status,
                agrivoltaics.PLOT_STATUSES,
            ),
            lines_report_command(
                "compliance",
                "dual-use compliance against each plot's promises",
                "dual_use_compliance",
                agri_reports.compliance_report,
                (_F("--as-of", **REQ), _SITE_FILTER, _PLOT_FILTER),
                _compliance_lines,
                negative="has_violations",
            ),
        ),
    )


def _cycle_group(sub: SubParsers) -> None:
    unit = ("crop_cycle", _CYCLE)
    command_group(
        sub,
        "cropcycle",
        "crop cycles and yield against reference",
        (
            _E(
                "add",
                "plan a crop cycle on an active plot",
                *unit,
                agri_cycles.add_cycle,
                (
                    _F("code"),
                    _PLOT_REQ,
                    _F("--crop", kw="crop_name", **REQ),
                    _F("--season-year", type=int, **REQ),
                    _F("--sown-on", **REQ),
                    _F("--expected-harvest-on", **REQ),
                    _F(
                        "--reference-yield-t-ha",
                        kw="reference_yield_milli_t_ha",
                        conv=milli("reference_yield_t_ha"),
                        **REQ,
                    ),
                    _NOTE,
                ),
            ),
            _L(
                "list",
                "list crop cycles with yield ratios",
                "crop_cycles",
                _CYCLE,
                agri_cycles.list_cycles,
                (
                    _PLOT_FILTER,
                    _SITE_FILTER,
                    _F("--status", choices=agrivoltaics.CYCLE_STATUSES),
                    _F("--crop", kw="crop_name"),
                ),
            ),
            _R("show", "show one crop cycle", *unit, agri_cycles.get_cycle, _CODE_ONLY),
            _cf.status_leaf(
                "status",
                "planned/sown/growing/harvested (second person)/failed/cancelled",
                "crop_cycle",
                agri_cycles.set_cycle_status,
                agrivoltaics.CYCLE_STATUSES,
                (
                    _ON,
                    _F(
                        "--actual-yield-t-ha",
                        kw="actual_yield_milli_t_ha",
                        conv=opt(milli("actual_yield_t_ha"), None),
                    ),
                ),
            ),
            lines_report_command(
                "yield-report",
                "harvested yield versus reference by plot and crop",
                "yield_report",
                agri_reports.yield_report,
                (_SITE_FILTER, _PLOT_FILTER, _F("--season-year", type=int)),
                _yield_lines,
                negative="has_below_promise",
            ),
        ),
    )


def _light_group(sub: SubParsers) -> None:
    unit = ("light_schedule", _LIGHT)
    command_group(
        sub,
        "lightsched",
        "shading and light-sharing schedules",
        (
            _E(
                "add",
                "draft a light-sharing schedule",
                *unit,
                agri_ops.add_light,
                (
                    _F("code"),
                    _PLOT_REQ,
                    _F("--starts-on", **REQ),
                    _F("--ends-on", **REQ),
                    _F("--tracker-mode", choices=agri_ops.TRACKER_MODES, **REQ),
                    _F("--shade-percent", kw="shade_bp", conv=percent("shade"), **REQ),
                    _F(
                        "--light-share-percent",
                        kw="light_share_bp",
                        conv=percent("light_share"),
                        **REQ,
                    ),
                    _NOTE,
                ),
            ),
            _L(
                "list",
                "list light schedules against the plot promise",
                "light_schedules",
                _LIGHT,
                agri_ops.list_lights,
                (
                    _PLOT_FILTER,
                    _SITE_FILTER,
                    _F("--status", choices=agri_ops.LIGHT_STATUSES),
                    _F("--tracker-mode", choices=agri_ops.TRACKER_MODES),
                ),
            ),
            _R("show", "show one light schedule", *unit, agri_ops.get_light, _CODE_ONLY),
            _cf.status_leaf(
                "status",
                "draft/active (second-person approval)/superseded/cancelled",
                "light_schedule",
                agri_ops.set_light_status,
                agri_ops.LIGHT_STATUSES,
                (_ON,),
            ),
        ),
    )


def register(sub: SubParsers) -> None:
    from solvara import cli_agri_ops

    _plot_group(sub)
    _cycle_group(sub)
    _light_group(sub)
    cli_agri_ops.register(sub)
