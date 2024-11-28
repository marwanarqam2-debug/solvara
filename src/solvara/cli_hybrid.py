"""CLI for solar/wind co-located hybrid plant operations."""

from __future__ import annotations

from solvara import cli_fields as _cf
from solvara import hybrid, hybrid_curtail, hybrid_forecast, hybrid_reports
from solvara.cli_common import SubParsers
from solvara.cli_fields import FieldSpec

_F = _cf.field
REQ = _cf.REQ
_NOTE, _ON = _cf.NOTE_FIELD, _cf.ON_FIELD
_PLANT_REQ, _PLANT_FILTER = _cf.ref_fields("plant")
_ASSET_REQ, _ = _cf.ref_fields("asset")

_plant_lines = _cf.report_lines(
    "{plant_count} hybrid plants as of {as_of}: {active_count} active, "
    "{nameplate_w} W nameplate behind {interconnection_limit_w} W of "
    "interconnection, {verified_clipped_wh} Wh clipped, "
    "{open_curtailment_count} unverified curtailments",
    ("plants", ["plant", "site", "status", "allocation_method", "oversize_bp", "clipping_bp"]),
)
_curtail_lines = _cf.report_lines(
    "{curtailment_count} curtailments as of {as_of}: {curtailed_wh} Wh "
    "curtailed of {available_wh} Wh available "
    "(solar {solar_curtailed_wh} Wh, wind {wind_curtailed_wh} Wh), "
    "{unverified_count} unverified",
    (
        "curtailments",
        ["curtailment", "plant", "reason", "status", "curtailed_wh", "curtailment_bp"],
    ),
)


def _energy(flag: str, kw: str) -> FieldSpec:
    return _F(flag, kw=kw, conv=_cf.energy(kw), **REQ)


def _power(flag: str, kw: str) -> FieldSpec:
    return _F(flag, kw=kw, conv=_cf.power(kw), **REQ)


def register(sub: SubParsers) -> None:
    _cf.register_group(
        sub,
        "hybplant",
        "hybrid plant",
        "hyb_plant",
        ["code", "site", "poi_name", "allocation_method", "oversize_bp", "status"],
        add=(
            hybrid.add_plant,
            (
                _F("code"),
                _cf.SITE_FIELD,
                _F("--name", **REQ),
                _F("--poi-name", **REQ),
                _power("--interconnection-limit-kw", "interconnection_limit_w"),
                _F("--allocation-method", choices=hybrid.ALLOCATION_METHODS, **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _cf.SITE_FILTER_FIELD,
            _F("--status", choices=hybrid.PLANT_STATUSES),
            _F("--allocation-method", choices=hybrid.ALLOCATION_METHODS),
        ),
        get_one=hybrid.get_plant,
        list_fn=hybrid.list_plants,
        status=(hybrid.set_plant_status, hybrid.PLANT_STATUSES, ()),
        extra=(
            _cf.lines_report_command(
                "report",
                "co-location position, clipping and forecast cover",
                "hyb_plant_report",
                hybrid_reports.plant_report,
                (_F("--as-of"),),
                _plant_lines,
                negative="has_plant_concern",
            ),
        ),
    )
    _cf.register_group(
        sub,
        "hybcomponent",
        "hybrid component",
        "hyb_component",
        ["code", "plant", "asset", "technology", "nameplate_kw", "status"],
        add=(hybrid.add_component, (_F("code"), _PLANT_REQ, _ASSET_REQ, _NOTE)),
        list_filters=(
            _PLANT_FILTER,
            _F("--status", choices=hybrid.COMPONENT_STATUSES),
            _F("--technology", choices=hybrid.TECHNOLOGIES),
        ),
        get_one=hybrid.get_component,
        list_fn=hybrid.list_components,
        status=(hybrid.set_component_status, hybrid.COMPONENT_STATUSES, ()),
    )
    _cf.register_group(
        sub,
        "hybforecast",
        "hybrid forecast",
        "hyb_forecast",
        ["code", "plant", "period_start", "horizon_hours", "combined_wh", "status"],
        add=(
            hybrid_forecast.add_forecast,
            (
                _F("code"),
                _PLANT_REQ,
                _F("--period-start", **REQ),
                _F("--horizon-hours", type=int, **REQ),
                _energy("--solar-forecast-kwh", "solar_forecast_wh"),
                _energy("--wind-forecast-kwh", "wind_forecast_wh"),
                _F(
                    "--confidence-percent",
                    kw="confidence_bp",
                    conv=_cf.percent("confidence"),
                    **REQ,
                ),
                _NOTE,
            ),
        ),
        list_filters=(_PLANT_FILTER, _F("--status", choices=hybrid_forecast.FORECAST_STATUSES)),
        get_one=hybrid_forecast.get_forecast,
        list_fn=hybrid_forecast.list_forecasts,
        status=(hybrid_forecast.set_forecast_status, hybrid_forecast.FORECAST_STATUSES, (_ON,)),
    )
    _cf.register_group(
        sub,
        "hybcurtail",
        "hybrid curtailment",
        "hyb_curtailment",
        ["code", "plant", "starts_at", "reason", "curtailed_wh", "status"],
        add=(
            hybrid_curtail.add_curtailment,
            (
                _F("code"),
                _PLANT_REQ,
                _F("--starts-at", **REQ),
                _F("--ends-at", **REQ),
                _power("--instructed-limit-kw", "instructed_limit_w"),
                _F("--reason", choices=hybrid_curtail.CURTAILMENT_REASONS, **REQ),
                _energy("--solar-available-kwh", "solar_available_wh"),
                _energy("--wind-available-kwh", "wind_available_wh"),
                _NOTE,
            ),
        ),
        list_filters=(
            _PLANT_FILTER,
            _F("--status", choices=hybrid_curtail.CURTAILMENT_STATUSES),
            _F("--reason", choices=hybrid_curtail.CURTAILMENT_REASONS),
        ),
        get_one=hybrid_curtail.get_curtailment,
        list_fn=hybrid_curtail.list_curtailments,
        status=(
            hybrid_curtail.set_curtailment_status,
            hybrid_curtail.CURTAILMENT_STATUSES,
            (_ON,),
        ),
        extra=(
            _cf.lines_report_command(
                "report",
                "curtailment allocation split between solar and wind",
                "hyb_curtailment_report",
                hybrid_reports.curtailment_report,
                (_PLANT_FILTER, _F("--as-of")),
                _curtail_lines,
                negative="has_curtailment_concern",
            ),
        ),
    )
    _cf.register_group(
        sub,
        "hybinterval",
        "hybrid output interval",
        "hyb_interval",
        ["code", "plant", "interval_start", "generated_wh", "clipped_wh", "status"],
        add=(
            hybrid_forecast.add_interval,
            (
                _F("code"),
                _PLANT_REQ,
                _F("--interval-start", **REQ),
                _energy("--solar-output-kwh", "solar_output_wh"),
                _energy("--wind-output-kwh", "wind_output_wh"),
                _energy("--exported-kwh", "exported_wh"),
                _NOTE,
            ),
        ),
        list_filters=(_PLANT_FILTER, _F("--status", choices=hybrid_forecast.INTERVAL_STATUSES)),
        get_one=hybrid_forecast.get_interval,
        list_fn=hybrid_forecast.list_intervals,
        status=(hybrid_forecast.set_interval_status, hybrid_forecast.INTERVAL_STATUSES, (_ON,)),
    )
