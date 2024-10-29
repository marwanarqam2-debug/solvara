"""Site-day construction for the weather-impact report.

Fixed physical bands, the five batched queries, and the per-site-day
join of contained generation intervals with pooled non-suspect weather
means. See ``weather_impact`` for the report semantics.
"""

from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime

from solvara.availability import union_seconds
from solvara.render import Payload
from solvara.store import Row
from solvara.units import half_up_div, mean_int, median_int, ratio_bp

METRICS = {
    "irradiance": "irradiance_wm2_milli",
    "wind_speed": "wind_speed_ms_milli",
    "ambient_temp": "ambient_temp_c_milli",
    "module_temp": "module_temp_c_milli",
}
BANDS: dict[str, tuple[tuple[str, int | None, int | None], ...]] = {
    "irradiance": (
        ("<100", None, 100_000),
        ("100-300", 100_000, 300_000),
        ("300-500", 300_000, 500_000),
        ("500-700", 500_000, 700_000),
        (">=700", 700_000, None),
    ),
    "wind_speed": (
        ("<3", None, 3_000),
        ("3-6", 3_000, 6_000),
        ("6-9", 6_000, 9_000),
        ("9-12", 9_000, 12_000),
        ("12-25", 12_000, 25_000),
        (">=25", 25_000, None),
    ),
    "ambient_temp": (
        ("<-10", None, -10_000),
        ("-10-0", -10_000, 0),
        ("0-10", 0, 10_000),
        ("10-20", 10_000, 20_000),
        ("20-30", 20_000, 30_000),
        (">=30", 30_000, None),
    ),
}
UNITS = {"irradiance": "W/m2", "wind_speed": "m/s", "ambient_temp": "degC"}
SITES_SQL = "SELECT code, kind, status FROM sites WHERE (? IS NULL OR code = ?) ORDER BY code"
ASSETS_SQL = (
    "SELECT s.code AS site_code, a.code, a.kind, a.rated_power_w,"
    " EXISTS (SELECT 1 FROM meters m WHERE m.asset_id = a.id AND m.kind = 'generation')"
    " AS metered FROM assets a JOIN sites s ON s.id = a.site_id"
    " WHERE (? IS NULL OR s.code = ?) AND a.status NOT IN ('planned', 'decommissioned')"
    " ORDER BY s.code, a.code"
)
STATIONS_SQL = (
    "SELECT s.code AS site_code, w.sample_interval_seconds FROM weather_stations w"
    " JOIN sites s ON s.id = w.site_id WHERE (? IS NULL OR s.code = ?)"
    " AND w.status = 'active' ORDER BY s.code, w.code"
)
WEATHER_SQL = (
    "SELECT s.code AS site_code, substr(o.at, 1, 10) AS day, COUNT(*) AS observations,"
    " SUM(o.quality = 'estimated') AS estimated, SUM(o.quality = 'suspect') AS suspect,"
    " SUM(CASE WHEN o.quality != 'suspect' THEN o.irradiance_wm2_milli END) AS irradiance_sum,"
    " COUNT(CASE WHEN o.quality != 'suspect' THEN o.irradiance_wm2_milli END) AS irradiance_count,"
    " SUM(CASE WHEN o.quality != 'suspect' THEN o.wind_speed_ms_milli END) AS wind_speed_sum,"
    " COUNT(CASE WHEN o.quality != 'suspect' THEN o.wind_speed_ms_milli END) AS wind_speed_count,"
    " SUM(CASE WHEN o.quality != 'suspect' THEN o.ambient_temp_c_milli END) AS ambient_temp_sum,"
    " COUNT(CASE WHEN o.quality != 'suspect' THEN o.ambient_temp_c_milli END)"
    " AS ambient_temp_count,"
    " SUM(CASE WHEN o.quality != 'suspect' THEN o.module_temp_c_milli END) AS module_temp_sum,"
    " COUNT(CASE WHEN o.quality != 'suspect' THEN o.module_temp_c_milli END) AS module_temp_count,"
    " MAX(CASE WHEN o.quality != 'suspect' THEN o.wind_speed_ms_milli END) AS wind_max"
    " FROM weather_observations o JOIN weather_stations w ON w.id = o.station_id"
    " JOIN sites s ON s.id = w.site_id WHERE (? IS NULL OR s.code = ?)"
    " AND w.status = 'active' AND o.at >= ? AND o.at < ? GROUP BY s.code, day"
)
INTERVALS_SQL = (
    "SELECT * FROM (SELECT m.code AS meter_code, s.code AS site_code,"
    " a.code AS asset_code, m.multiplier, r.at, r.cumulative_wh, r.quality, r.is_reset,"
    " LAG(r.at) OVER w AS prev_at, LAG(r.cumulative_wh) OVER w AS prev_wh,"
    " LAG(r.quality) OVER w AS prev_quality FROM readings r"
    " JOIN meters m ON m.id = r.meter_id JOIN sites s ON s.id = m.site_id"
    " LEFT JOIN assets a ON a.id = m.asset_id WHERE m.kind = 'generation'"
    " AND (? IS NULL OR s.code = ?) WINDOW w AS (PARTITION BY m.id ORDER BY r.at))"
    " WHERE prev_at IS NOT NULL AND at > ? AND at <= ? ORDER BY site_code, at, meter_code"
)


@dataclass
class Capacity:
    metered_w: int = 0
    solar_w: int = 0
    wind_w: int = 0
    unmetered_w: int = 0
    asset_w: dict[str, int] = field(default_factory=dict)


def band_label(covariate: str, value: int) -> str:
    for label, low, high in BANDS[covariate]:
        if (low is None or value >= low) and (high is None or value < high):
            return label
    raise AssertionError("bands cover every value")  # pragma: no cover


def metric_mean(row: Row | None, name: str) -> int | None:
    if row is None or not row[f"{name}_count"]:
        return None
    return half_up_div(int(row[f"{name}_sum"]), int(row[f"{name}_count"]))


def site_day(
    site: Row,
    day: date,
    capacity: Capacity,
    expected_obs: int,
    weather: Row | None,
    intervals: list[Payload],
) -> Payload:
    rated, solar_w, wind_w = capacity.metered_w, capacity.solar_w, capacity.wind_w
    primary = (
        None if solar_w == wind_w == 0 else "irradiance" if solar_w >= wind_w else "wind_speed"
    )
    contained = [i for i in intervals if not i["spanning"]]
    generation = sum(int(i["energy_wh"]) for i in contained) if contained else None
    spans: dict[str, list[tuple[datetime, datetime]]] = defaultdict(list)
    for item in contained:
        spans[str(item["asset"])].append((item["starts"], item["ends"]))
    covered_w_seconds = sum(
        watts * min(union_seconds(spans.get(code, [])), 86_400)
        for code, watts in capacity.asset_w.items()
    )
    coverage_bp = ratio_bp(covered_w_seconds, rated * 86_400) if rated else None
    observations = int(weather["observations"]) if weather else 0
    estimated = int(weather["estimated"] or 0) if weather else 0
    suspect = int(weather["suspect"] or 0) if weather else 0
    completeness_bp = ratio_bp(observations, expected_obs) if expected_obs else None
    means = {name: metric_mean(weather, name) for name in METRICS}
    reasons: list[str] = []
    if not rated:
        reasons.append("no_metered_capacity")
    if capacity.unmetered_w:
        reasons.append("unmetered_capacity")
    if not contained:
        reasons.append("no_generation_intervals")
    if any(i["spanning"] for i in intervals):
        reasons.append("spanning_intervals")
    if any(i["partial"] for i in contained):
        reasons.append("estimated_or_reset_intervals")
    if coverage_bp is not None and coverage_bp < 9_500:
        reasons.append("generation_coverage_below_95pct")
    if not expected_obs:
        reasons.append("no_weather_stations")
    elif not observations:
        reasons.append("no_weather_observations")
    if suspect:
        reasons.append("suspect_observations")
    if estimated:
        reasons.append("estimated_observations")
    if completeness_bp is not None and completeness_bp < 9_500:
        reasons.append("weather_completeness_below_95pct")
    if primary is None or means[primary] is None:
        reasons.append("missing_primary_covariate")
    cf_bp = (
        ratio_bp(generation * 3600, rated * 86_400) if generation is not None and rated else None
    )
    entry: Payload = {"site": site["code"], "site_kind": site["kind"], "date": day.isoformat()}
    entry.update(primary_covariate=primary, metered_rated_w=rated)
    entry.update(solar_metered_w=solar_w, wind_metered_w=wind_w)
    entry.update(unmetered_w=capacity.unmetered_w)
    entry.update(generation_wh=generation, capacity_factor_bp=cf_bp)
    entry.update(intervals=len(contained), spanning_intervals=len(intervals) - len(contained))
    entry.update(generation_coverage_bp=coverage_bp, observations=observations)
    entry.update(expected_observations=expected_obs, weather_completeness_bp=completeness_bp)
    entry.update(estimated_observations=estimated, suspect_observations=suspect)
    entry.update({f"mean_{name}_milli": means[name] for name in METRICS})
    entry.update(
        wind_max_ms_milli=int(weather["wind_max"])
        if weather and weather["wind_max"] is not None
        else None
    )
    entry.update(partial_reasons=reasons, partial=bool(reasons))
    entry.update(assessable=not reasons and cf_bp is not None)
    primary_mean = means[primary] if primary else None
    entry.update(
        band=band_label(primary, primary_mean) if primary and primary_mean is not None else None
    )
    entry.update(peer_days=0, expected_capacity_factor_bp=None, band_ratio_bp=None)
    entry.update(underperforming=False)
    return entry


def correlation_bp(pairs: list[tuple[int, int]]) -> int | None:
    """Pearson r in bp over (covariate, capacity-factor) pairs."""
    if len(pairs) < 3:
        return None
    n = len(pairs)
    sx = sum(p[0] for p in pairs)
    sy = sum(p[1] for p in pairs)
    sxx = sum(p[0] ** 2 for p in pairs)
    syy = sum(p[1] ** 2 for p in pairs)
    sxy = sum(p[0] * p[1] for p in pairs)
    var_x, var_y = n * sxx - sx * sx, n * syy - sy * sy
    if var_x <= 0 or var_y <= 0:
        return None
    return round((n * sxy - sx * sy) / math.sqrt(var_x * var_y) * 10_000)


def band_rows(days: list[Payload]) -> list[Payload]:
    rows: list[Payload] = []
    for covariate, bands in BANDS.items():
        usable = [
            d
            for d in days
            if d["capacity_factor_bp"] is not None and d[f"mean_{covariate}_milli"] is not None
        ]
        for label, _low, _high in bands:
            members = [
                d
                for d in usable
                if band_label(covariate, int(d[f"mean_{covariate}_milli"])) == label
            ]
            assessable = [d for d in members if d["assessable"]]
            generation = sum(int(d["generation_wh"]) for d in members)
            rated_days = sum(int(d["metered_rated_w"]) for d in members)
            rows.append(
                {
                    "covariate": covariate,
                    "unit": UNITS[covariate],
                    "band": label,
                    "site_days": len(members),
                    "assessable_days": len(assessable),
                    "partial_days": len(members) - len(assessable),
                    "sites": len({str(d["site"]) for d in members}),
                    "generation_wh": generation,
                    "mean_generation_wh": mean_int([int(d["generation_wh"]) for d in members]),
                    "metered_rated_w_days": rated_days,
                    "capacity_factor_bp": ratio_bp(generation * 3600, rated_days * 86_400)
                    if rated_days
                    else None,
                    "mean_covariate_milli": mean_int(
                        [int(d[f"mean_{covariate}_milli"]) for d in members]
                    ),
                    "median_assessable_capacity_factor_bp": median_int(
                        [int(d["capacity_factor_bp"]) for d in assessable]
                    ),
                }
            )
    return rows
