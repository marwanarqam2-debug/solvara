"""CLI for CSP mirror washing, reflectivity and output records.

Split from ``cli_csp_ops`` (fluid and dispatch) at the field seam;
shared field specs are imported from ``cli_csp`` so every CSP
command group presents identically.
"""

from __future__ import annotations

from solvara import cli_fields as _cf
from solvara import csp_mirrors, csp_output, csp_reports
from solvara.cli_common import Columns, SubParsers, command_group
from solvara.cli_csp import _CODE_ONLY, _NOTE, _ON, _PLANT_FILTER, _SITE_FILTER
from solvara.cli_csp_ops import _FROM_TO
from solvara.render import Payload

_E, _L, _R, _F = _cf.entity_command, _cf.list_command, _cf.read_command, _cf.field
REQ = _cf.REQ
energy, milli, money, opt, percent = (
    _cf.energy,
    _cf.milli,
    _cf.money,
    _cf.opt,
    _cf.percent,
)
headline_lines = _cf.headline_lines
lines_report_command = _cf.lines_report_command

_WASH: Columns = [
    "code",
    "field",
    "plant",
    "method",
    "planned_mirrors",
    "starts_on",
    "ends_on",
    "status",
    "washed_mirrors",
    "reflectivity_gain_bp",
    "meets_target",
]
_READING: Columns = [
    "code",
    "field",
    "plant",
    "recorded_on",
    "measured_bp",
    "target_bp",
    "below_target",
    "sample_count",
    "method",
    "status",
    "verified_by",
]
_OUTPUT: Columns = [
    "code",
    "plant",
    "site",
    "period_on",
    ("solar_thermal_kwh", "thermal kWh"),
    ("electric_kwh", "electric kWh"),
    "conversion_bp",
    "capacity_factor_bp",
    "status",
    "confirmed_by",
]


def _output_lines(report: Payload) -> list[str]:
    return headline_lines(
        f"{report['record_count']} confirmed records, electric"
        f" {report['electric_kwh']} kWh, conversion"
        f" {report['conversion_bp']} bp",
        (
            list(report["by_plant"]),
            ["plant", "site", "records", "electric_kwh", "conversion_bp", "capacity_factor_bp"],
        ),
    )


def _summary_lines(report: Payload) -> list[str]:
    return [
        f"csp summary as of {report['as_of']}: {report['plant_count']} plants,"
        f" electric {report['electric_kwh']} kWh, storage fill"
        f" {report['storage_fill_bp']} bp, {report['due_count']} fields due,"
        f" {report['open_dispatch_count']} open dispatches"
    ]


def _wash_group(sub: SubParsers) -> None:
    unit = ("mirror_wash", _WASH)
    command_group(
        sub,
        "mirrorwash",
        "mirror washing campaigns",
        (
            _E(
                "add",
                "draft a mirror wash for a heliostat field",
                *unit,
                csp_mirrors.add_wash,
                (
                    _F("code"),
                    _F("--field", kw="field_code", **REQ),
                    _F("--method", choices=csp_mirrors.WASH_METHODS, **REQ),
                    _F("--planned-mirrors", type=int, **REQ),
                    _F("--starts-on", **REQ),
                    _F("--ends-on", **REQ),
                    _NOTE,
                ),
            ),
            _L(
                "list",
                "list mirror washes with derived gain",
                "mirror_washes",
                _WASH,
                csp_mirrors.list_washes,
                (
                    _F("--field", kw="field_code"),
                    _PLANT_FILTER,
                    _SITE_FILTER,
                    _F("--status", choices=csp_mirrors.WASH_STATUSES),
                    _F("--method", choices=csp_mirrors.WASH_METHODS),
                ),
            ),
            _R("show", "show one mirror wash", *unit, csp_mirrors.get_wash, _CODE_ONLY),
            _cf.status_leaf(
                "status",
                "draft/approved/in_progress/completed/cancelled",
                "mirror_wash",
                csp_mirrors.set_wash_status,
                csp_mirrors.WASH_STATUSES,
                (
                    _ON,
                    _F(
                        "--washed-mirrors",
                        type=int,
                        conv=opt(lambda v: int(v), None),
                    ),
                    _F(
                        "--water-l",
                        kw="water_milli_l",
                        conv=opt(milli("water_l"), None),
                    ),
                    _F("--cost-usd", kw="cost_cents", conv=opt(money("cost"), None)),
                    _F(
                        "--reflectivity-before-percent",
                        kw="reflectivity_before_bp",
                        conv=opt(percent("reflectivity_before"), None),
                    ),
                    _F(
                        "--reflectivity-after-percent",
                        kw="reflectivity_after_bp",
                        conv=opt(percent("reflectivity_after"), None),
                    ),
                ),
            ),
        ),
    )


def _reading_group(sub: SubParsers) -> None:
    unit = ("reflectivity_reading", _READING)
    command_group(
        sub,
        "reflectivity",
        "mirror reflectivity readings",
        (
            _E(
                "add",
                "record a reflectivity reading for a field",
                *unit,
                csp_mirrors.add_reading,
                (
                    _F("code"),
                    _F("--field", kw="field_code", **REQ),
                    _F("--recorded-on", **REQ),
                    _F(
                        "--measured-percent",
                        kw="measured_bp",
                        conv=percent("measured_reflectivity"),
                        **REQ,
                    ),
                    _F("--sample-count", type=int, **REQ),
                    _F("--method", choices=csp_mirrors.READING_METHODS, **REQ),
                    _NOTE,
                ),
            ),
            _L(
                "list",
                "list reflectivity readings vs target",
                "reflectivity_readings",
                _READING,
                csp_mirrors.list_readings,
                (
                    _F("--field", kw="field_code"),
                    _PLANT_FILTER,
                    _SITE_FILTER,
                    _F("--status", choices=csp_mirrors.READING_STATUSES),
                    _F("--method", choices=csp_mirrors.READING_METHODS),
                ),
            ),
            _R(
                "show",
                "show one reflectivity reading",
                *unit,
                csp_mirrors.get_reading,
                _CODE_ONLY,
            ),
            _cf.status_leaf(
                "status",
                "recorded/verified (second person)/void",
                "reflectivity_reading",
                csp_mirrors.set_reading_status,
                csp_mirrors.READING_STATUSES,
                (_ON,),
            ),
        ),
    )


def _output_group(sub: SubParsers) -> None:
    unit = ("csp_output_record", _OUTPUT)
    command_group(
        sub,
        "cspoutput",
        "daily CSP output records and reporting",
        (
            _E(
                "add",
                "record one plant-day of CSP output",
                *unit,
                csp_output.add_output,
                (
                    _F("code"),
                    _F("--plant", kw="plant_code", **REQ),
                    _F("--period-on", **REQ),
                    _F(
                        "--solar-thermal-kwh",
                        kw="solar_thermal_wh",
                        conv=energy("solar_thermal_kwh"),
                        **REQ,
                    ),
                    _F(
                        "--electric-kwh",
                        kw="electric_wh",
                        conv=energy("electric_kwh"),
                        **REQ,
                    ),
                    _F(
                        "--auxiliary-kwh",
                        kw="auxiliary_wh",
                        conv=energy("auxiliary_kwh"),
                        **REQ,
                    ),
                    _F("--operating-minutes", type=int, **REQ),
                    _NOTE,
                ),
            ),
            _L(
                "list",
                "list CSP output records with conversion",
                "csp_output_records",
                _OUTPUT,
                csp_output.list_outputs,
                (
                    _PLANT_FILTER,
                    _SITE_FILTER,
                    _F("--status", choices=csp_output.OUTPUT_STATUSES),
                ),
            ),
            _R(
                "show",
                "show one CSP output record",
                *unit,
                csp_output.get_output,
                _CODE_ONLY,
            ),
            _cf.status_leaf(
                "status",
                "draft/confirmed (second person)/locked/void",
                "csp_output_record",
                csp_output.set_output_status,
                csp_output.OUTPUT_STATUSES,
                (_ON,),
            ),
            lines_report_command(
                "output-report",
                "confirmed CSP output by plant",
                "csp_output",
                csp_reports.output_report,
                (_SITE_FILTER, _PLANT_FILTER, *_FROM_TO),
                _output_lines,
            ),
            lines_report_command(
                "summary-report",
                "composed CSP output/storage/mirror/dispatch position",
                "csp_summary",
                csp_reports.summary_report,
                (_F("--as-of", **REQ), _SITE_FILTER, _PLANT_FILTER),
                _summary_lines,
                negative="has_concern",
            ),
        ),
    )


def register(sub: SubParsers) -> None:
    _wash_group(sub)
    _reading_group(sub)
    _output_group(sub)
