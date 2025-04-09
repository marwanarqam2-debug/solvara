"""CLI for demand-response aggregator settlement operations."""

from __future__ import annotations

from solvara import cli_fields as _cf
from solvara import (
    dra_aggregators,
    dra_events,
    dra_programs,
    dra_reports,
    dra_settlements,
)
from solvara.cli_common import SubParsers

_F = _cf.field
REQ = _cf.REQ
_NOTE = _cf.NOTE_FIELD
_ON = _cf.ON_FIELD
_AGG_REQ, _AGG_FILTER = _cf.ref_fields("aggregator")
_PROG_REQ, _PROG_FILTER = _cf.ref_fields("program")

_report_lines = _cf.report_lines(
    "{aggregator_count} demand-response aggregators ({active_count} active) "
    "as of {as_of}: {concern_count} with concerns, {overdue_count} overdue "
    "settlements, committed {committed_w}W",
    (
        "aggregators",
        [
            "aggregator",
            "site",
            "status",
            "market",
            "active_programs",
            "committed_w",
            "utilization_bp",
            "performance_bp",
            "confirmed_due_cents",
            "settled_net_cents",
            "concern",
        ],
    ),
)


def register(sub: SubParsers) -> None:
    _cf.register_group(
        sub,
        "draagg",
        "demand-response aggregator",
        "dra_aggregator",
        ["code", "site", "name", "market", "status", "max_capacity_kw"],
        add=(
            dra_aggregators.add_aggregator,
            (
                _F("code"),
                _cf.SITE_FIELD,
                _F("--name", **REQ),
                _F("--market", choices=dra_aggregators.MARKETS, **REQ),
                _F("--grid-operator", **REQ),
                _F("--license-ref", **REQ),
                _F(
                    "--max-capacity-kw",
                    kw="max_capacity_w",
                    conv=_cf.power("max_capacity"),
                    **REQ,
                ),
                _F(
                    "--participant-share-percent",
                    kw="participant_share_bp",
                    conv=_cf.percent("participant_share"),
                    **REQ,
                ),
                _F("--registered-on"),
                _NOTE,
            ),
        ),
        list_filters=(
            _cf.SITE_FILTER_FIELD,
            _F("--status", choices=dra_aggregators.AGGREGATOR_STATUSES),
            _F("--market", choices=dra_aggregators.MARKETS),
        ),
        get_one=dra_aggregators.get_aggregator,
        list_fn=dra_aggregators.list_aggregators,
        status=(
            dra_aggregators.set_aggregator_status,
            dra_aggregators.AGGREGATOR_STATUSES,
            (),
        ),
        extra=(
            _cf.lines_report_command(
                "report",
                "commitment, delivery and settlement position per aggregator",
                "dra_portfolio_report",
                dra_reports.portfolio_report,
                (_cf.SITE_FILTER_FIELD, _F("--as-of")),
                _report_lines,
                negative="has_dra_concern",
            ),
        ),
    )
    _cf.register_group(
        sub,
        "draprog",
        "demand-response program",
        "dra_program",
        ["code", "aggregator", "name", "kind", "status", "starts_on", "ends_on"],
        add=(
            dra_programs.add_program,
            (
                _F("code"),
                _AGG_REQ,
                _F("--name", **REQ),
                _F("--kind", choices=dra_programs.PROGRAM_KINDS, **REQ),
                _F("--starts-on", **REQ),
                _F("--ends-on", **REQ),
                _F(
                    "--committed-capacity-kw",
                    kw="committed_capacity_w",
                    conv=_cf.power("committed_capacity"),
                    **REQ,
                ),
                _F(
                    "--availability-usd-per-kw-month",
                    kw="availability_cents_per_kw_month",
                    conv=_cf.money("availability_price"),
                    **REQ,
                ),
                _F(
                    "--performance-usd-per-mwh",
                    kw="performance_cents_per_mwh",
                    conv=_cf.money("performance_price"),
                    **REQ,
                ),
                _F(
                    "--penalty-usd-per-mwh",
                    kw="penalty_cents_per_mwh",
                    conv=_cf.money("penalty_price"),
                    **REQ,
                ),
                _NOTE,
            ),
        ),
        list_filters=(
            _AGG_FILTER,
            _F("--status", choices=dra_programs.PROGRAM_STATUSES),
            _F("--kind", choices=dra_programs.PROGRAM_KINDS),
        ),
        get_one=dra_programs.get_program,
        list_fn=dra_programs.list_programs,
        status=(dra_programs.set_program_status, dra_programs.PROGRAM_STATUSES, (_ON,)),
    )
    _cf.register_group(
        sub,
        "draevent",
        "demand-response event",
        "dra_event",
        ["code", "program", "event_on", "status", "curtailed_kwh", "performance_bp"],
        add=(
            dra_events.add_event,
            (
                _F("code"),
                _PROG_REQ,
                _F("--event-on", **REQ),
                _F("--duration-minutes", type=int, **REQ),
                _F(
                    "--dispatched-capacity-kw",
                    kw="dispatched_capacity_w",
                    conv=_cf.power("dispatched_capacity"),
                    **REQ,
                ),
                _F(
                    "--baseline-kwh",
                    kw="baseline_wh",
                    conv=_cf.energy("baseline"),
                    **REQ,
                ),
                _F("--actual-kwh", kw="actual_wh", conv=_cf.energy("actual"), **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _PROG_FILTER,
            _F("--status", choices=dra_events.EVENT_STATUSES),
        ),
        get_one=dra_events.get_event,
        list_fn=dra_events.list_events,
        status=(dra_events.set_event_status, dra_events.EVENT_STATUSES, (_ON,)),
    )
    _cf.register_group(
        sub,
        "drasettle",
        "aggregator settlement",
        "dra_settlement",
        ["code", "program", "period_start", "period_end", "status", "net_cents"],
        add=(
            dra_settlements.add_settlement,
            (
                _F("code"),
                _PROG_REQ,
                _F("--period-start", **REQ),
                _F("--period-end", **REQ),
                _F("--due-on", **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _PROG_FILTER,
            _F("--status", choices=dra_settlements.SETTLEMENT_STATUSES),
        ),
        get_one=dra_settlements.get_settlement,
        list_fn=dra_settlements.list_settlements,
        status=(
            dra_settlements.set_settlement_status,
            dra_settlements.SETTLEMENT_STATUSES,
            (_ON,),
        ),
    )
