"""Site, duty and fleet rollups for crew utilisation.

Raw (unmerged) seconds per site or duty: site hours are real even
when one person is double-booked across two sites.  Fleet totals use
the merged per-crew figures, so overlap is visible as the gap
between raw and merged rostered time.
"""

from __future__ import annotations

from solvara.crew_utilisation import _hours, _pct
from solvara.render import Payload


def breakdown_rollup(
    members: list[Payload],
    shifts_by_crew: dict[str, list[Payload]],
    eligible: dict[str, Payload],
    key: str,
    threshold: float,
) -> list[Payload]:
    """Raw (unmerged) seconds per site or duty: site hours are real
    even when one person is double-booked across two sites."""
    buckets: dict[str, Payload] = {}
    for code, shifts in shifts_by_crew.items():
        home = eligible[code]["home_site_code"]
        for shift in shifts:
            bucket = buckets.setdefault(
                str(shift[key]),
                {
                    "key": shift[key],
                    "crew_set": set(),
                    "shifts": 0,
                    "completed_shifts": 0,
                    "cancelled_shifts": 0,
                    "rostered_seconds": 0,
                    "worked_seconds": 0,
                    "cancelled_seconds": 0,
                    "travel_seconds": 0,
                    "shift_overtime_seconds": 0,
                },
            )
            seconds = int((shift["clipped_end"] - shift["clipped_start"]).total_seconds())
            if shift["status"] == "cancelled":
                bucket["cancelled_shifts"] += 1
                bucket["cancelled_seconds"] += seconds
                continue
            bucket["crew_set"].add(code)
            bucket["shifts"] += 1
            bucket["rostered_seconds"] += seconds
            bucket["shift_overtime_seconds"] += max(0, round(seconds - threshold))
            if shift["status"] == "completed":
                bucket["completed_shifts"] += 1
                bucket["worked_seconds"] += seconds
            if home is not None and shift["site_code"] != home:
                bucket["travel_seconds"] += seconds
    total_raw = sum(int(m["raw_rostered_seconds"]) for m in members)
    label = "site" if key == "site_code" else "duty"
    rows: list[Payload] = []
    for bucket in sorted(buckets.values(), key=lambda item: str(item["key"])):
        rostered = int(bucket.pop("rostered_seconds"))
        worked = int(bucket.pop("worked_seconds"))
        cancelled = int(bucket.pop("cancelled_seconds"))
        rows.append(
            {
                label: bucket.pop("key"),
                "crew_count": len(bucket.pop("crew_set")),
                **bucket,
                "rostered_seconds": rostered,
                "rostered_hours": _hours(rostered),
                "worked_seconds": worked,
                "worked_hours": _hours(worked),
                "cancelled_seconds": cancelled,
                "fulfilment_pct": _pct(worked, rostered),
                "cancellation_share_pct": _pct(cancelled, rostered + cancelled),
                "travel_share_pct": _pct(int(bucket["travel_seconds"]), rostered),
                "share_of_rostered_pct": _pct(rostered, total_raw),
            }
        )
    return rows


def fleet_rollup(members: list[Payload], capacity: int, site_count: int) -> Payload:
    def total(field: str) -> int:
        return sum(int(member[field]) for member in members)

    rostered, worked, raw_rostered = (
        total("rostered_seconds"),
        total("worked_seconds"),
        total("raw_rostered_seconds"),
    )
    fleet_capacity = capacity * len(members)
    below = [m["crew"] for m in members if m["band"] == "below"]
    above = [m["crew"] for m in members if m["band"] == "above"]
    busiest = max(members, key=lambda m: int(m["rostered_seconds"]), default=None)
    return {
        "crew_count": len(members),
        "active_count": sum(1 for m in members if m["status"] == "active"),
        "inactive_count": sum(1 for m in members if m["status"] != "active"),
        "site_count": site_count,
        "shift_count": total("shifts"),
        "completed_shifts": total("completed_shifts"),
        "cancelled_shifts": total("cancelled_shifts"),
        "rostered_seconds": rostered,
        "rostered_hours": _hours(rostered),
        "raw_rostered_seconds": raw_rostered,
        "overlap_seconds": raw_rostered - rostered,
        "worked_seconds": worked,
        "worked_hours": _hours(worked),
        "pending_seconds": total("pending_seconds"),
        "cancelled_seconds": total("cancelled_seconds"),
        "capacity_seconds": fleet_capacity,
        "capacity_hours": _hours(fleet_capacity),
        "utilisation_pct": _pct(rostered, fleet_capacity),
        "worked_utilisation_pct": _pct(worked, fleet_capacity),
        "fulfilment_pct": _pct(worked, rostered),
        "overtime_seconds": total("overtime_seconds"),
        "overtime_hours": _hours(total("overtime_seconds")),
        "worked_overtime_seconds": total("worked_overtime_seconds"),
        "travel_seconds": total("travel_seconds"),
        "travel_hours": _hours(total("travel_seconds")),
        "travel_share_pct": _pct(total("travel_seconds"), raw_rostered),
        "site_switches": total("site_switches"),
        "idle_gap_seconds": total("idle_gap_seconds"),
        "idle_gap_hours": _hours(total("idle_gap_seconds")),
        "members_within_band": sum(1 for m in members if m["within_band"]),
        "members_below_band": len(below),
        "members_above_band": len(above),
        "below_band_crew": below,
        "above_band_crew": above,
        "outside_band_crew": sorted(below + above),
        "members_with_overtime": sum(1 for m in members if m["overtime_seconds"]),
        "members_with_no_shifts": sum(1 for m in members if not m["shifts"]),
        "busiest_crew": (
            {"crew": busiest["crew"], "rostered_hours": busiest["rostered_hours"]}
            if busiest is not None and int(busiest["rostered_seconds"])
            else None
        ),
        "within_band": not below and not above,
    }
