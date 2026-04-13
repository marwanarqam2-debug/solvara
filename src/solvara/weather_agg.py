"""Weather aggregation: daily and monthly station buckets.

Daily/monthly buckets summarise one station: mean and daylight-mean
irradiance, irradiation, wind mean/max, temperature means/extremes,
rainfall, heating/cooling degree-days (18 degC base). Suspect
observations are counted but excluded from metric aggregates;
estimated ones are included and make the bucket partial, as does any
shortfall against the declared sample interval (completeness and
neighbour-suspect detection live in ``weather_quality``).
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

from solvara import validate, weather
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import format_instant, format_month, window_stamps
from solvara.units import half_up_div, mean_int, ratio_bp

BUCKETS = ("daily", "monthly")
DAYLIGHT_MIN_MILLI = 10_000  # 10 W/m2 counts as daylight
DEGREE_DAY_BASE_MILLI = 18_000


def expected_slots(interval: int, seconds: int) -> int:
    return max(1, seconds // interval)


def metric_values(rows: list[Row], column: str) -> list[int]:
    return [int(row[column]) for row in rows if row[column] is not None]


def quality_counts(rows: list[Row]) -> dict[str, int]:
    return {q: sum(1 for r in rows if r["quality"] == q) for q in weather.OBSERVATION_QUALITIES}


def _degree_days(ambient: list[int], interval: int, *, heating: bool) -> int:
    gaps = [
        max(0, DEGREE_DAY_BASE_MILLI - v) if heating else max(0, v - DEGREE_DAY_BASE_MILLI)
        for v in ambient
    ]
    return half_up_div(sum(gaps) * interval, 86_400)


def _summarize(rows: list[Row], interval: int, expected: int) -> Payload:
    usable = [row for row in rows if row["quality"] != "suspect"]
    counts = quality_counts(rows)
    irradiance = metric_values(usable, "irradiance_wm2_milli")
    daylight = [v for v in irradiance if v >= DAYLIGHT_MIN_MILLI]
    wind = metric_values(usable, "wind_speed_ms_milli")
    ambient = metric_values(usable, "ambient_temp_c_milli")
    completeness = ratio_bp(len(rows), expected)
    return {
        "observations": len(rows),
        "expected_observations": expected,
        "completeness_bp": completeness,
        "actual_observations": counts["actual"],
        "estimated_observations": counts["estimated"],
        "suspect_observations": counts["suspect"],
        "mean_irradiance_wm2_milli": mean_int(irradiance),
        "daylight_observations": len(daylight),
        "daylight_hours_milli": half_up_div(len(daylight) * interval * 1000, 3600),
        "mean_daylight_irradiance_wm2_milli": mean_int(daylight),
        # milli-W/m2 summed over sample intervals, as milli-Wh/m2.
        "irradiation_wh_m2_milli": half_up_div(sum(irradiance) * interval, 3600),
        "wind_mean_ms_milli": mean_int(wind),
        "wind_max_ms_milli": max(wind) if wind else None,
        "ambient_mean_c_milli": mean_int(ambient),
        "ambient_min_c_milli": min(ambient) if ambient else None,
        "ambient_max_c_milli": max(ambient) if ambient else None,
        "module_mean_c_milli": mean_int(metric_values(usable, "module_temp_c_milli")),
        "rainfall_total_mm_milli": sum(metric_values(usable, "rainfall_mm_milli")),
        "heating_degree_days_milli": _degree_days(ambient, interval, heating=True),
        "cooling_degree_days_milli": _degree_days(ambient, interval, heating=False),
        "partial": (
            completeness is None
            or completeness < 10_000
            or counts["suspect"] > 0
            or counts["estimated"] > 0
        ),
    }


_MAX_INSTANT = datetime.max.replace(tzinfo=timezone.utc)


def _bucket_bounds(moment: datetime, bucket: str) -> tuple[datetime, datetime, str]:
    # The final bucket's exclusive end (next midnight / next month)
    # is unrepresentable at the calendar maximum; capping it there
    # is exact because the caller clips to the window end, which
    # cannot exceed it, and the cursor then reaches the window end.
    if bucket == "daily":
        start = moment.replace(hour=0, minute=0, second=0, microsecond=0)
        end = _MAX_INSTANT if start.date() == date.max else start + timedelta(days=1)
        return start, end, start.date().isoformat()
    start = moment.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    if (start.year, start.month) == (9999, 12):
        return start, _MAX_INSTANT, format_month(start.date())
    end = (start + timedelta(days=32)).replace(day=1)
    return start, end, format_month(start.date())


def aggregates(
    store: Store, *, station_code: str, start: datetime, end: datetime, bucket: str = "daily"
) -> Payload:
    """Daily or monthly weather buckets for one station over [start, end)."""
    bucket = validate.require_choice(bucket, BUCKETS, "bucket")
    start_stamp, end_stamp = window_stamps(start, end, "weather window")
    station = weather.station_row(store, station_code)
    interval = int(station["sample_interval_seconds"])
    rows = weather.observations_between(store, int(station["id"]), start_stamp, end_stamp)
    buckets: list[Payload] = []
    cursor = start
    while cursor < end:
        bound_start, bound_end, label = _bucket_bounds(cursor, bucket)
        clip_start, clip_end = max(bound_start, start), min(bound_end, end)
        members = [
            row
            for row in rows
            if format_instant(clip_start) <= str(row["at"]) < format_instant(clip_end)
        ]
        seconds = int((clip_end - clip_start).total_seconds())
        buckets.append(
            {
                "period": label,
                "starts_at": format_instant(clip_start),
                "ends_at": format_instant(clip_end),
                **_summarize(members, interval, expected_slots(interval, seconds)),
            }
        )
        cursor = bound_end
    window_seconds = int((end - start).total_seconds())
    return {
        "station": station["code"],
        "site": station["site_code"],
        "kind": station["kind"],
        "bucket": bucket,
        "from": start_stamp,
        "to": end_stamp,
        "sample_interval_seconds": interval,
        "buckets": buckets,
        "totals": _summarize(rows, interval, expected_slots(interval, window_seconds)),
        "partial": any(bool(item["partial"]) for item in buckets),
    }
