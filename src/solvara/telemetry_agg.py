"""Telemetry aggregation and data-quality reporting.

Aggregation is bucketed (hour or day) with completeness measured
against the channel's declared sample interval: a bucket average
over three of twelve expected samples is reported as exactly that,
never as if it were the whole hour. Gap detection walks the expected
slot grid from the window start and coalesces missing slots into
ranges. The quality report counts good/suspect/bad samples, stuck
runs of identical values (a frozen sensor), spikes between
consecutive samples, and out-of-bounds values. Imbalance compares
sibling channels of one kind on one asset — solar strings, inverter
outputs — against their mean, flagging channels that drift beyond a
threshold, which is how a failing string first shows up.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from itertools import pairwise

from solvara import telemetry, validate
from solvara.assets import get_asset_row
from solvara.errors import ValidationError
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import format_instant, parse_instant, window_stamps
from solvara.units import format_milliunits, half_up_div, mean_int, ratio_bp, require_threshold_bp

BUCKETS = ("hour", "day")
_BUCKET_SECONDS = {"hour": 3600, "day": 86_400}


def _expected_count(channel: Row, seconds: int) -> int:
    interval = int(channel["sample_interval_seconds"])
    return max(1, seconds // interval)


def _bucket_start(moment: datetime, bucket: str) -> datetime:
    if bucket == "day":
        return moment.replace(hour=0, minute=0, second=0, microsecond=0)
    return moment.replace(minute=0, second=0, microsecond=0)


def _slot_end_stamp(moment: datetime, interval: int) -> str:
    """Exclusive end stamp of the slot starting at ``moment``.

    At the calendar maximum the true end is unrepresentable; the
    lexicographic ``T24`` bound of the final day sorts after every
    stored stamp, which is exact for a range end. No later slot
    can follow it, so it is never parsed back for coalescing.
    """
    if datetime.max.replace(tzinfo=moment.tzinfo) - moment < timedelta(seconds=interval):
        return "9999-12-31T24:00:00Z"
    return format_instant(moment + timedelta(seconds=interval))


def summary(
    store: Store,
    *,
    channel_code: str,
    start: datetime,
    end: datetime,
    bucket: str = "hour",
) -> Payload:
    """Bucketed averages with completeness against the sample interval."""
    bucket = validate.require_choice(bucket, BUCKETS, "bucket")
    start_stamp, end_stamp = window_stamps(start, end, "telemetry window")
    channel = telemetry.channel_row(store, channel_code)
    rows = telemetry.samples_between(store, channel, start_stamp, end_stamp)
    width = _BUCKET_SECONDS[bucket]
    grouped: dict[datetime, list[Row]] = {}
    for row in rows:
        key = _bucket_start(parse_instant(str(row["at"])), bucket)
        grouped.setdefault(key, []).append(row)
    buckets: list[Payload] = []
    cursor = _bucket_start(start, bucket)
    while cursor < end:
        members = grouped.get(cursor, [])
        values = [int(row["value_milli"]) for row in members]
        expected = _expected_count(channel, width)
        mean = mean_int(values)
        buckets.append(
            {
                "starts_at": format_instant(cursor),
                "samples": len(values),
                "expected_samples": expected,
                "completeness_bp": ratio_bp(len(values), expected),
                "average_milli": mean,
                "average": format_milliunits(mean) if mean is not None else None,
                "min_milli": min(values) if values else None,
                "max_milli": max(values) if values else None,
                "suspect_samples": sum(1 for r in members if r["quality"] != "good"),
            }
        )
        # Advance by elapsed compare: cursor + width is
        # unrepresentable for the final bucket at the calendar max.
        if end - cursor <= timedelta(seconds=width):
            break
        cursor += timedelta(seconds=width)
    all_values = [int(row["value_milli"]) for row in rows]
    window_seconds = int((end - start).total_seconds())
    expected_total = _expected_count(channel, window_seconds)
    result: Payload = {
        "channel": channel["code"],
        "asset": channel["asset_code"],
        "kind": channel["kind"],
        "unit": channel["unit"],
        "bucket": bucket,
        "from": start_stamp,
        "to": end_stamp,
        "samples": len(all_values),
        "expected_samples": expected_total,
        "completeness_bp": ratio_bp(len(all_values), expected_total),
        "average_milli": mean_int(all_values),
        "buckets": buckets,
        "partial": len(all_values) < expected_total,
    }
    if channel["kind"] == "power" and all_values:
        # Mean power over the window, integrated: milli-kW * hours
        # gives milli-kWh; reported as watt-hours.
        mean_milli_kw = mean_int(all_values) or 0
        result["estimated_energy_wh"] = half_up_div(mean_milli_kw * window_seconds, 3600)
        result["estimate"] = True
    return result


def gaps(store: Store, *, channel_code: str, start: datetime, end: datetime) -> Payload:
    """Missing sample slots on the channel's expected grid, coalesced."""
    start_stamp, end_stamp = window_stamps(start, end, "telemetry window")
    channel = telemetry.channel_row(store, channel_code)
    interval = int(channel["sample_interval_seconds"])
    present = {
        str(row["at"]) for row in telemetry.samples_between(store, channel, start_stamp, end_stamp)
    }
    missing: list[datetime] = []
    cursor = start
    while cursor < end:
        if format_instant(cursor) not in present:
            missing.append(cursor)
        # Advance by elapsed compare, as in summary above.
        if end - cursor <= timedelta(seconds=interval):
            break
        cursor += timedelta(seconds=interval)
    ranges: list[Payload] = []
    for moment in missing:
        if ranges and parse_instant(str(ranges[-1]["ends_at"])) == moment:
            ranges[-1]["ends_at"] = _slot_end_stamp(moment, interval)
            ranges[-1]["missing_samples"] = int(ranges[-1]["missing_samples"]) + 1
        else:
            ranges.append(
                {
                    "starts_at": format_instant(moment),
                    "ends_at": _slot_end_stamp(moment, interval),
                    "missing_samples": 1,
                }
            )
    expected = _expected_count(channel, int((end - start).total_seconds()))
    return {
        "channel": channel["code"],
        "from": start_stamp,
        "to": end_stamp,
        "sample_interval_seconds": interval,
        "expected_samples": expected,
        "present_samples": len(present),
        "missing_samples": len(missing),
        "completeness_bp": ratio_bp(len(present), expected),
        "gaps": ranges,
        "partial": bool(missing),
    }


def _stuck_runs(rows: list[Row], minimum: int) -> list[Payload]:
    runs: list[Payload] = []
    run_start = 0
    for index in range(1, len(rows) + 1):
        if index == len(rows) or rows[index]["value_milli"] != rows[run_start]["value_milli"]:
            length = index - run_start
            if length >= minimum:
                runs.append(
                    {
                        "starts_at": rows[run_start]["at"],
                        "ends_at": rows[index - 1]["at"],
                        "samples": length,
                        "value_milli": int(rows[run_start]["value_milli"]),
                    }
                )
            run_start = index
    return runs


def quality_report(
    store: Store,
    *,
    channel_code: str,
    start: datetime,
    end: datetime,
    stuck_minimum: int = 5,
    spike_threshold_milli: int | None = None,
) -> Payload:
    """Good/suspect/bad counts, stuck runs, spikes and completeness."""
    if stuck_minimum < 2:
        raise ValidationError("stuck minimum must be at least 2", code="bad_threshold")
    if spike_threshold_milli is not None and spike_threshold_milli <= 0:
        raise ValidationError("spike threshold must be positive", code="bad_threshold")
    start_stamp, end_stamp = window_stamps(start, end, "telemetry window")
    channel = telemetry.channel_row(store, channel_code)
    rows = telemetry.samples_between(store, channel, start_stamp, end_stamp)
    counts = {quality: 0 for quality in telemetry.SAMPLE_QUALITIES}
    low, high = channel["min_milli"], channel["max_milli"]
    out_of_range = 0
    for row in rows:
        counts[str(row["quality"])] += 1
        value = int(row["value_milli"])
        if (low is not None and value < int(low)) or (high is not None and value > int(high)):
            out_of_range += 1
    threshold = spike_threshold_milli
    if threshold is None and low is not None and high is not None:
        threshold = max(1, (int(high) - int(low)) // 2)
    spikes: list[Payload] = []
    if threshold is not None:
        for previous, current in pairwise(rows):
            delta = int(current["value_milli"]) - int(previous["value_milli"])
            if abs(delta) > threshold:
                spikes.append(
                    {
                        "at": current["at"],
                        "from_milli": int(previous["value_milli"]),
                        "to_milli": int(current["value_milli"]),
                        "delta_milli": delta,
                    }
                )
    expected = _expected_count(channel, int((end - start).total_seconds()))
    stuck = _stuck_runs(rows, stuck_minimum)
    return {
        "channel": channel["code"],
        "from": start_stamp,
        "to": end_stamp,
        "samples": len(rows),
        "expected_samples": expected,
        "completeness_bp": ratio_bp(len(rows), expected),
        "good_samples": counts["good"],
        "suspect_samples": counts["suspect"],
        "bad_samples": counts["bad"],
        "out_of_range_samples": out_of_range,
        "stuck_runs": stuck,
        "spikes": spikes,
        "spike_threshold_milli": threshold,
        "healthy": (
            len(rows) >= expected
            and counts["suspect"] == 0
            and counts["bad"] == 0
            and not stuck
            and not spikes
        ),
    }


def imbalance(
    store: Store,
    *,
    asset_code: str,
    kind: str,
    start: datetime,
    end: datetime,
    threshold_bp: int = 1000,
) -> Payload:
    """Sibling channels of one kind on one asset against their mean.

    A string producing 20% below its siblings is a failing string
    long before it is a fault; channels without samples in the
    window are reported as unassessed, not as zero.
    """
    kind = validate.require_choice(kind, telemetry.CHANNEL_KINDS, "kind")
    require_threshold_bp(threshold_bp)
    start_stamp, end_stamp = window_stamps(start, end, "telemetry window")
    asset = get_asset_row(store, asset_code)
    channels = store.fetch_all(
        "SELECT * FROM telemetry_channels WHERE asset_id = ? AND kind = ?"
        " AND status = 'active' ORDER BY code",
        (asset["id"], kind),
    )
    entries: list[Payload] = []
    for channel in channels:
        rows = telemetry.samples_between(store, channel, start_stamp, end_stamp)
        values = [int(row["value_milli"]) for row in rows]
        entries.append(
            {
                "channel": channel["code"],
                "group_label": channel["group_label"],
                "samples": len(values),
                "average_milli": mean_int(values),
            }
        )
    assessed = [e for e in entries if e["average_milli"] is not None]
    mean_milli = mean_int([int(e["average_milli"]) for e in assessed])
    flagged = 0
    for entry in entries:
        if entry["average_milli"] is None or not mean_milli:
            entry["deviation_bp"] = None
            entry["flagged"] = False
            continue
        deviation = ratio_bp(int(entry["average_milli"]) - mean_milli, mean_milli)
        entry["deviation_bp"] = deviation
        entry["flagged"] = deviation is not None and abs(deviation) > threshold_bp
        flagged += 1 if entry["flagged"] else 0
    return {
        "asset": asset["code"],
        "kind": kind,
        "from": start_stamp,
        "to": end_stamp,
        "threshold_bp": threshold_bp,
        "channels": entries,
        "assessed_channels": len(assessed),
        "unassessed_channels": len(entries) - len(assessed),
        "mean_milli": mean_milli,
        "flagged_channels": flagged,
        "partial": len(assessed) < len(entries),
    }
