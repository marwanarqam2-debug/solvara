"""Contract and billing commands."""

from __future__ import annotations

import argparse
from typing import Any

from solvara import billing, contracts
from solvara.cli_common import (
    CODE_ARG,
    NOTE_ARG,
    SITE_ARG,
    arg,
    command_group,
    entity_handler,
    list_handler,
    showing,
    status_handler,
)
from solvara.render import Payload, table
from solvara.store import Store
from solvara.timeutil import parse_day
from solvara.units import parse_money_cents
from solvara.validate import require_actor

_CONTRACT_KEYS = [
    ("code", "code"),
    ("site", "site"),
    ("counterparty", "counterparty"),
    ("kind", "kind"),
    ("status", "status"),
    ("starts_on", "starts"),
    ("ends_on", "ends"),
    ("billing_cycle", "billing cycle"),
    ("payment_terms_days", "payment terms days"),
    ("fixed_fee_usd", "fixed fee USD"),
]
_PERIOD_KEYS = [
    ("code", "code"),
    ("contract", "contract"),
    ("period_start", "period start"),
    ("period_end", "period end"),
    ("due_on", "due"),
    ("status", "status"),
    ("amount_usd", "amount USD"),
    ("paid_cents", "paid cents"),
    ("partial", "partial"),
]
_PERIOD_COLUMNS = [
    ("code", "code"),
    ("contract", "contract"),
    ("period_start", "start"),
    ("period_end", "end"),
    ("due_on", "due"),
    ("status", "status"),
    ("amount_usd", "amount USD"),
]


def _add_contract(args: argparse.Namespace, store: Store, actor: str) -> Payload:
    return contracts.add_contract(
        store,
        actor,
        code=args.code,
        site_code=args.site,
        counterparty=args.counterparty,
        kind=args.kind,
        starts_on=args.starts_on,
        ends_on=args.ends_on,
        billing_cycle=args.billing_cycle,
        payment_terms_days=args.payment_terms_days,
        fixed_fee_cents=parse_money_cents(args.fixed_fee_usd, "fixed_fee_usd"),
        note=args.note or "",
    )


_contract_status = status_handler("contract", contracts.set_contract_status)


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


def _invoice(args: argparse.Namespace, store: Store, actor: str) -> Payload:
    return billing.invoice_period(store, actor, args.code, accept_partial=bool(args.accept_partial))


def _pay(args: argparse.Namespace, store: Store, actor: str) -> Payload:
    return billing.pay_period(
        store, actor, args.code, amount_cents=parse_money_cents(args.amount_usd, "amount_usd")
    )


def _void(args: argparse.Namespace, store: Store, actor: str) -> Payload:
    return billing.void_period(store, actor, args.code)


def _aging(args: argparse.Namespace, store: Store) -> tuple[Payload, list[str], int]:
    report = billing.aging_report(store, as_of=parse_day(args.as_of, "as_of"))
    lines = [
        f"receivables as of {report['as_of']}: {report['outstanding_cents']} cents"
        f" outstanding, {report['overdue_cents']} overdue"
    ]
    lines += table(
        list(report["buckets"]),
        [("bucket", "bucket"), ("periods", "periods"), ("outstanding_cents", "cents")],
    )
    lines += table(
        list(report["by_counterparty"]),
        [
            ("counterparty", "counterparty"),
            ("outstanding_cents", "cents"),
            ("max_days_overdue", "max days overdue"),
        ],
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
    command_group(
        sub,
        "contract",
        "counterparty contracts",
        (
            (
                "add",
                "add a draft contract",
                entity_handler("contract", _CONTRACT_KEYS, _add_contract),
                (
                    CODE_ARG,
                    SITE_ARG,
                    arg("--counterparty", required=True),
                    arg("--kind", required=True, choices=contracts.CONTRACT_KINDS),
                    arg("--starts-on", required=True),
                    arg("--ends-on", required=True),
                    arg("--billing-cycle", default="monthly", choices=contracts.BILLING_CYCLES),
                    arg("--payment-terms-days", type=int, default=30),
                    arg("--fixed-fee-usd", default="0"),
                    NOTE_ARG,
                ),
            ),
            (
                "list",
                "list contracts",
                list_handler(
                    "contracts",
                    [(key, label) for key, label in _CONTRACT_KEYS if key != "note"],
                    lambda args, store: contracts.list_contracts(
                        store, site_code=args.site, status=args.status, kind=args.kind
                    ),
                ),
                (
                    arg("--site"),
                    arg("--status", choices=contracts.CONTRACT_STATUSES),
                    arg("--kind", choices=contracts.CONTRACT_KINDS),
                ),
            ),
            (
                "show",
                "show one contract",
                lambda args, store: showing(
                    "contract", contracts.get_contract(store, args.code), _CONTRACT_KEYS
                ),
                (CODE_ARG,),
            ),
            (
                "status",
                "move a contract through its lifecycle",
                _contract_status,
                (CODE_ARG, arg("status", choices=contracts.CONTRACT_STATUSES)),
            ),
        ),
    )
    command_group(
        sub,
        "billing",
        "billing periods, invoicing and payment",
        (
            (
                "generate",
                "generate missing billing periods for a contract",
                _generate,
                (arg("contract"), arg("--prefix")),
            ),
            (
                "list",
                "list billing periods",
                list_handler(
                    "billing_periods",
                    _PERIOD_COLUMNS,
                    lambda args, store: contracts.list_periods(
                        store, contract_code=args.contract, status=args.status
                    ),
                ),
                (
                    arg("--contract"),
                    arg("--status", choices=("open", "invoiced", "paid", "void")),
                ),
            ),
            (
                "show",
                "show one billing period",
                lambda args, store: showing(
                    "billing_period", contracts.get_period(store, args.code), _PERIOD_KEYS
                ),
                (CODE_ARG,),
            ),
            (
                "invoice",
                "invoice a period from fixed fee plus finalized settlements",
                entity_handler("billing_period", _PERIOD_KEYS, _invoice),
                (CODE_ARG, arg("--accept-partial", action="store_true")),
            ),
            (
                "pay",
                "record a payment against an invoiced period",
                entity_handler("billing_period", _PERIOD_KEYS, _pay),
                (CODE_ARG, arg("--amount-usd", required=True)),
            ),
            (
                "void",
                "void an open billing period",
                entity_handler("billing_period", _PERIOD_KEYS, _void),
                (CODE_ARG,),
            ),
            (
                "aging",
                "receivables aging by days overdue",
                _aging,
                (arg("--as-of", required=True),),
            ),
            (
                "overdue",
                "invoiced periods past due",
                _overdue,
                (arg("--as-of", required=True),),
            ),
        ),
    )
