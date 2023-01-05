"""Performance analytics commands: ratio, yield, wind curve, baseline."""

from __future__ import annotations

from typing import Any

from solvara import cli_common as cc
from solvara import performance, performance_checks
from solvara.render import Payload, kv, table
from solvara.units import parse_percent_bp


def _kv_lines(keys: list[str]) -> Any:
    return lambda report: kv(report, [(key, key) for key in keys])


def _percent(text: str | None, field: str) -> int | None:
    return parse_percent_bp(text, field) if text else None


_ratio = cc.window_lines_handler(
    "performance",
    lambda a, s, start, end: performance.performance_ratio(
        s,
        site_code=a.site,
        start=start,
        end=end,
        station_code=a.station,
        min_pr_bp=_percent(a.min_pr_percent, "min_pr_percent"),
    ),
    _kv_lines(
        [
            "site",
            "station",
            "rated_solar_kwp",
            "observations",
            "mean_irradiance_wm2_milli",
            "actual_kwh",
            "expected_kwh",
            "performance_ratio",
            "performance_ratio_bp",
            "specific_yield_wh_per_kwp",
            "capacity_factor_bp",
            "partial",
        ]
    ),
    lambda report: bool(report["partial"]) or bool(report["below_min_pr"]),
)


def _yield_lines(report: Payload) -> list[str]:
    lines = [
        f"{report['site']}: {report['generation_kwh']} kWh,"
        f" specific yield {report['specific_yield_wh_per_kwp']} Wh/kWp,"
        f" capacity factor {report['capacity_factor_bp']} bp"
    ]
    lines += table(
        list(report["assets"]),
        [
            "asset",
            "rated_w",
            "generation_kwh",
            "specific_yield_wh_per_kwp",
            "capacity_factor_bp",
            "partial",
        ],
    )
    return lines


_yield = cc.window_lines_handler(
    "performance",
    lambda a, s, start, end: performance.specific_yield(s, site_code=a.site, start=start, end=end),
    _yield_lines,
    "partial",
)


def _wind_lines(report: Payload) -> list[str]:
    lines = [
        f"{report['asset']} at {report['station']}: actual {report['actual_kwh']} kWh"
        f" vs expected {report['expected_kwh']} kWh, ratio {report['ratio']}"
        f" ({report['ratio_bp']} bp), underperforming {report['underperforming']}"
    ]
    lines += table(
        list(report["bands"]),
        ["band_ms_milli", "observations", "mean_wind_ms_milli", "expected_wh"],
    )
    return lines


_wind_curve = cc.window_lines_handler(
    "performance",
    lambda a, s, start, end: performance_checks.wind_curve_check(
        s,
        asset_code=a.asset,
        station_code=a.station,
        start=start,
        end=end,
        threshold_bp=parse_percent_bp(a.threshold_percent, "threshold_percent"),
    ),
    _wind_lines,
    lambda report: bool(report["underperforming"]) or bool(report["partial"]),
)

_baseline = cc.window_lines_handler(
    "performance",
    lambda a, s, start, end: performance_checks.forecast_baseline(
        s,
        site_code=a.site,
        start=start,
        end=end,
        min_ratio_bp=_percent(a.min_ratio_percent, "min_ratio_percent"),
    ),
    _kv_lines(["site", "forecasts", "expected_kwh", "actual_kwh", "ratio", "ratio_bp", "partial"]),
    lambda report: bool(report["partial"]) or bool(report["below_min_ratio"]),
)

_summary = cc.window_lines_handler(
    "performance",
    lambda a, s, start, end: performance_checks.site_summary(
        s,
        site_code=a.site,
        start=start,
        end=end,
        station_code=a.station,
        min_pr_bp=_percent(a.min_pr_percent, "min_pr_percent"),
    ),
    _kv_lines(
        [
            "site",
            "performance_ratio",
            "performance_ratio_bp",
            "specific_yield_wh_per_kwp",
            "capacity_factor_bp",
            "weather_completeness_bp",
            "below_threshold_stations",
            "forecast_ratio_bp",
            "partial",
        ]
    ),
    lambda report: bool(report["partial"]) or bool(report["below_min_pr"]),
)

_STATION_ARG = cc.arg("--station", required=True)


def register(sub: Any) -> None:
    cmd, arg = cc.cmd, cc.arg
    cc.command_group(
        sub,
        "performance",
        "weather-normalised performance analytics",
        (
            cmd(
                "ratio",
                "performance ratio against irradiance",
                _ratio,
                cc.SITE_ARG,
                cc.FROM_ARG,
                cc.TO_ARG,
                arg("--station"),
                arg("--min-pr-percent"),
            ),
            cmd(
                "yield",
                "specific yield and capacity factor",
                _yield,
                cc.SITE_ARG,
                cc.FROM_ARG,
                cc.TO_ARG,
            ),
            cmd(
                "wind-curve",
                "turbine output against the power curve",
                _wind_curve,
                arg("--asset", required=True),
                _STATION_ARG,
                cc.FROM_ARG,
                cc.TO_ARG,
                arg("--threshold-percent", default="80"),
            ),
            cmd(
                "baseline",
                "actual generation against forecasts",
                _baseline,
                cc.SITE_ARG,
                cc.FROM_ARG,
                cc.TO_ARG,
                arg("--min-ratio-percent"),
            ),
            cmd(
                "summary",
                "ratio, completeness and baseline",
                _summary,
                cc.SITE_ARG,
                cc.FROM_ARG,
                cc.TO_ARG,
                arg("--station"),
                arg("--min-pr-percent"),
            ),
        ),
    )
