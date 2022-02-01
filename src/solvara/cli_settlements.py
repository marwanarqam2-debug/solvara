"""Tariff, curtailment and settlement commands."""

from __future__ import annotations

import argparse
from typing import Any

from solvara import settlements
from solvara.cli_common import listing, showing
from solvara.render import Payload, kv, table
from solvara.store import Store
from solvara.units import parse_money_cents, parse_power_w, parse_price_cents_per_kwh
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
    return {"tariff": tariff}, kv(tariff, list(tariff.keys()) and [(k, k) for k in tariff]), 0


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


def _settlement_show(args: argparse.Namespace, store: Store) -> tuple[Payload, list[str], int]:
    return showing("settlement", settlements.get_settlement(store, args.code), _SETTLEMENT_KEYS)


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
    tariff = sub.add_parser("tariff", help="energy tariffs")
    actions = tariff.add_subparsers(dest="tariff_action", required=True)
    add = actions.add_parser("add", help="add a tariff")
    add.add_argument("code")
    add.add_argument("--site", required=True)
    add.add_argument("--kind", required=True, choices=settlements.TARIFF_KINDS)
    add.add_argument("--price-usd-per-kwh", required=True)
    add.add_argument("--valid-from", required=True)
    add.add_argument("--valid-to")
    add.set_defaults(handler=_tariff_add)
    listing_parser = actions.add_parser("list", help="list tariffs")
    listing_parser.add_argument("--site")
    listing_parser.set_defaults(handler=_tariff_list)

    curtailment = sub.add_parser("curtailment", help="grid curtailment windows")
    cactions = curtailment.add_subparsers(dest="curtailment_action", required=True)
    cadd = cactions.add_parser("add", help="add a curtailment window")
    cadd.add_argument("code")
    cadd.add_argument("--site", required=True)
    cadd.add_argument("--starts-at", required=True)
    cadd.add_argument("--ends-at", required=True)
    cadd.add_argument("--limit-kw", required=True)
    cadd.add_argument("--reason")
    cadd.set_defaults(handler=_curtailment_add)
    clist = cactions.add_parser("list", help="list curtailments")
    clist.add_argument("--site")
    clist.set_defaults(handler=_curtailment_list)
    ccancel = cactions.add_parser("cancel", help="cancel a curtailment")
    ccancel.add_argument("code")
    ccancel.set_defaults(handler=_curtailment_cancel)
    cestimate = cactions.add_parser("estimate", help="upper-bound curtailed energy")
    cestimate.add_argument("code")
    cestimate.set_defaults(handler=_curtailment_estimate)

    limit = sub.add_parser("limit", help="effective grid limit at an instant")
    limit.add_argument("--site", required=True)
    limit.add_argument("--at", required=True)
    limit.set_defaults(handler=_limit)

    settlement = sub.add_parser("settlement", help="energy settlements")
    sactions = settlement.add_subparsers(dest="settlement_action", required=True)
    screate = sactions.add_parser("create", help="create a draft settlement")
    screate.add_argument("code")
    screate.add_argument("--site", required=True)
    screate.add_argument("--from", dest="from_at", required=True)
    screate.add_argument("--to", dest="to_at", required=True)
    screate.set_defaults(handler=_settlement_create)
    slist = sactions.add_parser("list", help="list settlements")
    slist.add_argument("--site")
    slist.set_defaults(handler=_settlement_list)
    sshow = sactions.add_parser("show", help="show one settlement")
    sshow.add_argument("code")
    sshow.set_defaults(handler=_settlement_show)
    sfinal = sactions.add_parser("finalize", help="finalize a draft settlement")
    sfinal.add_argument("code")
    sfinal.add_argument("--accept-partial", action="store_true")
    sfinal.set_defaults(handler=_settlement_finalize)
    svoid = sactions.add_parser("void", help="void a settlement")
    svoid.add_argument("code")
    svoid.add_argument("--reason", required=True)
    svoid.set_defaults(handler=_settlement_void)


# Referenced so the money parser stays part of the settlement surface for
# future fixed-charge lines; validated in units tests.
_ = parse_money_cents
