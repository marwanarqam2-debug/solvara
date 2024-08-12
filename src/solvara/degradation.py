"""Read-only asset degradation trend report.

Capacity factor is deepened from the one-window performance yield
report into a monthly trend: for every generation asset
(``solar_array`` / ``wind_turbine`` in an installed status) the
generation-meter intervals ending in each calendar month of the
``[--from, --to)`` date window give that month's capacity factor in
basis points, ``generation_wh * 3600 / (rated_w * bucket_seconds)``
half-up, the same no-intermediate-rounding shape ``performance``
uses.  An interval is attributed to the month containing its end
reading, with an interval ending exactly on a month boundary
belonging to the month it closes -- the ``(start, end]`` generation
convention -- so monthly readings taken on the first of the month
score the month just ended.

Honesty rules: a month only enters a trend slope when it is clean:
a full (unclipped) calendar month whose generation intervals cover
it end to end with no gap, and none of them estimated or spanning
a meter reset or spanning in from before the month.  Partial months are reported with their metered
energy and capacity factor flagged, never silently averaged in.
Battery and inverter assets have no generation capacity factor and
planned/decommissioned assets are not in service; both are counted
as excluded, never scored zero.  Rated power and status are the
current snapshot -- no rating or status history is stored, so none
is reconstructed.  This is a capacity-factor trend, not a
weather-normalised degradation measurement: seasonality and
curtailment move it, which the rules block states rather than
hiding behind the word degradation.

The slope is exact least squares over the clean months' rounded
capacity-factor basis points against calendar-month offset.  The
reported ``slope_bp_per_month`` is that fraction rounded half-up;
the exact reduced numerator/denominator ride along and the breach
judgement compares the exact fraction with
``--max-decline-bp-per-month`` (exactly at the threshold passes).
Kind and fleet series aggregate only clean asset-months, and a
kind/fleet month enters its slope only when every asset in the
group was clean that month, so a changing clean set cannot fake a
trend.  Four batched queries (sites, assets, meters, readings)
feed the whole report.
"""

from __future__ import annotations

from datetime import date
from fractions import Fraction
from math import gcd

from solvara.errors import ValidationError
from solvara.render import Payload
from solvara.timeutil import add_months
from solvara.units import half_up_div, mean_int

GENERATION_KINDS = ("solar_array", "wind_turbine")
INSTALLED_STATUSES = ("installed", "operating", "maintenance", "faulted", "curtailed")
DEFAULT_MAX_DECLINE_BP_PER_MONTH = 25
DEFAULT_MIN_MONTHS = 3
DEFAULT_WORST = 10
MAX_BUCKETS = 600


def buckets(start: date, end: date) -> list[Payload]:
    """Calendar-month buckets clipped to [start, end), in order."""
    buckets: list[Payload] = []
    cursor = date(start.year, start.month, 1)
    index = 0
    while cursor < end:
        following = add_months(cursor, 1)
        bucket_start, bucket_end = max(cursor, start), min(following, end)
        if bucket_start < bucket_end:
            buckets.append(
                {
                    "index": index,
                    "month": f"{cursor.year:04d}-{cursor.month:02d}",
                    "start": bucket_start.isoformat(),
                    "end": bucket_end.isoformat(),
                    "days": (bucket_end - bucket_start).days,
                    "clipped": bucket_start != cursor or bucket_end != following,
                }
            )
            index += 1
        cursor = following
        if len(buckets) > MAX_BUCKETS:
            raise ValidationError(
                f"degradation window spans more than {MAX_BUCKETS} months", code="bad_period"
            )
    return buckets


def trend(points: list[tuple[int, int]], threshold: int, min_months: int) -> Payload:
    """Exact least-squares slope of capacity-factor bp per month.

    ``points`` are (calendar-month offset, capacity_factor_bp) for
    clean months only.  Judged only with at least ``min_months``
    points; breach compares the exact fraction, never the rounded
    headline, so a slope of -25.4 bp/month breaches a 25 threshold
    even though both round near it.
    """
    judged = len(points) >= min_months
    result: Payload = {
        "clean_months": len(points),
        "judged": judged,
        "breach": False,
        "mean_capacity_factor_bp": mean_int([y for _x, y in points]),
        "slope_bp_per_month": None,
        "slope_numerator": None,
        "slope_denominator": None,
        "decline_bp_per_month": None,
        "relative_slope_bp_per_month": None,
        "endpoint_change_bp": None,
        "endpoint_slope_bp_per_month": None,
    }
    if len(points) < 2:
        return result
    count = len(points)
    sum_x = sum(x for x, _y in points)
    sum_y = sum(y for _x, y in points)
    numerator = count * sum(x * y for x, y in points) - sum_x * sum_y
    denominator = count * sum(x * x for x, _y in points) - sum_x * sum_x
    divisor = gcd(numerator, denominator)
    numerator, denominator = numerator // divisor, denominator // divisor
    slope = half_up_div(numerator, denominator)
    mean_bp = int(result["mean_capacity_factor_bp"])
    span = points[-1][0] - points[0][0]
    result.update(
        slope_bp_per_month=slope,
        slope_numerator=numerator,
        slope_denominator=denominator,
        decline_bp_per_month=-slope,
        relative_slope_bp_per_month=(
            half_up_div(numerator * 10_000, denominator * mean_bp) if mean_bp > 0 else None
        ),
        endpoint_change_bp=points[-1][1] - points[0][1],
        endpoint_slope_bp_per_month=(
            half_up_div(points[-1][1] - points[0][1], span) if span else None
        ),
        breach=bool(judged and numerator < -threshold * denominator),
    )
    return result


def validate_options(threshold: int, min_months: int, worst: int) -> None:
    if not 0 <= threshold <= 10_000:
        raise ValidationError("max_decline_bp_per_month must be 0..10000", code="bad_threshold")
    if not 2 <= min_months <= MAX_BUCKETS:
        raise ValidationError(f"min_months must be 2..{MAX_BUCKETS}", code="bad_min_months")
    if not 1 <= worst <= 100:
        raise ValidationError("worst must be 1..100", code="bad_worst_limit")


def verdict(
    assets: list[Payload],
    by_kind: list[Payload],
    fleet: Payload,
    *,
    site_code: str | None,
    worst: int,
    min_months: int,
    sites: int,
) -> Payload:
    """Worst decliners, breaches, insufficient list and rollup."""
    judged = [a for a in assets if a["judged"]]
    decliners = sorted(
        judged,
        key=lambda a: (
            Fraction(int(a["slope_numerator"]), int(a["slope_denominator"])),
            int(a["endpoint_change_bp"]),
            str(a["asset"]),
        ),
    )
    worst_rows = [
        {
            "rank": rank,
            **{
                key: asset[key]
                for key in [
                    "asset",
                    "site",
                    "kind",
                    "status",
                    "rated_kw",
                    "clean_months",
                    "mean_capacity_factor_bp",
                    "slope_bp_per_month",
                    "slope_numerator",
                    "slope_denominator",
                    "decline_bp_per_month",
                    "relative_slope_bp_per_month",
                    "endpoint_change_bp",
                    "breach",
                ]
            },
        }
        for rank, asset in enumerate(decliners[:worst], start=1)
    ]
    breaches: list[Payload] = [
        {
            "scope": "asset",
            "name": a["asset"],
            "slope_bp_per_month": a["slope_bp_per_month"],
            "slope_numerator": a["slope_numerator"],
            "slope_denominator": a["slope_denominator"],
        }
        for a in decliners
        if a["breach"]
    ]
    breaches += [
        {
            "scope": "kind",
            "name": row["kind"],
            "slope_bp_per_month": row["slope_bp_per_month"],
            "slope_numerator": row["slope_numerator"],
            "slope_denominator": row["slope_denominator"],
        }
        for row in by_kind
        if row["breach"]
    ]
    if fleet["breach"]:
        breaches.append(
            {
                "scope": "fleet",
                "name": site_code or "fleet",
                "slope_bp_per_month": fleet["slope_bp_per_month"],
                "slope_numerator": fleet["slope_numerator"],
                "slope_denominator": fleet["slope_denominator"],
            }
        )
    return {
        "worst_decliners": worst_rows,
        "breaches": breaches,
        "insufficient": [
            {
                "asset": a["asset"],
                "site": a["site"],
                "kind": a["kind"],
                "clean_months": a["clean_months"],
                "min_months": min_months,
                "flags": a["flags"],
            }
            for a in assets
            if not a["judged"]
        ],
        "rollup": {
            "sites": sites,
            "assets": len(assets),
            "judged_assets": len(judged),
            "breaching_assets": sum(1 for a in assets if a["breach"]),
            "breaching_kinds": sum(1 for row in by_kind if row["breach"]),
            "fleet_breach": bool(fleet["breach"]),
            "clean_asset_months": sum(int(a["clean_months"]) for a in assets),
            "partial_asset_months": sum(int(a["partial_months"]) for a in assets),
            "worst_asset": decliners[0]["asset"] if decliners else None,
            "worst_slope_bp_per_month": (decliners[0]["slope_bp_per_month"] if decliners else None),
            "attention_required": bool(breaches),
        },
        "compliant": not breaches,
        "attention_required": bool(breaches),
    }
