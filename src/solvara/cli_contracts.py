"""Contract and billing commands."""

from __future__ import annotations

import argparse
from typing import Any

from solvara import billing, contract_horizon, contracts, sla_attainment
from solvara import cli_common as cc
from solvara import cli_fields as cf
from solvara.render import Payload, table
from solvara.store import Store
from solvara.timeutil import parse_day
from solvara.validate import require_actor

_CONTRACT_KEYS: cc.Columns = [
    "code",
    "site",
    "counterparty",
    "kind",
    "status",
    ("starts_on", "starts"),
    ("ends_on", "ends"),
    ("billing_cycle", "billing cycle"),
    ("payment_terms_days", "payment terms days"),
    ("fixed_fee_usd", "fixed fee USD"),
]
_PERIOD_KEYS: cc.Columns = [
    "code",
    "contract",
    ("period_start", "period start"),
    ("period_end", "period end"),
    ("due_on", "due"),
    "status",
    ("amount_usd", "amount USD"),
    ("paid_cents", "paid cents"),
    "partial",
]
_PERIOD_COLUMNS: cc.Columns = [
    "code",
    "contract",
    ("period_start", "start"),
    ("period_end", "end"),
    ("due_on", "due"),
    "status",
    ("amount_usd", "amount USD"),
]
_F, _E, _L, _R = cf.field, cf.entity_command, cf.list_command, cf.read_command


def _generate(args: argparse.Namespace, store: Store) -> tuple[Payload, list[str], int]:
    result = contracts.generate_periods(
        store, require_actor(str(args.actor)), args.contract, prefix=args.prefix
    )
    lines = [
        f"contract {result['contract']}: {result['created_count']} created,"
        f" {result['existing_count']} existing"
    ]
    lines += table(list(result["periods"]), _PERIOD_COLUMNS)
    return {"billing": result}, lines, 0


def _horizon(args: argparse.Namespace, store: Store) -> tuple[Payload, list[str], int]:
    report = contract_horizon.horizon_report(
        store,
        as_of=args.as_of,
        within_days=args.within_days,
        warn_days=args.warn_days,
        site_code=args.site,
        kind=args.kind,
    )
    rollup = report["rollup"]
    scope = report["site"] or "fleet"
    lines = [
        f"{scope} contract horizon as of {report['as_of']}: {rollup['total']} contracts"
        f" ({rollup['live']} live, {rollup['in_force']} in force),"
        f" {rollup['expired_active']} expired but active,"
        f" {rollup['expiring_within_days']} expiring within {report['within_days']}d"
        f" ({rollup['annualised_expiring_cents']} annualised cents),"
        f" {rollup['uncovered_within_warn']} uncovered within {report['warn_days']}d"
    ]
    lines += table(
        list(report["bands"]),
        [
            "band",
            "count",
            "active",
            "suspended",
            ("annualised_fixed_fee_cents", "annualised cents"),
            ("remaining_fixed_fee_cents", "remaining cents"),
            "unpriced",
            "uncovered",
        ],
    )
    lines += table(
        list(report["sites"]),
        [
            "site",
            "total",
            "live",
            ("expired_active", "expired"),
            ("expiring_within_days", "expiring"),
            ("uncovered_within_warn", "uncovered"),
            ("annualised_live_cents", "annualised cents"),
            ("nearest_expiry_days", "nearest d"),
            "compliant",
        ],
    )
    lines += table(
        list(report["counterparties"]),
        [
            "counterparty",
            "total",
            "live",
            ("expired_active", "expired"),
            ("expiring_within_days", "expiring"),
            ("uncovered_within_warn", "uncovered"),
            ("annualised_live_cents", "annualised cents"),
            ("nearest_expiry_days", "nearest d"),
        ],
    )
    lines += [
        f"expired active {row['code']} ({row['kind']}) at {row['site']}"
        f" with {row['counterparty']}: ended {row['ends_on']},"
        f" {row['days_overdue']}d overdue"
        for row in report["expired_active"]
    ]
    lines += [
        f"uncovered {row['code']} ({row['kind']}) at {row['site']}"
        f" with {row['counterparty']}: ends {row['ends_on']}"
        f" in {row['days_to_expiry']}d, no covering successor"
        for row in report["warn_uncovered"]
    ]
    lines += [
        f"expiring {row['code']} ({row['kind']}) at {row['site']}"
        f" with {row['counterparty']}: ends {row['ends_on']}"
        f" in {row['days_to_expiry']}d [{row['band']}]"
        for row in report["expiring"]
        if row["code"] not in {warn["code"] for warn in report["warn_uncovered"]}
    ]
    return {"contract_horizon": report}, lines, 0 if report["compliant"] else 1


def _sla(args: argparse.Namespace, store: Store) -> tuple[Payload, list[str], int]:
    report = sla_attainment.sla_report(
        store, from_on=args.from_on, to_on=args.to_on, site_code=args.site
    )
    response = report["response"]
    scope = report["site"] or "fleet"
    lines = [
        f"{scope} SLA attainment {report['from']}..{report['to']}:"
        f" {report['contracts_in_scope']} contracts"
        f" ({report['breached_contracts']} breached),"
        f" {report['guarantees_evaluated']} guarantees"
        f" ({report['breached_guarantees']} breached,"
        f" {report['unmeasurable_guarantees']} unmeasurable),"
        f" credit exposure {report['credit_exposure_cents']} cents,"
        f" ack {response['ack_on_time']}/{response['ack_evaluated']},"
        f" resolve {response['resolve_on_time']}/{response['resolve_evaluated']},"
        f" {report['breach_count']} breaches"
    ]
    lines += table(
        list(report["contracts"]),
        [
            "contract",
            "site",
            "kind",
            "status",
            ("overlap_days", "overlap d"),
            ("guarantee_count", "guarantees"),
            ("breached_guarantees", "breached"),
            ("worst_shortfall_bp", "worst shortfall bp"),
            ("credit_exposure_cents", "credit cents"),
            "compliant",
        ],
    )
    lines += table(
        list(report["sites"]),
        [
            "site",
            "contracts",
            ("breached_contracts", "breached contracts"),
            "guarantees",
            ("breached_guarantees", "breached guarantees"),
            ("credit_exposure_cents", "credit cents"),
            "compliant",
        ],
    )
    for breach in report["breaches"]:
        if breach["type"] == "availability":
            lines.append(
                f"availability breach {breach['guarantee']} at {breach['site']}"
                f" ({breach['contractor']}): measured {breach['measured_bp']} bp"
                f" vs {breach['guaranteed_bp']} bp guaranteed,"
                f" shortfall {breach['shortfall_bp']} bp,"
                f" credit {breach['credit_cents']} cents"
            )
        else:
            lines.append(
                f"{breach['type']} breach {breach['complaint']} at {breach['site']}"
                f" ({breach['severity']}): due {breach['due_on']},"
                f" actual {breach['actual_on'] or 'none in window'},"
                f" {breach['days_late']}d late"
            )
    return {"contract_sla": report}, lines, 0 if report["compliant"] else 1


def _aging(args: argparse.Namespace, store: Store) -> tuple[Payload, list[str], int]:
    report = billing.aging_report(store, as_of=parse_day(args.as_of, "as_of"))
    lines = [
        f"receivables as of {report['as_of']}: {report['outstanding_cents']} cents"
        f" outstanding, {report['overdue_cents']} overdue"
    ]
    lines += table(
        list(report["buckets"]),
        ["bucket", "periods", ("outstanding_cents", "cents")],
    )
    lines += table(
        list(report["by_counterparty"]),
        ["counterparty", ("outstanding_cents", "cents"), ("max_days_overdue", "max days overdue")],
    )
    return {"aging": report}, lines, 1 if report["overdue_cents"] else 0


def _overdue(args: argparse.Namespace, store: Store) -> tuple[Payload, list[str], int]:
    report = billing.overdue_periods(store, as_of=parse_day(args.as_of, "as_of"))
    lines = [
        f"overdue as of {report['as_of']}: {report['count']} periods,"
        f" {report['outstanding_cents']} cents outstanding"
    ]
    lines += table(
        list(report["periods"]),
        [*_PERIOD_COLUMNS, ("days_overdue", "days overdue"), ("outstanding_cents", "outstanding")],
    )
    return {"overdue": report}, lines, 1 if report["count"] else 0


def register(sub: Any) -> None:
    cc.command_group(
        sub,
        "contract",
        "counterparty contracts",
        (
            _E(
                "add",
                "add a draft contract",
                "contract",
                _CONTRACT_KEYS,
                contracts.add_contract,
                (
                    cf.CODE_FIELD,
                    cf.SITE_FIELD,
                    _F("--counterparty", **cf.REQ),
                    _F("--kind", choices=contracts.CONTRACT_KINDS, **cf.REQ),
                    _F("--starts-on", **cf.REQ),
                    _F("--ends-on", **cf.REQ),
                    _F("--billing-cycle", default="monthly", choices=contracts.BILLING_CYCLES),
                    _F("--payment-terms-days", type=int, default=30),
                    _F(
                        "--fixed-fee-usd",
                        kw="fixed_fee_cents",
                        conv=cf.money("fixed_fee_usd"),
                        default="0",
                    ),
                    cf.NOTE_FIELD,
                ),
            ),
            _L(
                "list",
                "list contracts",
                "contracts",
                [c for c in _CONTRACT_KEYS if c != "note"],
                contracts.list_contracts,
                (
                    cf.SITE_FILTER_FIELD,
                    _F("--status", choices=contracts.CONTRACT_STATUSES),
                    _F("--kind", choices=contracts.CONTRACT_KINDS),
                ),
            ),
            _R(
                "show",
                "show one contract",
                "contract",
                _CONTRACT_KEYS,
                contracts.get_contract,
                (cf.CODE_FIELD,),
            ),
            cf.status_command(
                "status",
                "move a contract through its lifecycle",
                "contract",
                contracts.set_contract_status,
                (cf.CODE_FIELD, _F("status", choices=contracts.CONTRACT_STATUSES)),
            ),
            (
                "horizon",
                "contract expiry horizon by band/site/counterparty"
                " (exit 1 on expired-active or uncovered within --warn-days)",
                _horizon,
                (
                    cc.arg("--as-of", required=True, help="as-of DATE"),
                    cc.arg(
                        "--within-days",
                        type=int,
                        default=contract_horizon.DEFAULT_WITHIN_DAYS,
                        help="expiring list horizon in days (default 365)",
                    ),
                    cc.arg(
                        "--warn-days",
                        type=int,
                        default=contract_horizon.DEFAULT_WARN_DAYS,
                        help="uncovered-expiry alert window in days (default 90)",
                    ),
                    cc.arg("--site"),
                    cc.arg("--kind", choices=contracts.CONTRACT_KINDS),
                ),
            ),
            (
                "sla",
                "SLA attainment vs availability guarantees and complaint"
                " response deadlines (exit 1 on any breach)",
                _sla,
                (
                    cc.arg("--from", dest="from_on", required=True, help="window start DATE"),
                    cc.arg("--to", dest="to_on", required=True, help="window end DATE (exclusive)"),
                    cc.arg("--site"),
                ),
            ),
        ),
    )
    cc.command_group(
        sub,
        "billing",
        "billing periods, invoicing and payment",
        (
            (
                "generate",
                "generate missing billing periods for a contract",
                _generate,
                (cc.arg("contract"), cc.arg("--prefix")),
            ),
            _L(
                "list",
                "list billing periods",
                "billing_periods",
                _PERIOD_COLUMNS,
                contracts.list_periods,
                (
                    _F("--contract", kw="contract_code"),
                    _F("--status", choices=("open", "invoiced", "paid", "void")),
                ),
            ),
            _R(
                "show",
                "show one billing period",
                "billing_period",
                _PERIOD_KEYS,
                contracts.get_period,
                (cf.CODE_FIELD,),
            ),
            _E(
                "invoice",
                "invoice a period from fixed fee plus finalized settlements",
                "billing_period",
                _PERIOD_KEYS,
                billing.invoice_period,
                (cf.CODE_FIELD, _F("--accept-partial", action="store_true")),
            ),
            _E(
                "pay",
                "record a payment against an invoiced period",
                "billing_period",
                _PERIOD_KEYS,
                billing.pay_period,
                (
                    cf.CODE_FIELD,
                    _F("--amount-usd", kw="amount_cents", conv=cf.money("amount_usd"), **cf.REQ),
                ),
            ),
            _E(
                "void",
                "void an open billing period",
                "billing_period",
                _PERIOD_KEYS,
                billing.void_period,
                (cf.CODE_FIELD,),
            ),
            (
                "aging",
                "receivables aging by days overdue",
                _aging,
                (cc.arg("--as-of", required=True),),
            ),
            ("overdue", "invoiced periods past due", _overdue, (cc.arg("--as-of", required=True),)),
        ),
    )
