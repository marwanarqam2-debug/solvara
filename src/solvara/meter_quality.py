"""Read-only meter data-quality report over a half-open window.

Meters declare no reading interval (telemetry channels do; ``telemetry quality`` judges
those), so expected cadence is declared with ``--expected-interval-hours`` or inferred as
the median gap between the meter's most recent pre-window readings (up to 32, at least two
gaps, else ``none``). Expected readings are whole intervals in the effective window
(clipped at the installed date; installed after the window means excluded, not stale),
completeness caps at 10000 bp. Stale is no reading in the window; a rollback is a counter
below its predecessor's without the reset flag, which ``reading add`` refuses, so it
arrived by import or direct edit. Resets, estimates and overdue gaps are reported, not
failures: unhealthy (exit 1) is stale or rollback only; retired meters need
``--include-retired``. Three batched queries."""

from __future__ import annotations

from datetime import datetime, timedelta
from itertools import pairwise

from solvara import validate
from solvara.outage_reliability import parse_bound
from solvara.render import Payload
from solvara.sites import get_site_row
from solvara.store import Row, Store
from solvara.timeutil import day_start, format_instant, parse_day, parse_instant, window_stamps
from solvara.units import ratio_bp, require_positive

HISTORY_READINGS, MIN_HISTORY_GAPS = 32, 2
_SCOPE = (
    " JOIN sites ON sites.id = meters.site_id"
    " LEFT JOIN assets ON assets.id = meters.asset_id"
    " WHERE (? IS NULL OR sites.code = ?) AND (? OR meters.status = 'active')"
)


def _hours(seconds: int) -> float:
    return round(seconds / 3600, 2)


def _median(values: list[int]) -> int | None:
    ordered, middle = sorted(values), len(values) // 2
    if not ordered:
        return None
    if len(ordered) % 2:
        return ordered[middle]
    return (ordered[middle - 1] + ordered[middle] + 1) // 2


def _events(in_window: list[Row], predecessor: Row | None) -> list[Payload]:
    events: list[Payload] = []
    previous = predecessor
    for row in in_window:
        cumulative = int(row["cumulative_wh"])
        if row["is_reset"] or (previous and cumulative < int(previous["cumulative_wh"])):
            before = int(previous["cumulative_wh"]) if previous else None
            event: Payload = {}
            event.update(kind="reset" if row["is_reset"] else "rollback", at=row["at"])
            event.update(previous_at=previous["at"] if previous else None)
            event.update(previous_cumulative_wh=before, cumulative_wh=cumulative)
            event.update(drop_wh=max(before - cumulative, 0) if before is not None else None)
            event.update(note=row["note"])
            events.append(event)
        previous = row
    return events


def _longest_gap(
    start: datetime, moments: list[datetime], end: datetime
) -> tuple[Payload, list[int]]:
    points = [start, *moments, end]
    spans = [int((b - a).total_seconds()) for a, b in pairwise(points)]
    index = max(range(len(spans)), key=lambda i: spans[i])
    kinds = ("leading", "internal", "trailing")
    slot = 0 if index == 0 else 2 if index == len(spans) - 1 else 1
    kind = "full_window" if not moments else kinds[slot]
    gap: Payload = {}
    gap.update(kind=kind, starts_at=format_instant(points[index]))
    gap.update(ends_at=format_instant(points[index + 1]), seconds=spans[index])
    gap.update(hours=_hours(spans[index]))
    return gap, spans


def _entry(
    meter: Row,
    readings: list[Row],
    successor: Row | None,
    start: datetime,
    end: datetime,
    declared: int | None,
) -> Payload:
    history = [row for row in readings if str(row["at"]) < format_instant(start)]
    in_window = [row for row in readings if str(row["at"]) >= format_instant(start)]
    moments = [parse_instant(str(row["at"])) for row in in_window]
    installed = meter["installed_on"]
    installed_start = day_start(parse_day(str(installed), "installed_on")) if installed else start
    effective = max(start, installed_start)
    if declared is not None:
        interval: int | None = declared
        source = "declared"
    else:
        history_gaps = [
            int((b - a).total_seconds())
            for a, b in pairwise([parse_instant(str(row["at"])) for row in history])
        ]
        interval = _median(history_gaps) if len(history_gaps) >= MIN_HISTORY_GAPS else None
        source = "inferred" if interval else "none"
    expected = int((end - effective).total_seconds()) // interval if interval else None
    count = len(in_window)
    estimated = sum(1 for row in in_window if row["quality"] == "estimated")
    completeness = ratio_bp(min(count, expected), expected) if expected else None
    longest, spans = _longest_gap(effective, moments, end)
    events = _events(in_window, history[-1] if history else None)
    resets = sum(1 for event in events if event["kind"] == "reset")
    rollbacks = len(events) - resets
    overdue = sum(1 for span in spans if span > interval) if interval else None
    last = in_window[-1] if in_window else (history[-1] if history else None)
    since = int((end - parse_instant(str(last["at"]))).total_seconds()) if last else None
    flags = ["stale"] if not count else []
    flags += ["rollback"] if rollbacks else []
    flags += ["reset"] if resets else []
    flags += ["estimated"] if estimated else []
    flags += ["incomplete"] if completeness is not None and completeness < 10_000 else []
    flags += ["overdue_gap"] if overdue else []
    median_i = _median([int((b - a).total_seconds()) for a, b in pairwise(moments)])
    entry: Payload = {}
    entry.update(meter=meter["code"], site=meter["site_code"], asset=meter["asset_code"])
    entry.update(kind=meter["kind"], status=meter["status"], multiplier=meter["multiplier"])
    entry.update(installed_on=installed, effective_from=format_instant(effective))
    entry.update(reading_count=count, actual_count=count - estimated)
    entry.update(estimated_count=estimated, estimated_bp=ratio_bp(estimated, count))
    entry.update(first_reading_at=in_window[0]["at"] if in_window else None)
    entry.update(last_reading_at=in_window[-1]["at"] if in_window else None)
    entry.update(predecessor_at=history[-1]["at"] if history else None)
    entry.update(successor_at=successor["at"] if successor else None)
    entry.update(hours_since_last_reading=_hours(since) if since is not None else None)
    entry.update(stale=not count, cadence_source=source, expected_interval_seconds=interval)
    entry.update(
        expected_interval_hours=_hours(interval) if interval else None,
        expected_readings=expected,
        completeness_bp=completeness,
    )
    entry.update(missing_readings=max(expected - count, 0) if expected is not None else None)
    entry.update(actual_median_interval_seconds=median_i)
    entry.update(actual_median_interval_hours=_hours(median_i) if median_i else None)
    entry.update(longest_gap=longest, overdue_intervals=overdue, reset_count=resets)
    entry.update(rollback_count=rollbacks, events=events, flags=flags)
    return entry


def _expected_totals(entries: list[Payload]) -> tuple[int | None, int | None]:
    if not any(e["expected_readings"] is not None for e in entries):
        return None, None
    expected = sum(int(e["expected_readings"] or 0) for e in entries)
    capped = sum(
        min(int(e["reading_count"]), int(e["expected_readings"]))
        for e in entries
        if e["expected_readings"] is not None
    )
    return expected, ratio_bp(capped, expected)


def _by_site(entries: list[Payload]) -> list[Payload]:
    groups: list[Payload] = []
    for site in sorted({str(e["site"]) for e in entries}):
        members = [e for e in entries if e["site"] == site]
        expected, completeness = _expected_totals(members)
        group: Payload = {}
        group.update(
            site=site, meters=len(members), readings=sum(int(m["reading_count"]) for m in members)
        )
        group.update(stale_meters=[m["meter"] for m in members if m["stale"]])
        group.update(rollback_count=sum(int(m["rollback_count"]) for m in members))
        group.update(reset_count=sum(int(m["reset_count"]) for m in members))
        group.update(expected_readings=expected, completeness_bp=completeness)
        groups.append(group)
    return groups


def quality_report(
    store: Store,
    *,
    start_text: str,
    end_text: str,
    site_code: str | None = None,
    include_retired: bool = False,
    expected_interval_hours: int | None = None,
) -> Payload:
    start, end = parse_bound(start_text, "from"), parse_bound(end_text, "to")
    start_stamp, end_stamp = window_stamps(start, end)
    site_code = validate.optional_code(site_code, "site")
    if site_code is not None:
        get_site_row(store, site_code)
    declared = (
        require_positive(expected_interval_hours, "expected_interval_hours") * 3600
        if expected_interval_hours is not None
        else None
    )
    scope = (site_code, site_code, int(include_retired))
    meter_rows = store.fetch_all(
        "SELECT meters.*, sites.code AS site_code, assets.code AS asset_code"  # noqa: S608 - constant fragment, bound values
        f" FROM meters{_SCOPE} ORDER BY meters.code",
        scope,
    )
    # In-window readings plus recent pre-window history, one batched query.
    reading_rows = store.fetch_all(
        "SELECT * FROM (SELECT readings.*, meters.code AS meter_code,"  # noqa: S608 - constant fragment, bound values
        " ROW_NUMBER() OVER (PARTITION BY readings.meter_id ORDER BY readings.at DESC)"
        f" AS recent_rank FROM readings JOIN meters ON meters.id = readings.meter_id{_SCOPE}"
        " AND readings.at < ?) WHERE at >= ? OR recent_rank <= ? ORDER BY meter_code, at",
        (*scope, end_stamp, start_stamp, HISTORY_READINGS),
    )
    successor_rows = store.fetch_all(
        "SELECT * FROM (SELECT readings.at, meters.code AS meter_code,"  # noqa: S608 - constant fragment, bound values
        " ROW_NUMBER() OVER (PARTITION BY readings.meter_id ORDER BY readings.at)"
        f" AS next_rank FROM readings JOIN meters ON meters.id = readings.meter_id{_SCOPE}"
        " AND readings.at >= ?) WHERE next_rank = 1",
        (*scope, end_stamp),
    )
    by_meter: dict[str, list[Row]] = {}
    for row in reading_rows:
        by_meter.setdefault(str(row["meter_code"]), []).append(row)
    successors = {str(row["meter_code"]): row for row in successor_rows}
    last_day = (end - timedelta(seconds=1)).date()
    entries: list[Payload] = []
    excluded = 0
    for meter in meter_rows:
        installed = meter["installed_on"]
        if installed and parse_day(str(installed), "installed_on") > last_day:
            excluded += 1
            continue
        entries.append(
            _entry(
                meter,
                by_meter.get(str(meter["code"]), []),
                successors.get(str(meter["code"])),
                start,
                end,
                declared,
            )
        )
    stale = [entry["meter"] for entry in entries if entry["stale"]]
    rollbacks = sum(int(e["rollback_count"]) for e in entries)
    expected_total, completeness = _expected_totals(entries)
    worst = max(entries, key=lambda e: int(e["longest_gap"]["seconds"]), default=None)
    healthy = not stale and not rollbacks
    rollup: Payload = {}
    rollup.update(meter_count=len(entries), excluded_not_yet_installed=excluded)
    rollup.update(active_count=sum(1 for e in entries if e["status"] == "active"))
    rollup.update(retired_count=sum(1 for e in entries if e["status"] == "retired"))
    rollup.update(site_count=len({str(e["site"]) for e in entries}))
    for key in ("reading_count", "actual_count", "estimated_count"):
        rollup[key] = sum(int(e[key]) for e in entries)
    rollup.update(stale_count=len(stale), stale_meters=stale)
    rollup.update(reset_count=sum(int(e["reset_count"]) for e in entries))
    rollup.update(meters_with_resets=sum(1 for e in entries if e["reset_count"]))
    rollup.update(rollback_count=rollbacks)
    rollup.update(meters_with_rollbacks=sum(1 for e in entries if e["rollback_count"]))
    rollup.update(
        meters_with_expected_cadence=sum(1 for e in entries if e["expected_readings"] is not None)
    )
    rollup.update(expected_readings=expected_total, completeness_bp=completeness)
    rollup.update(
        longest_gap={"meter": worst["meter"], **worst["longest_gap"]} if worst else None,
        healthy=healthy,
    )
    window_seconds = int((end - start).total_seconds())
    report: Payload = {"from": start_stamp, "to": end_stamp}
    report.update(window_seconds=window_seconds, window_hours=_hours(window_seconds))
    report.update(site_filter=site_code, include_retired=include_retired)
    report.update(expected_interval_hours=expected_interval_hours)
    report.update(meters=entries, by_site=_by_site(entries), rollup=rollup, healthy=healthy)
    return report
