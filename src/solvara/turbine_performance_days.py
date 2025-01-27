"""Turbine-day construction for the turbine performance report.

The five batched queries and the per-turbine-day join of contained
generation intervals with pooled site wind. Wind bands are the fixed
``weather_impact_days`` wind-speed bands, reused so a band means the
same thing in both reports; the unit here is the turbine, not the
site, which is what makes peer comparison between machines possible.
See ``turbine_performance`` for the report semantics.
"""

from __future__ import annotations

from datetime import date

from solvara.availability import union_seconds
from solvara.render import Payload
from solvara.store import Row
from solvara.units import half_up_div, ratio_bp
from solvara.weather_impact_days import BANDS, band_label

WIND_BANDS = BANDS["wind_speed"]
SITES_SQL = "SELECT code, kind, status FROM sites WHERE (? IS NULL OR code = ?) ORDER BY code"
TURBINES_SQL = (
    "SELECT s.code AS site_code, s.kind AS site_kind, a.code, a.name, a.status,"
    " a.rated_power_w, (SELECT COUNT(*) FROM meters m WHERE m.asset_id = a.id"
    " AND m.kind = 'generation') AS meters FROM assets a JOIN sites s ON s.id = a.site_id"
    " WHERE (? IS NULL OR s.code = ?) AND a.kind = 'wind_turbine'"
    " AND a.status NOT IN ('planned', 'decommissioned') ORDER BY s.code, a.code"
)
STATIONS_SQL = (
    "SELECT s.code AS site_code, w.sample_interval_seconds FROM weather_stations w"
    " JOIN sites s ON s.id = w.site_id WHERE (? IS NULL OR s.code = ?)"
    " AND w.status = 'active' AND w.kind IN ('met_mast', 'anemometer', 'combined')"
    " ORDER BY s.code, w.code"
)
WEATHER_SQL = (
    "SELECT s.code AS site_code, substr(o.at, 1, 10) AS day, COUNT(*) AS observations,"
    " SUM(o.quality = 'estimated') AS estimated, SUM(o.quality = 'suspect') AS suspect,"
    " SUM(CASE WHEN o.quality != 'suspect' THEN o.wind_speed_ms_milli END) AS wind_sum,"
    " COUNT(CASE WHEN o.quality != 'suspect' THEN o.wind_speed_ms_milli END) AS wind_count,"
    " MAX(CASE WHEN o.quality != 'suspect' THEN o.wind_speed_ms_milli END) AS wind_max"
    " FROM weather_observations o JOIN weather_stations w ON w.id = o.station_id"
    " JOIN sites s ON s.id = w.site_id WHERE (? IS NULL OR s.code = ?)"
    " AND w.status = 'active' AND o.wind_speed_ms_milli IS NOT NULL"
    " AND o.at >= ? AND o.at < ? GROUP BY s.code, day"
)
INTERVALS_SQL = (
    "SELECT * FROM (SELECT m.code AS meter_code, s.code AS site_code,"
    " a.code AS asset_code, m.multiplier, r.at, r.cumulative_wh, r.quality, r.is_reset,"
    " LAG(r.at) OVER w AS prev_at, LAG(r.cumulative_wh) OVER w AS prev_wh,"
    " LAG(r.quality) OVER w AS prev_quality FROM readings r"
    " JOIN meters m ON m.id = r.meter_id JOIN sites s ON s.id = m.site_id"
    " JOIN assets a ON a.id = m.asset_id WHERE m.kind = 'generation'"
    " AND a.kind = 'wind_turbine' AND (? IS NULL OR s.code = ?)"
    " WINDOW w AS (PARTITION BY m.id ORDER BY r.at))"
    " WHERE prev_at IS NOT NULL AND at > ? AND at <= ? ORDER BY asset_code, at, meter_code"
)


def turbine_day(
    turbine: Row,
    day: date,
    expected_obs: int,
    weather: Row | None,
    intervals: list[Payload],
) -> Payload:
    """One turbine on one UTC day: generation, wind, assessability."""
    rated = int(turbine["rated_power_w"])
    metered = int(turbine["meters"]) > 0
    contained = [i for i in intervals if not i["spanning"]]
    generation = sum(int(i["energy_wh"]) for i in contained) if contained else None
    covered = min(union_seconds([(i["starts"], i["ends"]) for i in contained]), 86_400)
    coverage_bp = ratio_bp(covered, 86_400) if metered else None
    observations = int(weather["observations"]) if weather else 0
    estimated = int(weather["estimated"] or 0) if weather else 0
    suspect = int(weather["suspect"] or 0) if weather else 0
    completeness_bp = ratio_bp(observations, expected_obs) if expected_obs else None
    wind_count = int(weather["wind_count"] or 0) if weather else 0
    mean_wind = (
        half_up_div(int(weather["wind_sum"]), wind_count)
        if weather is not None and wind_count
        else None
    )
    reasons: list[str] = []
    if not metered:
        reasons.append("unmetered_turbine")
    if metered and not contained:
        reasons.append("no_generation_intervals")
    if any(i["spanning"] for i in intervals):
        reasons.append("spanning_intervals")
    if any(i["partial"] for i in contained):
        reasons.append("estimated_or_reset_intervals")
    if coverage_bp is not None and coverage_bp < 9_500:
        reasons.append("generation_coverage_below_95pct")
    if not expected_obs:
        reasons.append("no_wind_stations")
    elif not observations:
        reasons.append("no_wind_observations")
    if suspect:
        reasons.append("suspect_observations")
    if estimated:
        reasons.append("estimated_observations")
    if completeness_bp is not None and completeness_bp < 9_500:
        reasons.append("weather_completeness_below_95pct")
    if mean_wind is None and observations:
        reasons.append("missing_wind_speed")
    cf_bp = (
        ratio_bp(generation * 3600, rated * 86_400) if generation is not None and rated else None
    )
    entry: Payload = {"turbine": turbine["code"], "site": turbine["site_code"]}
    entry.update(date=day.isoformat(), rated_w=rated, metered=metered)
    entry.update(generation_wh=generation, capacity_factor_bp=cf_bp)
    entry.update(mean_wind_ms_milli=mean_wind)
    entry.update(
        wind_max_ms_milli=int(weather["wind_max"])
        if weather is not None and weather["wind_max"] is not None
        else None
    )
    entry.update(wind_band=band_label("wind_speed", mean_wind) if mean_wind is not None else None)
    entry.update(intervals=len(contained), spanning_intervals=len(intervals) - len(contained))
    entry.update(generation_coverage_bp=coverage_bp, observations=observations)
    entry.update(expected_observations=expected_obs, weather_completeness_bp=completeness_bp)
    entry.update(estimated_observations=estimated, suspect_observations=suspect)
    entry.update(partial_reasons=reasons, partial=bool(reasons))
    entry.update(assessable=not reasons and cf_bp is not None and mean_wind is not None)
    return entry
