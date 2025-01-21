"""CLI for soiling stations and measurements."""

from __future__ import annotations

from solvara import cli_fields as _cf
from solvara import panel_soiling_rollup, soiling, soiling_reports
from solvara.cli_common import Columns, SubParsers, command_group

_E, _L, _R, _F = _cf.entity_command, _cf.list_command, _cf.read_command, _cf.field
REQ = _cf.REQ
energy, milli, or_empty, percent, tenths = (
    _cf.energy,
    _cf.milli,
    _cf.or_empty,
    _cf.percent,
    _cf.tenths,
)
headline_lines = _cf.headline_lines
lines_report_command = _cf.lines_report_command

_STATION: Columns = [
    "code",
    "site",
    "asset",
    "kind",
    ("tilt_deg", "tilt deg"),
    "trigger_loss_bp",
    ("reference_capacity_kw", "ref kW"),
    "status",
    "verified_measurements",
    "latest_loss_bp",
    "cleaning_due",
]
_MEASUREMENT: Columns = [
    "code",
    "station",
    "site",
    "recorded_on",
    ("clean_yield_kwh", "clean kWh"),
    ("soiled_yield_kwh", "soiled kWh"),
    "loss_bp",
    "exceeds_trigger",
    "method",
    "status",
    "verified_by",
]
_STATION_FILTER = _F("--station", kw="station_code")


_loss_lines = _cf.report_lines(
    "{verified_measurements} verified measurements, mean loss {mean_loss_bp} bp, max "
    "{max_loss_bp} bp, lost {lost_yield_kwh} kWh; {exceedance_count} above trigger",
    (
        "by_station",
        ["station", "site", "measurements", "mean_loss_bp", "max_loss_bp", "exceedance_count"],
    ),
)


_due_lines = _cf.report_lines(
    "{due_count} of {station_count} active stations due for cleaning as of {as_of}; "
    "{unmeasured_count} unmeasured",
    (
        "stations",
        [
            "station",
            "site",
            "trigger_loss_bp",
            "latest_loss_bp",
            "days_since_measurement",
            "cleaned_since",
            "due",
        ],
    ),
)


def _station_group(sub: SubParsers) -> None:
    unit = ("soiling_station", _STATION)
    command_group(
        sub,
        "soilstation",
        "soiling station register and cleaning-due reporting",
        (
            _E(
                "add",
                "register a soiling station at a site",
                *unit,
                soiling.add_station,
                (
                    _F("code"),
                    _F("--site", kw="site_code", **REQ),
                    _F("--kind", choices=soiling.STATION_KINDS, **REQ),
                    _F("--tilt-deg", kw="tilt_tenths_deg", conv=tenths("tilt_deg"), **REQ),
                    _F(
                        "--trigger-loss-percent",
                        kw="trigger_loss_bp",
                        conv=percent("trigger_loss"),
                        **REQ,
                    ),
                    _F(
                        "--reference-capacity-kw",
                        kw="reference_capacity_w",
                        conv=_cf.power("reference_capacity"),
                        **REQ,
                    ),
                    _F("--asset", kw="asset_code"),
                    _cf.NOTE_FIELD,
                ),
            ),
            _L(
                "list",
                "list soiling stations with latest verified loss",
                "soiling_stations",
                _STATION,
                soiling.list_stations,
                (
                    _cf.SITE_FILTER_FIELD,
                    _F("--status", choices=soiling.STATION_STATUSES),
                    _F("--kind", choices=soiling.STATION_KINDS),
                ),
            ),
            _R(
                "show", "show one soiling station", *unit, soiling.get_station, _cf.CODE_ONLY_FIELDS
            ),
            _cf.status_leaf(
                "status",
                "draft/active/suspended/retired",
                "soiling_station",
                soiling.set_station_status,
                soiling.STATION_STATUSES,
            ),
            lines_report_command(
                "cleaning-due",
                "active stations at/above trigger with no cleaning since",
                "cleaning_due",
                soiling_reports.cleaning_due_report,
                (_F("--as-of", **REQ), _cf.SITE_FILTER_FIELD, _STATION_FILTER),
                _due_lines,
                negative="has_due",
            ),
        ),
    )


def _measurement_group(sub: SubParsers) -> None:
    unit = ("soiling_measurement", _MEASUREMENT)
    command_group(
        sub,
        "soilmeasure",
        "paired clean/soiled yield measurements",
        (
            _E(
                "add",
                "record clean and soiled yield for one period",
                *unit,
                soiling.add_measurement,
                (
                    _F("code"),
                    _F("--station", kw="station_code", **REQ),
                    _F("--recorded-on", **REQ),
                    _F(
                        "--clean-yield-kwh",
                        kw="clean_yield_wh",
                        conv=energy("clean_yield_kwh"),
                        **REQ,
                    ),
                    _F(
                        "--soiled-yield-kwh",
                        kw="soiled_yield_wh",
                        conv=energy("soiled_yield_kwh"),
                        **REQ,
                    ),
                    _F(
                        "--dust-density-g-m2",
                        kw="dust_density_milli_g_m2",
                        conv=milli("dust_density_g_m2"),
                        **REQ,
                    ),
                    _F(
                        "--rainfall-mm",
                        kw="rainfall_milli_mm",
                        conv=milli("rainfall_mm"),
                        **REQ,
                    ),
                    _F("--method", choices=soiling.MEASUREMENT_METHODS, **REQ),
                    _cf.NOTE_FIELD,
                ),
            ),
            _L(
                "list",
                "list soiling measurements with derived loss",
                "soiling_measurements",
                _MEASUREMENT,
                soiling.list_measurements,
                (
                    _STATION_FILTER,
                    _cf.SITE_FILTER_FIELD,
                    _F("--status", choices=soiling.MEASUREMENT_STATUSES),
                    _F("--method", choices=soiling.MEASUREMENT_METHODS),
                ),
            ),
            _R(
                "show",
                "show one soiling measurement",
                *unit,
                soiling.get_measurement,
                _cf.CODE_ONLY_FIELDS,
            ),
            _cf.status_leaf(
                "status",
                "recorded/verified (second person)/void",
                "soiling_measurement",
                soiling.set_measurement_status,
                soiling.MEASUREMENT_STATUSES,
                (_cf.ON_FIELD,),
            ),
            lines_report_command(
                "loss-report",
                "verified soiling loss by station with exceedances",
                "soiling_loss",
                soiling_reports.loss_report,
                (
                    _cf.SITE_FILTER_FIELD,
                    _STATION_FILTER,
                    _F("--from", dest="from_on", kw="from_on"),
                    _F("--to", dest="to_on", kw="to_on"),
                ),
                _loss_lines,
                negative="has_exceedances",
            ),
        ),
    )


_solar_lines = _cf.report_lines(
    "{station_count} stations {from}..{to}; {overdue_count} overdue for "
    "cleaning, {worsening_count} worsening since last cleaning, "
    "{measured_recovery_count} measured recoveries",
    (
        "stations",
        [
            "station",
            "site",
            "status",
            "latest_loss_bp",
            "latest_ratio_bp",
            "days_since_cleaning",
            "trend_loss_change_bp",
            "trend_direction",
            "overdue",
            "days_overdue",
            "recovered_ratio_bp",
        ],
    ),
)


def _solar_group(sub: SubParsers) -> None:
    command_group(
        sub,
        "solar",
        "solar panel soiling and cleaning reports",
        (
            lines_report_command(
                "soiling",
                "ratio trend since last cleaning, overdue cleaning, recovery",
                "solar_soiling",
                panel_soiling_rollup.solar_soiling_report,
                (
                    _F("--from", dest="from_on", kw="from_on", **REQ),
                    _F("--to", dest="to_on", kw="to_on", **REQ),
                    _cf.SITE_FILTER_FIELD,
                ),
                _solar_lines,
                negative="has_overdue",
            ),
        ),
    )


def register(sub: SubParsers) -> None:
    from solvara import cli_soiling_ops

    _solar_group(sub)
    _station_group(sub)
    _measurement_group(sub)
    cli_soiling_ops.register(sub)
