"""Tariff, curtailment and settlement commands."""

from __future__ import annotations

import argparse
from typing import Any

from solvara import reconciliation, settlements
from solvara.cli_common import (
    all_keys,
    arg,
    command_group,
    listing,
    show_handler,
    single_command,
)
from solvara.render import Payload, kv, table
from solvara.store import Store
from solvara.units import parse_power_w, parse_price_cents_per_kwh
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


def _tariff_list(args: argparse.Namespace, store: Store) -> tuple[Payload, list[str], int]:
    rows = settlements.list_tariffs(store, site_code=args.site)
    columns = [
        ("code", "code"),
        ("site", "site"),
        ("kind", "kind"),
        ("price_micro_cents_per_kwh", "micro-cents/kWh"),
        ("valid_from", "from"),
        ("valid_to", "to"),
    ]
    return listing("tariffs", rows, columns)


def _curtailment_add(args: argparse.Namespace, store: Store) -> tuple[Payload, list[str], int]:
    item = settlements.add_curtailment(
        store,
        require_actor(args.actor),
        code=args.code,
        site_code=args.site,
        starts_at=args.starts_at,
        ends_at=args.ends_at,
        limit_w=parse_power_w(args.limit_kw, "limit_kw"),
        reason=args.reason or "",
    )
    return {"curtailment": item}, kv(item, [(k, k) for k in item]), 0


def _curtailment_list(args: argparse.Namespace, store: Store) -> tuple[Payload, list[str], int]:
    rows = settlements.list_curtailments(store, site_code=args.site)
    columns = [
        ("code", "code"),
        ("site", "site"),
        ("starts_at", "starts"),
        ("ends_at", "ends"),
        ("limit_w", "limit W"),
        ("status", "status"),
    ]
    return listing("curtailments", rows, columns)


def _curtailment_cancel(args: argparse.Namespace, store: Store) -> tuple[Payload, list[str], int]:
    item = settlements.cancel_curtailment(store, require_actor(args.actor), args.code)
    return {"curtailment": item}, [f"{item['code']} cancelled"], 0


def _curtailment_estimate(args: argparse.Namespace, store: Store) -> tuple[Payload, list[str], int]:
    report = settlements.curtailment_estimate(store, args.code)
    lines = [
        f"{report['curtailment']} at {report['site']}: estimated curtailed"
        f" {report['estimated_curtailed_kwh']} kWh (upper bound)"
    ]
    return {"estimate": report}, lines, 0


def _limit(args: argparse.Namespace, store: Store) -> tuple[Payload, list[str], int]:
    report = settlements.effective_limit_w(store, args.site, args.at)
    lines = [
        f"{report['site']} at {report['at']}: effective limit"
        f" {report['effective_limit_w']} W (grid {report['grid_limit_w']} W,"
        f" curtailments {report['curtailments']})"
    ]
    return {"limit": report}, lines, 0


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


def _settlement_list(args: argparse.Namespace, store: Store) -> tuple[Payload, list[str], int]:
    rows = settlements.list_settlements(store, site_code=args.site)
    columns = [
        ("code", "code"),
        ("site", "site"),
        ("period_start", "from"),
        ("period_end", "to"),
        ("net_usd", "net USD"),
        ("status", "status"),
        ("partial", "partial"),
    ]
    return listing("settlements", rows, columns)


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


def _settlement_finalize(args: argparse.Namespace, store: Store) -> tuple[Payload, list[str], int]:
    item = settlements.finalize_settlement(
        store, require_actor(args.actor), args.code, accept_partial=args.accept_partial
    )
    return {"settlement": item}, [f"{item['code']} finalized net {item['net_usd']} USD"], 0


def _settlement_void(args: argparse.Namespace, store: Store) -> tuple[Payload, list[str], int]:
    item = settlements.void_settlement(
        store, require_actor(args.actor), args.code, reason=args.reason
    )
    return {"settlement": item}, [f"{item['code']} voided"], 0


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
                    arg("code"),
                    arg("--site", required=True),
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
        "curtailment",
        "grid curtailment windows",
        (
            (
                "add",
                "add a curtailment window",
                _curtailment_add,
                (
                    arg("code"),
                    arg("--site", required=True),
                    arg("--starts-at", required=True),
                    arg("--ends-at", required=True),
                    arg("--limit-kw", required=True),
                    arg("--reason"),
                ),
            ),
            ("list", "list curtailments", _curtailment_list, (arg("--site"),)),
            ("cancel", "cancel a curtailment", _curtailment_cancel, (arg("code"),)),
            ("estimate", "upper-bound curtailed energy", _curtailment_estimate, (arg("code"),)),
        ),
    )
    single_command(
        sub,
        "limit",
        "effective grid limit at an instant",
        _limit,
        (arg("--site", required=True), arg("--at", required=True)),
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
                    arg("code"),
                    arg("--site", required=True),
                    arg("--from", dest="from_at", required=True),
                    arg("--to", dest="to_at", required=True),
                ),
            ),
            ("list", "list settlements", _settlement_list, (arg("--site"),)),
            ("show", "show one settlement", _settlement_show, (arg("code"),)),
            (
                "finalize",
                "finalize a draft settlement",
                _settlement_finalize,
                (
                    arg("code"),
                    arg("--accept-partial", action="store_true"),
                ),
            ),
            ("reconcile", "reconcile lines and billing", _settlement_reconcile, (arg("code"),)),
            (
                "void",
                "void a settlement",
                _settlement_void,
                (
                    arg("code"),
                    arg("--reason", required=True),
                ),
            ),
        ),
    )
