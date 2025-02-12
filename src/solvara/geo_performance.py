"""Geothermal plant performance over an explicit window.

Read-only depth over the confirmed output register: each plant's
electric capacity factor and thermal factor against its own
nameplate, peer comparison against the other judged plants of the
same plant kind, and output decline between the window's halves.
Confirmed output periods that straddle a window edge are prorated
by overlapping days (uniform output across the period, stated in
the payload), so an arbitrary ``--from``/``--to`` window is judged
on the same arithmetic as an aligned one; draft and void records
never count; overlapping drafts are reported so a shortfall caused
by unconfirmed paperwork is visible as such. Only active plants
are judged. The window capacity factor uses the whole window as
denominator, so missing coverage lowers it as missing generation
would; the covered-only factor separates the two. Exact arithmetic.
"""

from __future__ import annotations

from datetime import date, timedelta
from fractions import Fraction

from solvara import errors, geo_reports
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import parse_day
from solvara.units import format_kwh, half_up_div, median_int, ratio_bp, require_bp

DEFAULT_MIN_CAPACITY_FACTOR_BP = 7000
DEFAULT_DECLINE_THRESHOLD_BP = 1000
_WATCH_MARGIN_BP = 500


def _round_fraction(value: Fraction) -> int:
    return half_up_div(value.numerator, value.denominator)


def _factor_bp(energy_wh: Fraction, capacity_w: int, days: int) -> int | None:
    if days <= 0:
        return None
    return _round_fraction(energy_wh * 10_000 / (capacity_w * days * 24))


def _overlap_days(start: date, end: date, lo: date, hi: date) -> int:
    return max(0, (min(end, hi) - max(start, lo)).days)


def _plant_entry(
    plant: Row,
    records: list[Row],
    draft_overlaps: int,
    start: date,
    end: date,
    midpoint: date,
    min_cf_bp: int,
    decline_threshold_bp: int,
) -> Payload:
    window_days = (end - start).days
    electric = Fraction(0)
    heat = Fraction(0)
    first_half = Fraction(0)
    second_half = Fraction(0)
    covered_days = 0
    for record in records:
        rec_start = date.fromisoformat(str(record["period_start"]))
        rec_end = date.fromisoformat(str(record["period_end"]))
        period_days = (rec_end - rec_start).days
        overlap = _overlap_days(rec_start, rec_end, start, end)
        if not overlap:
            continue
        covered_days += overlap
        electric += Fraction(int(record["electric_wh"]) * overlap, period_days)
        heat += Fraction(int(record["heat_wh"]) * overlap, period_days)
        first = _overlap_days(rec_start, rec_end, start, midpoint)
        second = _overlap_days(rec_start, rec_end, midpoint, end)
        first_half += Fraction(int(record["electric_wh"]) * first, period_days)
        second_half += Fraction(int(record["electric_wh"]) * second, period_days)
    rated = int(plant["rated_power_w"])
    thermal = int(plant["thermal_capacity_w"])
    capacity_factor = _factor_bp(electric, rated, window_days)
    first_cf = _factor_bp(first_half, rated, (midpoint - start).days)
    second_cf = _factor_bp(second_half, rated, (end - midpoint).days)
    decline_bp = (
        ratio_bp(first_cf - second_cf, first_cf)
        if first_cf is not None and second_cf is not None and first_cf > 0
        else None
    )
    judged = plant["status"] == "active"
    reasons: list[str] = []
    if judged and not records:
        reasons.append("no_confirmed_output")
    if judged and capacity_factor is not None and capacity_factor < min_cf_bp:
        reasons.append("capacity_factor_below_minimum")
    if judged and decline_bp is not None and decline_bp > decline_threshold_bp:
        reasons.append("output_decline_above_threshold")
    coverage_bp = ratio_bp(covered_days, window_days)
    if not judged:
        classification = "not_judged"
    elif reasons:
        classification = "shortfall"
    elif (
        (capacity_factor is not None and capacity_factor < min_cf_bp + _WATCH_MARGIN_BP)
        or (decline_bp is not None and decline_bp * 2 > decline_threshold_bp)
        or (coverage_bp is not None and coverage_bp < 10_000)
    ):
        classification = "watch"
    else:
        classification = "on_target"
    electric_wh = _round_fraction(electric)
    heat_wh = _round_fraction(heat)
    return {
        "plant": plant["code"],
        "site": plant["site_code"],
        "plant_kind": plant["plant_kind"],
        "status": plant["status"],
        "judged": judged,
        "rated_power_w": rated,
        "thermal_capacity_w": thermal,
        "confirmed_records": len(records),
        "draft_overlapping_records": draft_overlaps,
        "covered_days": covered_days,
        "coverage_bp": coverage_bp,
        "electric_wh": electric_wh,
        "electric_kwh": format_kwh(electric_wh),
        "heat_wh": heat_wh,
        "heat_kwh": format_kwh(heat_wh),
        "capacity_factor_bp": capacity_factor,
        "covered_capacity_factor_bp": _factor_bp(electric, rated, covered_days),
        "thermal_factor_bp": _factor_bp(heat, thermal, window_days),
        "first_half_capacity_factor_bp": first_cf,
        "second_half_capacity_factor_bp": second_cf,
        "decline_bp": decline_bp,
        "peer_count": 0,
        "peer_median_capacity_factor_bp": None,
        "peer_delta_bp": None,
        "kind_rank": None,
        "kind_size": 0,
        "classification": classification,
        "shortfall": bool(reasons),
        "shortfall_reasons": reasons,
    }


def _add_peers(plants: list[Payload]) -> None:
    judged = [p for p in plants if p["judged"]]
    for plant in plants:
        peers = [
            p
            for p in judged
            if p["plant_kind"] == plant["plant_kind"] and p["plant"] != plant["plant"]
        ]
        peer_factors = [int(p["capacity_factor_bp"]) for p in peers]
        median = median_int(peer_factors)
        plant["peer_count"] = len(peers)
        plant["peer_median_capacity_factor_bp"] = median
        plant["peer_delta_bp"] = (
            int(plant["capacity_factor_bp"]) - median if median is not None else None
        )
        cohort = [p for p in judged if p["plant_kind"] == plant["plant_kind"]]
        plant["kind_size"] = len(cohort)
        if plant["judged"]:
            plant["kind_rank"] = 1 + sum(
                1 for p in cohort if int(p["capacity_factor_bp"]) > int(plant["capacity_factor_bp"])
            )


def performance_report(
    store: Store,
    *,
    from_on: str,
    to_on: str,
    site_code: str | None = None,
    plant_code: str | None = None,
    min_capacity_factor_bp: int = DEFAULT_MIN_CAPACITY_FACTOR_BP,
    decline_threshold_bp: int = DEFAULT_DECLINE_THRESHOLD_BP,
) -> Payload:
    start = parse_day(from_on, "from")
    end = parse_day(to_on, "to")
    if end <= start:
        raise errors.ValidationError(f"to {end} must be after from {start}", code="bad_window")
    require_bp(min_capacity_factor_bp, "min_capacity_factor")
    require_bp(decline_threshold_bp, "decline_threshold", positive=True)
    plant_rows = geo_reports._plants(store, site_code, plant_code)
    if site_code is not None and plant_code is not None:
        plant_rows = [p for p in plant_rows if p["site_code"] == site_code]
    records_by_plant: dict[int, list[Row]] = {int(p["id"]): [] for p in plant_rows}
    drafts_by_plant: dict[int, int] = {int(p["id"]): 0 for p in plant_rows}
    if plant_rows:
        for record in store.fetch_all(
            "SELECT * FROM geo_output_records WHERE status = 'confirmed'"
            " AND period_start < ? AND ? < period_end ORDER BY plant_id, period_start, code",
            (end.isoformat(), start.isoformat()),
        ):
            if int(record["plant_id"]) in records_by_plant:
                records_by_plant[int(record["plant_id"])].append(record)
        for draft in store.fetch_all(
            "SELECT plant_id, COUNT(*) AS n FROM geo_output_records"
            " WHERE status = 'draft' AND period_start < ? AND ? < period_end"
            " GROUP BY plant_id",
            (end.isoformat(), start.isoformat()),
        ):
            if int(draft["plant_id"]) in drafts_by_plant:
                drafts_by_plant[int(draft["plant_id"])] = int(draft["n"])
    window_days = (end - start).days
    midpoint = start + timedelta(days=window_days // 2)
    plants = [
        _plant_entry(
            plant,
            records_by_plant[int(plant["id"])],
            drafts_by_plant[int(plant["id"])],
            start,
            end,
            midpoint,
            min_capacity_factor_bp,
            decline_threshold_bp,
        )
        for plant in plant_rows
    ]
    _add_peers(plants)
    judged = [p for p in plants if p["judged"]]
    shortfalls = [p for p in plants if p["shortfall"]]
    fleet_electric = sum(int(p["electric_wh"]) for p in judged)
    fleet_capacity = sum(int(p["rated_power_w"]) for p in judged) * window_days * 24
    ranked = sorted(judged, key=lambda p: (-int(p["capacity_factor_bp"]), str(p["plant"])))
    return {
        "from": start.isoformat(),
        "to": end.isoformat(),
        "window_days": window_days,
        "midpoint": midpoint.isoformat(),
        "site": site_code,
        "plant": plant_code,
        "min_capacity_factor_bp": min_capacity_factor_bp,
        "decline_threshold_bp": decline_threshold_bp,
        "proration": "uniform_by_overlapping_days",
        "plant_count": len(plants),
        "judged_count": len(judged),
        "not_judged_count": len(plants) - len(judged),
        "on_target_count": sum(1 for p in plants if p["classification"] == "on_target"),
        "watch_count": sum(1 for p in plants if p["classification"] == "watch"),
        "shortfall_count": len(shortfalls),
        "has_shortfall": bool(shortfalls),
        "shortfall_plants": [str(p["plant"]) for p in shortfalls],
        "fleet_capacity_factor_bp": ratio_bp(fleet_electric, fleet_capacity),
        "fleet_median_capacity_factor_bp": median_int(
            [int(p["capacity_factor_bp"]) for p in judged]
        ),
        "best_plant": ranked[0]["plant"] if ranked else None,
        "worst_plant": ranked[-1]["plant"] if ranked else None,
        "plants": plants,
    }
