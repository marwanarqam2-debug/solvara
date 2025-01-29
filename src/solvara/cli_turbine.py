"""Wind turbine performance command: peer comparison within wind bands."""

from __future__ import annotations

from typing import Any

from solvara import cli_common as cc
from solvara import turbine_performance
from solvara.cli_fields import report_lines
from solvara.timeutil import parse_day
from solvara.units import parse_percent_bp

_lines = report_lines(
    "turbine performance {from_date}..{to_date}: "
    "{rollup[assessable_turbine_days]}/{rollup[turbine_days]} assessable turbine-days, "
    "{rollup[underperforming_turbines]} underperforming turbines, "
    "capacity factor {rollup[capacity_factor_bp]} bp, partial {partial}",
    (
        "turbines",
        [
            "turbine",
            "site",
            "rated_w",
            "assessable_days",
            "partial_days",
            "generation_wh",
            "capacity_factor_bp",
            "mean_wind_ms_milli",
            "worst_peer_ratio_bp",
            "shortfall_wh",
            "underperforming",
        ],
    ),
    (
        "bands",
        [
            "band",
            "turbines",
            "assessable_turbine_days",
            "generation_wh",
            "capacity_factor_bp",
            "median_turbine_capacity_factor_bp",
            "mean_wind_ms_milli",
            "underperforming_turbines",
        ],
    ),
    (
        "underperformers",
        [
            "turbine",
            "site",
            "band",
            "assessable_days",
            "capacity_factor_bp",
            "peer_median_capacity_factor_bp",
            "peer_ratio_bp",
            "peer_turbines",
            "shortfall_wh",
        ],
    ),
)

_performance = cc.lines_handler(
    "turbine_performance",
    lambda a, s: turbine_performance.turbine_performance_report(
        s,
        from_day=parse_day(str(a.from_at), "from"),
        to_day=parse_day(str(a.to_at), "to"),
        site_code=a.site,
        min_peer_ratio_bp=parse_percent_bp(a.min_peer_ratio_percent, "min_peer_ratio_percent"),
        min_peers=a.min_peers,
        worst_bands=a.worst_bands,
    ),
    _lines,
    "attention_required",
)


def register(sub: Any) -> None:
    cmd, arg = cc.cmd, cc.arg
    cc.command_group(
        sub,
        "turbine",
        "wind turbine performance analytics",
        (
            cmd(
                "performance",
                "turbine capacity factor by wind band against peer turbines",
                _performance,
                cc.FROM_ARG,
                cc.TO_ARG,
                arg("--site"),
                arg("--min-peer-ratio-percent", default="80"),
                arg("--min-peers", type=int, default=3),
                arg("--worst-bands", type=int, default=5),
            ),
        ),
    )
