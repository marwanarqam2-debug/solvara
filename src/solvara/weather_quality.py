"""Weather data quality: completeness and neighbour-suspect detection.

Completeness is present over expected slots (window seconds over the
sample interval, floored, at least one), per station or rolled up
over a site's active stations, with the longest gap (window edges
included) so a single long outage is visible behind a good average.
Neighbour detection compares each observation with the mean of at
least two other stations at the same site and instant: one neighbour
cannot say which of the pair is wrong, two can, and the median (not
the mean) keeps one outlier from incriminating its good neighbours. Irradiance and wind
flag on relative deviation above a threshold, with floors so dawn
and calm do not flag noise; temperature flags on an absolute 5 degC
deviation. Flagging marks observations suspect, audited per row;
already-suspect rows are excluded, so re-running flags nothing new.
"""

from __future__ import annotations

from datetime import datetime
from itertools import pairwise

from solvara import weather
from solvara.errors import ValidationError
from solvara.render import Payload
from solvara.sites import get_site_row
from solvara.store import Row, Store
from solvara.timeutil import format_instant, now_stamp, parse_instant, window_stamps
from solvara.units import mean_int, ratio_bp, require_threshold_bp
from solvara.weather_agg import expected_slots, metric_values, quality_counts

TEMP_DEVIATION_MILLI = 5_000
# Neighbour checks: relative-deviation floors per metric; temperature
# (None) flags on the absolute TEMP_DEVIATION_MILLI instead.
_NEIGHBOUR_CHECKS: dict[str, int | None] = {
    "irradiance_wm2_milli": 50_000,
    "wind_speed_ms_milli": 2_000,
    "ambient_temp_c_milli": None,
}


def _station_completeness(
    store: Store, station: Row, start: datetime, end: datetime, threshold_bp: int
) -> Payload:
    interval = int(station["sample_interval_seconds"])
    rows = weather.observations_between(
        store, int(station["id"]), format_instant(start), format_instant(end)
    )
    seconds = int((end - start).total_seconds())
    expected = expected_slots(interval, seconds)
    completeness = ratio_bp(len(rows), expected)
    stamps = [start, *[parse_instant(str(row["at"])) for row in rows], end]
    longest_gap = max(
        int((later - earlier).total_seconds())
        for earlier, later in pairwise(stamps)
    )
    counts = quality_counts(rows)
    return {
        "station": station["code"],
        "site": station["site_code"],
        "kind": station["kind"],
        "status": station["status"],
        "sample_interval_seconds": interval,
        "observations": len(rows),
        "expected_observations": expected,
        "missing_observations": max(0, expected - len(rows)),
        "completeness_bp": completeness,
        "threshold_bp": threshold_bp,
        "below_threshold": completeness is None or completeness < threshold_bp,
        "longest_gap_seconds": longest_gap,
        "actual_observations": counts["actual"],
        "estimated_observations": counts["estimated"],
        "suspect_observations": counts["suspect"],
    }


def completeness(
    store: Store,
    *,
    start: datetime,
    end: datetime,
    station_code: str | None = None,
    site_code: str | None = None,
    threshold_bp: int = 9500,
) -> Payload:
    """Data completeness for one station, or every active station at a site."""
    if (station_code is None) == (site_code is None):
        raise ValidationError(
            "give exactly one of --station and --site", code="station_or_site_required"
        )
    require_threshold_bp(threshold_bp)
    window_stamps(start, end, "weather window")
    if station_code is not None:
        stations = [weather.station_row(store, station_code)]
        scope = {"station": station_code, "site": stations[0]["site_code"]}
    else:
        site = get_site_row(store, str(site_code))
        stations = weather.site_stations(store, int(site["id"]))
        scope = {"station": None, "site": site["code"]}
    entries = [_station_completeness(store, s, start, end, threshold_bp) for s in stations]
    present = sum(int(e["observations"]) for e in entries)
    expected = sum(int(e["expected_observations"]) for e in entries)
    return {
        **scope,
        "from": format_instant(start),
        "to": format_instant(end),
        "threshold_bp": threshold_bp,
        "stations": entries,
        "observations": present,
        "expected_observations": expected,
        "completeness_bp": ratio_bp(present, expected) if expected else None,
        "below_threshold_stations": sum(1 for e in entries if e["below_threshold"]),
        "partial": not entries or any(bool(e["below_threshold"]) for e in entries),
    }


def _median(values: list[int]) -> int:
    ordered = sorted(values)
    middle = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[middle]
    return mean_int([ordered[middle - 1], ordered[middle]]) or 0

def _flag(
    row: Row, at: str, column: str, peer_median: int, neighbours: int, deviation_bp: int | None
) -> Payload:
    return {
        "code": row["code"],
        "station": row["station_code"],
        "at": at,
        "metric": column,
        "value_milli": int(row[column]),
        "neighbour_median_milli": peer_median,
        "neighbours": neighbours,
        "deviation_bp": deviation_bp,
        "deviation_milli": int(row[column]) - peer_median,
    }


def _deviation_flags(rows: list[Row], threshold_bp: int) -> tuple[list[Payload], int]:
    by_at: dict[str, list[Row]] = {}
    for row in rows:
        by_at.setdefault(str(row["at"]), []).append(row)
    flags: list[Payload] = []
    assessed = 0
    for at in sorted(by_at):
        for row in by_at[at]:
            neighbours = [r for r in by_at[at] if r["station_id"] != row["station_id"]]
            row_assessed = False
            for column, floor in _NEIGHBOUR_CHECKS.items():
                if row[column] is None:
                    continue
                peer = metric_values(neighbours, column)
                if len(peer) < 2:
                    continue
                row_assessed = True
                peer_median = _median(peer)
                if floor is None:
                    deviation = None
                    flagged = abs(int(row[column]) - peer_median) >= TEMP_DEVIATION_MILLI
                elif peer_median < floor:
                    continue
                else:
                    deviation = ratio_bp(int(row[column]) - peer_median, peer_median)
                    flagged = deviation is not None and abs(deviation) > threshold_bp
                if flagged:
                    flags.append(_flag(row, at, column, peer_median, len(peer), deviation))
            assessed += 1 if row_assessed else 0
    return flags, assessed

def suspects(
    store: Store, *, site_code: str, start: datetime, end: datetime, threshold_bp: int = 2000
) -> Payload:
    """Observations deviating from same-site neighbours at the same instant."""
    require_threshold_bp(threshold_bp)
    start_stamp, end_stamp = window_stamps(start, end, "weather window")
    site = get_site_row(store, site_code)
    rows = store.fetch_all(
        "SELECT weather_observations.*, weather_stations.code AS station_code"
        " FROM weather_observations"
        " JOIN weather_stations ON weather_stations.id = weather_observations.station_id"
        " WHERE weather_stations.site_id = ? AND weather_observations.at >= ?"
        " AND weather_observations.at < ? AND weather_observations.quality != 'suspect'"
        " ORDER BY weather_observations.at, weather_observations.code",
        (site["id"], start_stamp, end_stamp),
    )
    flags, assessed = _deviation_flags(rows, threshold_bp)
    return {
        "site": site["code"],
        "from": start_stamp,
        "to": end_stamp,
        "threshold_bp": threshold_bp,
        "observations": len(rows),
        "assessed_observations": assessed,
        "unassessed_observations": len(rows) - assessed,
        "flagged_observations": len({str(flag["code"]) for flag in flags}),
        "flags": flags,
        "partial": bool(flags),
    }


def flag_suspects(
    store: Store,
    actor: str,
    *,
    site_code: str,
    start: datetime,
    end: datetime,
    threshold_bp: int = 2000,
) -> Payload:
    """Mark neighbour-deviating observations suspect, audited per row.

    Already-suspect observations are excluded from the comparison, so
    re-running flags nothing new; the original values stay recorded.
    """
    with store.transaction():
        report = suspects(
            store, site_code=site_code, start=start, end=end, threshold_bp=threshold_bp
        )
        codes = sorted({str(flag["code"]) for flag in report["flags"]})
        for code in codes:
            metrics = sorted(
                {str(f["metric"]) for f in report["flags"] if f["code"] == code}
            )
            store.execute(
                "UPDATE weather_observations SET quality = 'suspect', updated_at = ?"
                " WHERE code = ?",
                (now_stamp(), code),
            )
            store.audit(
                actor,
                "weather.flag_suspect",
                "weather_observation",
                code,
                f"neighbour deviation in {', '.join(metrics)}",
            )
        return {**report, "flagged_codes": codes, "partial": bool(codes)}
