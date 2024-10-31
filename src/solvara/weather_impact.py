"""Read-only weather-impact report: generation against weather bands.

Unit of analysis is the site-day over whole UTC days ``[--from, --to]``
inclusive. Generation sums generation-meter intervals wholly inside the
day (ending at midnight closes that day); spanning intervals are counted
and partial, never prorated into an invented power profile. Weather
means pool non-suspect observations from active stations (suspect
excluded and counted, estimated included and partial, as in
``weather_agg``). Capacity factor divides by current rated watts of
assets holding generation meters; unmetered solar/wind capacity is
reported and partial instead of silently deflating it. No physical
model is fitted: site-days fall into fixed irradiance, wind-speed and
ambient-temperature bands with observed capacity factor per band, plus
Pearson correlation of capacity factor with each covariate over
assessable (non-partial) days. Underperformance is empirical
leave-one-out: an assessable day below ``--min-band-ratio-percent`` of
the median capacity factor of at least three peer assessable days in
the same primary-covariate band (irradiance or wind, whichever metered
capacity dominates) is flagged. Five batched queries; no writes.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta

from solvara.errors import NotFoundError, ValidationError
from solvara.render import Payload
from solvara.store import Store
from solvara.timeutil import day_bounds, day_start, format_instant, parse_instant
from solvara.units import mean_int, median_int, ratio_bp, require_threshold_bp
from solvara.validate import optional_code
from solvara.weather_agg import expected_slots
from solvara.weather_impact_days import (
    ASSETS_SQL,
    BANDS,
    INTERVALS_SQL,
    METRICS,
    SITES_SQL,
    STATIONS_SQL,
    UNITS,
    WEATHER_SQL,
    Capacity,
    band_rows,
    correlation_bp,
    site_day,
)


def weather_impact_report(
    store: Store,
    *,
    from_day: date,
    to_day: date,
    site_code: str | None = None,
    min_band_ratio_bp: int = 8_000,
    worst_days: int = 5,
) -> Payload:
    if to_day < from_day:
        raise ValidationError("impact period end must not precede its start", code="bad_period")
    period_days = (to_day - from_day).days + 1
    if period_days > 3662:
        raise ValidationError("impact period exceeds 3662 days", code="period_too_long")
    require_threshold_bp(min_band_ratio_bp, "min_band_ratio")
    if not 1 <= worst_days <= 366:
        raise ValidationError("worst_days must be 1..366", code="worst_days_out_of_range")
    site_code = optional_code(site_code, "site")
    start, end = day_start(from_day), day_bounds(to_day)[1]
    start_s, end_s = format_instant(start), format_instant(end)
    sites = store.fetch_all(SITES_SQL, (site_code, site_code))
    if site_code is not None and not sites:
        raise NotFoundError(f"site {site_code} not found", code="site_not_found")
    capacity = {str(s["code"]): Capacity() for s in sites}
    for row in store.fetch_all(ASSETS_SQL, (site_code, site_code)):
        cap = capacity[str(row["site_code"])]
        rated = int(row["rated_power_w"])
        if row["metered"]:
            cap.metered_w += rated
            cap.asset_w[str(row["code"])] = rated
            if row["kind"] == "solar_array":
                cap.solar_w += rated
            elif row["kind"] == "wind_turbine":
                cap.wind_w += rated
        elif row["kind"] in ("solar_array", "wind_turbine"):
            cap.unmetered_w += rated
    expected_obs: dict[str, int] = defaultdict(int)
    for row in store.fetch_all(STATIONS_SQL, (site_code, site_code)):
        expected_obs[str(row["site_code"])] += expected_slots(
            int(row["sample_interval_seconds"]), 86_400
        )
    weather_rows = {
        (str(r["site_code"]), str(r["day"])): r
        for r in store.fetch_all(WEATHER_SQL, (site_code, site_code, start_s, end_s))
    }
    intervals: dict[tuple[str, str], list[Payload]] = defaultdict(list)
    for row in store.fetch_all(INTERVALS_SQL, (site_code, site_code, start_s, end_s)):
        ends = parse_instant(str(row["at"]))
        starts = parse_instant(str(row["prev_at"]))
        assigned = (ends - timedelta(seconds=1)).date()
        if row["is_reset"]:
            energy, partial = int(row["cumulative_wh"]) * int(row["multiplier"]), True
        else:
            energy = (int(row["cumulative_wh"]) - int(row["prev_wh"])) * int(row["multiplier"])
            partial = row["quality"] == "estimated" or row["prev_quality"] == "estimated"
        intervals[(str(row["site_code"]), assigned.isoformat())].append(
            {
                "asset": row["asset_code"],
                "starts": starts,
                "ends": ends,
                "energy_wh": energy,
                "partial": partial,
                "spanning": starts < day_start(assigned),
            }
        )
    days: list[Payload] = []
    for site in sites:
        code = str(site["code"])
        for offset in range(period_days):
            day = from_day + timedelta(days=offset)
            days.append(
                site_day(
                    site,
                    day,
                    capacity[code],
                    expected_obs[code],
                    weather_rows.get((code, day.isoformat())),
                    intervals.get((code, day.isoformat()), []),
                )
            )
    peers: dict[tuple[str, str], list[Payload]] = defaultdict(list)
    for entry in days:
        if entry["assessable"]:
            peers[(str(entry["primary_covariate"]), str(entry["band"]))].append(entry)
    for entry in days:
        if not entry["assessable"]:
            continue
        group = peers[(str(entry["primary_covariate"]), str(entry["band"]))]
        others = [int(d["capacity_factor_bp"]) for d in group if d is not entry]
        entry["peer_days"] = len(others)
        if len(others) >= 3:
            expected_cf = median_int(others)
            entry["expected_capacity_factor_bp"] = expected_cf
            if expected_cf:
                entry["band_ratio_bp"] = ratio_bp(int(entry["capacity_factor_bp"]), expected_cf)
                entry["underperforming"] = int(entry["band_ratio_bp"]) < min_band_ratio_bp
    assessable = [d for d in days if d["assessable"]]
    underperforming = sorted(
        (d for d in days if d["underperforming"]),
        key=lambda d: (int(d["band_ratio_bp"]), str(d["site"]), str(d["date"])),
    )
    judged = sorted(
        (d for d in assessable if d["band_ratio_bp"] is not None),
        key=lambda d: (
            int(d["band_ratio_bp"]),
            int(d["capacity_factor_bp"]),
            str(d["site"]),
            str(d["date"]),
        ),
    )
    by_site: list[Payload] = []
    for site in sites:
        code = str(site["code"])
        mine = [d for d in days if d["site"] == code]
        good = [d for d in mine if d["assessable"]]
        generation = sum(int(d["generation_wh"] or 0) for d in mine)
        good_generation = sum(int(d["generation_wh"]) for d in good)
        rated = capacity[code].metered_w
        site_entry: Payload = {
            "site": code,
            "site_kind": site["kind"],
            "site_status": site["status"],
        }
        site_entry.update(
            days=len(mine), assessable_days=len(good), partial_days=len(mine) - len(good)
        )
        site_entry.update(underperforming_days=sum(1 for d in mine if d["underperforming"]))
        site_entry.update(metered_rated_w=rated, unmetered_w=capacity[code].unmetered_w)
        site_entry.update(generation_wh=generation, assessable_generation_wh=good_generation)
        site_entry.update(
            capacity_factor_bp=ratio_bp(good_generation * 3600, rated * 86_400 * len(good))
            if rated and good
            else None
        )
        site_entry.update(
            mean_capacity_factor_bp=mean_int([int(d["capacity_factor_bp"]) for d in good])
        )
        for name in METRICS:
            values = [
                int(d[f"mean_{name}_milli"]) for d in mine if d[f"mean_{name}_milli"] is not None
            ]
            site_entry[f"mean_{name}_milli"] = mean_int(values)
        site_entry.update(observations=sum(int(d["observations"]) for d in mine))
        site_entry.update(partial=any(bool(d["partial"]) for d in mine))
        by_site.append(site_entry)
    covariates = [
        {
            "covariate": name,
            "unit": UNITS[name],
            "assessable_days": sum(1 for d in assessable if d[f"mean_{name}_milli"] is not None),
            "correlation_bp": correlation_bp(
                [
                    (int(d[f"mean_{name}_milli"]), int(d["capacity_factor_bp"]))
                    for d in assessable
                    if d[f"mean_{name}_milli"] is not None
                ]
            ),
        }
        for name in BANDS
    ]
    good_generation = sum(int(d["generation_wh"]) for d in assessable)
    rated_days = sum(int(d["metered_rated_w"]) for d in assessable)
    rollup: Payload = {"sites": len(sites), "site_days": len(days)}
    rollup.update(assessable_days=len(assessable), partial_days=len(days) - len(assessable))
    rollup.update(underperforming_days=len(underperforming), judged_days=len(judged))
    rollup.update(generation_wh=sum(int(d["generation_wh"] or 0) for d in days))
    rollup.update(assessable_generation_wh=good_generation, metered_rated_w_days=rated_days)
    rollup.update(
        capacity_factor_bp=ratio_bp(good_generation * 3600, rated_days * 86_400)
        if rated_days
        else None
    )
    rollup.update(
        mean_capacity_factor_bp=mean_int([int(d["capacity_factor_bp"]) for d in assessable])
    )
    rollup.update(observations=sum(int(d["observations"]) for d in days))
    rollup.update(suspect_observations=sum(int(d["suspect_observations"]) for d in days))
    rollup.update(estimated_observations=sum(int(d["estimated_observations"]) for d in days))
    rollup.update(intervals=sum(int(d["intervals"]) for d in days))
    rollup.update(spanning_intervals=sum(int(d["spanning_intervals"]) for d in days))
    partial = not days or any(bool(d["partial"]) for d in days)
    report: Payload = {"from_date": from_day.isoformat(), "to_date": to_day.isoformat()}
    report.update(**{"from": start_s, "to": end_s}, period_days=period_days, site=site_code)
    report.update(min_band_ratio_bp=min_band_ratio_bp, worst_days_limit=worst_days)
    report.update(rollup=rollup, by_site=by_site, bands=band_rows(days), covariates=covariates)
    report.update(site_days=days, underperforming=underperforming)
    report.update(worst_days=[{"rank": i + 1, **d} for i, d in enumerate(judged[:worst_days])])
    report.update(partial=partial, attention_required=partial or bool(underperforming))
    return report
