"""Read-only wind turbine performance report: peers within wind bands.

Unit of analysis is the turbine-day over whole UTC days
``[--from, --to]`` inclusive. ``weather impact`` judges site-days
against peer days and ``performance wind-curve`` judges one turbine
against a declared power curve; this report deepens both by judging
each turbine against the other turbines in scope that saw the same
wind. A turbine-day is assessable only when its generation intervals
are contained in the day (spanning intervals are counted and partial,
never prorated), cover at least 95% of the day, are neither estimated
nor reset, and the site wind record is complete, actual and
non-suspect -- the ``weather_impact`` assessability rules, per
machine. Assessable days fall into the fixed wind-speed bands; a
turbine's capacity factor in a band is compared leave-one-out with
the median band capacity factor of at least ``--min-peers`` peer
turbines, and below ``--min-peer-ratio-percent`` of that median it is
an underperformer with the shortfall stated in Wh against the peer
median. Five batched queries; no writes.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta

from solvara.errors import NotFoundError, ValidationError
from solvara.render import Payload
from solvara.store import Store
from solvara.timeutil import day_bounds, day_start, format_instant, parse_instant
from solvara.turbine_performance_days import (
    INTERVALS_SQL,
    SITES_SQL,
    STATIONS_SQL,
    TURBINES_SQL,
    WEATHER_SQL,
    WIND_BANDS,
    turbine_day,
)
from solvara.turbine_performance_rows import (
    assessable,
    band_rows,
    cf_bp,
    grouped_bands,
    site_rows,
    turbine_rows,
)
from solvara.units import half_up_div, mean_int, median_int, ratio_bp, require_threshold_bp
from solvara.validate import optional_code
from solvara.weather_agg import expected_slots


def turbine_performance_report(
    store: Store,
    *,
    from_day: date,
    to_day: date,
    site_code: str | None = None,
    min_peer_ratio_bp: int = 8_000,
    min_peers: int = 3,
    worst_bands: int = 5,
) -> Payload:
    if to_day < from_day:
        raise ValidationError(
            "performance period end must not precede its start", code="bad_period"
        )
    period_days = (to_day - from_day).days + 1
    if period_days > 3662:
        raise ValidationError("performance period exceeds 3662 days", code="period_too_long")
    require_threshold_bp(min_peer_ratio_bp, "min_peer_ratio")
    if not 1 <= min_peers <= 1000:
        raise ValidationError("min_peers must be 1..1000", code="min_peers_out_of_range")
    if not 1 <= worst_bands <= 366:
        raise ValidationError("worst_bands must be 1..366", code="worst_bands_out_of_range")
    site_code = optional_code(site_code, "site")
    start, end = day_start(from_day), day_bounds(to_day)[1]
    start_s, end_s = format_instant(start), format_instant(end)
    sites = store.fetch_all(SITES_SQL, (site_code, site_code))
    if site_code is not None and not sites:
        raise NotFoundError(f"site {site_code} not found", code="site_not_found")
    turbines = store.fetch_all(TURBINES_SQL, (site_code, site_code))
    expected_obs: dict[str, int] = defaultdict(int)
    for station_row in store.fetch_all(STATIONS_SQL, (site_code, site_code)):
        expected_obs[str(station_row["site_code"])] += expected_slots(
            int(station_row["sample_interval_seconds"]), 86_400
        )
    weather_rows = {
        (str(r["site_code"]), str(r["day"])): r
        for r in store.fetch_all(WEATHER_SQL, (site_code, site_code, start_s, end_s))
    }
    intervals: dict[tuple[str, str], list[Payload]] = defaultdict(list)
    for interval_row in store.fetch_all(INTERVALS_SQL, (site_code, site_code, start_s, end_s)):
        ends = parse_instant(str(interval_row["at"]))
        starts = parse_instant(str(interval_row["prev_at"]))
        assigned = (ends - timedelta(seconds=1)).date()
        if interval_row["is_reset"]:
            energy, partial = (
                int(interval_row["cumulative_wh"]) * int(interval_row["multiplier"]),
                True,
            )
        else:
            energy = (int(interval_row["cumulative_wh"]) - int(interval_row["prev_wh"])) * int(
                interval_row["multiplier"]
            )
            partial = (
                interval_row["quality"] == "estimated"
                or interval_row["prev_quality"] == "estimated"
            )
        intervals[(str(interval_row["asset_code"]), assigned.isoformat())].append(
            {
                "starts": starts,
                "ends": ends,
                "energy_wh": energy,
                "partial": partial,
                "spanning": starts < day_start(assigned),
            }
        )
    days: list[Payload] = []
    for turbine in turbines:
        for offset in range(period_days):
            day = from_day + timedelta(days=offset)
            days.append(
                turbine_day(
                    turbine,
                    day,
                    expected_obs[str(turbine["site_code"])],
                    weather_rows.get((str(turbine["site_code"]), day.isoformat())),
                    intervals.get((str(turbine["code"]), day.isoformat()), []),
                )
            )
    band_order = {label: index for index, (label, _lo, _hi) in enumerate(WIND_BANDS)}
    grouped: dict[tuple[str, str], list[Payload]] = defaultdict(list)
    for entry in days:
        if entry["wind_band"] is not None:
            grouped[(str(entry["turbine"]), str(entry["wind_band"]))].append(entry)
    turbine_bands: list[Payload] = []
    for turbine in turbines:
        code, rated = str(turbine["code"]), int(turbine["rated_power_w"])
        for label, low, high in WIND_BANDS:
            members = grouped.get((code, label), [])
            if not members:
                continue
            good = assessable(members)
            generation = sum(int(d["generation_wh"]) for d in good)
            row: Payload = {"turbine": code, "site": turbine["site_code"], "band": label}
            row.update(band_low_ms_milli=low, band_high_ms_milli=high, rated_w=rated)
            row.update(days=len(members), assessable_days=len(good))
            row.update(partial_days=len(members) - len(good))
            row.update(generation_wh=generation if good else None)
            row.update(
                total_generation_wh=sum(int(d["generation_wh"] or 0) for d in members)
                if any(d["generation_wh"] is not None for d in members)
                else None
            )
            row.update(capacity_factor_bp=cf_bp(generation, rated * len(good)) if good else None)
            row.update(mean_wind_ms_milli=mean_int([int(d["mean_wind_ms_milli"]) for d in good]))
            row.update(peer_turbines=0, peer_median_capacity_factor_bp=None)
            row.update(peer_ratio_bp=None, expected_generation_wh=None, shortfall_wh=None)
            row.update(judged=False, underperforming=False)
            turbine_bands.append(row)
    by_band = grouped_bands(turbine_bands)
    for row in turbine_bands:
        if row["capacity_factor_bp"] is None:
            continue
        peers = [r for r in by_band[str(row["band"])] if r is not row]
        row["peer_turbines"] = len(peers)
        if len(peers) < min_peers:
            continue
        median_cf = median_int([int(r["capacity_factor_bp"]) for r in peers])
        row["peer_median_capacity_factor_bp"] = median_cf
        if not median_cf:
            continue
        row["peer_ratio_bp"] = ratio_bp(int(row["capacity_factor_bp"]), median_cf)
        row["expected_generation_wh"] = half_up_div(
            median_cf * int(row["rated_w"]) * 24 * int(row["assessable_days"]), 10_000
        )
        row["shortfall_wh"] = max(0, int(row["expected_generation_wh"]) - int(row["generation_wh"]))
        row["judged"] = True
        row["underperforming"] = int(row["peer_ratio_bp"]) < min_peer_ratio_bp
    judged = sorted(
        (r for r in turbine_bands if r["judged"]),
        key=lambda r: (
            int(r["peer_ratio_bp"]),
            int(r["capacity_factor_bp"]),
            str(r["turbine"]),
            band_order[str(r["band"])],
        ),
    )
    underperformers = [r for r in judged if r["underperforming"]]
    turbines_summary = turbine_rows(turbines, days, turbine_bands)
    bands_summary = band_rows(days, by_band)
    by_site = site_rows(sites, days, turbines_summary)
    assessable_days = assessable(days)
    generation = sum(int(d["generation_wh"]) for d in assessable_days)
    rated_days = sum(int(d["rated_w"]) for d in assessable_days)
    rollup: Payload = {"sites": len(sites), "turbines": len(turbines)}
    rollup.update(metered_turbines=sum(1 for t in turbines_summary if t["metered"]))
    rollup.update(unmetered_turbines=sum(1 for t in turbines_summary if not t["metered"]))
    rollup.update(rated_w=sum(int(t["rated_w"]) for t in turbines_summary))
    rollup.update(turbine_days=len(days), assessable_turbine_days=len(assessable_days))
    rollup.update(partial_turbine_days=len(days) - len(assessable_days))
    rollup.update(judged_turbine_bands=len(judged))
    rollup.update(underperforming_turbine_bands=len(underperformers))
    rollup.update(underperforming_turbines=len({str(r["turbine"]) for r in underperformers}))
    rollup.update(
        generation_wh=sum(int(d["generation_wh"] or 0) for d in days)
        if any(d["generation_wh"] is not None for d in days)
        else None
    )
    rollup.update(assessable_generation_wh=generation if assessable_days else None)
    rollup.update(rated_w_days=rated_days, capacity_factor_bp=cf_bp(generation, rated_days))
    rollup.update(
        mean_capacity_factor_bp=mean_int([int(d["capacity_factor_bp"]) for d in assessable_days])
    )
    rollup.update(
        mean_wind_ms_milli=mean_int([int(d["mean_wind_ms_milli"]) for d in assessable_days])
    )
    rollup.update(shortfall_wh=sum(int(r["shortfall_wh"]) for r in judged))
    rollup.update(observations=sum(int(r["observations"]) for r in weather_rows.values()))
    rollup.update(suspect_observations=sum(int(r["suspect"] or 0) for r in weather_rows.values()))
    rollup.update(
        estimated_observations=sum(int(r["estimated"] or 0) for r in weather_rows.values())
    )
    rollup.update(intervals=sum(int(d["intervals"]) for d in days))
    rollup.update(spanning_intervals=sum(int(d["spanning_intervals"]) for d in days))
    partial = not turbines or any(bool(d["partial"]) for d in days)
    report: Payload = {"from_date": from_day.isoformat(), "to_date": to_day.isoformat()}
    report.update(**{"from": start_s, "to": end_s}, period_days=period_days, site=site_code)
    report.update(min_peer_ratio_bp=min_peer_ratio_bp, min_peers=min_peers)
    report.update(worst_bands_limit=worst_bands, rollup=rollup, by_site=by_site)
    report.update(bands=bands_summary, turbines=turbines_summary, turbine_bands=turbine_bands)
    report.update(turbine_days=days, underperformers=underperformers)
    report.update(worst=[{"rank": i + 1, **r} for i, r in enumerate(judged[:worst_bands])])
    report.update(partial=partial, attention_required=partial or bool(underperformers))
    return report
