"""CLI for offshore marine operations: vessels, charters, windows, transfers."""

from __future__ import annotations  # noqa: I001

from solvara import cli_fields as _cf
from solvara import marine_charters, marine_reports, marine_transfers, marine_weather
from solvara.cli_common import SubParsers, command_group

from solvara.cli_marine_fields import (
    _E as _E,
    _L as _L,
    _R as _R,
    _F as _F,
    REQ as REQ,
    milli as milli,
    money as money,
    opt as opt,
    or_empty as or_empty,
    tenths as tenths,
    lines_report_command as lines_report_command,
    _VESSEL as _VESSEL,
    _CHARTER as _CHARTER,
    _WINDOW as _WINDOW,
    _TRANSFER as _TRANSFER,
    _VESSEL_REQ as _VESSEL_REQ,
    _VESSEL_FILTER as _VESSEL_FILTER,
    _ledger_lines as _ledger_lines,
    _window_lines as _window_lines,
    _pob_lines as _pob_lines,
    _vessel_group as _vessel_group,
)


def _charter_group(sub: SubParsers) -> None:
    unit = ("marine_charter", _CHARTER)
    command_group(
        sub,
        "charter",
        "vessel charters, off-hire and settlement",
        (
            _E(
                "add",
                "draft a vessel charter at a day rate",
                *unit,
                marine_charters.add_charter,
                (
                    _F("code"),
                    _VESSEL_REQ,
                    _F("--charterer", **REQ),
                    _F("--kind", kw="charter_kind", choices=marine_charters.CHARTER_KINDS, **REQ),
                    _F("--starts-on", **REQ),
                    _F("--ends-on", **REQ),
                    _F("--day-rate", kw="day_rate_cents", conv=money("day_rate"), **REQ),
                    _F(
                        "--offhire-rate",
                        kw="offhire_rate_cents",
                        conv=opt(money("offhire_rate"), 0),
                    ),
                    _cf.NOTE_FIELD,
                ),
            ),
            _L(
                "list",
                "list charters with derived hire",
                "marine_charters",
                _CHARTER,
                marine_charters.list_charters,
                (
                    _VESSEL_FILTER,
                    _cf.SITE_FILTER_FIELD,
                    _F("--status", choices=marine_charters.CHARTER_STATUSES),
                    _F("--kind", kw="charter_kind", choices=marine_charters.CHARTER_KINDS),
                    _F("--charterer"),
                ),
            ),
            _R(
                "show", "show one charter", *unit, marine_charters.get_charter, _cf.CODE_ONLY_FIELDS
            ),
            _cf.status_leaf(
                "status",
                "draft/active (second person)/suspended/completed"
                "/settled (third hand)/terminated",
                "marine_charter",
                marine_charters.set_charter_status,
                marine_charters.CHARTER_STATUSES,
                (_cf.ON_FIELD, _F("--offhire-days", type=int)),
            ),
            lines_report_command(
                "ledger",
                "charter ledger with settled and outstanding hire",
                "charter_ledger",
                marine_reports.charter_ledger,
                (
                    _cf.SITE_FILTER_FIELD,
                    _VESSEL_FILTER,
                    _F("--status", choices=marine_charters.CHARTER_STATUSES),
                ),
                _ledger_lines,
                negative="has_outstanding",
            ),
        ),
    )


def _window_group(sub: SubParsers) -> None:
    unit = ("marine_weather_window", _WINDOW)
    command_group(
        sub,
        "wxwindow",
        "weather-window go/no-go decisions",
        (
            _E(
                "add",
                "propose a weather window from a forecast",
                *unit,
                marine_weather.add_window,
                (
                    _F("code"),
                    _F("--site", kw="site_code", **REQ),
                    _VESSEL_FILTER,
                    _F("--starts-at", **REQ),
                    _F("--ends-at", **REQ),
                    _F(
                        "--forecast-wave-m",
                        kw="forecast_wave_milli_m",
                        conv=milli("forecast_wave_m"),
                        **REQ,
                    ),
                    _F(
                        "--forecast-wind-ms",
                        kw="forecast_wind_tenths_ms",
                        conv=tenths("forecast_wind_ms"),
                        **REQ,
                    ),
                    _F(
                        "--forecast-visibility-km",
                        kw="forecast_visibility_milli_km",
                        conv=milli("forecast_visibility_km"),
                        **REQ,
                    ),
                    _F(
                        "--limit-wave-m",
                        kw="limit_wave_milli_m",
                        conv=opt(milli("limit_wave_m"), None),
                    ),
                    _F(
                        "--limit-wind-ms",
                        kw="limit_wind_tenths_ms",
                        conv=opt(tenths("limit_wind_ms"), None),
                    ),
                    _F(
                        "--limit-visibility-km",
                        kw="limit_visibility_milli_km",
                        conv=opt(milli("limit_visibility_km"), None),
                    ),
                    _cf.NOTE_FIELD,
                ),
            ),
            _L(
                "list",
                "list weather windows with limit margins",
                "marine_weather_windows",
                _WINDOW,
                marine_weather.list_windows,
                (
                    _cf.SITE_FILTER_FIELD,
                    _VESSEL_FILTER,
                    _F("--status", choices=marine_weather.WINDOW_STATUSES),
                ),
            ),
            _R(
                "show",
                "show one weather window",
                *unit,
                marine_weather.get_window,
                _cf.CODE_ONLY_FIELDS,
            ),
            _cf.status_leaf(
                "status",
                "proposed/go (second person)/no_go (second person, reason)/cancelled",
                "marine_weather_window",
                marine_weather.set_window_status,
                marine_weather.WINDOW_STATUSES,
                (_cf.ON_FIELD, _F("--reason", conv=or_empty)),
            ),
            lines_report_command(
                "report",
                "go/no-go record, margins and undecided windows",
                "weather_window_report",
                marine_reports.window_report,
                (_F("--as-of", **REQ), _cf.SITE_FILTER_FIELD, _VESSEL_FILTER),
                _window_lines,
                negative="has_overdue_proposed",
            ),
        ),
    )


def _transfer_group(sub: SubParsers) -> None:
    unit = ("marine_transfer", _TRANSFER)
    command_group(
        sub,
        "marinetransfer",
        "personnel transfers and persons-on-board tracking",
        (
            _E(
                "add",
                "plan one person's embark/disembark transfer",
                *unit,
                marine_transfers.add_transfer,
                (
                    _F("code"),
                    _VESSEL_REQ,
                    _F("--person", kw="person_name", **REQ),
                    _F("--role", kw="person_role", choices=marine_transfers.PERSON_ROLES, **REQ),
                    _F("--direction", choices=marine_transfers.DIRECTIONS, **REQ),
                    _F("--method", choices=marine_transfers.METHODS, **REQ),
                    _F("--scheduled-at", **REQ),
                    _F("--asset", kw="asset_code"),
                    _F("--window", kw="window_code"),
                    _cf.NOTE_FIELD,
                ),
            ),
            _L(
                "list",
                "list personnel transfers with vessel POB",
                "marine_transfers",
                _TRANSFER,
                marine_transfers.list_transfers,
                (
                    _VESSEL_FILTER,
                    _cf.SITE_FILTER_FIELD,
                    _F("--asset", kw="asset_code"),
                    _F("--status", choices=marine_transfers.TRANSFER_STATUSES),
                    _F("--direction", choices=marine_transfers.DIRECTIONS),
                    _F("--person", kw="person_name"),
                ),
            ),
            _R(
                "show",
                "show one transfer",
                *unit,
                marine_transfers.get_transfer,
                _cf.CODE_ONLY_FIELDS,
            ),
            _cf.status_leaf(
                "status",
                "planned/boarded/completed/cancelled/aborted",
                "marine_transfer",
                marine_transfers.set_transfer_status,
                marine_transfers.TRANSFER_STATUSES,
                (_F("--at"),),
            ),
            lines_report_command(
                "pob",
                "persons on board per vessel with the muster",
                "pob_report",
                marine_reports.pob_report,
                (_cf.SITE_FILTER_FIELD, _VESSEL_FILTER),
                _pob_lines,
                negative="has_over_capacity",
            ),
        ),
    )


def register(sub: SubParsers) -> None:
    from solvara import cli_marine_ops

    _vessel_group(sub)
    _charter_group(sub)
    _window_group(sub)
    _transfer_group(sub)
    cli_marine_ops.register(sub)
