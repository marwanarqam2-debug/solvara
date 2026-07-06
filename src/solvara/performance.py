"""Performance analytics: weather-normalised yield against metering.

Performance ratio compares metered generation with the energy the
recorded irradiance implies for the installed solar capacity. The
arithmetic is exact integer milli-units with one half-up rounding at
each reported step: mean irradiance is the half-up mean of pooled
non-suspect samples (one named station, or every active station at
the site), expected watt-hours are
``mean_irradiance_milli * rated_w * window_seconds / (1000 * 1000 * 3600)``
half-up (irradiance over the 1000 W/m2 reference, times rated watts,
times hours), and the ratio is basis points of actual over expected.
Specific yield is watt-hours per kWp (numerically milli-kWh/kWp);
capacity factor is actual over rated-times-hours with no intermediate
rounding. Partial metering, estimated weather, or missing irradiance
propagate as ``partial`` — never as a clean ratio. Meter intervals
are attributed to their end reading, and the interval ending exactly
at the window end counts (the window is (from, to] for generation),
so a 10:00-12:00 window scores the energy metered up to 12:00.

Wind power-curve, forecast-baseline and combined site-summary
checks live in ``performance_checks``.
"""

from __future__ import annotations

from datetime import datetime

from solvara import metering, sqlident, weather
from solvara.errors import ConflictError, ValidationError
from solvara.render import Payload
from solvara.sites import get_site_row
from solvara.store import Row, Store
from solvara.timeutil import format_instant, window_stamps
from solvara.units import (
    format_bp,
    format_kw,
    format_kwh,
    half_up_div,
    mean_int,
    ratio_bp,
    require_threshold_bp,
)

_INSTALLED = ("installed", "operating", "maintenance", "faulted", "curtailed")


def _assets(store: Store, site_id: int, kind: str) -> list[Row]:
    return store.fetch_all(
        sqlident.in_list_sql(
            "SELECT * FROM assets WHERE site_id = ? AND kind = ? AND status",
            len(_INSTALLED),
            " ORDER BY code",
        ),
        (site_id, kind, *_INSTALLED),
    )


def _solar_rated_w(store: Store, site_id: int) -> int:
    return sum(int(asset["rated_power_w"]) for asset in _assets(store, site_id, "solar_array"))


def _irradiance_pool(
    store: Store, site: Row, station_code: str | None, start_stamp: str, end_stamp: str
) -> tuple[list[int], int, int, int]:
    """Pooled non-suspect irradiance samples, estimated count, stations."""
    if station_code is not None:
        station = weather.station_row(store, station_code)
        if int(station["site_id"]) != int(site["id"]):
            raise ConflictError(
                f"station {station_code} is not at site {site['code']}",
                code="station_site_mismatch",
            )
        if (
            "irradiance_wm2_milli" not in weather.METRICS
            or str(station["kind"]) not in (weather.METRICS["irradiance_wm2_milli"][2])
        ):
            raise ValidationError(
                f"a {station['kind']} station does not measure irradiance",
                code="metric_not_measured",
            )
        station_ids = [int(station["id"])]
    else:
        station_ids = [
            int(s["id"])
            for s in weather.site_stations(store, int(site["id"]))
            if str(s["kind"]) in weather.METRICS["irradiance_wm2_milli"][2]
        ]
    values: list[int] = []
    estimated = 0
    suspect = 0
    for station_id in station_ids:
        for row in weather.observations_between(store, station_id, start_stamp, end_stamp):
            if row["irradiance_wm2_milli"] is None:
                continue
            if row["quality"] == "suspect":
                suspect += 1
                continue
            values.append(int(row["irradiance_wm2_milli"]))
            estimated += 1 if row["quality"] == "estimated" else 0
    return values, estimated, suspect, len(station_ids)


def actual_generation(
    store: Store,
    start: datetime,
    end: datetime,
    *,
    site_code: str | None = None,
    asset_code: str | None = None,
) -> tuple[int, int, bool]:
    """Generation Wh, interval count and partial flag over (start, end].

    Widening by a second captures the interval ending at ``end``;
    dropping the interval ending at ``start`` keeps the previous
    window's energy out, matching forecast scoring.
    """
    if asset_code is not None:
        intervals = metering.asset_intervals_between(
            store,
            asset_code=asset_code,
            kind="generation",
            start=start,
            end=end,
            end_inclusive=True,
        )
    else:
        intervals = metering.intervals_between(
            store,
            site_code=str(site_code),
            kind="generation",
            start=start,
            end=end,
            end_inclusive=True,
        )
    kept = [i for i in intervals if str(i["ends_at"]) != format_instant(start)]
    return (
        sum(int(i["energy_wh"]) for i in kept),
        len(kept),
        any(bool(i["partial"]) for i in kept),
    )


def ratio_payload(
    store: Store,
    site: Row,
    start: datetime,
    end: datetime,
    station_code: str | None,
    min_pr_bp: int | None,
    *,
    require_solar: bool,
) -> Payload:
    start_stamp, end_stamp = window_stamps(start, end, "performance window")
    if min_pr_bp is not None:
        require_threshold_bp(min_pr_bp, "min_pr")
    rated_w = _solar_rated_w(store, int(site["id"]))
    if require_solar and rated_w == 0:
        raise ConflictError(
            f"site {site['code']} has no installed solar capacity", code="no_solar_capacity"
        )
    values, estimated, suspect, stations = _irradiance_pool(
        store, site, station_code, start_stamp, end_stamp
    )
    actual_wh, _intervals, metering_partial = actual_generation(
        store, start, end, site_code=str(site["code"])
    )
    seconds = int((end - start).total_seconds())
    mean_irradiance = mean_int(values)
    expected_wh = (
        half_up_div(mean_irradiance * rated_w * seconds, 1000 * 1000 * 3600)
        if mean_irradiance is not None and rated_w
        else None
    )
    pr_bp = ratio_bp(actual_wh, expected_wh) if expected_wh else None
    return {
        "site": site["code"],
        "station": station_code,
        "stations": stations,
        "from": start_stamp,
        "to": end_stamp,
        "rated_solar_w": rated_w,
        "rated_solar_kwp": format_kw(rated_w),
        "observations": len(values),
        "estimated_observations": estimated,
        "suspect_observations": suspect,
        "mean_irradiance_wm2_milli": mean_irradiance,
        "reference_yield_hours_milli": (
            half_up_div(mean_irradiance * seconds, 3_600_000)
            if mean_irradiance is not None
            else None
        ),
        "actual_wh": actual_wh,
        "actual_kwh": format_kwh(actual_wh),
        "expected_wh": expected_wh,
        "expected_kwh": format_kwh(expected_wh) if expected_wh is not None else None,
        "performance_ratio_bp": pr_bp,
        "performance_ratio": format_bp(pr_bp),
        "specific_yield_wh_per_kwp": (half_up_div(actual_wh * 1000, rated_w) if rated_w else None),
        "capacity_factor_bp": (ratio_bp(actual_wh * 3600, rated_w * seconds) if rated_w else None),
        "min_pr_bp": min_pr_bp,
        "below_min_pr": bool(min_pr_bp is not None and (pr_bp is None or pr_bp < min_pr_bp)),
        "partial": metering_partial or not values or estimated > 0 or suspect > 0 or rated_w == 0,
    }


def performance_ratio(
    store: Store,
    *,
    site_code: str,
    start: datetime,
    end: datetime,
    station_code: str | None = None,
    min_pr_bp: int | None = None,
) -> Payload:
    """Actual generation against irradiance-implied expected energy."""
    site = get_site_row(store, site_code)
    return ratio_payload(store, site, start, end, station_code, min_pr_bp, require_solar=True)


def specific_yield(store: Store, *, site_code: str, start: datetime, end: datetime) -> Payload:
    """Per-array and site specific yield and capacity factor."""
    window_stamps(start, end, "performance window")
    site = get_site_row(store, site_code)
    seconds = int((end - start).total_seconds())
    entries: list[Payload] = []
    for asset in _assets(store, int(site["id"]), "solar_array"):
        actual_wh, intervals, metering_partial = actual_generation(
            store, start, end, asset_code=str(asset["code"])
        )
        rated_w = int(asset["rated_power_w"])
        entries.append(
            {
                "asset": asset["code"],
                "status": asset["status"],
                "rated_w": rated_w,
                "generation_wh": actual_wh,
                "generation_kwh": format_kwh(actual_wh),
                "intervals": intervals,
                "specific_yield_wh_per_kwp": half_up_div(actual_wh * 1000, rated_w),
                "capacity_factor_bp": ratio_bp(actual_wh * 3600, rated_w * seconds),
                "partial": metering_partial or intervals == 0,
            }
        )
    rated_w = sum(int(e["rated_w"]) for e in entries)
    if rated_w == 0:
        raise ConflictError(
            f"site {site_code} has no installed solar capacity", code="no_solar_capacity"
        )
    actual_wh = sum(int(e["generation_wh"]) for e in entries)
    return {
        "site": site["code"],
        "from": format_instant(start),
        "to": format_instant(end),
        "rated_solar_w": rated_w,
        "generation_wh": actual_wh,
        "generation_kwh": format_kwh(actual_wh),
        "specific_yield_wh_per_kwp": half_up_div(actual_wh * 1000, rated_w),
        "capacity_factor_bp": ratio_bp(actual_wh * 3600, rated_w * seconds),
        "assets": entries,
        "partial": any(bool(e["partial"]) for e in entries),
    }
