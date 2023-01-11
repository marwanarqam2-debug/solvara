"""Forecast commands."""

from __future__ import annotations

import argparse
from typing import Any

from solvara import cli_common as cc
from solvara import cli_fields as cf
from solvara import forecasting
from solvara.render import Payload, table
from solvara.store import Store
from solvara.timeutil import parse_instant

_KEYS: cc.Columns = [
    "code", "site", "source", "status", "revision", ("issued_at", "issued"),
    ("valid_from", "valid from"), ("valid_to", "valid to"),
    ("expected_kwh", "expected kWh"), ("expected_peak_kw", "expected peak kW"),
    "confidence", "availability",
]
_COLUMNS: cc.Columns = [
    "code", "site", "source", "status", ("revision", "rev"),
    ("valid_from", "valid from"), ("expected_kwh", "expected kWh"), "confidence",
]
_F, _REQ = cf.field, {"required": True}


def _accuracy(args: argparse.Namespace, store: Store) -> tuple[Payload, list[str], int]:
    report = forecasting.forecast_accuracy(
        store,
        site_code=args.site,
        start=parse_instant(args.from_at, "from"),
        end=parse_instant(args.to_at, "to"),
        source=args.source,
        include_superseded=bool(args.include_superseded),
    )
    lines = [
        f"site {report['site']} forecasts {report['forecasts']} partial {report['partial']}",
        f"mean abs error Wh: {report['mean_abs_error_wh']}",
        f"bias Wh: {report['bias_wh']}",
        f"mean abs error bp: {report['mean_abs_error_bp']}",
    ]
    lines += table(
        list(report["scores"]),
        [
            "code", "source", ("expected_wh", "expected Wh"),
            ("actual_wh", "actual Wh"), ("error_wh", "error Wh"),
            ("error_bp", "error bp"), "partial",
        ],
    )
    return {"accuracy": report}, lines, 1 if report["partial"] else 0


def register(sub: Any) -> None:
    cc.command_group(
        sub,
        "forecast",
        "generation forecasts and accuracy",
        (
            cf.entity_command(
                "add", "record a generation forecast", "forecast", _KEYS,
                forecasting.add_forecast, (
                    _F("code"), _F("--site", kw="site_code", **_REQ),
                    _F("--source", **_REQ), _F("--issued-at", **_REQ),
                    _F("--valid-from", **_REQ), _F("--valid-to", **_REQ),
                    _F("--expected-kwh", kw="expected_wh",
                       conv=cf.energy("expected_kwh"), **_REQ),
                    _F("--expected-peak-kw", kw="expected_peak_w",
                       conv=cf.opt(cf.power("expected_peak_kw"), 0)),
                    _F("--confidence-percent", kw="confidence_bp",
                       conv=cf.percent("confidence_percent"), default="50"),
                    _F("--availability-percent", kw="availability_bp",
                       conv=cf.percent("availability_percent"), default="100"),
                    _F("--note", conv=cf.or_empty),
                ),
            ),
            cf.list_command(
                "list", "list forecasts", "forecasts", _COLUMNS,
                forecasting.list_forecasts, (
                    _F("--site", kw="site_code"), _F("--source"),
                    _F("--status", choices=forecasting.FORECAST_STATUSES),
                ),
            ),
            cf.read_command(
                "show", "show one forecast", "forecast", _KEYS,
                forecasting.get_forecast, (_F("code"),),
            ),
            (
                "accuracy",
                "score forecasts against metered generation",
                _accuracy,
                (
                    cc.SITE_ARG, cc.FROM_ARG, cc.TO_ARG,
                    cc.arg("--source"),
                    cc.arg("--include-superseded", action="store_true"),
                ),
            ),
        ),
    )
