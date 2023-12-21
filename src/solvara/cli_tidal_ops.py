"""CLI for subsea inspections and marine-growth cleaning."""

from __future__ import annotations

from solvara import cli_fields as _cf
from solvara import tidal_ops, tidal_reports
from solvara.cli_common import Columns, SubParsers, command_group
from solvara.cli_tidal import _DEVICE_FILTER, _DEVICE_REQ

_E, _L, _R, _F = _cf.entity_command, _cf.list_command, _cf.read_command, _cf.field
REQ = _cf.REQ
mass, milli, money, opt, or_empty, percent = (
    _cf.mass,
    _cf.milli,
    _cf.money,
    _cf.opt,
    _cf.or_empty,
    _cf.percent,
)
lines_report_command = _cf.lines_report_command

_INSPECTION: Columns = [
    "code",
    "device",
    "site",
    "cable",
    "kind",
    "method",
    "scheduled_on",
    "status",
    "result",
    ("marine_growth_percent", "growth %"),
    "growth_exceeds_trigger",
    ("exposure_m", "exposure m"),
    "next_due_on",
]
_CLEANING: Columns = [
    "code",
    "device",
    "site",
    "method",
    "planned_on",
    "status",
    ("growth_before_percent", "before %"),
    ("growth_after_percent", "after %"),
    "growth_reduction_bp",
    ("removed_mass_kg", "removed kg"),
    ("cost_usd", "cost USD"),
    "downtime_minutes",
]
_CABLE_FILTER = _F("--cable", kw="cable_code")

_inspection_lines = _cf.report_lines(
    "{inspection_count} inspections as of {as_of}; {overdue_count} overdue, "
    "failed: {failed_inspections}, next-due overdue: {next_due_overdue}",
    ("by_kind", ["kind", "inspections", "completed", "overdue", "failed"]),
)
_cleaning_lines = _cf.report_lines(
    "{completed_count} completed cleanings removed {removed_mass_grams} g for "
    "{cost_usd} USD; {due_count} devices due: {due_devices}",
    (
        "by_method",
        ["method", "cleanings", "growth_reduction_bp", "removed_mass_grams", "cost_cents"],
    ),
    (
        "devices",
        ["device", "site", "cleaning_trigger_bp", "latest_growth_bp", "cleaned_since", "due"],
    ),
)


def _inspection_group(sub: SubParsers) -> None:
    unit = ("subsea_inspection", _INSPECTION)
    command_group(
        sub,
        "subseainspect",
        "mooring, cable and device subsea inspections",
        (
            _E(
                "add",
                "schedule a subsea inspection",
                *unit,
                tidal_ops.add_inspection,
                (
                    _F("code"),
                    _DEVICE_REQ,
                    _F("--kind", choices=tidal_ops.INSPECTION_KINDS, **REQ),
                    _F("--method", choices=tidal_ops.INSPECTION_METHODS, **REQ),
                    _F("--scheduled-on", **REQ),
                    _F("--cable", kw="cable_code"),
                    _cf.NOTE_FIELD,
                ),
            ),
            _L(
                "list",
                "list subsea inspections",
                "subsea_inspections",
                _INSPECTION,
                tidal_ops.list_inspections,
                (
                    _DEVICE_FILTER,
                    _cf.SITE_FILTER_FIELD,
                    _CABLE_FILTER,
                    _F("--status", choices=tidal_ops.INSPECTION_STATUSES),
                    _F("--kind", choices=tidal_ops.INSPECTION_KINDS),
                    _F("--result", choices=tidal_ops.INSPECTION_RESULTS),
                ),
            ),
            _R(
                "show",
                "show one subsea inspection",
                *unit,
                tidal_ops.get_inspection,
                _cf.CODE_ONLY_FIELDS,
            ),
            _cf.status_leaf(
                "status",
                "scheduled/completed (second person, findings)/cancelled",
                "subsea_inspection",
                tidal_ops.set_inspection_status,
                tidal_ops.INSPECTION_STATUSES,
                (
                    _cf.ON_FIELD,
                    _F("--result", choices=tidal_ops.INSPECTION_RESULTS),
                    _F(
                        "--marine-growth-percent",
                        kw="marine_growth_bp",
                        conv=opt(percent("marine_growth"), None),
                    ),
                    _F(
                        "--exposure-m",
                        kw="exposure_milli_m",
                        conv=opt(milli("exposure_m"), None),
                    ),
                    _F("--next-due-on"),
                    _F("--finding", conv=or_empty),
                ),
            ),
            lines_report_command(
                "report",
                "overdue, failed and next-due inspections",
                "subsea_inspection_report",
                tidal_reports.inspection_report,
                (
                    _F("--as-of", **REQ),
                    _cf.SITE_FILTER_FIELD,
                    _DEVICE_FILTER,
                    _F("--within-days", type=int, default=90),
                ),
                _inspection_lines,
                negative="has_attention",
            ),
        ),
    )


def _cleaning_group(sub: SubParsers) -> None:
    unit = ("marine_cleaning", _CLEANING)
    command_group(
        sub,
        "marineclean",
        "marine-growth cleaning, approval and completion actuals",
        (
            _E(
                "add",
                "plan a marine-growth cleaning",
                *unit,
                tidal_ops.add_cleaning,
                (
                    _F("code"),
                    _DEVICE_REQ,
                    _F("--method", choices=tidal_ops.CLEANING_METHODS, **REQ),
                    _F("--planned-on", **REQ),
                    _cf.NOTE_FIELD,
                ),
            ),
            _L(
                "list",
                "list marine cleanings",
                "marine_cleanings",
                _CLEANING,
                tidal_ops.list_cleanings,
                (
                    _DEVICE_FILTER,
                    _cf.SITE_FILTER_FIELD,
                    _F("--status", choices=tidal_ops.CLEANING_STATUSES),
                    _F("--method", choices=tidal_ops.CLEANING_METHODS),
                ),
            ),
            _R(
                "show",
                "show one marine cleaning",
                *unit,
                tidal_ops.get_cleaning,
                _cf.CODE_ONLY_FIELDS,
            ),
            _cf.status_leaf(
                "status",
                "planned/approved (second person)/completed (third hand)/cancelled",
                "marine_cleaning",
                tidal_ops.set_cleaning_status,
                tidal_ops.CLEANING_STATUSES,
                (
                    _cf.ON_FIELD,
                    _F(
                        "--growth-before-percent",
                        kw="growth_before_bp",
                        conv=opt(percent("growth_before"), None),
                    ),
                    _F(
                        "--growth-after-percent",
                        kw="growth_after_bp",
                        conv=opt(percent("growth_after"), None),
                    ),
                    _F(
                        "--removed-mass-kg",
                        kw="removed_mass_grams",
                        conv=opt(mass("removed_mass_kg"), None),
                    ),
                    _F("--cost-usd", kw="cost_cents", conv=opt(money("cost"), None)),
                    _F("--downtime-minutes", type=int),
                ),
            ),
            lines_report_command(
                "report",
                "completed cleaning economics and devices due",
                "marine_cleaning_report",
                tidal_reports.cleaning_report,
                (_F("--as-of", **REQ), _cf.SITE_FILTER_FIELD, _DEVICE_FILTER),
                _cleaning_lines,
                negative="has_due",
            ),
        ),
    )


def register(sub: SubParsers) -> None:
    _inspection_group(sub)
    _cleaning_group(sub)
