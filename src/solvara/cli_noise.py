"""CLI for noise and shadow-flicker compliance."""

from __future__ import annotations  # noqa: I001

from solvara import cli_fields as _cf
from solvara import (
    noise,
    noise_limits,
    noise_readings,
    noise_reports,
)
from solvara.cli_common import SubParsers, command_group

from solvara.cli_noise_fields import (
    _E as _E,
    _L as _L,
    _R as _R,
    _F as _F,
    REQ as REQ,
    FROM_TO_FIELDS as FROM_TO_FIELDS,
    milli as milli,
    money as money,
    opt as opt,
    or_empty as or_empty,
    tenths as tenths,
    lines_report_command as lines_report_command,
    headline_lines as headline_lines,
    _RECEPTOR as _RECEPTOR,
    _LIMIT as _LIMIT,
    _READING as _READING,
    _RECEPTOR_REQ as _RECEPTOR_REQ,
    _RECEPTOR_FILTER as _RECEPTOR_FILTER,
    _compliance_lines as _compliance_lines,
    _summary_lines as _summary_lines,
    _register_lines as _register_lines,
    _receptor_group as _receptor_group,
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
                    _cf.NOTE_FIELD,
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
                    _cf.SITE_FILTER_FIELD,
                    _F("--status", choices=noise_limits.LIMIT_STATUSES),
                    _F("--period", choices=noise.PERIODS),
                ),
            ),
            _R(
                "limit-show",
                "show one noise limit",
                *limit,
                noise_limits.get_limit,
                _cf.CODE_ONLY_FIELDS,
            ),
            _cf.status_leaf(
                "limit-status",
                "draft/active (second person)/superseded/expired",
                "noise_limit",
                noise_limits.set_limit_status,
                noise_limits.LIMIT_STATUSES,
                (_cf.ON_FIELD,),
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
                    _cf.NOTE_FIELD,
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
                    _cf.SITE_FILTER_FIELD,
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
                _cf.CODE_ONLY_FIELDS,
            ),
            _cf.status_leaf(
                "reading-status",
                "recorded/validated/invalidated (second person)",
                "noise_reading",
                noise_readings.set_reading_status,
                noise_readings.READING_STATUSES,
                (_cf.ON_FIELD,),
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
                    _cf.ON_FIELD,
                ),
            ),
            lines_report_command(
                "summary",
                "measured-vs-modelled summary; exit 1 while an exceedance is open",
                "noise_summary",
                noise_reports.noise_summary,
                (
                    _cf.SITE_FILTER_FIELD,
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
                    _cf.SITE_FILTER_FIELD,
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
