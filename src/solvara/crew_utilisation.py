"""Read-only crew utilisation report over an inclusive date window.

The schema records no timesheet actuals and no travel legs, so the
report is explicit about its proxies: *rostered* is scheduled plus
completed shift time clipped to the window (overlaps merged, so a
person is never double-counted), *worked* is the completed part of
it, and *travel* is rostered time away from the member's home site
(unknown when no home site is recorded) plus site switches between
consecutive shifts.  Capacity is a standard week (40 hours by
default) prorated over the window; utilisation is rostered over
capacity and is judged against a band (50-110% by default).
Overtime is rostered time beyond a standard day (a fifth of the
standard week) within each UTC calendar day, with the worked-only
figure alongside.  Idle gaps are the spaces between consecutive
rostered shifts, net of the 11-hour minimum rest the scheduler
enforces.  Cancelled shifts never count as rostered; they are
reported as lost roster.  Two batched queries; nothing is written.
This deepens ``crew compliance`` (certificates, trailing load, rest)
and ``shift roster`` (scheduled hours) rather than repeating them:
neither compares rostered with worked, capacity, travel or idleness.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from fractions import Fraction
from itertools import pairwise

from solvara.crew_records import MIN_REST
from solvara.render import Payload
from solvara.timeutil import day_start, format_instant

DEFAULT_STANDARD_HOURS = "40"
DEFAULT_MIN_PCT = "50"
DEFAULT_MAX_PCT = "110"
Interval = tuple[datetime, datetime, str, str]  # start, end, first code, last code


def _hours(seconds: int) -> float:
    return round(seconds / 3600, 2)


def _pct(part: int, whole: int) -> float | None:
    return round(part * 100 / whole, 2) if whole else None


def _merge(intervals: list[Interval]) -> list[Interval]:
    merged: list[Interval] = []
    for start, end, first, last in sorted(intervals):
        if merged and start <= merged[-1][1]:
            prev = merged[-1]
            merged[-1] = (prev[0], max(prev[1], end), prev[2], last if end >= prev[1] else prev[3])
        else:
            merged.append((start, end, first, last))
    return merged


def _seconds(merged: list[Interval]) -> int:
    return sum(int((end - start).total_seconds()) for start, end, _, _ in merged)


def _daily_overtime(merged: list[Interval], threshold: float) -> int:
    """Seconds beyond ``threshold`` per UTC day; interior full days of
    a long imported interval are counted arithmetically, not looped."""
    per_day: dict[date, int] = {}
    excess = 0.0
    for start, end, _, _ in merged:
        cursor = start
        while cursor < end:
            if cursor.date() == date.max:
                per_day[cursor.date()] = per_day.get(cursor.date(), 0) + int(
                    (end - cursor).total_seconds()
                )
                break
            day_end = day_start(cursor.date()) + timedelta(days=1)
            if cursor == day_start(cursor.date()) and end >= day_end + timedelta(days=1):
                full_days = (end - cursor).days
                excess += full_days * max(0.0, 86400 - threshold)
                cursor += timedelta(days=full_days)
                continue
            chunk_end = min(end, day_end)
            per_day[cursor.date()] = per_day.get(cursor.date(), 0) + int(
                (chunk_end - cursor).total_seconds()
            )
            cursor = chunk_end
    excess += sum(max(0.0, secs - threshold) for secs in per_day.values())
    return round(excess)


def _date_ranges(merged: list[Interval]) -> list[tuple[date, date]]:
    ranges: list[tuple[date, date]] = []
    for start, end, _, _ in merged:
        first, last = start.date(), (end - timedelta(seconds=1)).date()
        if ranges and (ranges[-1][1] == date.max or first <= ranges[-1][1] + timedelta(days=1)):
            ranges[-1] = (ranges[-1][0], max(ranges[-1][1], last))
        else:
            ranges.append((first, last))
    return ranges


def _streaks(ranges: list[tuple[date, date]], first: date, last: date) -> tuple[int, int, int]:
    rostered = sum((end - start).days + 1 for start, end in ranges)
    longest = max(((end - start).days + 1 for start, end in ranges), default=0)
    idle = (ranges[0][0] - first).days if ranges else (last - first).days + 1
    if ranges:
        idle = max(idle, (last - ranges[-1][1]).days)
        idle = max([idle] + [(b[0] - a[1]).days - 1 for a, b in pairwise(ranges)])
    return rostered, longest, idle


def _gaps(merged: list[Interval]) -> list[Payload]:
    gaps: list[Payload] = []
    for (_, prev_end, _, prev_code), (start, _, code, _) in pairwise(merged):
        gap = int((start - prev_end).total_seconds())
        idle = max(0, gap - int(MIN_REST.total_seconds()))
        gaps.append(
            {
                "after_shift": prev_code,
                "before_shift": code,
                "from": format_instant(prev_end),
                "to": format_instant(start),
                "gap_seconds": gap,
                "gap_hours": _hours(gap),
                "idle_seconds": idle,
                "idle_hours": _hours(idle),
            }
        )
    return gaps


def member_utilisation(
    row: Payload,
    shifts: list[Payload],
    first: date,
    last: date,
    capacity: int,
    threshold: float,
    band_min: Fraction,
    band_max: Fraction,
) -> Payload:
    home = row["home_site_code"]
    live = [s for s in shifts if s["status"] != "cancelled"]
    done = [s for s in shifts if s["status"] == "completed"]
    cancelled = [s for s in shifts if s["status"] == "cancelled"]

    def intervals(items: list[Payload]) -> list[Interval]:
        return [
            (s["clipped_start"], s["clipped_end"], str(s["code"]), str(s["code"])) for s in items
        ]

    def raw(items: list[Payload]) -> int:
        return sum(int((s["clipped_end"] - s["clipped_start"]).total_seconds()) for s in items)

    merged, worked_merged = _merge(intervals(live)), _merge(intervals(done))
    rostered, worked, raw_rostered = _seconds(merged), _seconds(worked_merged), raw(live)
    pending = _seconds(_merge(intervals([s for s in live if s["status"] == "scheduled"])))
    away = raw([s for s in live if home is not None and s["site_code"] != home])
    at_home = raw([s for s in live if home is not None and s["site_code"] == home])
    unknown = raw(live) - away - at_home
    switches = sum(1 for a, b in pairwise(live) if a["site_code"] != b["site_code"])
    gaps = _gaps(merged)
    ranges = _date_ranges(merged)
    rostered_days, longest_streak, longest_idle = _streaks(ranges, first, last)
    utilisation = Fraction(rostered * 100, capacity) if capacity else Fraction(0)
    band = "below" if utilisation < band_min else "above" if utilisation > band_max else "within"
    overtime = _daily_overtime(merged, threshold)
    travel_share = _pct(away, raw_rostered)
    flags = [f"{band}_band"] if band != "within" else []
    if not live:
        flags.append("no_shifts")
    if overtime:
        flags.append("overtime")
    if travel_share is not None and travel_share >= 50:
        flags.append("high_travel")
    if home is None and live:
        flags.append("unknown_home_site")
    if cancelled:
        flags.append("cancellations")
    if raw_rostered > rostered:
        flags.append("overlapping_shifts")
    if gaps and max(int(g["gap_seconds"]) for g in gaps) >= 72 * 3600:
        flags.append("long_idle_gap")
    if rostered and worked * 100 < rostered * 80:
        flags.append("low_fulfilment")
    longest_gap = max((int(g["gap_seconds"]) for g in gaps), default=0)
    return {
        "crew": row["code"],
        "name": row["name"],
        "role": row["role"],
        "status": row["status"],
        "home_site": home,
        "shifts": len(live),
        "completed_shifts": len(done),
        "scheduled_shifts": len(live) - len(done),
        "cancelled_shifts": len(cancelled),
        "rostered_seconds": rostered,
        "rostered_hours": _hours(rostered),
        "raw_rostered_seconds": raw_rostered,
        "overlap_seconds": raw_rostered - rostered,
        "worked_seconds": worked,
        "worked_hours": _hours(worked),
        "pending_seconds": pending,
        "pending_hours": _hours(pending),
        "unworked_seconds": rostered - worked,
        "cancelled_seconds": raw(cancelled),
        "cancelled_hours": _hours(raw(cancelled)),
        "cancellation_share_pct": _pct(raw(cancelled), raw_rostered + raw(cancelled)),
        "capacity_seconds": capacity,
        "capacity_hours": _hours(capacity),
        "utilisation_pct": round(float(utilisation), 2),
        "worked_utilisation_pct": _pct(worked, capacity),
        "fulfilment_pct": _pct(worked, rostered),
        "band": band,
        "within_band": band == "within",
        "overtime_seconds": overtime,
        "overtime_hours": _hours(overtime),
        "worked_overtime_seconds": _daily_overtime(worked_merged, threshold),
        "over_capacity_seconds": max(0, rostered - capacity),
        "long_shifts": sum(
            1 for s in live if (s["clipped_end"] - s["clipped_start"]).total_seconds() > threshold
        ),
        "travel_seconds": away,
        "travel_hours": _hours(away),
        "travel_share_pct": travel_share,
        "home_seconds": at_home,
        "unknown_home_seconds": unknown,
        "worked_travel_seconds": raw(
            [s for s in done if home is not None and s["site_code"] != home]
        ),
        "site_switches": switches,
        "sites": sorted({str(s["site_code"]) for s in live}),
        "duties": sorted({str(s["duty"]) for s in live}),
        "rostered_days": rostered_days,
        "idle_days": (last - first).days + 1 - rostered_days,
        "longest_rostered_streak_days": longest_streak,
        "longest_idle_streak_days": longest_idle,
        "gap_count": len(gaps),
        "idle_gap_seconds": sum(int(g["idle_seconds"]) for g in gaps),
        "idle_gap_hours": _hours(sum(int(g["idle_seconds"]) for g in gaps)),
        "longest_gap_seconds": longest_gap,
        "longest_gap_hours": _hours(longest_gap),
        "gaps_over_24h": sum(1 for g in gaps if int(g["gap_seconds"]) > 24 * 3600),
        "gaps_over_72h": sum(1 for g in gaps if int(g["gap_seconds"]) >= 72 * 3600),
        "idle_gaps": gaps,
        "flags": flags,
    }
