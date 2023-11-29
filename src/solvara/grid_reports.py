"""Grid compliance, headroom and agreement-outlook reporting.

Split from ``grid_ops`` (operator instructions) at the reporting
seam: compliance replays export meter intervals against the
effective limit, headroom compares operating rated power with the
ceiling at an instant, and the outlook lists agreements expiring
inside a horizon with their successor coverage.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from solvara import grid_limits, metering, validity
from solvara.render import Payload
from solvara.sites import get_site_row, site_capacity
from solvara.store import Store
from solvara.timeutil import format_instant, parse_day, parse_instant, window_stamps
from solvara.units import format_kwh, half_up_div, ratio_bp


def _interval_average_w(energy_wh: int, seconds: int) -> int:
    return half_up_div(energy_wh * 3600, seconds) if seconds > 0 else 0


def compliance_report(store: Store, *, site_code: str, start: datetime, end: datetime) -> Payload:
    """Export intervals replayed against the effective limit.

    The ceiling for an interval is the tighter of the effective
    limits at its start and end, so a limit tightening mid-interval
    is not averaged away. Intervals with no recorded ceiling are
    counted as unassessed rather than compliant.
    """
    start_stamp, end_stamp = window_stamps(start, end, "compliance window")
    site = get_site_row(store, site_code)
    intervals = metering.intervals_between(
        store, site_code=site_code, kind="export", start=start, end=end
    )
    breaches: list[Payload] = []
    unassessed = 0
    partial = False
    excess_wh = 0
    peak_w = 0
    for interval in intervals:
        partial = partial or bool(interval["partial"])
        if interval["starts_at"] is None:
            unassessed += 1
            continue
        begin = parse_instant(str(interval["starts_at"]))
        finish = parse_instant(str(interval["ends_at"]))
        seconds = int((finish - begin).total_seconds())
        average_w = _interval_average_w(int(interval["energy_wh"]), seconds)
        peak_w = max(peak_w, average_w)
        ceilings = [
            int(
                grid_limits.effective_limit_w(store, site_code, format_instant(moment))[
                    "effective_limit_w"
                ]
            )
            for moment in (begin, finish)
        ]
        if all(ceiling == 0 for ceiling in ceilings) and not _has_full_stop(
            store, site_code, begin, finish
        ):
            unassessed += 1
            continue
        ceiling_w = min(ceilings)
        if average_w > ceiling_w:
            excess = half_up_div((average_w - ceiling_w) * seconds, 3600)
            excess_wh += excess
            breaches.append(
                {
                    "meter": interval["meter"],
                    "starts_at": interval["starts_at"],
                    "ends_at": interval["ends_at"],
                    "energy_wh": interval["energy_wh"],
                    "average_w": average_w,
                    "ceiling_w": ceiling_w,
                    "excess_wh": excess,
                    "partial": bool(interval["partial"]),
                }
            )
    assessed = len(intervals) - unassessed
    return {
        "site": site["code"],
        "from": start_stamp,
        "to": end_stamp,
        "intervals": len(intervals),
        "assessed_intervals": assessed,
        "unassessed_intervals": unassessed,
        "breaches": breaches,
        "breach_count": len(breaches),
        "excess_wh": excess_wh,
        "excess_kwh": format_kwh(excess_wh),
        "peak_average_w": peak_w,
        "compliance_bp": ratio_bp(assessed - len(breaches), assessed) if assessed else None,
        "partial": partial or unassessed > 0,
    }


def _has_full_stop(store: Store, site_code: str, begin: datetime, finish: datetime) -> bool:
    """True when a 0 W source binds at either end (a real full stop)."""
    for moment in (begin, finish):
        report = grid_limits.effective_limit_w(store, site_code, format_instant(moment))
        if any(int(source["limit_w"]) == 0 for source in report["sources"]):
            return True
    return False


def headroom_report(store: Store, *, site_code: str, at: str) -> Payload:
    """Operating rated power against the effective ceiling at an instant."""
    limit = grid_limits.effective_limit_w(store, site_code, at)
    capacity = site_capacity(store, site_code)
    operating_w = int(capacity["operating_rated_w"])
    ceiling_w = int(limit["effective_limit_w"])
    return {
        "site": site_code,
        "at": limit["at"],
        "operating_rated_w": operating_w,
        "installed_rated_w": capacity["installed_rated_w"],
        "effective_limit_w": ceiling_w,
        "binding_source": limit["binding_source"],
        "agreement": limit["agreement"],
        "headroom_w": ceiling_w - operating_w if ceiling_w else None,
        "utilisation_bp": ratio_bp(operating_w, ceiling_w) if ceiling_w else None,
        "over_limit": bool(ceiling_w) and operating_w > ceiling_w,
        "sources": limit["sources"],
    }


def agreement_outlook(store: Store, *, as_of: str, within_days: int) -> Payload:
    """Agreements expiring inside a horizon, with successor coverage.

    A site whose governing agreement lapses without a successor loses
    its recorded export ceiling, so each expiring agreement reports
    whether another agreement at the same site starts on or before
    the day this one ends. ``uncovered`` counts the ones that do not.
    """
    validity.require_within_days(within_days)
    start = parse_day(as_of, "as_of")
    horizon = start + timedelta(days=within_days)
    rows = store.fetch_all(
        "SELECT grid_agreements.*, sites.code AS site_code FROM grid_agreements"
        " JOIN sites ON sites.id = grid_agreements.site_id"
        " WHERE grid_agreements.status IN ('active', 'suspended')"
        " AND grid_agreements.ends_on > ? AND grid_agreements.ends_on <= ?"
        " ORDER BY grid_agreements.ends_on, grid_agreements.code",
        (start.isoformat(), horizon.isoformat()),
    )
    expiring: list[Payload] = []
    for row in rows:
        successor = store.fetch_one(
            "SELECT code FROM grid_agreements WHERE site_id = ? AND id != ?"
            " AND status IN ('draft', 'active', 'suspended')"
            " AND starts_on <= ? AND ends_on > ? ORDER BY starts_on LIMIT 1",
            (row["site_id"], row["id"], row["ends_on"], row["ends_on"]),
        )
        expiring.append(
            {
                "agreement": row["code"],
                "site": row["site_code"],
                "operator": row["operator"],
                "status": row["status"],
                "ends_on": row["ends_on"],
                "days_remaining": (parse_day(str(row["ends_on"])) - start).days,
                "export_limit_w": int(row["export_limit_w"]),
                "successor": successor["code"] if successor is not None else None,
                "covered": successor is not None,
            }
        )
    uncovered = sum(1 for item in expiring if not item["covered"])
    return {
        "as_of": start.isoformat(),
        "within_days": within_days,
        "horizon": horizon.isoformat(),
        "expiring": expiring,
        "expiring_count": len(expiring),
        "uncovered_count": uncovered,
    }
