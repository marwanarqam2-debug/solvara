"""Telemetry channel, sample and data-quality commands."""

from __future__ import annotations

import argparse
from typing import Any

from solvara import cli_common as cc
from solvara import telemetry, telemetry_agg
from solvara.render import Payload, kv, table
from solvara.store import Store
from solvara.timeutil import parse_instant
from solvara.units import parse_milliunits

_CHANNEL_KEYS: cc.Columns = [
    "code",
    "asset",
    "site",
    "kind",
    "unit",
    "group_label",
    "sample_interval_seconds",
    "status",
]
_SAMPLE_COLUMNS: cc.Columns = ["at", "value", "unit", "quality", "out_of_range", "source"]


def _add_channel(args: argparse.Namespace, store: Store, actor: str) -> Payload:
    return telemetry.add_channel(
        store,
        actor,
        code=args.code,
        asset_code=args.asset,
        kind=args.kind,
        sample_interval_seconds=args.interval_seconds,
        unit=args.unit,
        group_label=args.group or "",
        min_milli=parse_milliunits(args.min, "min") if args.min else None,
        max_milli=parse_milliunits(args.max, "max") if args.max else None,
    )


def _record(args: argparse.Namespace, store: Store, actor: str) -> Payload:
    return telemetry.record_sample(
        store,
        actor,
        channel_code=args.channel,
        at=args.at,
        value_milli=parse_milliunits(args.value, "value"),
        quality=args.quality,
        source=args.source or "",
    )


def _summary(args: argparse.Namespace, store: Store) -> tuple[Payload, list[str], int]:
    report = telemetry_agg.summary(
        store,
        channel_code=args.channel,
        start=parse_instant(args.from_at, "from"),
        end=parse_instant(args.to_at, "to"),
        bucket=args.bucket,
    )
    lines = [
        f"{report['channel']} ({report['kind']} {report['unit']}):"
        f" {report['samples']}/{report['expected_samples']} samples,"
        f" completeness {report['completeness_bp']} bp"
    ]
    lines += table(
        list(report["buckets"]),
        ["starts_at", "samples", "expected_samples", "average", "min_milli", "max_milli"],
    )
    return {"summary": report}, lines, 1 if report["partial"] else 0


def _gaps(args: argparse.Namespace, store: Store) -> tuple[Payload, list[str], int]:
    report = telemetry_agg.gaps(
        store,
        channel_code=args.channel,
        start=parse_instant(args.from_at, "from"),
        end=parse_instant(args.to_at, "to"),
    )
    lines = [
        f"{report['channel']}: {report['missing_samples']} missing of"
        f" {report['expected_samples']} expected samples"
    ]
    lines += table(list(report["gaps"]), ["starts_at", "ends_at", "missing_samples"])
    return {"gaps": report}, lines, 1 if report["partial"] else 0


def _quality(args: argparse.Namespace, store: Store) -> tuple[Payload, list[str], int]:
    report = telemetry_agg.quality_report(
        store,
        channel_code=args.channel,
        start=parse_instant(args.from_at, "from"),
        end=parse_instant(args.to_at, "to"),
        stuck_minimum=args.stuck_minimum,
        spike_threshold_milli=(
            parse_milliunits(args.spike_threshold, "spike_threshold")
            if args.spike_threshold
            else None
        ),
    )
    lines = kv(
        report,
        [
            "channel",
            "samples",
            "expected_samples",
            "completeness_bp",
            "good_samples",
            "suspect_samples",
            "bad_samples",
            "out_of_range_samples",
            "healthy",
        ],
    )
    lines += [
        f"stuck {run['starts_at']}..{run['ends_at']} x{run['samples']}"
        for run in report["stuck_runs"]
    ]
    lines += [f"spike at {spike['at']} delta {spike['delta_milli']}" for spike in report["spikes"]]
    return {"quality": report}, lines, 0 if report["healthy"] else 1


def _imbalance(args: argparse.Namespace, store: Store) -> tuple[Payload, list[str], int]:
    report = telemetry_agg.imbalance(
        store,
        asset_code=args.asset,
        kind=args.kind,
        start=parse_instant(args.from_at, "from"),
        end=parse_instant(args.to_at, "to"),
        threshold_bp=args.threshold_bp,
    )
    lines = [
        f"{report['asset']} {report['kind']}: {report['flagged_channels']} flagged"
        f" of {report['assessed_channels']} assessed channels"
    ]
    lines += table(
        list(report["channels"]),
        ["channel", "group_label", "samples", "average_milli", "deviation_bp", "flagged"],
    )
    negative = bool(report["flagged_channels"]) or bool(report["partial"])
    return {"imbalance": report}, lines, 1 if negative else 0


_channel_show = cc.show_handler("telemetry_channel", _CHANNEL_KEYS, telemetry.get_channel)


def register(sub: Any) -> None:
    cc.command_group(
        sub,
        "channel",
        "telemetry channels",
        (
            (
                "add",
                "add a telemetry channel to an asset",
                cc.entity_handler("telemetry_channel", _CHANNEL_KEYS, _add_channel),
                (
                    cc.CODE_ARG,
                    cc.arg("--asset", required=True),
                    cc.arg("--kind", required=True, choices=telemetry.CHANNEL_KINDS),
                    cc.arg("--interval-seconds", type=int, default=300),
                    cc.arg("--unit"),
                    cc.arg("--group"),
                    cc.arg("--min"),
                    cc.arg("--max"),
                ),
            ),
            (
                "list",
                "list telemetry channels",
                cc.list_handler(
                    "telemetry_channels",
                    _CHANNEL_KEYS,
                    lambda a, s: telemetry.list_channels(
                        s, asset_code=a.asset, kind=a.kind, status=a.status
                    ),
                ),
                (
                    cc.arg("--asset"),
                    cc.arg("--kind", choices=telemetry.CHANNEL_KINDS),
                    cc.arg("--status", choices=("active", "retired")),
                ),
            ),
            ("show", "show one channel", _channel_show, (cc.CODE_ARG,)),
            (
                "retire",
                "retire a channel",
                cc.message_handler(
                    "telemetry_channel",
                    lambda a, s, actor: telemetry.retire_channel(s, actor, a.code),
                    lambda item: f"{item['code']} retired",
                ),
                (cc.CODE_ARG,),
            ),
        ),
    )
    cc.command_group(
        sub,
        "sample",
        "telemetry samples",
        (
            (
                "add",
                "record one sample",
                cc.entity_handler(
                    "telemetry_sample",
                    ["channel", "at", "value", "unit", "quality", "out_of_range"],
                    _record,
                ),
                (
                    cc.arg("channel"),
                    cc.arg("--at", required=True),
                    cc.arg("--value", required=True),
                    cc.arg("--quality", default="good", choices=telemetry.SAMPLE_QUALITIES),
                    cc.arg("--source"),
                ),
            ),
            (
                "list",
                "list samples for a channel",
                cc.list_handler(
                    "telemetry_samples",
                    _SAMPLE_COLUMNS,
                    lambda a, s: telemetry.list_samples(
                        s, a.channel, since=a.since, until=a.until, quality=a.quality
                    ),
                ),
                (
                    cc.arg("channel"),
                    cc.arg("--since"),
                    cc.arg("--until"),
                    cc.arg("--quality", choices=telemetry.SAMPLE_QUALITIES),
                ),
            ),
        ),
    )
    cc.command_group(
        sub,
        "telemetry",
        "telemetry aggregation and data quality",
        (
            (
                "summary",
                "bucketed averages with completeness",
                _summary,
                (
                    cc.arg("--channel", required=True),
                    cc.FROM_ARG,
                    cc.TO_ARG,
                    cc.arg("--bucket", default="hour", choices=telemetry_agg.BUCKETS),
                ),
            ),
            (
                "gaps",
                "missing sample slots, coalesced",
                _gaps,
                (cc.arg("--channel", required=True), cc.FROM_ARG, cc.TO_ARG),
            ),
            (
                "quality",
                "data-quality report for a channel",
                _quality,
                (
                    cc.arg("--channel", required=True),
                    cc.FROM_ARG,
                    cc.TO_ARG,
                    cc.arg("--stuck-minimum", type=int, default=5),
                    cc.arg("--spike-threshold"),
                ),
            ),
            (
                "imbalance",
                "sibling channels against their mean",
                _imbalance,
                (
                    cc.arg("--asset", required=True),
                    cc.arg("--kind", required=True, choices=telemetry.CHANNEL_KINDS),
                    cc.FROM_ARG,
                    cc.TO_ARG,
                    cc.arg("--threshold-bp", type=int, default=1000),
                ),
            ),
        ),
    )
