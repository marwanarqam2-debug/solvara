"""Monthly capacity-factor buckets for the degradation trend.

Interval attribution, per-asset month cleanliness and kind/fleet
aggregation live here; the exact slope arithmetic and the report
assembly are in ``degradation`` and ``degradation_report``.
"""

from __future__ import annotations

from solvara.render import Payload
from solvara.store import Row
from solvara.units import format_kwh, ratio_bp


def intervals(rows: list[Row]) -> dict[int, list[Payload]]:
    """Generation intervals per asset from batched reading rows.

    The first fetched row per meter is the window predecessor (or
    the meter's first reading ever); either way it closes no
    interval inside the window, mirroring ``metering`` deltas.
    """
    by_asset: dict[int, list[Payload]] = {}
    previous: dict[int, Row] = {}
    for row in rows:
        meter_id = int(row["meter_id"])
        prior = previous.get(meter_id)
        previous[meter_id] = row
        if prior is None:
            continue
        if row["is_reset"]:
            energy, partial = int(row["cumulative_wh"]) * int(row["multiplier"]), True
        else:
            energy = (int(row["cumulative_wh"]) - int(prior["cumulative_wh"])) * int(
                row["multiplier"]
            )
            partial = row["quality"] == "estimated" or prior["quality"] == "estimated"
        by_asset.setdefault(int(row["asset_id"]), []).append(
            {
                "meter": row["meter_code"],
                "starts_at": str(prior["at"]),
                "ends_at": str(row["at"]),
                "energy_wh": energy,
                "partial": partial,
            }
        )
    return by_asset


def asset_month(bucket: Payload, intervals: list[Payload], rated_w: int) -> Payload:
    """One asset-month: metered energy, capacity factor, cleanliness."""
    start_stamp = f"{bucket['start']}T00:00:00Z"
    end_stamp = f"{bucket['end']}T00:00:00Z"
    own = [i for i in intervals if start_stamp < str(i["ends_at"]) <= end_stamp]
    reasons: list[str] = []
    if bucket["clipped"]:
        reasons.append("clipped_month")
    if not own:
        reasons.append("no_generation_intervals")
    if any(i["partial"] for i in own):
        reasons.append("estimated_or_reset_interval")
    if any(str(i["starts_at"]) < start_stamp for i in own):
        # Energy metered before the bucket rode in with this
        # interval; attributing it all to this month would
        # inflate the month, so it is partial, never clean.
        reasons.append("spanning_interval")
    cursor = start_stamp
    for interval in sorted(own, key=lambda i: (str(i["starts_at"]), str(i["ends_at"]))):
        if max(str(interval["starts_at"]), start_stamp) > cursor:
            break
        cursor = max(cursor, str(interval["ends_at"]))
    if own and cursor < end_stamp:
        reasons.append("coverage_gap")
    generation_wh = sum(int(i["energy_wh"]) for i in own)
    seconds = int(bucket["days"]) * 86_400
    return {
        "month": bucket["month"],
        "index": bucket["index"],
        "start": bucket["start"],
        "end": bucket["end"],
        "days": bucket["days"],
        "clipped": bucket["clipped"],
        "generation_wh": generation_wh,
        "generation_kwh": format_kwh(generation_wh),
        "intervals": len(own),
        "capacity_factor_bp": (ratio_bp(generation_wh * 3600, rated_w * seconds) if own else None),
        "partial": bool(reasons),
        "partial_reasons": reasons,
    }


def group_months(assets: list[Payload], buckets: list[Payload]) -> list[Payload]:
    """Kind/fleet months over clean asset-months only.

    A month is slope-eligible only when every asset in the group
    was clean, so composition change cannot masquerade as trend.
    """
    months: list[Payload] = []
    for position, bucket in enumerate(buckets):
        clean = [a for a in assets if not a["months"][position]["partial"]]
        generation_wh = sum(int(a["months"][position]["generation_wh"]) for a in clean)
        rated_w = sum(int(a["rated_power_w"]) for a in clean)
        seconds = int(bucket["days"]) * 86_400
        months.append(
            {
                "month": bucket["month"],
                "index": bucket["index"],
                "start": bucket["start"],
                "end": bucket["end"],
                "days": bucket["days"],
                "clipped": bucket["clipped"],
                "assets_total": len(assets),
                "assets_clean": len(clean),
                "rated_clean_w": rated_w,
                "generation_wh": generation_wh,
                "generation_kwh": format_kwh(generation_wh),
                "capacity_factor_bp": (
                    ratio_bp(generation_wh * 3600, rated_w * seconds) if clean else None
                ),
                "partial": len(clean) != len(assets) or not assets,
            }
        )
    return months


def points(months: list[Payload]) -> list[tuple[int, int]]:
    return [
        (int(m["index"]), int(m["capacity_factor_bp"]))
        for m in months
        if not m["partial"] and m["capacity_factor_bp"] is not None
    ]
