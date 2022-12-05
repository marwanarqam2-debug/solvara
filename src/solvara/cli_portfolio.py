"""Report-pack and portfolio rollup commands."""

from __future__ import annotations

import argparse
from typing import Any

from solvara import packs, portfolio
from solvara.cli_common import (
    AS_OF_ARG,
    CODE_ARG,
    FROM_ARG,
    TO_ARG,
    arg,
    command_group,
    entity_handler,
    list_handler,
    message_handler,
)
from solvara.render import Payload, table
from solvara.store import Store
from solvara.timeutil import parse_instant

_pack_add = entity_handler(
    "pack",
    [],
    lambda a, s, actor: packs.add_pack(
        s,
        actor,
        code=a.code,
        title=a.title,
        period_start=a.period_start,
        period_end=a.period_end,
        note=a.note or "",
    ),
)
_pack_list = list_handler(
    "packs",
    ["code", "title", "period_start", "period_end", "status", "line_count"],
    lambda a, s: packs.list_packs(s, status=a.status),
)


def _pack_show(args: argparse.Namespace, store: Store) -> tuple[Payload, list[str], int]:
    pack = packs.get_pack(store, args.code)
    lines = [
        f"{pack['code']} {pack['title']} {pack['period_start']}..{pack['period_end']}"
        f" {pack['status']}, {pack['line_count']} lines"
    ]
    lines += table(list(pack["lines"]), ["section", "metric", "value", "unit"])
    return {"pack": pack}, lines, 0


_pack_generate = message_handler(
    "pack",
    lambda a, s, actor: packs.generate_pack(s, actor, a.code),
    lambda item: f"{item['code']} generated with {item['line_count']} lines",
)
_pack_approve = message_handler(
    "pack",
    lambda a, s, actor: packs.approve_pack(s, actor, a.code),
    lambda item: f"{item['code']} approved by {item['approved_by']}",
)


def _pack_compare(args: argparse.Namespace, store: Store) -> tuple[Payload, list[str], int]:
    report = packs.compare_packs(store, base_code=args.base, other_code=args.other)
    lines = [
        f"{report['base']} -> {report['other']}: {report['changed_count']}"
        f" of {report['metric_count']} metrics changed,"
        f" {report['worsened_count']} worsened"
    ]
    lines += [
        f"{item['section']}.{item['metric']}: {item['base_value']} ->"
        f" {item['other_value']} ({item['delta']:+d} {item['unit']})"
        for item in report["deltas"]
        if item["delta"]
    ]
    return {"comparison": report}, lines, 1 if report["worsened_count"] else 0


def _audit_lines(report: Payload) -> list[str]:
    lines = [f"{report['total']} audit entries {report['from']}..{report['to']}"]
    for dimension in ("by_actor", "by_action", "by_entity"):
        lines += [f"{dimension[3:]} {item['name']}: {item['count']}" for item in report[dimension]]
    return lines


def _pack_audit(args: argparse.Namespace, store: Store) -> tuple[Payload, list[str], int]:
    report = packs.pack_audit(store, args.code)
    return {"audit": report}, _audit_lines(report), 0


def _rollup(args: argparse.Namespace, store: Store) -> tuple[Payload, list[str], int]:
    report = portfolio.rollup(store, as_of=args.as_of)
    fleet = report["fleet"]
    lines = [
        f"fleet: {fleet['operating_rated_w']}/{fleet['installed_rated_w']} W operating"
        f" ({fleet['operating_percent']}), {fleet['open_work_orders']} open work,"
        f" {fleet['open_faults']} faults, {fleet['open_alarms']} alarms,"
        f" overdue rent {fleet['overdue_rent_usd']} USD,"
        f" {fleet['orphan_count']} orphans, {fleet['competency_gap_count']} competency gaps"
    ]
    lines += [
        f"{site['site']} {site['status']}: {site['operating_rated_w']}/"
        f"{site['installed_rated_w']} W ({site['operating_percent']})"
        + (f" flags {', '.join(site['flags'])}" if site["flags"] else "")
        for site in report["sites"]
    ]
    return {"rollup": report}, lines, 1 if report["negative"] else 0


def _flags(args: argparse.Namespace, store: Store) -> tuple[Payload, list[str], int]:
    report = portfolio.rollup(store, as_of=args.as_of)
    flagged = [site for site in report["sites"] if site["flags"]]
    lines = [
        f"{site['site']}: {', '.join(site['flags'])}"
        f" (overdue {site['overdue_rent_usd']} USD, orphans {site['orphan_count']},"
        f" gaps {site['competency_gap_count']})"
        for site in flagged
    ] or ["no portfolio flags"]
    payload = {
        "as_of": report["as_of"],
        "flagged_site_count": len(flagged),
        "sites": flagged,
        "negative": bool(flagged),
    }
    return {"flags": payload}, lines, 1 if flagged else 0


def _portfolio_audit(args: argparse.Namespace, store: Store) -> tuple[Payload, list[str], int]:
    report = portfolio.audit_slice(
        store,
        start=parse_instant(args.from_at, "from"),
        end=parse_instant(args.to_at, "to"),
    )
    return {"audit": report}, _audit_lines(report), 0


def register(sub: Any) -> None:
    command_group(
        sub,
        "pack",
        "frozen portfolio report packs",
        (
            (
                "add",
                "draft a report pack for a period",
                _pack_add,
                (
                    CODE_ARG,
                    arg("--title", required=True),
                    arg("--period-start", required=True),
                    arg("--period-end", required=True),
                    arg("--note"),
                ),
            ),
            (
                "list",
                "list report packs",
                _pack_list,
                (arg("--status", choices=packs.PACK_STATUSES),),
            ),
            ("show", "show one pack with its frozen lines", _pack_show, (CODE_ARG,)),
            ("generate", "freeze live KPIs into the pack", _pack_generate, (CODE_ARG,)),
            ("approve", "approve a generated pack (second person)", _pack_approve, (CODE_ARG,)),
            (
                "compare",
                "delta between two pack snapshots",
                _pack_compare,
                (arg("base"), arg("other")),
            ),
            ("audit", "audit-trail counts over the pack period", _pack_audit, (CODE_ARG,)),
        ),
    )
    command_group(
        sub,
        "portfolio",
        "multi-site portfolio rollups",
        (
            ("rollup", "per-site and fleet portfolio rollup", _rollup, (AS_OF_ARG,)),
            ("flags", "sites carrying negative portfolio flags", _flags, (AS_OF_ARG,)),
            (
                "audit",
                "audit-trail counts by actor, action and entity",
                _portfolio_audit,
                (FROM_ARG, TO_ARG),
            ),
        ),
    )
