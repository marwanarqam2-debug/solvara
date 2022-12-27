"""Performance checks: wind power curve, forecast baseline, summary.

The wind check scores a turbine against a declared power curve
(cut-in 3 m/s, rated 12 m/s, cut-out 25 m/s, cubic between cut-in
and rated): expected power per observation in milli-watts, half-up,
integrated over the station interval as
``sum(expected_milli_w) * interval_seconds / (3600 * 1000)`` Wh,
against the asset's own generation meters. Below the threshold ratio
the turbine is underperforming. The baseline check reuses active
generation forecasts fully inside the window as the expectation, and
the site summary combines ratio, weather completeness and baseline
so one answer carries every partial flag.
"""

from __future__ import annotations

from datetime import datetime

from solvara import metering, performance, weather, weather_quality
from solvara.assets import get_asset_row
from solvara.errors import ConflictError, ValidationError
from solvara.render import Payload
from solvara.sites import get_site_row
from solvara.store import Store
from solvara.timeutil import window_stamps
from solvara.units import (
    format_bp,
    format_kwh,
    half_up_div,
    mean_int,
    ratio_bp,
    require_threshold_bp,
)

CUT_IN_MS_MILLI = 3_000
RATED_MS_MILLI = 12_000
CUT_OUT_MS_MILLI = 25_000
_WIND_BANDS: tuple[tuple[int, int | None], ...] = (
    (0, CUT_IN_MS_MILLI),
    (CUT_IN_MS_MILLI, 6_000),
    (6_000, 9_000),
    (9_000, RATED_MS_MILLI),
    (RATED_MS_MILLI, CUT_OUT_MS_MILLI),
    (CUT_OUT_MS_MILLI, None),
)


def expected_turbine_milli_w(rated_w: int, wind_ms_milli: int) -> int:
    """Power-curve expected output in milli-watts for one wind sample."""
    if wind_ms_milli < CUT_IN_MS_MILLI or wind_ms_milli >= CUT_OUT_MS_MILLI:
        return 0
    if wind_ms_milli >= RATED_MS_MILLI:
        return rated_w * 1000
    numerator = wind_ms_milli**3 - CUT_IN_MS_MILLI**3
    denominator = RATED_MS_MILLI**3 - CUT_IN_MS_MILLI**3
    return half_up_div(rated_w * 1000 * numerator, denominator)


def wind_curve_check(
    store: Store,
    *,
    asset_code: str,
    station_code: str,
    start: datetime,
    end: datetime,
    threshold_bp: int = 8000,
) -> Payload:
    """Turbine generation against power-curve expectation from wind data."""
    require_threshold_bp(threshold_bp)
    start_stamp, end_stamp = window_stamps(start, end, "performance window")
    asset = get_asset_row(store, asset_code)
    if asset["kind"] != "wind_turbine":
        raise ConflictError(
            f"asset {asset_code} is a {asset['kind']}, not a wind turbine",
            code="asset_kind_mismatch",
        )
    station = weather.station_row(store, station_code)
    if int(station["site_id"]) != int(asset["site_id"]):
        raise ConflictError(
            f"station {station_code} is not at site {asset['site_code']}",
            code="station_site_mismatch",
        )
    if str(station["kind"]) not in weather.METRICS["wind_speed_ms_milli"][2]:
        raise ValidationError(
            f"a {station['kind']} station does not measure wind speed",
            code="metric_not_measured",
        )
    interval = int(station["sample_interval_seconds"])
    rated_w = int(asset["rated_power_w"])
    samples = [
        row
        for row in weather.observations_between(store, int(station["id"]), start_stamp, end_stamp)
        if row["wind_speed_ms_milli"] is not None and row["quality"] != "suspect"
    ]
    winds = [int(row["wind_speed_ms_milli"]) for row in samples]
    expected_wh = half_up_div(
        sum(expected_turbine_milli_w(rated_w, wind) for wind in winds) * interval, 3600 * 1000
    )
    energy = metering.asset_energy_between(
        store, asset_code=asset_code, kind="generation", start=start, end=end
    )
    actual_wh = int(energy["energy_wh"])
    ratio = ratio_bp(actual_wh, expected_wh) if expected_wh else None
    bands: list[Payload] = []
    for low, high in _WIND_BANDS:
        members = [w for w in winds if w >= low and (high is None or w < high)]
        bands.append(
            {
                "band_ms_milli": f"{low}..{high if high is not None else ''}",
                "observations": len(members),
                "mean_wind_ms_milli": mean_int(members),
                "expected_wh": half_up_div(
                    sum(expected_turbine_milli_w(rated_w, w) for w in members) * interval,
                    3600 * 1000,
                ),
            }
        )
    estimated = sum(1 for row in samples if row["quality"] == "estimated")
    return {
        "asset": asset["code"],
        "site": asset["site_code"],
        "station": station["code"],
        "from": start_stamp,
        "to": end_stamp,
        "rated_w": rated_w,
        "observations": len(samples),
        "estimated_observations": estimated,
        "mean_wind_ms_milli": mean_int(winds),
        "max_wind_ms_milli": max(winds) if winds else None,
        "expected_wh": expected_wh,
        "expected_kwh": format_kwh(expected_wh),
        "actual_wh": actual_wh,
        "actual_kwh": format_kwh(actual_wh),
        "ratio_bp": ratio,
        "ratio": format_bp(ratio),
        "threshold_bp": threshold_bp,
        "underperforming": bool(ratio is not None and ratio < threshold_bp),
        "bands": bands,
        "partial": bool(energy["partial"]) or not samples or estimated > 0,
    }


def forecast_baseline(
    store: Store,
    *,
    site_code: str,
    start: datetime,
    end: datetime,
    min_ratio_bp: int | None = None,
) -> Payload:
    """Actual generation against active forecasts inside the window."""
    start_stamp, end_stamp = window_stamps(start, end, "performance window")
    if min_ratio_bp is not None:
        require_threshold_bp(min_ratio_bp, "min_ratio")
    site = get_site_row(store, site_code)
    row = store.fetch_one(
        "SELECT COUNT(*) AS n, COALESCE(SUM(expected_wh), 0) AS expected"
        " FROM forecasts WHERE site_id = ? AND status = 'active'"
        " AND valid_from >= ? AND valid_to <= ?",
        (site["id"], start_stamp, end_stamp),
    )
    forecasts = int(row["n"]) if row else 0
    expected_wh = int(row["expected"]) if row else 0
    generation = metering.energy_between(
        store, site_code=site_code, kind="generation", start=start, end=end
    )
    actual_wh = int(generation["energy_wh"])
    ratio = ratio_bp(actual_wh, expected_wh) if expected_wh else None
    return {
        "site": site["code"],
        "from": start_stamp,
        "to": end_stamp,
        "forecasts": forecasts,
        "expected_wh": expected_wh,
        "expected_kwh": format_kwh(expected_wh),
        "actual_wh": actual_wh,
        "actual_kwh": format_kwh(actual_wh),
        "ratio_bp": ratio,
        "ratio": format_bp(ratio),
        "min_ratio_bp": min_ratio_bp,
        "below_min_ratio": bool(
            min_ratio_bp is not None and (ratio is None or ratio < min_ratio_bp)
        ),
        "partial": forecasts == 0 or bool(generation["partial"]),
    }


def site_summary(
    store: Store,
    *,
    site_code: str,
    start: datetime,
    end: datetime,
    station_code: str | None = None,
    min_pr_bp: int | None = None,
) -> Payload:
    """Ratio, weather completeness and forecast baseline in one answer."""
    site = get_site_row(store, site_code)
    ratio = performance.ratio_payload(
        store, site, start, end, station_code, min_pr_bp, require_solar=False
    )
    completeness = weather_quality.completeness(store, start=start, end=end, site_code=site_code)
    baseline = forecast_baseline(store, site_code=site_code, start=start, end=end)
    return {
        **ratio,
        "weather_completeness_bp": completeness["completeness_bp"],
        "below_threshold_stations": completeness["below_threshold_stations"],
        "forecasts": baseline["forecasts"],
        "forecast_expected_wh": baseline["expected_wh"],
        "forecast_ratio_bp": baseline["ratio_bp"],
        "partial": bool(ratio["partial"] or completeness["partial"] or baseline["partial"]),
    }
