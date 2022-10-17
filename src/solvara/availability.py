"""Capacity-weighted availability measurement over a date period.

This is the guarantee-grade measurement, deliberately stricter than
the performance report in ``reporting.py``: overlapping outages on
one asset are unioned before weighting, so two simultaneous records
of the same downtime cannot charge a contractor twice, whereas the
report's Pareto view sums records as recorded. Both share the outage
window query, so they read the same underlying rows.

Exact method, for a half-open period ``[start, end)`` of whole days:

- scope is the site's installed base: assets neither ``planned`` nor
  ``decommissioned``, weighted by rated watts (the same denominator
  family as ``reporting.site_performance``);
- only unplanned outages count against availability; planned outage
  seconds are measured and reported separately, never charged;
- each asset's unplanned outage intervals are clipped to the period
  (open outages clip at the period end) and merged into their union;
- measured availability in basis points is
  ``1 - sum(rated_w * union_seconds) / (total_rated_w * period_seconds)``
  computed in integers and rounded half-up once, at the end.
"""

from __future__ import annotations

from datetime import date, datetime, time

from solvara import reporting
from solvara.errors import ConflictError
from solvara.render import Payload
from solvara.sites import get_site_row
from solvara.store import Store
from solvara.timeutil import UTC, parse_instant
from solvara.units import format_bp, ratio_bp

Interval = tuple[datetime, datetime]


def union_seconds(intervals: list[Interval]) -> int:
    """Total seconds covered by intervals, overlaps counted once."""
    merged: list[Interval] = []
    for start, end in sorted(intervals):
        if end <= start:
            continue
        if merged and start <= merged[-1][1]:
            if end > merged[-1][1]:
                merged[-1] = (merged[-1][0], end)
        else:
            merged.append((start, end))
    return sum(int((end - start).total_seconds()) for start, end in merged)


def _clip(window: Payload, start: datetime, end: datetime) -> Interval:
    outage_start = max(parse_instant(str(window["starts_at"])), start)
    raw_end = parse_instant(str(window["ends_at"])) if window["ends_at"] else end
    return outage_start, min(raw_end, end)


def measure_availability(store: Store, *, site_id: int, start_day: date, end_day: date) -> Payload:
    """Measured availability of one site over ``[start_day, end_day)``.

    Raises ``no_installed_capacity`` when the site has no installed
    base to weight: availability of nothing is undefined, not 100%.
    """
    start = datetime.combine(start_day, time.min, tzinfo=UTC)
    end = datetime.combine(end_day, time.min, tzinfo=UTC)
    period_seconds = int((end - start).total_seconds())
    assets = store.fetch_all(
        "SELECT id, code, kind, status, rated_power_w FROM assets"
        " WHERE site_id = ? AND status NOT IN ('planned', 'decommissioned')"
        " ORDER BY code",
        (site_id,),
    )
    total_rated_w = sum(int(asset["rated_power_w"]) for asset in assets)
    if not assets or total_rated_w <= 0:
        raise ConflictError(
            "site has no installed assets to measure availability over",
            code="no_installed_capacity",
        )
    windows = reporting.outage_windows(store, start=start, end=end, site_id=site_id)
    unplanned: dict[str, list[Interval]] = {}
    planned: dict[str, list[Interval]] = {}
    for window in windows:
        bucket = planned if window["planned"] else unplanned
        bucket.setdefault(str(window["asset"]), []).append(_clip(window, start, end))
    rows: list[Payload] = []
    weighted_unavailable = 0
    for asset in assets:
        code = str(asset["code"])
        rated_w = int(asset["rated_power_w"])
        down = union_seconds(unplanned.get(code, []))
        planned_down = union_seconds(planned.get(code, []))
        weighted_unavailable += rated_w * down
        rows.append(
            {
                "asset": code,
                "kind": asset["kind"],
                "status": asset["status"],
                "rated_w": rated_w,
                "outage_seconds": down,
                "planned_outage_seconds": planned_down,
                "availability_bp": ratio_bp(period_seconds - down, period_seconds),
            }
        )
    denominator = total_rated_w * period_seconds
    measured_bp = ratio_bp(denominator - weighted_unavailable, denominator)
    by_kind: list[Payload] = []
    for kind in sorted({str(row["kind"]) for row in rows}):
        members = [row for row in rows if row["kind"] == kind]
        kind_rated_w = sum(int(row["rated_w"]) for row in members)
        kind_weighted = sum(int(row["rated_w"]) * int(row["outage_seconds"]) for row in members)
        kind_bp = ratio_bp(
            kind_rated_w * period_seconds - kind_weighted, kind_rated_w * period_seconds
        )
        by_kind.append(
            {
                "kind": kind,
                "assets": len(members),
                "rated_w": kind_rated_w,
                "outage_seconds": sum(int(row["outage_seconds"]) for row in members),
                "availability_bp": kind_bp,
                "availability_percent": format_bp(kind_bp),
            }
        )
    return {
        "period_start": start_day.isoformat(),
        "period_end": end_day.isoformat(),
        "period_days": (end_day - start_day).days,
        "period_seconds": period_seconds,
        "total_rated_w": total_rated_w,
        "asset_count": len(assets),
        "unplanned_outages": sum(len(v) for v in unplanned.values()),
        "planned_outages": sum(len(v) for v in planned.values()),
        "weighted_unavailable_w_seconds": weighted_unavailable,
        "measured_bp": measured_bp,
        "measured_percent": format_bp(measured_bp),
        "assets": rows,
        "by_kind": by_kind,
    }


def measure_site_window(store: Store, *, site_code: str, start_day: date, end_day: date) -> Payload:
    """``measure_availability`` addressed by site code, for reports."""
    site = get_site_row(store, site_code)
    result = measure_availability(
        store, site_id=int(site["id"]), start_day=start_day, end_day=end_day
    )
    result["site"] = site["code"]
    return result


def partial_window(start_day: date, end_day: date, as_of: date) -> tuple[date, date] | None:
    """The measured-to-date slice of a period as of a date, if any.

    ``as_of`` is an exclusive bound like every period end here: the
    slice is ``[start, min(as_of, end))``, empty (None) until the
    period has begun.
    """
    bound = min(as_of, end_day)
    if bound <= start_day:
        return None
    return start_day, bound
