"""Degradation trend report assembly: queries, assets, verdict.

The honesty rules and slope definition are documented in
``degradation``; this module runs the four batched queries and
assembles asset, kind and fleet series from the monthly buckets.
"""

from __future__ import annotations

from solvara import validate
from solvara.degradation import (
    DEFAULT_MAX_DECLINE_BP_PER_MONTH,
    DEFAULT_MIN_MONTHS,
    DEFAULT_WORST,
    GENERATION_KINDS,
    INSTALLED_STATUSES,
    buckets,
    trend,
    validate_options,
    verdict,
)
from solvara.degradation_months import asset_month, group_months, intervals, points
from solvara.errors import NotFoundError, ValidationError
from solvara.render import Payload
from solvara.store import Store
from solvara.timeutil import day_start, format_instant, parse_day
from solvara.units import format_kw


def degradation_report(
    store: Store,
    *,
    from_on: str,
    to_on: str,
    site_code: str | None = None,
    kind: str | None = None,
    max_decline_bp_per_month: int = DEFAULT_MAX_DECLINE_BP_PER_MONTH,
    min_months: int = DEFAULT_MIN_MONTHS,
    worst: int = DEFAULT_WORST,
) -> Payload:
    """Monthly capacity-factor trend, worst decliners, breach exit."""
    start, end = parse_day(from_on, "from"), parse_day(to_on, "to")
    if end <= start:
        raise ValidationError("to must be after from", code="bad_period")
    validate_options(max_decline_bp_per_month, min_months, worst)
    site_code = validate.optional_code(site_code, "site")
    kind = validate.optional_choice(kind, GENERATION_KINDS, "kind")
    month_buckets = buckets(start, end)
    site_rows = store.fetch_all(
        "SELECT code FROM sites WHERE (? IS NULL OR code = ?) ORDER BY code",
        (site_code, site_code),
    )
    if site_code is not None and not site_rows:
        raise NotFoundError(f"site not found: {site_code}", code="site_not_found")
    asset_rows = store.fetch_all(
        "SELECT assets.*, sites.code AS site_code FROM assets JOIN sites"
        " ON sites.id = assets.site_id WHERE (? IS NULL OR sites.code = ?)"
        " ORDER BY sites.code, assets.code",
        (site_code, site_code),
    )
    meter_rows = store.fetch_all(
        "SELECT meters.code, meters.asset_id FROM meters JOIN assets"
        " ON assets.id = meters.asset_id JOIN sites ON sites.id = assets.site_id"
        " WHERE meters.kind = 'generation' AND (? IS NULL OR sites.code = ?)"
        " ORDER BY meters.code",
        (site_code, site_code),
    )
    from_stamp = format_instant(day_start(start))
    to_stamp = format_instant(day_start(end))
    reading_rows = store.fetch_all(
        "SELECT readings.meter_id, readings.at, readings.cumulative_wh,"
        " readings.quality, readings.is_reset, meters.code AS meter_code,"
        " meters.asset_id, meters.multiplier FROM readings"
        " JOIN meters ON meters.id = readings.meter_id"
        " JOIN assets ON assets.id = meters.asset_id"
        " JOIN sites ON sites.id = assets.site_id"
        " WHERE meters.kind = 'generation' AND (? IS NULL OR sites.code = ?)"
        " AND readings.at <= ? AND (readings.at > ? OR readings.at ="
        " (SELECT MAX(prior.at) FROM readings AS prior"
        " WHERE prior.meter_id = readings.meter_id AND prior.at <= ?))"
        " ORDER BY meters.asset_id, meters.id, readings.at",
        (site_code, site_code, to_stamp, from_stamp, from_stamp),
    )
    meters_by_asset: dict[int, list[str]] = {}
    for row in meter_rows:
        meters_by_asset.setdefault(int(row["asset_id"]), []).append(str(row["code"]))
    asset_intervals = intervals(reading_rows)
    excluded: dict[str, list[str]] = {
        "non_generation_kind": [],
        "not_installed": [],
        "kind_filtered": [],
    }
    assets: list[Payload] = []
    for row in asset_rows:
        if str(row["kind"]) not in GENERATION_KINDS:
            excluded["non_generation_kind"].append(str(row["code"]))
            continue
        if str(row["status"]) not in INSTALLED_STATUSES:
            excluded["not_installed"].append(str(row["code"]))
            continue
        if kind is not None and str(row["kind"]) != kind:
            excluded["kind_filtered"].append(str(row["code"]))
            continue
        rated_w = int(row["rated_power_w"])
        months = [
            asset_month(bucket, asset_intervals.get(int(row["id"]), []), rated_w)
            for bucket in month_buckets
        ]
        asset_trend = trend(points(months), max_decline_bp_per_month, min_months)
        clean = [m for m in months if not m["partial"]]
        flags = [
            name
            for name, hit in (
                ("no_generation_meter", int(row["id"]) not in meters_by_asset),
                ("insufficient_clean_months", not asset_trend["judged"]),
                ("partial_months_present", len(clean) != len(months)),
                ("declining", (asset_trend["slope_numerator"] or 0) < 0),
                ("improving", (asset_trend["slope_numerator"] or 0) > 0),
                ("breach", bool(asset_trend["breach"])),
            )
            if hit
        ]
        assets.append(
            {
                "asset": row["code"],
                "site": row["site_code"],
                "kind": row["kind"],
                "status": row["status"],
                "rated_power_w": rated_w,
                "rated_kw": format_kw(rated_w),
                "generation_meters": meters_by_asset.get(int(row["id"]), []),
                "months": months,
                "partial_months": len(months) - len(clean),
                "first_clean_month": clean[0]["month"] if clean else None,
                "last_clean_month": clean[-1]["month"] if clean else None,
                "flags": flags,
                **asset_trend,
            }
        )
    kinds = [kind] if kind is not None else list(GENERATION_KINDS)
    by_kind: list[Payload] = []
    for group_kind in kinds:
        group = [a for a in assets if a["kind"] == group_kind]
        months = group_months(group, month_buckets)
        by_kind.append(
            {
                "kind": group_kind,
                "assets": len(group),
                "rated_power_w": sum(int(a["rated_power_w"]) for a in group),
                "months": months,
                **trend(points(months), max_decline_bp_per_month, min_months),
            }
        )
    fleet_months = group_months(assets, month_buckets)
    fleet = {
        "assets": len(assets),
        "rated_power_w": sum(int(a["rated_power_w"]) for a in assets),
        "months": fleet_months,
        **trend(points(fleet_months), max_decline_bp_per_month, min_months),
    }
    return {
        "from": start.isoformat(),
        "to": end.isoformat(),
        "site": site_code,
        "kind": kind,
        "max_decline_bp_per_month": max_decline_bp_per_month,
        "min_months": min_months,
        "worst_limit": worst,
        "rules": {
            "window": "[from, to) dates; calendar-month buckets clipped to it",
            "attribution": "interval to the month of its end reading;"
            " ending on a boundary closes the earlier month",
            "capacity_factor": "generation_wh*3600/(rated_w*bucket_seconds) bp half-up",
            "clean_month": "full month, intervals cover it without gap,"
            " none estimated or reset-spanning; only clean months slope",
            "slope": "exact least squares over clean-month capacity-factor"
            " bp vs calendar-month offset; breach on the exact fraction",
            "group_months": "clean asset-months only; slope needs every"
            " group asset clean that month",
            "snapshot": "current rated power and status; no history stored",
            "caveat": "capacity-factor trend, not weather-normalised;"
            " seasonality and curtailment move it",
            "fails_on": "judged asset/kind/fleet slope below" " -max_decline_bp_per_month exactly",
        },
        "months": fleet_months,
        "fleet": fleet,
        "by_kind": by_kind,
        "assets": assets,
        "excluded": {
            name: {"count": len(codes), "assets": codes} for name, codes in excluded.items()
        },
        **verdict(
            assets,
            by_kind,
            fleet,
            site_code=site_code,
            worst=worst,
            min_months=min_months,
            sites=len(site_rows),
        ),
    }
