"""CLI for flexibility events, dispatch, baselines and settlement.

Split from cli_flexibility at the event seam: portfolios, loads and
contracts stay there; everything that happens once an event is
scheduled lives here. Registered by cli_flexibility.register.
"""

from __future__ import annotations

from solvara import cli_fields as _cf
from solvara import (
    flex_baseline,
    flex_dispatch,
    flex_events,
    flex_measurements,
    flex_reports,
    flex_settlements,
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


def _dispatch_group(sub: SubParsers) -> None:
    unit = ("flex_dispatch", _DISPATCH)
    command_group(
        sub,
        "flexdispatch",
        "dispatch instructions to loads",
        (
            _L(
                "list",
                "list dispatch instructions",
                "flex_dispatches",
                _DISPATCH,
                flex_dispatch.list_dispatches,
                (
                    _EVENT_FILTER,
                    _LOAD_FILTER,
                    _F("--status", choices=flex_dispatch.DISPATCH_STATUSES),
                ),
            ),
            _R("show", "show one dispatch", *unit, flex_dispatch.get_dispatch, (_cf.CODE_FIELD,)),
            _cf.status_leaf(
                "status",
                "acknowledged/opted_out/failed",
                "flex_dispatch",
                flex_dispatch.set_dispatch_status,
                flex_dispatch.DISPATCH_STATUSES,
                (_AT,),
            ),
        ),
    )


def _sample_group(sub: SubParsers) -> None:
    unit = ("flex_baseline_sample", _SAMPLE)
    command_group(
        sub,
        "flexsample",
        "baseline samples per load",
        (
            _E(
                "add",
                "record a dated baseline sample for a load",
                *unit,
                flex_baseline.add_sample,
                (
                    _cf.CODE_FIELD,
                    _F("--load", kw="load_code", **REQ),
                    _F("--sample-on", **REQ),
                    _F("--avg-kw", kw="avg_w", conv=power("avg_kw"), **REQ),
                    _F("--excluded", action="store_true"),
                    _F("--exclusion-reason", conv=or_empty),
                    _cf.NOTE_FIELD,
                ),
            ),
            _L(
                "list",
                "list baseline samples",
                "flex_baseline_samples",
                _SAMPLE,
                flex_baseline.list_baseline_samples,
                (_LOAD_FILTER, _PORTFOLIO_FILTER, _F("--excluded", choices=("yes", "no"))),
            ),
            _R(
                "show",
                "show one baseline sample",
                *unit,
                flex_baseline.get_sample,
                (_cf.CODE_FIELD,),
            ),
        ),
    )


def _baseline_group(sub: SubParsers) -> None:
    command_group(
        sub,
        "flexbaseline",
        "frozen event baselines",
        (
            _L(
                "list",
                "list frozen baselines",
                "flex_baselines",
                _BASELINE,
                flex_baseline.list_baselines,
                (_EVENT_FILTER, _LOAD_FILTER),
            ),
            _R(
                "show",
                "show one frozen baseline",
                "flex_baseline",
                _BASELINE,
                flex_baseline.get_baseline,
                (_cf.CODE_FIELD,),
            ),
        ),
    )


def _measure_group(sub: SubParsers) -> None:
    unit = ("flex_measurement", _MEASURE)
    command_group(
        sub,
        "flexmeasure",
        "response measurements",
        (
            _E(
                "add",
                "measure a dispatched load's response vs baseline",
                *unit,
                flex_measurements.add_measurement,
                (
                    _cf.CODE_FIELD,
                    _F("--event", kw="event_code", **REQ),
                    _F("--load", kw="load_code", **REQ),
                    _F("--actual-kw", kw="actual_w", conv=power("actual_kw"), **REQ),
                    _F("--before-kw", kw="before_w", conv=opt(power("before_kw"), None)),
                    _F("--after-kw", kw="after_w", conv=opt(power("after_kw"), None)),
                    _cf.NOTE_FIELD,
                ),
            ),
            _L(
                "list",
                "list response measurements",
                "flex_measurements",
                _MEASURE,
                flex_measurements.list_measurements,
                (_EVENT_FILTER, _LOAD_FILTER),
            ),
            _R(
                "show",
                "show one measurement",
                *unit,
                flex_measurements.get_measurement,
                (_cf.CODE_FIELD,),
            ),
        ),
    )


def _settle_group(sub: SubParsers) -> None:
    unit = ("flex_settlement", _SETTLE)
    command_group(
        sub,
        "flexsettle",
        "event settlements",
        (
            _E(
                "add",
                "draft a settlement for a measured event",
                *unit,
                flex_settlements.add_settlement,
                (_cf.CODE_FIELD, _F("--event", kw="event_code", **REQ), _cf.NOTE_FIELD),
            ),
            _L(
                "list",
                "list event settlements",
                "flex_settlements",
                _SETTLE,
                flex_settlements.list_settlements,
                (
                    _EVENT_FILTER,
                    _F("--contract", kw="contract_code"),
                    _PORTFOLIO_FILTER,
                    _F("--status", choices=flex_settlements.SETTLEMENT_STATUSES),
                ),
            ),
            _R(
                "show",
                "show one settlement",
                *unit,
                flex_settlements.get_settlement,
                (_cf.CODE_FIELD,),
            ),
            _cf.status_leaf(
                "status",
                "confirmed (second person)/paid/void",
                "flex_settlement",
                flex_settlements.set_settlement_status,
                flex_settlements.SETTLEMENT_STATUSES,
                (_cf.ON_FIELD, _F("--reason", conv=or_empty)),
            ),
        ),
    )


def _report_group(sub: SubParsers) -> None:
    command_group(
        sub,
        "flexreport",
        "flexibility portfolio reporting",
        (
            lines_report_command(
                "summary",
                "per-portfolio capacity, performance and settlement summary",
                "flex_summary",
                flex_reports.summary_report,
                (_cf.SITE_FILTER_FIELD, *_cf.FROM_TO_FIELDS),
                _summary_lines,
                negative="underperforming",
            ),
        ),
    )


def register(sub: SubParsers) -> None:
    _event_group(sub)
    _dispatch_group(sub)
    _sample_group(sub)
    _baseline_group(sub)
    _measure_group(sub)
    _settle_group(sub)
    _report_group(sub)
