"""Contract and billing commands."""

from __future__ import annotations

import argparse
from typing import Any

from solvara import billing, contracts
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
                    _F("code"),
                    _F("--site", kw="site_code", **cf.REQ),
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
                    _F("--note", conv=cf.or_empty),
                ),
            ),
            _L(
                "list",
                "list contracts",
                "contracts",
                [c for c in _CONTRACT_KEYS if c != "note"],
                contracts.list_contracts,
                (
                    _F("--site", kw="site_code"),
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
                (_F("code"),),
            ),
            cf.status_command(
                "status",
                "move a contract through its lifecycle",
                "contract",
                contracts.set_contract_status,
                (_F("code"), _F("status", choices=contracts.CONTRACT_STATUSES)),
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
                (_F("code"),),
            ),
            _E(
                "invoice",
                "invoice a period from fixed fee plus finalized settlements",
                "billing_period",
                _PERIOD_KEYS,
                billing.invoice_period,
                (_F("code"), _F("--accept-partial", action="store_true")),
            ),
            _E(
                "pay",
                "record a payment against an invoiced period",
                "billing_period",
                _PERIOD_KEYS,
                billing.pay_period,
                (
                    _F("code"),
                    _F("--amount-usd", kw="amount_cents", conv=cf.money("amount_usd"), **cf.REQ),
                ),
            ),
            _E(
                "void",
                "void an open billing period",
                "billing_period",
                _PERIOD_KEYS,
                billing.void_period,
                (_F("code"),),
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
