"""Rollup rows for the turbine performance report.

Per-turbine, per-band and per-site summaries over the turbine-days
and judged turbine-band rows built by ``turbine_performance``. Every
capacity factor here divides assessable generation by assessable
rated-watt-days, so a partial day never deflates a figure it could
not honestly contribute to.
"""

from __future__ import annotations

from collections import defaultdict

from solvara.render import Payload
from solvara.store import Row
from solvara.turbine_performance_days import WIND_BANDS
from solvara.units import mean_int, median_int, ratio_bp


def cf_bp(generation_wh: int, rated_w_days: int) -> int | None:
    """Capacity factor in bp over assessable rated-watt-days."""
    return ratio_bp(generation_wh * 3600, rated_w_days * 86_400) if rated_w_days else None


def assessable(days: list[Payload]) -> list[Payload]:
    return [d for d in days if d["assessable"]]


def _generation(days: list[Payload]) -> int | None:
    """Contained generation, or None when no interval landed at all."""
    if not any(d["generation_wh"] is not None for d in days):
        return None
    return sum(int(d["generation_wh"] or 0) for d in days)


def turbine_rows(
    turbines: list[Row], days: list[Payload], turbine_bands: list[Payload]
) -> list[Payload]:
    rows: list[Payload] = []
    for turbine in turbines:
        code, rated = str(turbine["code"]), int(turbine["rated_power_w"])
        mine = [d for d in days if d["turbine"] == code]
        good = assessable(mine)
        my_bands = [r for r in turbine_bands if r["turbine"] == code]
        my_judged = [r for r in my_bands if r["judged"]]
        generation = sum(int(d["generation_wh"]) for d in good)
        entry: Payload = {"turbine": code, "site": turbine["site_code"]}
        entry.update(site_kind=turbine["site_kind"], status=turbine["status"], rated_w=rated)
        entry.update(metered=int(turbine["meters"]) > 0, meters=int(turbine["meters"]))
        entry.update(days=len(mine), assessable_days=len(good), partial_days=len(mine) - len(good))
        entry.update(generation_wh=_generation(mine))
        entry.update(assessable_generation_wh=generation if good else None)
        entry.update(capacity_factor_bp=cf_bp(generation, rated * len(good)) if good else None)
        entry.update(mean_wind_ms_milli=mean_int([int(d["mean_wind_ms_milli"]) for d in good]))
        entry.update(bands=len(my_bands), judged_bands=len(my_judged))
        entry.update(underperforming_bands=sum(1 for r in my_bands if r["underperforming"]))
        entry.update(
            worst_peer_ratio_bp=min((int(r["peer_ratio_bp"]) for r in my_judged), default=None)
        )
        entry.update(shortfall_wh=sum(int(r["shortfall_wh"]) for r in my_judged))
        entry.update(underperforming=any(r["underperforming"] for r in my_bands))
        entry.update(partial=any(bool(d["partial"]) for d in mine))
        rows.append(entry)
    return rows


def band_rows(days: list[Payload], by_band: dict[str, list[Payload]]) -> list[Payload]:
    rows: list[Payload] = []
    for label, low, high in WIND_BANDS:
        members = [d for d in days if d["wind_band"] == label]
        good = assessable(members)
        judged_rows = by_band[label]
        generation = sum(int(d["generation_wh"]) for d in good)
        rated_days = sum(int(d["rated_w"]) for d in good)
        entry: Payload = {"band": label, "band_low_ms_milli": low, "band_high_ms_milli": high}
        entry.update(turbines=len(judged_rows), turbine_days=len(members))
        entry.update(assessable_turbine_days=len(good))
        entry.update(partial_turbine_days=len(members) - len(good))
        entry.update(generation_wh=generation if good else None, rated_w_days=rated_days)
        entry.update(capacity_factor_bp=cf_bp(generation, rated_days))
        entry.update(
            median_turbine_capacity_factor_bp=median_int(
                [int(r["capacity_factor_bp"]) for r in judged_rows]
            )
        )
        entry.update(mean_wind_ms_milli=mean_int([int(d["mean_wind_ms_milli"]) for d in good]))
        entry.update(underperforming_turbines=sum(1 for r in judged_rows if r["underperforming"]))
        rows.append(entry)
    return rows


def site_rows(sites: list[Row], days: list[Payload], turbines: list[Payload]) -> list[Payload]:
    rows: list[Payload] = []
    for site in sites:
        code = str(site["code"])
        mine = [d for d in days if d["site"] == code]
        good = assessable(mine)
        my_turbines = [t for t in turbines if t["site"] == code]
        generation = sum(int(d["generation_wh"]) for d in good)
        rated_days = sum(int(d["rated_w"]) for d in good)
        entry: Payload = {"site": code, "site_kind": site["kind"], "site_status": site["status"]}
        entry.update(turbines=len(my_turbines))
        entry.update(rated_w=sum(int(t["rated_w"]) for t in my_turbines))
        entry.update(metered_rated_w=sum(int(t["rated_w"]) for t in my_turbines if t["metered"]))
        entry.update(unmetered_turbines=sum(1 for t in my_turbines if not t["metered"]))
        entry.update(turbine_days=len(mine), assessable_turbine_days=len(good))
        entry.update(partial_turbine_days=len(mine) - len(good))
        entry.update(generation_wh=_generation(mine))
        entry.update(assessable_generation_wh=generation if good else None)
        entry.update(capacity_factor_bp=cf_bp(generation, rated_days))
        entry.update(underperforming_turbines=sum(1 for t in my_turbines if t["underperforming"]))
        entry.update(shortfall_wh=sum(int(t["shortfall_wh"]) for t in my_turbines))
        entry.update(partial=any(bool(d["partial"]) for d in mine))
        rows.append(entry)
    return rows


def grouped_bands(turbine_bands: list[Payload]) -> dict[str, list[Payload]]:
    """Turbine-band rows with a capacity factor, keyed by band label."""
    by_band: dict[str, list[Payload]] = defaultdict(list)
    for row in turbine_bands:
        if row["capacity_factor_bp"] is not None:
            by_band[str(row["band"])].append(row)
    return by_band
