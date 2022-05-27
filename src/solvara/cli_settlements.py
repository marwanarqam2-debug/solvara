"""Tariff and settlement commands."""

from __future__ import annotations

import argparse
from typing import Any

from solvara import reconciliation, settlements
from solvara.cli_common import (
    CODE_ARG,
    FROM_ARG,
    SITE_ARG,
    TO_ARG,
    all_keys,
    arg,
    command_group,
    list_handler,
    message_handler,
    show_handler,
)
from solvara.render import Payload, kv, table
from solvara.store import Store
from solvara.units import parse_price_cents_per_kwh
from solvara.validate import require_actor

_SETTLEMENT_KEYS = [
    ("code", "code"),
    ("site", "site"),
    ("period_start", "from"),
    ("period_end", "to"),
    ("export_wh", "export Wh"),
    ("import_wh", "import Wh"),
    ("net_usd", "net USD"),
    ("partial", "partial"),
    ("status", "status"),
    ("created_by", "created by"),
    ("finalized_by", "finalized by"),
]


def _tariff_add(args: argparse.Namespace, store: Store) -> tuple[Payload, list[str], int]:
    tariff = settlements.add_tariff(
        store,
        require_actor(args.actor),
        code=args.code,
        site_code=args.site,
        kind=args.kind,
        price_micro_cents_per_kwh=parse_price_cents_per_kwh(args.price_usd_per_kwh, "price"),
        valid_from=args.valid_from,
        valid_to=args.valid_to,
    )
    return {"tariff": tariff}, kv(tariff, all_keys(tariff)), 0


def _settlement_create(args: argparse.Namespace, store: Store) -> tuple[Payload, list[str], int]:
    item = settlements.create_settlement(
        store,
        require_actor(args.actor),
        code=args.code,
        site_code=args.site,
        period_start=args.from_at,
        period_end=args.to_at,
    )
    lines = kv(item, _SETTLEMENT_KEYS)
    lines += table(
        list(item["lines"]),
        [
            ("tariff_code", "tariff"),
            ("kind", "kind"),
            ("energy_wh", "Wh"),
            ("amount_cents", "cents"),
        ],
    )
    return {"settlement": item}, lines, 1 if item["partial"] else 0


_settlement_show = show_handler("settlement", _SETTLEMENT_KEYS, settlements.get_settlement)


def _settlement_reconcile(args: argparse.Namespace, store: Store) -> tuple[Payload, list[str], int]:
    report = reconciliation.reconcile_settlement(store, args.code)
    lines = kv(report, [(k, k) for k in report if k not in ("discrepancies", "billing_periods")])
    lines += [
        f"discrepancy {d['check']}: stored {d['stored']} computed {d['computed']}"
        for d in report["discrepancies"]
    ]
    lines += [
        f"billing {link['billing_period']} {link['status']}"
        f" contained={link['contained']} included={link['included']}"
        for link in report["billing_periods"]
    ]
    return {"reconciliation": report}, lines, 0 if report["reconciled"] else 1


_tariff_list = list_handler(
    "tariffs",
    [
        ("code", "code"),
        ("site", "site"),
        ("kind", "kind"),
        ("price_micro_cents_per_kwh", "micro-cents/kWh"),
        ("valid_from", "from"),
        ("valid_to", "to"),
    ],
    lambda a, s: settlements.list_tariffs(s, site_code=a.site),
)
_settlement_list = list_handler(
    "settlements",
    [
        ("code", "code"),
        ("site", "site"),
        ("period_start", "from"),
        ("period_end", "to"),
        ("net_usd", "net USD"),
        ("status", "status"),
        ("partial", "partial"),
    ],
    lambda a, s: settlements.list_settlements(s, site_code=a.site),
)
_settlement_finalize = message_handler(
    "settlement",
    lambda a, s, actor: settlements.finalize_settlement(
        s, actor, a.code, accept_partial=a.accept_partial
    ),
    lambda item: f"{item['code']} finalized net {item['net_usd']} USD",
)
_settlement_void = message_handler(
    "settlement",
    lambda a, s, actor: settlements.void_settlement(s, actor, a.code, reason=a.reason),
    lambda item: f"{item['code']} voided",
)


def register(sub: Any) -> None:
    command_group(
        sub,
        "tariff",
        "energy tariffs",
        (
            (
                "add",
                "add a tariff",
                _tariff_add,
                (
                    CODE_ARG,
                    SITE_ARG,
                    arg("--kind", required=True, choices=settlements.TARIFF_KINDS),
                    arg("--price-usd-per-kwh", required=True),
                    arg("--valid-from", required=True),
                    arg("--valid-to"),
                ),
            ),
            ("list", "list tariffs", _tariff_list, (arg("--site"),)),
        ),
    )
    command_group(
        sub,
        "settlement",
        "energy settlements",
        (
            (
                "create",
                "create a draft settlement",
                _settlement_create,
                (
                    CODE_ARG,
                    SITE_ARG,
                    FROM_ARG,
                    TO_ARG,
                ),
            ),
            ("list", "list settlements", _settlement_list, (arg("--site"),)),
            ("show", "show one settlement", _settlement_show, (CODE_ARG,)),
            (
                "finalize",
                "finalize a draft settlement",
                _settlement_finalize,
                (
                    CODE_ARG,
                    arg("--accept-partial", action="store_true"),
                ),
            ),
            ("reconcile", "reconcile lines and billing", _settlement_reconcile, (CODE_ARG,)),
            (
                "void",
                "void a settlement",
                _settlement_void,
                (
                    CODE_ARG,
                    arg("--reason", required=True),
                ),
            ),
        ),
    )
