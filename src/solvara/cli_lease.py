"""CLI for land leases and rent payments."""

from __future__ import annotations

import argparse
from typing import cast

from solvara import cli_common as cc
from solvara import lease_renewal, lease_reports, leases, rent_payments
from solvara.render import Payload, table
from solvara.store import Store
from solvara.units import (
    parse_money_cents,
    parse_optional_money_cents,
    parse_percent_bp,
)

_LEASE: cc.Columns = [
    "code",
    "site",
    "landlord",
    "parcel_ref",
    "status",
    "starts_on",
    "ends_on",
    "annual_rent_usd",
    "payment_frequency",
    "notice_deadline",
    "outstanding_cents",
]
_PAYMENT: cc.Columns = [
    "code",
    "lease",
    "site",
    "due_on",
    "amount_usd",
    "paid_cents",
    "outstanding_cents",
    "status",
    "paid_on",
    "reference",
]
_E, _L, _A, _C = cc.entity_handler, cc.list_handler, cc.arg, cc.CODE_ARG


def _schedule(args: argparse.Namespace, store: Store) -> tuple[Payload, list[str], int]:
    from solvara.validate import require_actor

    result = rent_payments.generate_payments(
        store, require_actor(str(args.actor)), args.code, prefix=args.prefix
    )
    lines = [
        f"lease {result['lease']}: {result['created_count']} rent payments created,"
        f" {result['existing_count']} existing"
    ]
    lines += table(cast("list[Payload]", result["payments"]), _PAYMENT)
    return {"schedule": result}, lines, 0


def _preview(args: argparse.Namespace, store: Store) -> tuple[Payload, list[str], int]:
    result = leases.preview_schedule(store, args.code)
    lines = [
        f"lease {result['lease']}: {result['period_count']} periods,"
        f" {result['total_cents']} cents total rent"
    ]
    lines += table(
        cast("list[Payload]", result["periods"]),
        ["due_on", "period_start", "period_end", "lease_year", "amount_usd"],
    )
    return {"preview": result}, lines, 0


def _obligations_lines(report: Payload) -> list[str]:
    lines = [
        f"lease obligations as of {report['as_of']}: {report['lease_count']} leases"
        f" ({report['live_lease_count']} live), current annual rent"
        f" {report['current_annual_rent_cents']} cents, arrears"
        f" {report['arrears_cents']} cents on {report['arrears_lease_count']} leases,"
        f" {report['expired_without_renewal_count']} expired without renewal,"
        f" {report['notice_due_count']} in their notice window,"
        f" schedule gaps due {report['schedule_gap_due_cents']} cents"
    ]
    lines += table(
        cast("list[Payload]", report["leases"]),
        [
            "lease",
            "site",
            "landlord",
            "phase",
            "ends_on",
            "notice_deadline",
            "current_annual_rent_cents",
            "arrears_cents",
            "successor_lease",
        ],
    )
    for label, key, name in (
        ("by site", "by_site", "site"),
        ("by landlord", "by_landlord", "landlord"),
    ):
        for bucket in cast("list[Payload]", report[key]):
            lines.append(
                f"{label} {bucket[name]}: {bucket['lease_count']} leases,"
                f" current annual {bucket['current_annual_rent_cents']} cents,"
                f" arrears {bucket['arrears_cents']} cents,"
                f" expired without renewal"
                f" {bucket['expired_without_renewal_count']}"
            )
    return lines


def _lease_group(sub: cc.SubParsers) -> None:
    cc.command_group(
        sub,
        "lease",
        "land leases and rent payments",
        (
            (
                "add",
                "add a draft land lease",
                _E(
                    "lease",
                    _LEASE,
                    lambda a, s, u: leases.add_lease(
                        s,
                        u,
                        code=a.code,
                        site_code=a.site,
                        landlord=a.landlord,
                        parcel_ref=a.parcel,
                        area_m2=a.area_m2,
                        starts_on=a.starts_on,
                        ends_on=a.ends_on,
                        annual_rent_cents=parse_money_cents(a.annual_rent_usd, "annual_rent"),
                        rent_escalation_bp=parse_percent_bp(a.escalation_percent, "escalation"),
                        payment_frequency=a.frequency,
                        notice_period_days=a.notice_days,
                        renewal_option=bool(a.renewal_option),
                        note=a.note or "",
                    ),
                ),
                (
                    _C,
                    cc.SITE_ARG,
                    _A("--landlord", required=True),
                    _A("--parcel", required=True),
                    _A("--area-m2", type=int, required=True),
                    _A("--starts-on", required=True),
                    _A("--ends-on", required=True),
                    _A("--annual-rent-usd", required=True),
                    _A("--escalation-percent", default="0"),
                    _A("--frequency", choices=leases.PAYMENT_FREQUENCIES, default="monthly"),
                    _A("--notice-days", type=int, default=90),
                    _A("--renewal-option", action="store_true"),
                    cc.NOTE_ARG,
                ),
            ),
            (
                "list",
                "list land leases",
                _L(
                    "leases",
                    _LEASE,
                    lambda a, s: leases.list_leases(
                        s, as_of=a.as_of, site_code=a.site, status=a.status, landlord=a.landlord
                    ),
                ),
                (
                    cc.AS_OF_ARG,
                    _A("--site"),
                    _A("--status", choices=leases.LEASE_STATUSES),
                    _A("--landlord"),
                ),
            ),
            (
                "show",
                "show one land lease",
                cc.read_handler(
                    "lease", _LEASE, lambda a, s: leases.get_lease(s, a.code, as_of=a.as_of)
                ),
                (_C, cc.AS_OF_ARG),
            ),
            (
                "status",
                "move a lease through its lifecycle",
                _E(
                    "lease",
                    _LEASE,
                    lambda a, s, u: leases.set_lease_status(s, u, a.code, a.status, on=a.on),
                ),
                (_C, _A("status", choices=leases.LEASE_STATUSES), _A("--on")),
            ),
            (
                "renew",
                "exercise the renewal option into a successor lease",
                _E(
                    "lease",
                    _LEASE,
                    lambda a, s, u: lease_renewal.renew_lease(
                        s,
                        u,
                        a.code,
                        new_code=a.new_code,
                        starts_on=a.starts_on,
                        ends_on=a.ends_on,
                        annual_rent_cents=parse_optional_money_cents(
                            a.annual_rent_usd, "annual_rent"
                        ),
                    ),
                ),
                (
                    _C,
                    _A("new_code"),
                    _A("--starts-on", required=True),
                    _A("--ends-on", required=True),
                    _A("--annual-rent-usd"),
                ),
            ),
            ("preview", "preview the rent schedule without writing", _preview, (_C,)),
            ("schedule", "generate missing rent payments", _schedule, (_C, _A("--prefix"))),
            (
                "payments",
                "list rent payments",
                _L(
                    "payments",
                    _PAYMENT,
                    lambda a, s: rent_payments.list_payments(
                        s, as_of=a.as_of, lease_code=a.lease, site_code=a.site, status=a.status
                    ),
                ),
                (
                    cc.AS_OF_ARG,
                    _A("--lease"),
                    _A("--site"),
                    _A("--status", choices=leases.PAYMENT_STATUSES),
                ),
            ),
            (
                "payment",
                "show one rent payment",
                cc.read_handler(
                    "payment",
                    _PAYMENT,
                    lambda a, s: rent_payments.get_payment(s, a.code, as_of=a.as_of),
                ),
                (_C, cc.AS_OF_ARG),
            ),
            (
                "pay",
                "record rent money (partials accumulate)",
                _E(
                    "payment",
                    _PAYMENT,
                    lambda a, s, u: rent_payments.pay_payment(
                        s,
                        u,
                        a.code,
                        amount_cents=parse_money_cents(a.amount_usd, "amount"),
                        on=a.on,
                        reference=a.reference or "",
                    ),
                ),
                (
                    _C,
                    _A("--amount-usd", required=True),
                    _A("--on", required=True),
                    _A("--reference"),
                ),
            ),
            (
                "waive",
                "waive outstanding rent (second person, reason required)",
                _E(
                    "payment",
                    _PAYMENT,
                    lambda a, s, u: rent_payments.waive_payment(s, u, a.code, reason=a.reason),
                ),
                (_C, _A("--reason", required=True)),
            ),
            (
                "rent-report",
                "rent due, overdue and upcoming by site",
                cc.report_handler(
                    "rent_report",
                    lambda a, s: lease_reports.rent_report(s, as_of=a.as_of, site_code=a.site),
                    lambda r: r["overdue_cents"] > 0,
                ),
                (cc.AS_OF_ARG, _A("--site")),
            ),
            (
                "expiry-report",
                "leases at their notice deadline or end",
                cc.report_handler(
                    "expiry_report",
                    lambda a, s: lease_reports.expiry_report(
                        s, as_of=a.as_of, within_days=a.within_days
                    ),
                    lambda r: r["notice_due_count"] + r["lapsed_count"] > 0,
                ),
                (cc.AS_OF_ARG, _A("--within-days", type=int, default=180)),
            ),
            (
                "obligations",
                "land/lease obligations: escalation, renewal, arrears",
                cc.lines_handler(
                    "obligations_report",
                    lambda a, s: lease_reports.obligations_report(
                        s,
                        as_of=a.as_of,
                        site_code=a.site,
                        landlord=a.landlord,
                        within_days=a.within_days,
                    ),
                    _obligations_lines,
                    negative="breach",
                ),
                (
                    cc.AS_OF_ARG,
                    _A("--site"),
                    _A("--landlord"),
                    _A("--within-days", type=int, default=365),
                ),
            ),
        ),
    )


def register(sub: cc.SubParsers) -> None:
    _lease_group(sub)
