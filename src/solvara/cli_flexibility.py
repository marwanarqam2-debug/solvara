"""CLI for demand flexibility and aggregation.

Portfolios, enrolled loads and aggregator contracts live here;
events, dispatch, baselines, measurements, settlement and the
summary report live in cli_flexibility_ops, registered below.
"""

from __future__ import annotations

from solvara import cli_fields as _cf
from solvara import flex_contracts, flex_loads, flex_reports, flexibility
from solvara.cli_common import Columns, SubParsers, command_group
from solvara.render import Payload

_E, _L, _R, _F = _cf.entity_command, _cf.list_command, _cf.read_command, _cf.field
REQ = _cf.REQ
opt_money, or_empty = _cf.opt_money, _cf.or_empty
percent, power, price = _cf.percent, _cf.power, _cf.price
lines_report_command = _cf.lines_report_command
headline_lines = _cf.headline_lines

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
_NOTE = _cf.NOTE_FIELD
_CODE = _cf.CODE_FIELD
_ON = _F("--on")
_SITE_FILTER = _F("--site", kw="site_code")
_PORTFOLIO_REQ = _F("--portfolio", kw="portfolio_code", **REQ)
_PORTFOLIO_FILTER = _F("--portfolio", kw="portfolio_code")
_FROM_TO = _cf.FROM_TO_FIELDS


def _portfolio_lines(report: Payload) -> list[str]:
    return headline_lines(
        f"{report['code']}: {report['active_capacity_kw']} kW active,"
        f" {report['event_count']} events"
        f" ({report['settled_event_count']} settled),"
        f" performance {report['performance_bp']} bp,"
        f" net {report['net_usd']} USD,"
        f" penalties {report['penalty_usd']} USD",
        (list(report["active_by_kind"]), ["load_kind", "load_count", "active_kw"]),
    )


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


def register(sub: SubParsers) -> None:
    from solvara import cli_flexibility_ops

    _portfolio_group(sub)
    _load_group(sub)
    _contract_group(sub)
    cli_flexibility_ops.register(sub)
