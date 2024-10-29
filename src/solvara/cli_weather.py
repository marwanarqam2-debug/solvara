"""Weather station, observation and data-quality commands."""

from __future__ import annotations

import argparse
from typing import Any

from solvara import cli_common as cc
from solvara import weather, weather_agg, weather_impact, weather_quality
from solvara.cli_fields import report_lines
from solvara.render import Payload
from solvara.store import Store
from solvara.timeutil import parse_day, parse_instant
from solvara.units import parse_milliunits, parse_percent_bp
from solvara.validate import require_actor

_STATION_KEYS: cc.Columns = [
    "code",
    "site",
    "kind",
    "name",
    "status",
    "sample_interval_seconds",
    "installed_on",
]
_OBS_KEYS: cc.Columns = [
    "code",
    "station",
    "site",
    "at",
    "irradiance_wm2",
    "wind_speed_ms",
    "wind_dir_deg",
    "ambient_temp_c",
    "module_temp_c",
    "rainfall_mm",
    "quality",
    "source",
]
_BUCKET_COLUMNS: cc.Columns = [
    "period",
    "observations",
    "expected_observations",
    "completeness_bp",
    "mean_irradiance_wm2_milli",
    "daylight_hours_milli",
    "irradiation_wh_m2_milli",
    "wind_mean_ms_milli",
    "wind_max_ms_milli",
    "ambient_mean_c_milli",
    "rainfall_total_mm_milli",
    "partial",
]


def _station_add(args: argparse.Namespace, store: Store, actor: str) -> Payload:
    return weather.add_station(
        store,
        actor,
        code=args.code,
        site_code=args.site,
        kind=args.kind,
        name=args.name or "",
        sample_interval_seconds=args.interval_seconds,
        installed_on=args.installed_on,
        note=args.note or "",
    )


def _observe(args: argparse.Namespace, store: Store, actor: str) -> Payload:
    metrics: dict[str, int | None] = {}
    for field, column in weather.METRIC_FIELDS.items():
        text = getattr(args, field)
        if text is None:
            metrics[column] = None
        elif column == "wind_dir_deg":
            metrics[column] = int(text)
        else:
            metrics[column] = parse_milliunits(str(text), field)
    return weather.record_observation(
        store,
        actor,
        code=args.code,
        station_code=args.station,
        at=args.at,
        quality=args.quality,
        source=args.source or "",
        note=args.note or "",
        **metrics,
    )


def _aggregate_totals(report: Payload) -> list[str]:
    totals = report["totals"]
    return [
        f"totals: {totals['observations']}/{totals['expected_observations']} observations,"
        f" completeness {totals['completeness_bp']} bp,"
        f" heating degree-days milli {totals['heating_degree_days_milli']},"
        f" cooling degree-days milli {totals['cooling_degree_days_milli']}"
    ]


_aggregate_lines = report_lines(
    "{station} ({kind}) {bucket} {from}..{to}",
    ("buckets", _BUCKET_COLUMNS),
    extra=_aggregate_totals,
)


def _daily(bucket: str) -> cc.HandlerFn:
    return cc.window_lines_handler(
        "weather",
        lambda a, s, start, end: weather_agg.aggregates(
            s, station_code=a.station, start=start, end=end, bucket=bucket
        ),
        _aggregate_lines,
        "partial",
    )


_completeness_lines = report_lines(
    "completeness {completeness_bp} bp ({observations}/{expected_observations}), "
    "{below_threshold_stations} stations below {threshold_bp} bp",
    (
        "stations",
        [
            "station",
            "kind",
            "observations",
            "expected_observations",
            "completeness_bp",
            "longest_gap_seconds",
            "below_threshold",
        ],
    ),
)


_completeness = cc.window_lines_handler(
    "completeness",
    lambda a, s, start, end: weather_quality.completeness(
        s,
        start=start,
        end=end,
        station_code=a.station,
        site_code=a.site,
        threshold_bp=parse_percent_bp(a.threshold_percent, "threshold_percent"),
    ),
    _completeness_lines,
    "partial",
)


_suspect_lines = report_lines(
    "{site}: {flagged_observations} flagged of {assessed_observations} assessed "
    "observations ({unassessed_observations} unassessed)",
    (
        "flags",
        [
            "code",
            "station",
            "at",
            "metric",
            "value_milli",
            "neighbour_median_milli",
            "deviation_bp",
        ],
    ),
)


_suspects = cc.window_lines_handler(
    "suspects",
    lambda a, s, start, end: weather_quality.suspects(
        s,
        site_code=a.site,
        start=start,
        end=end,
        threshold_bp=parse_percent_bp(a.threshold_percent, "threshold_percent"),
    ),
    _suspect_lines,
    "partial",
)


def _flag_suspects(args: argparse.Namespace, store: Store) -> tuple[Payload, list[str], int]:
    report = weather_quality.flag_suspects(
        store,
        require_actor(str(args.actor)),
        site_code=args.site,
        start=parse_instant(str(args.from_at), "from"),
        end=parse_instant(str(args.to_at), "to"),
        threshold_bp=parse_percent_bp(args.threshold_percent, "threshold_percent"),
    )
    lines = [f"flagged {len(report['flagged_codes'])} observations suspect"]
    lines += _suspect_lines(report)
    return {"suspects": report}, lines, 1 if report["partial"] else 0


_impact_lines = report_lines(
    "weather impact {from_date}..{to_date}: {rollup[assessable_days]}/{rollup[site_days]} "
    "assessable site-days, {rollup[underperforming_days]} underperforming, "
    "capacity factor {rollup[capacity_factor_bp]} bp, partial {partial}",
    (
        "by_site",
        [
            "site",
            "days",
            "assessable_days",
            "partial_days",
            "underperforming_days",
            "generation_wh",
            "capacity_factor_bp",
            "mean_irradiance_milli",
            "mean_wind_speed_milli",
            "mean_ambient_temp_milli",
        ],
    ),
    (
        "bands",
        [
            "covariate",
            "band",
            "unit",
            "site_days",
            "assessable_days",
            "generation_wh",
            "capacity_factor_bp",
            "mean_covariate_milli",
        ],
    ),
    (
        "underperforming",
        [
            "site",
            "date",
            "primary_covariate",
            "band",
            "capacity_factor_bp",
            "expected_capacity_factor_bp",
            "band_ratio_bp",
            "peer_days",
        ],
    ),
)


_impact = cc.lines_handler(
    "weather_impact",
    lambda a, s: weather_impact.weather_impact_report(
        s,
        from_day=parse_day(str(a.from_at), "from"),
        to_day=parse_day(str(a.to_at), "to"),
        site_code=a.site,
        min_band_ratio_bp=parse_percent_bp(a.min_band_ratio_percent, "min_band_ratio_percent"),
        worst_days=a.worst_days,
    ),
    _impact_lines,
    "attention_required",
)


_STATION_ARG = cc.arg("--station", required=True)
_THRESHOLD_ARG = cc.arg("--threshold-percent", default="20")


def register(sub: Any) -> None:
    cmd, arg = cc.cmd, cc.arg
    station_add = cc.entity_handler("weather_station", _STATION_KEYS, _station_add)
    station_list = cc.list_handler(
        "weather_stations",
        _STATION_KEYS,
        lambda a, s: weather.list_stations(s, site_code=a.site, kind=a.kind, status=a.status),
    )
    observations = cc.list_handler(
        "weather_observations",
        _OBS_KEYS,
        lambda a, s: weather.list_observations(
            s,
            station_code=a.station,
            site_code=a.site,
            since=a.since,
            until=a.until,
            quality=a.quality,
        ),
    )
    cc.command_group(
        sub,
        "weather",
        "weather stations, observations and data quality",
        (
            cmd(
                "station-add",
                "add a weather station to a site",
                station_add,
                cc.CODE_ARG,
                cc.SITE_ARG,
                arg("--kind", required=True, choices=weather.STATION_KINDS),
                arg("--name"),
                arg("--interval-seconds", type=int, default=3600),
                arg("--installed-on"),
                cc.NOTE_ARG,
            ),
            cmd(
                "station-list",
                "list weather stations",
                station_list,
                arg("--site"),
                arg("--kind", choices=weather.STATION_KINDS),
                arg("--status", choices=weather.STATION_STATUSES),
            ),
            cmd(
                "station-show",
                "show one weather station",
                cc.show_handler("weather_station", _STATION_KEYS, weather.get_station),
                cc.CODE_ARG,
            ),
            cmd(
                "station-status",
                "activate or retire a weather station",
                cc.status_handler("weather_station", weather.set_station_status),
                cc.CODE_ARG,
                arg("status", choices=weather.STATION_STATUSES),
            ),
            cmd(
                "observe",
                "record one weather observation",
                cc.entity_handler("weather_observation", _OBS_KEYS, _observe),
                cc.CODE_ARG,
                _STATION_ARG,
                arg("--at", required=True),
                arg("--irradiance-wm2", dest="irradiance_wm2"),
                arg("--wind-speed-ms", dest="wind_speed_ms"),
                arg("--wind-dir-deg", dest="wind_dir_deg", type=int),
                arg("--ambient-temp-c", dest="ambient_temp_c"),
                arg("--module-temp-c", dest="module_temp_c"),
                arg("--rainfall-mm", dest="rainfall_mm"),
                arg("--quality", default="actual", choices=weather.OBSERVATION_QUALITIES),
                arg("--source"),
                cc.NOTE_ARG,
            ),
            cmd(
                "observations",
                "list weather observations",
                observations,
                arg("--station"),
                arg("--site"),
                arg("--since"),
                arg("--until"),
                arg("--quality", choices=weather.OBSERVATION_QUALITIES),
            ),
            cmd(
                "show",
                "show one weather observation",
                cc.show_handler("weather_observation", _OBS_KEYS, weather.get_observation),
                cc.CODE_ARG,
            ),
            cmd(
                "daily",
                "daily weather aggregates",
                _daily("daily"),
                _STATION_ARG,
                cc.FROM_ARG,
                cc.TO_ARG,
            ),
            cmd(
                "monthly",
                "monthly weather aggregates",
                _daily("monthly"),
                _STATION_ARG,
                cc.FROM_ARG,
                cc.TO_ARG,
            ),
            cmd(
                "completeness",
                "completeness against the sample interval",
                _completeness,
                arg("--station"),
                arg("--site"),
                cc.FROM_ARG,
                cc.TO_ARG,
                arg("--threshold-percent", default="95"),
            ),
            cmd(
                "suspects",
                "observations deviating from neighbours",
                _suspects,
                cc.SITE_ARG,
                cc.FROM_ARG,
                cc.TO_ARG,
                _THRESHOLD_ARG,
            ),
            cmd(
                "flag-suspects",
                "mark neighbour-deviating observations suspect",
                _flag_suspects,
                cc.SITE_ARG,
                cc.FROM_ARG,
                cc.TO_ARG,
                _THRESHOLD_ARG,
            ),
            cmd(
                "impact",
                "generation and capacity factor by weather band over whole days",
                _impact,
                cc.FROM_ARG,
                cc.TO_ARG,
                arg("--site"),
                arg("--min-band-ratio-percent", default="80"),
                arg("--worst-days", type=int, default=5),
            ),
        ),
    )
