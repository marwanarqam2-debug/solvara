"""Inverter commands: read-only efficiency and clipping report."""

from __future__ import annotations

from typing import Any

from solvara import inverter_efficiency, inverter_efficiency_report
from solvara.cli_common import command_group
from solvara.cli_fields import REQ, field, lines_report_command
from solvara.cli_inverter_views import inverter_efficiency_lines

_F = field


def register(sub: Any) -> None:
    command_group(
        sub,
        "inverter",
        "inverter efficiency and clipping exposure",
        (
            lines_report_command(
                "efficiency",
                "DC/AC efficiency, losses, export capture and clipping exposure",
                "inverter_efficiency",
                inverter_efficiency_report.efficiency_report,
                (
                    _F("--from", dest="from_on", kw="from_on", **REQ),
                    _F("--to", dest="to_on", kw="to_on", **REQ),
                    _F("--site", kw="site_code"),
                    _F(
                        "--min-efficiency-bp",
                        type=int,
                        default=inverter_efficiency.DEFAULT_MIN_EFFICIENCY_BP,
                    ),
                    _F(
                        "--clip-threshold-bp",
                        type=int,
                        default=inverter_efficiency.DEFAULT_CLIP_THRESHOLD_BP,
                    ),
                    _F("--worst", type=int, default=inverter_efficiency.DEFAULT_WORST),
                ),
                inverter_efficiency_lines,
                # Exit 1 only on a judged inverter below the exact
                # efficiency threshold; partial data warns at 0.
                lambda report: bool(report["attention_required"]),
            ),
        ),
    )
