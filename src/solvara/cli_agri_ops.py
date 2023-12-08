"""CLI for agrivoltaic soil records, grazing rotations, revenue share.

Split from ``cli_agri`` (plots, crop cycles, light schedules) at the
operations seam; shared columns and field specs are imported from
there so the two halves present identically.
"""

from __future__ import annotations

from solvara import agri_grazing, agri_ops, agri_reports, agri_revenue
from solvara import cli_fields as _cf
from solvara.cli_agri import (
    _PLOT_FILTER,
    _PLOT_REQ,
    _ROTATION,
    _SHARE,
    _SOIL,
    _ledger_lines,
    _water_lines,
)
from solvara.cli_common import SubParsers, command_group

_E, _L, _R, _F = _cf.entity_command, _cf.list_command, _cf.read_command, _cf.field
REQ = _cf.REQ
milli, money, percent = _cf.milli, _cf.money, _cf.percent
lines_report_command = _cf.lines_report_command


def _soil_group(sub: SubParsers) -> None:
    unit = ("soil_record", _SOIL)
    command_group(
        sub,
        "soilrec",
        "soil moisture and irrigation records",
        (
            _E(
                "add",
                "record soil moisture, irrigation and rainfall",
                *unit,
                agri_ops.add_soil,
                (
                    _F("code"),
                    _PLOT_REQ,
                    _F("--recorded-on", **REQ),
                    _F("--moisture-percent", kw="moisture_bp", conv=percent("moisture"), **REQ),
                    _F(
                        "--irrigation-mm",
                        kw="irrigation_milli_mm",
                        conv=milli("irrigation_mm"),
                        **REQ,
                    ),
                    _F("--rainfall-mm", kw="rainfall_milli_mm", conv=milli("rainfall_mm"), **REQ),
                    _F(
                        "--soil-temp-c",
                        kw="soil_temp_milli_c",
                        conv=milli("soil_temp_c"),
                        **REQ,
                    ),
                    _F("--method", choices=agri_ops.SOIL_METHODS, **REQ),
                    _cf.NOTE_FIELD,
                ),
            ),
            _L(
                "list",
                "list soil records against the moisture target",
                "soil_records",
                _SOIL,
                agri_ops.list_soil,
                (
                    _PLOT_FILTER,
                    _cf.SITE_FILTER_FIELD,
                    _F("--status", choices=agri_ops.SOIL_STATUSES),
                    _F("--method", choices=agri_ops.SOIL_METHODS),
                ),
            ),
            _R("show", "show one soil record", *unit, agri_ops.get_soil, _cf.CODE_ONLY_FIELDS),
            _cf.status_leaf(
                "status",
                "recorded/verified (second person)/void",
                "soil_record",
                agri_ops.set_soil_status,
                agri_ops.SOIL_STATUSES,
                (_cf.ON_FIELD,),
            ),
            lines_report_command(
                "water-report",
                "verified moisture and irrigation totals per plot",
                "water_report",
                agri_reports.water_report,
                (
                    _cf.SITE_FILTER_FIELD,
                    _PLOT_FILTER,
                    _F("--from", dest="from_on", kw="from_on"),
                    _F("--to", dest="to_on", kw="to_on"),
                ),
                _water_lines,
                negative="has_below_target",
            ),
        ),
    )


def _rotation_group(sub: SubParsers) -> None:
    unit = ("grazing_rotation", _ROTATION)
    command_group(
        sub,
        "grazerot",
        "grazing rotations under the arrays",
        (
            _E(
                "add",
                "plan a grazing rotation on a livestock/mixed plot",
                *unit,
                agri_grazing.add_rotation,
                (
                    _F("code"),
                    _PLOT_REQ,
                    _F("--paddock", **REQ),
                    _F("--livestock-type", **REQ),
                    _F("--head-count", type=int, **REQ),
                    _F("--starts-on", **REQ),
                    _F("--ends-on", **REQ),
                    _cf.NOTE_FIELD,
                ),
            ),
            _L(
                "list",
                "list grazing rotations with stocking density",
                "grazing_rotations",
                _ROTATION,
                agri_grazing.list_rotations,
                (
                    _PLOT_FILTER,
                    _cf.SITE_FILTER_FIELD,
                    _F("--status", choices=agri_ops.ROTATION_STATUSES),
                    _F("--livestock-type"),
                ),
            ),
            _R(
                "show",
                "show one grazing rotation",
                *unit,
                agri_grazing.get_rotation,
                _cf.CODE_ONLY_FIELDS,
            ),
            _cf.status_leaf(
                "status",
                "planned/active/completed/cancelled",
                "grazing_rotation",
                agri_grazing.set_rotation_status,
                agri_ops.ROTATION_STATUSES,
                (_cf.ON_FIELD,),
            ),
        ),
    )


def _share_group(sub: SubParsers) -> None:
    unit = ("revenue_share", _SHARE)
    command_group(
        sub,
        "revshare",
        "landowner revenue-share settlements",
        (
            _E(
                "add",
                "draft a revenue-share settlement for a period",
                *unit,
                agri_revenue.add_share,
                (
                    _F("code"),
                    _PLOT_REQ,
                    _F("--period-start", **REQ),
                    _F("--period-end", **REQ),
                    _F(
                        "--gross-revenue",
                        kw="gross_revenue_cents",
                        conv=money("gross_revenue"),
                        **REQ,
                    ),
                    _F(
                        "--crop-revenue",
                        kw="crop_revenue_cents",
                        conv=money("crop_revenue"),
                        **REQ,
                    ),
                    _cf.NOTE_FIELD,
                ),
            ),
            _L(
                "list",
                "list revenue-share settlements",
                "revenue_shares",
                _SHARE,
                agri_revenue.list_shares,
                (
                    _PLOT_FILTER,
                    _cf.SITE_FILTER_FIELD,
                    _F("--status", choices=agri_revenue.SHARE_STATUSES),
                    _F("--landowner"),
                ),
            ),
            _R(
                "show",
                "show one revenue share",
                *unit,
                agri_revenue.get_share,
                _cf.CODE_ONLY_FIELDS,
            ),
            _cf.status_leaf(
                "status",
                "draft/confirmed (second person)/settled (third hand)/void",
                "revenue_share",
                agri_revenue.set_share_status,
                agri_revenue.SHARE_STATUSES,
                (_cf.ON_FIELD,),
            ),
            lines_report_command(
                "ledger",
                "revenue-share ledger with due and settled totals",
                "revenue_ledger",
                agri_reports.revenue_ledger,
                (
                    _cf.SITE_FILTER_FIELD,
                    _PLOT_FILTER,
                    _F("--status", choices=agri_revenue.SHARE_STATUSES),
                ),
                _ledger_lines,
                negative="has_outstanding",
            ),
        ),
    )


def register(sub: SubParsers) -> None:
    _soil_group(sub)
    _rotation_group(sub)
    _share_group(sub)
