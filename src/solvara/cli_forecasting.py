"""Forecast commands."""

from __future__ import annotations

import argparse
from typing import Any

from solvara import forecasting
from solvara.cli_common import arg, command_group, entity_handler, list_handler, showing
from solvara.render import Payload, table
from solvara.store import Store
from solvara.timeutil import parse_instant
from solvara.units import parse_energy_wh, parse_percent_bp, parse_power_w

_KEYS = [
    ("code", "code"),
    ("site", "site"),
    ("source", "source"),
    ("status", "status"),
    ("revision", "revision"),
    ("issued_at", "issued"),
    ("valid_from", "valid from"),
    ("valid_to", "valid to"),
    ("expected_kwh", "expected kWh"),
    ("expected_peak_kw", "expected peak kW"),
    ("confidence", "confidence"),
    ("availability", "availability"),
]
_COLUMNS = [
    ("code", "code"),
    ("site", "site"),
    ("source", "source"),
    ("status", "status"),
    ("revision", "rev"),
    ("valid_from", "valid from"),
    ("expected_kwh", "expected kWh"),
    ("confidence", "confidence"),
]


def _add(args: argparse.Namespace, store: Store, actor: str) -> Payload:
    return forecasting.add_forecast(
        store,
        actor,
        code=args.code,
        site_code=args.site,
        source=args.source,
        issued_at=args.issued_at,
        valid_from=args.valid_from,
        valid_to=args.valid_to,
        expected_wh=parse_energy_wh(args.expected_kwh, "expected_kwh"),
        expected_peak_w=(
            parse_power_w(args.expected_peak_kw, "expected_peak_kw") if args.expected_peak_kw else 0
        ),
        confidence_bp=parse_percent_bp(args.confidence_percent, "confidence_percent"),
        availability_bp=parse_percent_bp(args.availability_percent, "availability_percent"),
        note=args.note or "",
    )


def _show(args: argparse.Namespace, store: Store) -> tuple[Payload, list[str], int]:
    return showing("forecast", forecasting.get_forecast(store, args.code), _KEYS)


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
            ("code", "code"),
            ("source", "source"),
            ("expected_wh", "expected Wh"),
            ("actual_wh", "actual Wh"),
            ("error_wh", "error Wh"),
            ("error_bp", "error bp"),
            ("partial", "partial"),
        ],
    )
    return {"accuracy": report}, lines, 1 if report["partial"] else 0


def register(sub: Any) -> None:
    command_group(
        sub,
        "forecast",
        "generation forecasts and accuracy",
        (
            (
                "add",
                "record a generation forecast",
                entity_handler("forecast", _KEYS, _add),
                (
                    arg("code"),
                    arg("--site", required=True),
                    arg("--source", required=True),
                    arg("--issued-at", required=True),
                    arg("--valid-from", required=True),
                    arg("--valid-to", required=True),
                    arg("--expected-kwh", required=True),
                    arg("--expected-peak-kw"),
                    arg("--confidence-percent", default="50"),
                    arg("--availability-percent", default="100"),
                    arg("--note"),
                ),
            ),
            (
                "list",
                "list forecasts",
                list_handler(
                    "forecasts",
                    _COLUMNS,
                    lambda args, store: forecasting.list_forecasts(
                        store, site_code=args.site, source=args.source, status=args.status
                    ),
                ),
                (
                    arg("--site"),
                    arg("--source"),
                    arg("--status", choices=forecasting.FORECAST_STATUSES),
                ),
            ),
            ("show", "show one forecast", _show, (arg("code"),)),
            (
                "accuracy",
                "score forecasts against metered generation",
                _accuracy,
                (
                    arg("--site", required=True),
                    arg("--from", dest="from_at", required=True),
                    arg("--to", dest="to_at", required=True),
                    arg("--source"),
                    arg("--include-superseded", action="store_true"),
                ),
            ),
        ),
    )
