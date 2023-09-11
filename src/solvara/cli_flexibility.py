"""CLI for demand flexibility and aggregation."""

from __future__ import annotations

from solvara import (
    cli_fields as _cf,
)
from solvara import (
    flex_baseline,
    flex_contracts,
    flex_dispatch,
    flex_events,
    flex_loads,
    flex_measurements,
    flex_reports,
    flex_settlements,
    flexibility,
)
from solvara.cli_common import Columns, SubParsers, command_group
from solvara.render import Payload, table

_E, _L, _R, _F = _cf.entity_command, _cf.list_command, _cf.read_command, _cf.field
REQ = _cf.REQ
opt, opt_money = _cf.opt, _cf.opt_money
or_empty, percent, power, price = _cf.or_empty, _cf.percent, _cf.power, _cf.price
lines_report_command = _cf.lines_report_command

_PORTFOLIO: Columns = [
    "code",
    "site",
    "name",
    "aggregator_name",
    "baseline_method",
    "status",
    ("active_capacity_kw", "active kw"),
    "committed_w",
    "open_event_count",
]
_LOAD: Columns = [
    "code",
    "portfolio",
    "load_name",
    "load_kind",
    "direction",
    ("enrolled_kw", "enrolled kw"),
    ("baseline_kw", "baseline kw"),
    "status",
    "usable_sample_count",
]
_CONTRACT: Columns = [
    "code",
    "portfolio",
    "counterparty",
    "market",
    "starts_on",
    "ends_on",
    ("committed_kw", "committed kw"),
    "status",
    "open_event_count",
]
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
_NOTE = _F("--note", conv=or_empty)
_CODE = _F("code")
_ON = _F("--on")
_AT = _F("--at")
_SITE_FILTER = _F("--site", kw="site_code")
_PORTFOLIO_REQ = _F("--portfolio", kw="portfolio_code", **REQ)
_PORTFOLIO_FILTER = _F("--portfolio", kw="portfolio_code")
_EVENT_FILTER = _F("--event", kw="event_code")
_LOAD_FILTER = _F("--load", kw="load_code")
_FROM_TO = (
    _F("--from", dest="from_on", kw="from_on"),
    _F("--to", dest="to_on", kw="to_on"),
)


def _portfolio_lines(report: Payload) -> list[str]:
    lines = [
        f"{report['code']}: {report['active_capacity_kw']} kW active,"
        f" {report['event_count']} events"
        f" ({report['settled_event_count']} settled),"
        f" performance {report['performance_bp']} bp,"
        f" net {report['net_usd']} USD,"
        f" penalties {report['penalty_usd']} USD"
    ]
    lines += table(list(report["active_by_kind"]), ["load_kind", "load_count", "active_kw"])
    return lines


def _summary_lines(report: Payload) -> list[str]:
    lines = [
        f"{report['portfolio_count']} portfolios,"
        f" {report['event_count']} events,"
        f" performance {report['performance_bp']} bp,"
        f" net {report['net_usd']} USD,"
        f" {report['underperforming_count']} underperforming settlements"
    ]
    lines += table(
        list(report["portfolios"]),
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
    )
    return lines


def _portfolio_group(sub: SubParsers) -> None:
    unit = ("flex_portfolio", _PORTFOLIO)
    command_group(
        sub,
        "flexportfolio",
        "flexible load portfolios",
        (
            _E(
                "add",
                "create a flexible load portfolio at a site",
                *unit,
                flexibility.add_portfolio,
                (
                    _CODE,
                    _F("--site", kw="site_code", **REQ),
                    _F("--name", **REQ),
                    _F("--aggregator", kw="aggregator_name", **REQ),
                    _F("--region", conv=or_empty),
                    _F(
                        "--baseline-method",
                        choices=flexibility.BASELINE_METHODS,
                        default="x_of_y",
                    ),
                    _F("--baseline-days", type=int, default=10),
                    _F("--baseline-x-days", type=int),
                    _F(
                        "--adjustment-cap-percent",
                        kw="adjustment_cap_bp",
                        conv=percent("adjustment_cap"),
                        default="20",
                    ),
                    _F("--min-notice-minutes", type=int, default=60),
                    _F("--max-event-minutes", type=int, default=240),
                    _NOTE,
                ),
            ),
            _L(
                "list",
                "list flex portfolios with capacity rollups",
                "flex_portfolios",
                _PORTFOLIO,
                flexibility.list_portfolios,
                (
                    _SITE_FILTER,
                    _F("--status", choices=flexibility.PORTFOLIO_STATUSES),
                    _F("--baseline-method", choices=flexibility.BASELINE_METHODS),
                    _F("--aggregator", kw="aggregator_name"),
                ),
            ),
            _R("show", "show one flex portfolio", *unit, flexibility.get_portfolio, (_CODE,)),
            _cf.status_leaf(
                "status",
                "draft/active/suspended/retired",
                "flex_portfolio",
                flexibility.set_portfolio_status,
                flexibility.PORTFOLIO_STATUSES,
            ),
            lines_report_command(
                "report",
                "capacity, performance and settlement report; exit 1 if underperforming",
                "flex_portfolio_report",
                flex_reports.portfolio_report,
                (_CODE, *_FROM_TO),
                _portfolio_lines,
                negative="underperforming",
            ),
        ),
    )


def _load_group(sub: SubParsers) -> None:
    unit = ("flex_load", _LOAD)
    command_group(
        sub,
        "flexload",
        "enrolled flexible loads",
        (
            _E(
                "add",
                "enrol a flexible load in a portfolio",
                *unit,
                flex_loads.add_load,
                (
                    _CODE,
                    _PORTFOLIO_REQ,
                    _F("--load-name", **REQ),
                    _F("--customer-ref", conv=or_empty),
                    _F("--load-kind", choices=flex_loads.LOAD_KINDS, **REQ),
                    _F("--direction", choices=flexibility.DIRECTIONS, **REQ),
                    _F("--enrolled-kw", kw="enrolled_w", conv=power("enrolled_kw"), **REQ),
                    _F("--baseline-kw", kw="baseline_w", conv=power("baseline_kw"), **REQ),
                    _F("--ramp-minutes", type=int, default=15),
                    _F("--max-duration-minutes", type=int, default=240),
                    _F("--recovery-minutes", type=int, default=60),
                    _F("--window-start-minute", type=int, default=0),
                    _F("--window-end-minute", type=int, default=1440),
                    _F("--enrolled-on", **REQ),
                    _NOTE,
                ),
            ),
            _L(
                "list",
                "list flexible loads",
                "flex_loads",
                _LOAD,
                flex_loads.list_loads,
                (
                    _PORTFOLIO_FILTER,
                    _SITE_FILTER,
                    _F("--status", choices=flex_loads.LOAD_STATUSES),
                    _F("--direction", choices=flexibility.DIRECTIONS),
                    _F("--load-kind", choices=flex_loads.LOAD_KINDS),
                ),
            ),
            _R("show", "show one flexible load", *unit, flex_loads.get_load, (_CODE,)),
            _cf.status_leaf(
                "status",
                "enrolled/active/suspended/withdrawn",
                "flex_load",
                flex_loads.set_load_status,
                flex_loads.LOAD_STATUSES,
            ),
        ),
    )


def _contract_group(sub: SubParsers) -> None:
    unit = ("flex_contract", _CONTRACT)
    command_group(
        sub,
        "flexcontract",
        "aggregator contracts",
        (
            _E(
                "add",
                "draft an aggregator contract for a portfolio",
                *unit,
                flex_contracts.add_contract,
                (
                    _CODE,
                    _PORTFOLIO_REQ,
                    _F("--counterparty", **REQ),
                    _F("--market", choices=flex_contracts.MARKETS, **REQ),
                    _F("--starts-on", **REQ),
                    _F("--ends-on", **REQ),
                    _F("--committed-kw", kw="committed_w", conv=power("committed_kw"), **REQ),
                    _F(
                        "--availability-usd-per-kw-hour",
                        kw="availability_micro_cents_per_kw_hour",
                        conv=price("availability_price"),
                        **REQ,
                    ),
                    _F(
                        "--utilisation-usd-per-kwh",
                        kw="utilisation_micro_cents_per_kwh",
                        conv=price("utilisation_price"),
                        **REQ,
                    ),
                    _F(
                        "--penalty-percent",
                        kw="penalty_bp",
                        conv=percent("penalty"),
                        default="50",
                    ),
                    _F(
                        "--threshold-percent",
                        kw="threshold_bp",
                        conv=percent("threshold"),
                        default="80",
                    ),
                    _F(
                        "--penalty-cap-usd",
                        kw="penalty_cap_cents",
                        conv=opt_money("penalty_cap"),
                    ),
                    _NOTE,
                ),
            ),
            _L(
                "list",
                "list aggregator contracts",
                "flex_contracts",
                _CONTRACT,
                flex_contracts.list_contracts,
                (
                    _PORTFOLIO_FILTER,
                    _SITE_FILTER,
                    _F("--status", choices=flex_contracts.CONTRACT_STATUSES),
                    _F("--market", choices=flex_contracts.MARKETS),
                    _F("--counterparty"),
                ),
            ),
            _R(
                "show", "show one aggregator contract", *unit, flex_contracts.get_contract, (_CODE,)
            ),
            _cf.status_leaf(
                "status",
                "draft/active (second person)/suspended/expired/terminated",
                "flex_contract",
                flex_contracts.set_contract_status,
                flex_contracts.CONTRACT_STATUSES,
                (_ON,),
            ),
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
                    _CODE,
                    _F("--contract", kw="contract_code", **REQ),
                    _F("--direction", choices=flexibility.DIRECTIONS, **REQ),
                    _F("--starts-at", **REQ),
                    _F("--ends-at", **REQ),
                    _F("--target-kw", kw="target_w", conv=power("target_kw"), **REQ),
                    _NOTE,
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
                    _SITE_FILTER,
                    _F("--status", choices=flex_events.EVENT_STATUSES),
                    _F("--direction", choices=flexibility.DIRECTIONS),
                ),
            ),
            _R("show", "show one flexibility event", *unit, flex_events.get_event, (_CODE,)),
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
            _R("show", "show one dispatch", *unit, flex_dispatch.get_dispatch, (_CODE,)),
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
                    _CODE,
                    _F("--load", kw="load_code", **REQ),
                    _F("--sample-on", **REQ),
                    _F("--avg-kw", kw="avg_w", conv=power("avg_kw"), **REQ),
                    _F("--excluded", action="store_true"),
                    _F("--exclusion-reason", conv=or_empty),
                    _NOTE,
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
            _R("show", "show one baseline sample", *unit, flex_baseline.get_sample, (_CODE,)),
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
                (_CODE,),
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
                    _CODE,
                    _F("--event", kw="event_code", **REQ),
                    _F("--load", kw="load_code", **REQ),
                    _F("--actual-kw", kw="actual_w", conv=power("actual_kw"), **REQ),
                    _F("--before-kw", kw="before_w", conv=opt(power("before_kw"), None)),
                    _F("--after-kw", kw="after_w", conv=opt(power("after_kw"), None)),
                    _NOTE,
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
            _R("show", "show one measurement", *unit, flex_measurements.get_measurement, (_CODE,)),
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
                (_CODE, _F("--event", kw="event_code", **REQ), _NOTE),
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
            _R("show", "show one settlement", *unit, flex_settlements.get_settlement, (_CODE,)),
            _cf.status_leaf(
                "status",
                "confirmed (second person)/paid/void",
                "flex_settlement",
                flex_settlements.set_settlement_status,
                flex_settlements.SETTLEMENT_STATUSES,
                (_ON, _F("--reason", conv=or_empty)),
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
                (_SITE_FILTER, *_FROM_TO),
                _summary_lines,
                negative="underperforming",
            ),
        ),
    )


def register(sub: SubParsers) -> None:
    _portfolio_group(sub)
    _load_group(sub)
    _contract_group(sub)
    _event_group(sub)
    _dispatch_group(sub)
    _sample_group(sub)
    _baseline_group(sub)
    _measure_group(sub)
    _settle_group(sub)
    _report_group(sub)
