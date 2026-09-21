"""Outage reliability indices over a window, per site and fleet-wide.

Deepens ``report outages`` (a Pareto by cause and asset) with the duration distribution and
availability judgement an operator polls: counts, total/mean/median/p90/longest duration,
repeat-outage assets, aged open outages, and whether availability held a threshold. Reads the
same clipped windows as every other report (``reporting.outage_windows``), so figures cannot
drift apart.

Exact method, half-open window ``[start, end)``: scope is the installed base (assets neither
``planned`` nor ``decommissioned``, as in ``availability.measure_availability``); outages on
other assets are excluded, so counts, durations and availability describe the same fleet. An
overlapping outage counts once, duration clipped to the window (open outages clip at the end;
touching either bound is not an overlap). Duration statistics cover *unplanned* outages, whole
minutes floored per outage from clipped seconds (exact seconds ride along); planned outages are
counted and their minutes reported separately, never charged. Mean and even-count median round
half-up, p90 is nearest-rank; all figures are exact integers. Availability is rated-weighted
with per-asset interval union (overlaps on one asset count once), rounded half-up once in basis
points; no rated capacity means undefined (``None``), not 100%, and undefined is not judged.
Open outages are aged at the window end (full age, planned included and flagged); a repeat asset
has 2+ unplanned outages. Below threshold means the fleet *or any in-scope site* is under
``min_availability_bp`` -- a failing site must not hide inside a healthy fleet average.
"""

from __future__ import annotations

import re
from collections import Counter
from datetime import datetime

from solvara import reporting
from solvara.availability import union_seconds
from solvara.errors import ValidationError
from solvara.render import Payload
from solvara.sites import get_site_row
from solvara.store import Store
from solvara.timeutil import day_start, parse_day, parse_instant, window_stamps
from solvara.units import format_bp, half_up_div, mean_int, ratio_bp

DEFAULT_MIN_AVAILABILITY_BP = 9900
REPEAT_OUTAGE_MINIMUM = 2


def parse_bound(text: str, field: str) -> datetime:
    """A window bound: ISO date (midnight UTC) or a full instant."""
    stripped = text.strip()
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", stripped):
        return day_start(parse_day(stripped, field))
    return parse_instant(stripped, field)


def _median(values: list[int]) -> int | None:
    if not values:
        return None
    ordered = sorted(values)
    middle = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[middle]
    return half_up_div(ordered[middle - 1] + ordered[middle], 2)


def _p90(values: list[int]) -> int | None:
    """Nearest-rank 90th percentile: the value at rank ceil(0.9n)."""
    if not values:
        return None
    return sorted(values)[(9 * len(values) + 9) // 10 - 1]


def _group(rows: list[Payload], key: str, codes: list[str]) -> dict[str, list[Payload]]:
    grouped: dict[str, list[Payload]] = {code: [] for code in codes}
    for row in rows:
        grouped[str(row[key])].append(row)
    return grouped


def _minutes(window: Payload) -> int:
    return int(window["overlap_seconds"]) // 60


def _longest(windows: list[Payload]) -> Payload | None:
    """Longest clipped unplanned outage; ties go to the earliest."""
    if not windows:
        return None
    worst = min(windows, key=lambda w: (-int(w["overlap_seconds"]), str(w["starts_at"]), w["code"]))
    return {
        "code": worst["code"],
        "asset": worst["asset"],
        "site": worst["site"],
        "cause": worst["cause"],
        "starts_at": worst["starts_at"],
        "ends_at": worst["ends_at"],
        "open": bool(worst["open"]),
        "duration_seconds": int(worst["overlap_seconds"]),
        "duration_minutes": _minutes(worst),
    }


def _availability_bp(
    assets: list[Payload], unplanned: list[Payload], start: datetime, end: datetime
) -> int | None:
    """Rated-weighted availability with per-asset interval union."""
    rated_w = sum(int(asset["rated_power_w"]) for asset in assets)
    if rated_w <= 0:
        return None
    intervals: dict[str, list[tuple[datetime, datetime]]] = {}
    for window in unplanned:
        outage_start = max(parse_instant(str(window["starts_at"])), start)
        raw_end = parse_instant(str(window["ends_at"])) if window["ends_at"] else end
        intervals.setdefault(str(window["asset"]), []).append((outage_start, min(raw_end, end)))
    weighted_down = sum(
        int(asset["rated_power_w"]) * union_seconds(intervals.get(str(asset["code"]), []))
        for asset in assets
    )
    denominator = rated_w * int((end - start).total_seconds())
    return ratio_bp(denominator - weighted_down, denominator)


def _summarize(
    assets: list[Payload], windows: list[Payload], start: datetime, end: datetime, min_bp: int
) -> Payload:
    """The index block shared by one site and the whole fleet."""
    unplanned = [window for window in windows if not window["planned"]]
    planned = [window for window in windows if window["planned"]]
    durations = [_minutes(window) for window in unplanned]
    longest = _longest(unplanned)
    availability_bp = _availability_bp(assets, unplanned, start, end)
    return {
        "assets": len(assets),
        "rated_w": sum(int(asset["rated_power_w"]) for asset in assets),
        "outages": len(windows),
        "unplanned_outages": len(unplanned),
        "planned_outages": len(planned),
        "total_duration_minutes": sum(durations),
        "total_duration_seconds": sum(int(w["overlap_seconds"]) for w in unplanned),
        "planned_duration_minutes": sum(_minutes(window) for window in planned),
        "mean_duration_minutes": mean_int(durations),
        "median_duration_minutes": _median(durations),
        "p90_duration_minutes": _p90(durations),
        "longest_outage": longest,
        "longest_duration_minutes": longest["duration_minutes"] if longest else None,
        "availability_bp": availability_bp,
        "availability": format_bp(availability_bp),
        "below_threshold": availability_bp is not None and availability_bp < min_bp,
        "open_outages": sum(1 for window in windows if window["open"]),
    }


def reliability_report(
    store: Store,
    *,
    start: datetime,
    end: datetime,
    site_code: str | None = None,
    min_availability_bp: int = DEFAULT_MIN_AVAILABILITY_BP,
) -> Payload:
    """Per-site/fleet reliability over ``[start, end)``; three batched queries, read-only."""
    start_stamp, end_stamp = window_stamps(start, end, "reliability window")
    if not 0 <= min_availability_bp <= 10_000:
        raise ValidationError(
            "min-availability-bp must be between 0 and 10000", code="percent_out_of_range"
        )
    window_seconds = int((end - start).total_seconds())
    if site_code is not None:
        site = get_site_row(store, site_code)
        sites, site_id = [{"id": site["id"], "code": site["code"]}], int(site["id"])
    else:
        sites, site_id = store.fetch_all("SELECT id, code FROM sites ORDER BY code"), None
    assets = store.fetch_all(
        "SELECT assets.code, assets.rated_power_w, sites.code AS site_code"
        " FROM assets JOIN sites ON sites.id = assets.site_id"
        " WHERE assets.status NOT IN ('planned', 'decommissioned')"
        " AND (? IS NULL OR assets.site_id = ?) ORDER BY sites.code, assets.code",
        (site_id, site_id),
    )
    installed = {str(asset["code"]) for asset in assets}
    windows = [
        window
        for window in reporting.outage_windows(store, start=start, end=end, site_id=site_id)
        if str(window["asset"]) in installed
    ]
    codes = [str(site["code"]) for site in sites]
    assets_by_site = _group(assets, "site_code", codes)
    windows_by_site = _group(windows, "site", codes)

    open_ages = [
        {
            "code": window["code"],
            "asset": window["asset"],
            "site": window["site"],
            "cause": window["cause"],
            "planned": bool(window["planned"]),
            "starts_at": window["starts_at"],
            "age_minutes": int((end - parse_instant(str(window["starts_at"]))).total_seconds())
            // 60,
            "window_minutes": _minutes(window),
        }
        for window in windows
        if window["open"]
    ]
    open_ages.sort(key=lambda row: (-int(row["age_minutes"]), str(row["code"])))

    repeat: dict[str, list[Payload]] = {}
    for window in windows:
        if not window["planned"]:
            repeat.setdefault(str(window["asset"]), []).append(window)
    repeat_assets = [
        {
            "asset": asset,
            "site": rows[0]["site"],
            "outages": len(rows),
            "total_duration_minutes": sum(_minutes(row) for row in rows),
            "longest_duration_minutes": max(_minutes(row) for row in rows),
            "open_outages": sum(1 for row in rows if row["open"]),
        }
        for asset, rows in repeat.items()
        if len(rows) >= REPEAT_OUTAGE_MINIMUM
    ]
    repeat_assets.sort(
        key=lambda row: (-int(row["outages"]), -int(row["total_duration_minutes"]), row["asset"])
    )
    repeat_by_site = Counter(str(row["site"]) for row in repeat_assets)

    site_rows: list[Payload] = []
    for site in sites:
        code = str(site["code"])
        summary = _summarize(
            assets_by_site[code], windows_by_site[code], start, end, min_availability_bp
        )
        site_rows.append(
            {
                "site": code,
                **summary,
                "longest_outage_code": summary["longest_outage"]["code"]
                if summary["longest_outage"]
                else None,
                "oldest_open_age_minutes": max(
                    (int(r["age_minutes"]) for r in open_ages if r["site"] == code), default=None
                ),
                "repeat_assets": repeat_by_site.get(code, 0),
            }
        )

    fleet = _summarize(assets, windows, start, end, min_availability_bp)
    return {
        "from": start_stamp,
        "to": end_stamp,
        "window_seconds": window_seconds,
        "window_minutes": window_seconds // 60,
        "site": site_code,
        "min_availability_bp": min_availability_bp,
        **fleet,
        "sites_below_threshold": [row["site"] for row in site_rows if row["below_threshold"]],
        "open_outage_ages": open_ages,
        "repeat_assets": repeat_assets,
        "sites": site_rows,
    }
