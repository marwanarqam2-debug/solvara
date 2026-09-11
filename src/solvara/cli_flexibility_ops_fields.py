"""CLI for flexibility events, dispatch, baselines and settlement.

Split from ``cli_flexibility_ops`` at the head seam: field specs and report-line declarations
live here; mutations stay in ``cli_flexibility_ops``, which
import surface.
"""

from __future__ import annotations

from solvara import cli_fields as _cf
from solvara import (
    flex_baseline,
    flex_events,
    flexibility,
)
from solvara.cli_common import Columns, SubParsers, command_group

_E, _L, _R, _F = _cf.entity_command, _cf.list_command, _cf.read_command, _cf.field
REQ = _cf.REQ
opt, or_empty, percent, power = _cf.opt, _cf.or_empty, _cf.percent, _cf.power
lines_report_command = _cf.lines_report_command
headline_lines = _cf.headline_lines

_EVENT: Columns = [
    "code",
    "contract",
    "portfolio",
    "direction",
    "starts_at",
    "ends_at",
    ("target_kw", "target kw"),
    ("instructed_kw", "instructed kw"),
    ("delivered_kw", "delivered kw"),
    "performance_bp",
    "status",
]
_DISPATCH: Columns = [
    "code",
    "event",
    "load",
    "direction",
    ("instructed_kw", "instructed kw"),
    "status",
    "acknowledged_at",
]
_SAMPLE: Columns = ["code", "load", "sample_on", ("avg_kw", "avg kw"), "excluded"]
_BASELINE: Columns = [
    "code",
    "event",
    "load",
    "method",
    ("baseline_kw", "baseline kw"),
    "sample_count",
    "adjustment_bp",
]
_MEASURE: Columns = [
    "code",
    "event",
    "load",
    ("actual_kw", "actual kw"),
    ("baseline_kw", "baseline kw"),
    ("delivered_kw", "delivered kw"),
    "performance_bp",
]
_SETTLE: Columns = [
    "code",
    "event",
    "contract",
    "performance_bp",
    ("availability_usd", "availability $"),
    ("utilisation_usd", "utilisation $"),
    ("penalty_usd", "penalty $"),
    ("net_usd", "net $"),
    "status",
]
_AT = _F("--at")
_PORTFOLIO_FILTER = _F("--portfolio", kw="portfolio_code")
_EVENT_FILTER = _F("--event", kw="event_code")
_LOAD_FILTER = _F("--load", kw="load_code")


_summary_lines = _cf.report_lines(
    "{portfolio_count} portfolios, {event_count} events, performance {performance_bp} bp, "
    "net {net_usd} USD, {underperforming_count} underperforming settlements",
    (
        "portfolios",
        [
            "portfolio",
            "site",
            "status",
            "active_capacity_kw",
            "event_count",
            "performance_bp",
            "net_usd",
            "underperforming_count",
        ],
    ),
)


def _event_group(sub: SubParsers) -> None:
    unit = ("flex_event", _EVENT)
    command_group(
        sub,
        "flexevent",
        "flexibility events and dispatch",
        (
            _E(
                "add",
                "schedule a flexibility event under a contract",
                *unit,
                flex_events.add_event,
                (
                    _cf.CODE_FIELD,
                    _F("--contract", kw="contract_code", **REQ),
                    _F("--direction", choices=flexibility.DIRECTIONS, **REQ),
                    _F("--starts-at", **REQ),
                    _F("--ends-at", **REQ),
                    _F("--target-kw", kw="target_w", conv=power("target_kw"), **REQ),
                    _cf.NOTE_FIELD,
                ),
            ),
            _L(
                "list",
                "list flexibility events",
                "flex_events",
                _EVENT,
                flex_events.list_events,
                (
                    _F("--contract", kw="contract_code"),
                    _PORTFOLIO_FILTER,
                    _cf.SITE_FILTER_FIELD,
                    _F("--status", choices=flex_events.EVENT_STATUSES),
                    _F("--direction", choices=flexibility.DIRECTIONS),
                ),
            ),
            _R(
                "show",
                "show one flexibility event",
                *unit,
                flex_events.get_event,
                (_cf.CODE_FIELD,),
            ),
            _cf.status_leaf(
                "status",
                "scheduled/dispatched/completed/measured/cancelled",
                "flex_event",
                flex_events.set_event_status,
                flex_events.EVENT_STATUSES,
                (_AT,),
            ),
            _E(
                "baseline",
                "freeze per-load baselines for a dispatched event",
                "flex_baseline_result",
                ["code", "status", "method", "baseline_count", "baseline_total_kw"],
                flex_baseline.compute_baselines,
                (
                    _F("code", kw="event_code"),
                    _F(
                        "--adjustment-percent",
                        kw="adjustment_bp",
                        conv=opt(percent("adjustment"), 0),
                    ),
                ),
            ),
        ),
    )
