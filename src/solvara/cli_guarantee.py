"""CLI for availability guarantees and liquidated damages."""

from __future__ import annotations

import argparse
from typing import cast

from solvara import cli_common as cc
from solvara import guarantee_measurement, guarantee_reports, guarantees
from solvara.render import Payload, table
from solvara.store import Store
from solvara.units import parse_money_cents, parse_optional_money_cents, parse_percent_bp

_GUARANTEE: cc.Columns = [
    "code",
    "site",
    "contractor",
    "period_start",
    "period_end",
    "period_days",
    "guaranteed_percent",
    "ld_rate_usd_per_bp",
    "ld_cap_usd",
    "status",
    "measured_percent",
    "shortfall_bp",
    "ld_usd",
    "ld_capped",
    "met",
    "created_by",
    "measured_by",
    "settled_by",
    "phase",
    "elapsed_days",
    "remaining_days",
]
_E, _L, _A, _C = cc.entity_handler, cc.list_handler, cc.arg, cc.CODE_ARG


def _measure(args: argparse.Namespace, store: Store) -> tuple[Payload, list[str], int]:
    from solvara.validate import require_actor

    result = guarantee_measurement.measure_guarantee(
        store, require_actor(str(args.actor)), args.code, as_of=args.as_of
    )
    measurement = cast("Payload", result["measurement"])
    lines = [
        f"guarantee {result['code']}: measured {result['measured_percent']}"
        f" against {result['guaranteed_percent']} guaranteed over"
        f" {measurement['period_days']} days on {measurement['total_rated_w']} W;"
        f" shortfall {result['shortfall_bp']} bp, LD {result['ld_usd']} USD"
        + (" (capped)" if result["ld_capped"] else "")
    ]
    lines += table(
        cast("list[Payload]", measurement["assets"]),
        ["asset", "kind", "rated_w", "outage_seconds", "planned_outage_seconds", "availability_bp"],
    )
    return {"guarantee": result}, lines, 0


def _report(args: argparse.Namespace, store: Store) -> tuple[Payload, list[str], int]:
    report = guarantee_reports.guarantee_report(
        store, as_of=args.as_of, site_code=args.site, contractor_code=args.contractor
    )
    lines = [
        f"guarantees as of {report['as_of']}: {report['active_count']} active,"
        f" {report['at_risk_count']} at risk,"
        f" LD exposure {report['total_ld_exposure_cents']} cents,"
        f" settled LD {report['settled_ld_cents']} cents"
    ]
    lines += table(
        cast("list[Payload]", report["guarantees"]),
        [
            "code",
            "site",
            "contractor",
            "guaranteed_percent",
            "measured_to_date_percent",
            "shortfall_to_date_bp",
            "ld_exposure_usd",
            "at_risk",
        ],
    )
    return {"report": report}, lines, 1 if report["at_risk_count"] else 0


def register(sub: cc.SubParsers) -> None:
    cc.command_group(
        sub,
        "guarantee",
        "availability guarantees and liquidated damages",
        (
            (
                "add",
                "draft an availability guarantee for a contractor",
                _E(
                    "guarantee",
                    _GUARANTEE,
                    lambda a, s, u: guarantees.add_guarantee(
                        s,
                        u,
                        code=a.code,
                        site_code=a.site,
                        contractor_code=a.contractor,
                        period_start=a.period_start,
                        period_end=a.period_end,
                        guaranteed_bp=parse_percent_bp(a.guaranteed_percent, "guaranteed"),
                        ld_rate_cents_per_bp=parse_money_cents(a.ld_rate_usd_per_bp, "ld_rate"),
                        ld_cap_cents=parse_optional_money_cents(a.ld_cap_usd, "ld_cap"),
                        note=a.note or "",
                    ),
                ),
                (
                    _C,
                    cc.SITE_ARG,
                    _A("--contractor", required=True),
                    _A("--period-start", required=True),
                    _A("--period-end", required=True),
                    _A("--guaranteed-percent", required=True),
                    _A("--ld-rate-usd-per-bp", required=True),
                    _A("--ld-cap-usd"),
                    cc.NOTE_ARG,
                ),
            ),
            (
                "list",
                "list availability guarantees",
                _L(
                    "guarantees",
                    _GUARANTEE,
                    lambda a, s: guarantees.list_guarantees(
                        s, site_code=a.site, contractor_code=a.contractor, status=a.status
                    ),
                ),
                (
                    _A("--site"),
                    _A("--contractor"),
                    _A("--status", choices=guarantees.GUARANTEE_STATUSES),
                ),
            ),
            (
                "show",
                "show one availability guarantee",
                cc.read_handler(
                    "guarantee",
                    _GUARANTEE,
                    lambda a, s: guarantees.get_guarantee(s, a.code, as_of=a.as_of),
                ),
                (_C, _A("--as-of")),
            ),
            (
                "activate",
                "activate a draft guarantee",
                _E(
                    "guarantee",
                    _GUARANTEE,
                    lambda a, s, u: guarantees.activate_guarantee(s, u, a.code),
                ),
                (_C,),
            ),
            (
                "measure",
                "measure a finished period and price the shortfall",
                _measure,
                (_C, cc.AS_OF_ARG),
            ),
            (
                "settle",
                "settle a measured guarantee (second person)",
                _E(
                    "guarantee",
                    _GUARANTEE,
                    lambda a, s, u: guarantee_measurement.settle_guarantee(s, u, a.code, on=a.on),
                ),
                (_C, _A("--on", required=True)),
            ),
            (
                "void",
                "void a draft or active guarantee",
                _E(
                    "guarantee",
                    _GUARANTEE,
                    lambda a, s, u: guarantees.void_guarantee(s, u, a.code),
                ),
                (_C,),
            ),
            (
                "report",
                "active guarantees measured to date; at-risk exposure",
                _report,
                (cc.AS_OF_ARG, _A("--site"), _A("--contractor")),
            ),
        ),
    )
