"""Forecast commands."""

from __future__ import annotations

import argparse
from typing import Any

from solvara import forecast_accuracy, forecasting
from solvara.cli_common import (
    CODE_ARG,
    FROM_ARG,
    NOTE_ARG,
    SITE_ARG,
    TO_ARG,
    Columns,
    arg,
    cmd,
    command_group,
    entity_handler,
    lines_handler,
    list_handler,
    show_handler,
    window_lines_handler,
)
from solvara.render import Payload, table
from solvara.store import Store
from solvara.timeutil import parse_day
from solvara.units import parse_energy_wh, parse_percent_bp, parse_power_w

_KEYS: Columns = [
    "code",
    "site",
    "source",
    "status",
    "revision",
    ("issued_at", "issued"),
    ("valid_from", "valid from"),
    ("valid_to", "valid to"),
    ("expected_kwh", "expected kWh"),
    ("expected_peak_kw", "expected peak kW"),
    "confidence",
    "availability",
]
_COLUMNS: Columns = [
    "code",
    "site",
    "source",
    "status",
    ("revision", "rev"),
    ("valid_from", "valid from"),
    ("expected_kwh", "expected kWh"),
    "confidence",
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


_show = show_handler("forecast", _KEYS, forecasting.get_forecast)


def _accuracy_lines(report: Payload) -> list[str]:
    lines = [
        f"site {report['site']} forecasts {report['forecasts']} partial {report['partial']}",
        f"mean abs error Wh: {report['mean_abs_error_wh']}",
        f"bias Wh: {report['bias_wh']}",
        f"mean abs error bp: {report['mean_abs_error_bp']}",
    ]
    lines += table(
        list(report["scores"]),
        [
            "code",
            "source",
            ("expected_wh", "expected Wh"),
            ("actual_wh", "actual Wh"),
            ("error_wh", "error Wh"),
            ("error_bp", "error bp"),
            "partial",
        ],
    )
    return lines


_accuracy = window_lines_handler(
    "accuracy",
    lambda a, s, start, end: forecasting.forecast_accuracy(
        s,
        site_code=a.site,
        start=start,
        end=end,
        source=a.source,
        include_superseded=bool(a.include_superseded),
    ),
    _accuracy_lines,
    "partial",
)


def _report_lines(report: Payload) -> list[str]:
    rollup = report["rollup"]
    lines = [
        f"forecast accuracy {report['from_date']}..{report['to_date']}:"
        f" {rollup['forecasts']} forecasts at {rollup['sites_with_forecasts']}"
        f"/{rollup['sites']} sites, MAE {rollup['mean_abs_error_wh']} Wh,"
        f" bias {rollup['bias_wh']} Wh ({rollup['bias_bp']} bp),"
        f" weighted error {rollup['weighted_abs_error_bp']} bp"
        f" ({rollup['weighted_abs_error_percent']}),"
        f" coverage {rollup['coverage_bp']} bp ({rollup['coverage_percent']})"
        + (", ATTENTION REQUIRED" if report["attention_required"] else "")
    ]
    lines += table(
        list(report["by_site"]),
        [
            "site",
            "forecasts",
            ("expected_wh", "expected Wh"),
            ("actual_wh", "actual Wh"),
            ("mean_abs_error_wh", "MAE Wh"),
            ("bias_wh", "bias Wh"),
            ("weighted_abs_error_bp", "error bp"),
            ("coverage_bp", "coverage bp"),
            "partial",
        ],
    )
    lines += table(
        list(report["by_asset_kind"]),
        [
            "asset_kind",
            "forecasts",
            ("expected_allocated_wh", "allocated Wh"),
            ("actual_wh", "actual Wh"),
            ("mean_abs_error_wh", "MAE Wh"),
            ("bias_bp", "bias bp"),
            ("weighted_abs_error_bp", "error bp"),
            ("actual_share_bp", "share bp"),
        ],
    )
    lines += table(
        list(report["worst_days"]),
        [
            "rank",
            "date",
            "forecasts",
            ("expected_wh", "expected Wh"),
            ("actual_wh", "actual Wh"),
            ("mean_abs_error_wh", "MAE Wh"),
            ("weighted_abs_error_bp", "error bp"),
        ],
    )
    lines += table(
        list(report["horizon_buckets"]),
        ["bucket", "forecasts", ("weighted_abs_error_bp", "error bp")],
    )
    return lines


_accuracy_report = lines_handler(
    "forecast_accuracy",
    lambda a, s: forecast_accuracy.forecast_accuracy_report(
        s,
        from_day=parse_day(a.from_at, "from"),
        to_day=parse_day(a.to_at, "to"),
        site_code=a.site,
        source=a.source,
        include_superseded=bool(a.include_superseded),
        max_error_bp=a.max_error_bp,
        min_coverage_bp=a.min_coverage_bp,
        worst_days=a.worst_days,
    ),
    _report_lines,
    "attention_required",
)


def register(sub: Any) -> None:
    command_group(
        sub,
        "forecast",
        "generation forecasts and accuracy",
        (
            cmd(
                "add",
                "record a generation forecast",
                entity_handler("forecast", _KEYS, _add),
                CODE_ARG,
                SITE_ARG,
                arg("--source", required=True),
                arg("--issued-at", required=True),
                arg("--valid-from", required=True),
                arg("--valid-to", required=True),
                arg("--expected-kwh", required=True),
                arg("--expected-peak-kw"),
                arg("--confidence-percent", default="50"),
                arg("--availability-percent", default="100"),
                NOTE_ARG,
            ),
            cmd(
                "list",
                "list forecasts",
                list_handler(
                    "forecasts",
                    _COLUMNS,
                    lambda args, store: forecasting.list_forecasts(
                        store, site_code=args.site, source=args.source, status=args.status
                    ),
                ),
                arg("--site"),
                arg("--source"),
                arg("--status", choices=forecasting.FORECAST_STATUSES),
            ),
            cmd("show", "show one forecast", _show, CODE_ARG),
            cmd(
                "accuracy",
                "score forecasts against metered generation",
                _accuracy,
                SITE_ARG,
                FROM_ARG,
                TO_ARG,
                arg("--source"),
                arg("--include-superseded", action="store_true"),
            ),
            cmd(
                "accuracy-report",
                "fleet forecast accuracy by site and asset kind over whole days",
                _accuracy_report,
                FROM_ARG,
                TO_ARG,
                arg("--site"),
                arg("--source"),
                arg("--include-superseded", action="store_true"),
                arg("--max-error-bp", type=int),
                arg("--min-coverage-bp", type=int),
                arg("--worst-days", type=int, default=5),
            ),
        ),
    )
