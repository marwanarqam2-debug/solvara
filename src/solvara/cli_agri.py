"""CLI for agrivoltaics and dual land use."""

from __future__ import annotations  # noqa: I001

from solvara import agri_cycles, agri_ops, agri_reports, agrivoltaics
from solvara import cli_fields as _cf
from solvara.cli_common import SubParsers, command_group

from solvara.cli_agri_fields import (
    _E as _E,
    _L as _L,
    _R as _R,
    _F as _F,
    REQ as REQ,
    milli as milli,
    money as money,
    opt as opt,
    or_empty as or_empty,
    percent as percent,
    lines_report_command as lines_report_command,
    _PLOT as _PLOT,
    _CYCLE as _CYCLE,
    _LIGHT as _LIGHT,
    _SOIL as _SOIL,
    _ROTATION as _ROTATION,
    _SHARE as _SHARE,
    _PLOT_REQ as _PLOT_REQ,
    _PLOT_FILTER as _PLOT_FILTER,
    _compliance_lines as _compliance_lines,
    _yield_lines as _yield_lines,
    _water_lines as _water_lines,
    _ledger_lines as _ledger_lines,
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
                    _cf.NOTE_FIELD,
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
                    _cf.SITE_FILTER_FIELD,
                    _F("--status", choices=agrivoltaics.PLOT_STATUSES),
                    _F("--kind", kw="plot_kind", choices=agrivoltaics.PLOT_KINDS),
                ),
            ),
            _R(
                "show", "show one dual-use plot", *unit, agrivoltaics.get_plot, _cf.CODE_ONLY_FIELDS
            ),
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
                (_F("--as-of", **REQ), _cf.SITE_FILTER_FIELD, _PLOT_FILTER),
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
                    _cf.NOTE_FIELD,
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
                    _cf.SITE_FILTER_FIELD,
                    _F("--status", choices=agrivoltaics.CYCLE_STATUSES),
                    _F("--crop", kw="crop_name"),
                ),
            ),
            _R("show", "show one crop cycle", *unit, agri_cycles.get_cycle, _cf.CODE_ONLY_FIELDS),
            _cf.status_leaf(
                "status",
                "planned/sown/growing/harvested (second person)/failed/cancelled",
                "crop_cycle",
                agri_cycles.set_cycle_status,
                agrivoltaics.CYCLE_STATUSES,
                (
                    _cf.ON_FIELD,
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
                (_cf.SITE_FILTER_FIELD, _PLOT_FILTER, _F("--season-year", type=int)),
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
                    _cf.NOTE_FIELD,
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
                    _cf.SITE_FILTER_FIELD,
                    _F("--status", choices=agri_ops.LIGHT_STATUSES),
                    _F("--tracker-mode", choices=agri_ops.TRACKER_MODES),
                ),
            ),
            _R("show", "show one light schedule", *unit, agri_ops.get_light, _cf.CODE_ONLY_FIELDS),
            _cf.status_leaf(
                "status",
                "draft/active (second-person approval)/superseded/cancelled",
                "light_schedule",
                agri_ops.set_light_status,
                agri_ops.LIGHT_STATUSES,
                (_cf.ON_FIELD,),
            ),
        ),
    )


def register(sub: SubParsers) -> None:
    from solvara import cli_agri_ops

    _plot_group(sub)
    _cycle_group(sub)
    _light_group(sub)
    cli_agri_ops.register(sub)
