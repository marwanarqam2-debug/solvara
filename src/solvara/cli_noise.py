"""CLI for noise and shadow-flicker compliance."""

from __future__ import annotations

from solvara import cli_fields as _cf
from solvara import (
    noise,
    noise_limits,
    noise_readings,
    noise_reports,
)
from solvara.cli_common import Columns, SubParsers, command_group
from solvara.render import Payload

_E, _L, _R, _F = _cf.entity_command, _cf.list_command, _cf.read_command, _cf.field
REQ, FROM_TO_FIELDS = _cf.REQ, _cf.FROM_TO_FIELDS
milli, money, opt, or_empty, tenths = _cf.milli, _cf.money, _cf.opt, _cf.or_empty, _cf.tenths
lines_report_command = _cf.lines_report_command
headline_lines = _cf.headline_lines

_RECEPTOR: Columns = [
    "code",
    "site",
    "turbine",
    "kind",
    "distance_m",
    ("bearing_deg", "bearing"),
    "compass",
    "households",
    "status",
    "open_exceedances",
    "open_complaints",
]
_LIMIT: Columns = [
    "code",
    "receptor",
    "period",
    ("limit_dba", "limit dB(A)"),
    ("background_dba", "background"),
    ("tonal_penalty_dba", "penalty"),
    "effective_from",
    "effective_to",
    "status",
    "approved_by",
]
_READING: Columns = [
    "code",
    "receptor",
    "measured_at",
    "period",
    ("measured_dba", "measured"),
    ("modelled_dba", "modelled"),
    ("assessed_dba", "assessed"),
    ("limit_dba", "limit"),
    ("margin_dba", "margin"),
    "status",
    "exceedance_status",
]
_NOTE = _F("--note", conv=or_empty)
_ON = _F("--on")
_CODE_ONLY = (_F("code"),)
_SITE_REQ = _F("--site", kw="site_code", **REQ)
_SITE_FILTER = _F("--site", kw="site_code")
_RECEPTOR_REQ = _F("--receptor", kw="receptor_code", **REQ)
_RECEPTOR_FILTER = _F("--receptor", kw="receptor_code")


def _compliance_lines(report: Payload) -> list[str]:
    return headline_lines(
        f"{report['noncompliant_count']} of {report['receptor_count']} receptors"
        f" non-compliant as of {report['as_of']};"
        f" {report['open_exceedances']} open exceedances,"
        f" {report['overdue_complaints']} overdue complaints",
        (
            list(report["receptors"]),
            [
                "receptor",
                "site",
                "distance_m",
                "validated_readings",
                "open_exceedances",
                "worst_margin_dba",
                "flicker_effective_minutes",
                "flicker_budget_minutes",
                "open_complaints",
                "compliant",
            ],
        ),
    )


def _summary_lines(report: Payload) -> list[str]:
    return headline_lines(
        f"{report['validated_count']} validated readings,"
        f" {report['exceedance_count']} exceedances"
        f" ({report['exceedance_rate_bp']} bp), worst margin"
        f" {report['worst_margin_dba']} dB(A), mean model bias"
        f" {report['mean_model_bias_dba']} dB(A)",
        (
            list(report["by_period"]),
            [
                "group",
                "validated_count",
                "exceedance_count",
                "exceedance_rate_bp",
                "worst_margin_dba",
            ],
        ),
        (
            list(report["by_site"]),
            [
                "group",
                "validated_count",
                "exceedance_count",
                "open_exceedances",
                "worst_margin_dba",
            ],
        ),
    )


def _register_lines(report: Payload) -> list[str]:
    return headline_lines(
        f"{report['count']} exceedances, {report['open_count']} open,"
        f" worst margin {report['worst_margin_dba']} dB(A)",
        (
            list(report["entries"]),
            [
                "date",
                "code",
                "receptor",
                "period",
                "assessed_dba",
                "limit_dba",
                "margin_dba",
                "exceedance_status",
            ],
        ),
    )


def _receptor_group(sub: SubParsers) -> None:
    unit = ("receptor", _RECEPTOR)
    command_group(
        sub,
        "receptor",
        "sensitive receptors and compliance reporting",
        (
            _E(
                "add",
                "register a sensitive receptor against its nearest turbine",
                *unit,
                noise.add_receptor,
                (
                    _F("code"),
                    _SITE_REQ,
                    _F("--turbine", kw="asset_code", **REQ),
                    _F("--kind", choices=noise.RECEPTOR_KINDS, **REQ),
                    _F("--name", **REQ),
                    _F("--distance-m", type=int, **REQ),
                    _F("--bearing-deg", kw="bearing_tenths", conv=tenths("bearing_deg"), **REQ),
                    _F("--households", type=int, default=1),
                    _NOTE,
                ),
            ),
            _L(
                "list",
                "list sensitive receptors nearest first",
                "receptors",
                _RECEPTOR,
                noise.list_receptors,
                (
                    _SITE_FILTER,
                    _F("--turbine", kw="asset_code"),
                    _F("--status", choices=noise.RECEPTOR_STATUSES),
                    _F("--kind", choices=noise.RECEPTOR_KINDS),
                ),
            ),
            _R("show", "show one sensitive receptor", *unit, noise.get_receptor, _CODE_ONLY),
            _cf.status_leaf(
                "status",
                "active/unoccupied/retired",
                "receptor",
                noise.set_receptor_status,
                noise.RECEPTOR_STATUSES,
            ),
            lines_report_command(
                "compliance",
                "per-receptor compliance; exit 1 while any receptor is non-compliant",
                "compliance_report",
                noise_reports.compliance_report,
                (_SITE_FILTER, _RECEPTOR_FILTER, _F("--as-of"), _F("--year", type=int)),
                _compliance_lines,
                negative="noncompliant_found",
            ),
        ),
    )


def _noise_group(sub: SubParsers) -> None:
    limit = ("noise_limit", _LIMIT)
    reading = ("noise_reading", _READING)
    command_group(
        sub,
        "noise",
        "noise limits, readings and exceedances",
        (
            _E(
                "limit-add",
                "draft a time-of-day noise limit for a receptor",
                *limit,
                noise_limits.add_limit,
                (
                    _F("code"),
                    _RECEPTOR_REQ,
                    _F("--period", choices=noise.PERIODS, **REQ),
                    _F("--limit-dba", kw="limit_tenths", conv=tenths("limit_dba"), **REQ),
                    _F("--effective-from", **REQ),
                    _F("--effective-to"),
                    _F(
                        "--background-dba",
                        kw="background_tenths",
                        conv=opt(tenths("background_dba"), None),
                    ),
                    _F(
                        "--tonal-penalty-dba",
                        kw="tonal_penalty_tenths",
                        conv=opt(tenths("tonal_penalty_dba"), 0),
                    ),
                    _NOTE,
                ),
            ),
            _L(
                "limit-list",
                "list noise limits",
                "noise_limits",
                _LIMIT,
                noise_limits.list_limits,
                (
                    _RECEPTOR_FILTER,
                    _SITE_FILTER,
                    _F("--status", choices=noise_limits.LIMIT_STATUSES),
                    _F("--period", choices=noise.PERIODS),
                ),
            ),
            _R("limit-show", "show one noise limit", *limit, noise_limits.get_limit, _CODE_ONLY),
            _cf.status_leaf(
                "limit-status",
                "draft/active (second person)/superseded/expired",
                "noise_limit",
                noise_limits.set_limit_status,
                noise_limits.LIMIT_STATUSES,
                (_ON,),
            ),
            _E(
                "reading-add",
                "record a measured and/or modelled noise reading",
                *reading,
                noise_readings.add_reading,
                (
                    _F("code"),
                    _RECEPTOR_REQ,
                    _F("--measured-at", **REQ),
                    _F(
                        "--measured-dba",
                        kw="measured_tenths",
                        conv=opt(tenths("measured_dba"), None),
                    ),
                    _F(
                        "--modelled-dba",
                        kw="modelled_tenths",
                        conv=opt(tenths("modelled_dba"), None),
                    ),
                    _F(
                        "--wind-speed-ms",
                        kw="wind_speed_milli",
                        conv=opt(milli("wind_speed_ms"), None),
                    ),
                    _F(
                        "--wind-bearing-deg",
                        kw="wind_bearing_tenths",
                        conv=opt(tenths("wind_bearing_deg"), None),
                    ),
                    _NOTE,
                ),
            ),
            _L(
                "reading-list",
                "list noise readings with assessed margins",
                "noise_readings",
                _READING,
                noise_readings.list_readings,
                (
                    _RECEPTOR_FILTER,
                    _SITE_FILTER,
                    _F("--status", choices=noise_readings.READING_STATUSES),
                    _F("--period", choices=noise.PERIODS),
                    _F("--exceedance-status", choices=noise_readings.EXCEEDANCE_STATUSES),
                ),
            ),
            _R(
                "reading-show",
                "show one noise reading",
                *reading,
                noise_readings.get_reading,
                _CODE_ONLY,
            ),
            _cf.status_leaf(
                "reading-status",
                "recorded/validated/invalidated (second person)",
                "noise_reading",
                noise_readings.set_reading_status,
                noise_readings.READING_STATUSES,
                (_ON,),
            ),
            _cf.status_command(
                "exceedance",
                "acknowledge/mitigate/close/waive an exceedance",
                "noise_reading",
                lambda store, actor, code, status, on=None: noise_readings.set_exceedance(
                    store, actor, code, status, on=on
                ),
                (
                    _F("code"),
                    _F("status", choices=noise_readings.EXCEEDANCE_ACTIONS),
                    _ON,
                ),
            ),
            lines_report_command(
                "summary",
                "measured-vs-modelled summary; exit 1 while an exceedance is open",
                "noise_summary",
                noise_reports.noise_summary,
                (
                    _SITE_FILTER,
                    _RECEPTOR_FILTER,
                    _F("--period", choices=noise.PERIODS),
                    *FROM_TO_FIELDS,
                ),
                _summary_lines,
                negative="exceedance_found",
            ),
            lines_report_command(
                "exceedances",
                "exceedance register; exit 1 while any exceedance is open",
                "exceedance_register",
                noise_reports.exceedance_register,
                (
                    _SITE_FILTER,
                    _RECEPTOR_FILTER,
                    _F("--exceedance-status", choices=noise_readings.EXCEEDANCE_STATUSES),
                    *FROM_TO_FIELDS,
                ),
                _register_lines,
                negative="open_found",
            ),
        ),
    )


def register(sub: SubParsers) -> None:
    _receptor_group(sub)
    _noise_group(sub)
