"""CLI for community solar gardens, subscribers, subscriptions, waitlist."""

from __future__ import annotations

from solvara import cli_fields as _cf
from solvara import community_solar as cs
from solvara import cs_reports, cs_subscriptions, cs_waitlist
from solvara.cli_common import Columns, SubParsers, command_group
from solvara.render import Payload

_E, _L, _R, _F = _cf.entity_command, _cf.list_command, _cf.read_command, _cf.field
REQ = _cf.REQ
money, or_empty, percent, power, price = _cf.money, _cf.or_empty, _cf.percent, _cf.power, _cf.price
headline_lines = _cf.headline_lines
lines_report_command = _cf.lines_report_command

_GARDEN: Columns = [
    "code",
    "site",
    "name",
    ("capacity_kw", "kW"),
    "total_shares",
    "reserved_shares",
    "available_shares",
    "carveout_shares",
    "low_income_reserved_shares",
    "carveout_met",
    "status",
]
_SUBSCRIBER: Columns = [
    "code",
    "name",
    "kind",
    "utility_account",
    "income_verified",
    "status",
    "live_subscriptions",
    "active_shares",
]
_SUBSCRIPTION: Columns = [
    "code",
    "garden",
    "subscriber",
    "shares",
    ("allocated_kw", "kW"),
    "is_low_income",
    "status",
    "starts_on",
    "ends_on",
    "net_credit_cents",
]
_WAITLIST: Columns = [
    "code",
    "garden",
    "subscriber",
    "subscriber_kind",
    "requested_shares",
    "joined_on",
    "status",
    "offer_expires_on",
    "subscription_code",
]
_NOTE = _F("--note", conv=or_empty)
_ON = _F("--on")
_CODE_ONLY = (_F("code"),)
_GARDEN_REQ = _F("--garden", kw="garden_code", **REQ)
_GARDEN_FILTER = _F("--garden", kw="garden_code")
_SUBSCRIBER_REQ = _F("--subscriber", kw="subscriber_code", **REQ)
_SUBSCRIBER_FILTER = _F("--subscriber", kw="subscriber_code")


def _garden_lines(report: Payload) -> list[str]:
    return headline_lines(
        f"{report['garden_count']} gardens as of {report['as_of']}:"
        f" {report['reserved_shares']}/{report['total_shares']} shares reserved,"
        f" low-income {report['low_income_reserved_shares']}/{report['carveout_shares']}"
        " carve-out shares",
        (
            list(report["gardens"]),
            [
                "garden",
                "site",
                "status",
                "reserved_shares",
                "total_shares",
                "subscribed_bp",
                "carveout_shares",
                "low_income_reserved_shares",
                "carveout_concern",
            ],
        ),
    )


def _subscription_lines(report: Payload) -> list[str]:
    return headline_lines(
        f"{report['active_count']} active subscriptions, {report['active_shares']} shares"
        f" ({report['low_income_share_bp']} bp low-income); churn"
        f" {report['churned_count']} ({report['churn_rate_bp']} bp),"
        f" {report['waitlisted_count']} waiting, {report['offered_count']} offered",
        (list(report["by_status"]), ["status", "subscriptions", "shares"]),
        (list(report["by_kind"]), ["kind", "subscriptions", "shares"]),
    )


def _garden_group(sub: SubParsers) -> None:
    unit = ("cs_garden", _GARDEN)
    command_group(
        sub,
        "csgarden",
        "community solar garden register",
        (
            _E(
                "add",
                "register a community solar garden at a site",
                *unit,
                cs.add_garden,
                (
                    _F("code"),
                    _F("--site", kw="site_code", **REQ),
                    _F("--name", **REQ),
                    _F("--capacity-kw", kw="capacity_w", conv=power("capacity"), **REQ),
                    _F("--share-unit-kw", kw="share_unit_w", conv=power("share_unit"), **REQ),
                    _F(
                        "--low-income-carveout-percent",
                        kw="low_income_carveout_bp",
                        conv=percent("low_income_carveout"),
                        **REQ,
                    ),
                    _F(
                        "--max-subscriber-percent",
                        kw="max_subscriber_bp",
                        conv=percent("max_subscriber"),
                        **REQ,
                    ),
                    _F(
                        "--credit-rate-usd-per-kwh",
                        kw="credit_rate_micro_cents_per_kwh",
                        conv=price("credit_rate"),
                        **REQ,
                    ),
                    _F(
                        "--fee-usd-per-share-month",
                        kw="fee_cents_per_share_month",
                        conv=money("fee"),
                        **REQ,
                    ),
                    _NOTE,
                ),
            ),
            _L(
                "list",
                "list gardens with reserved and carve-out shares",
                "cs_gardens",
                _GARDEN,
                cs.list_gardens,
                (_F("--site", kw="site_code"), _F("--status", choices=cs.GARDEN_STATUSES)),
            ),
            _R("show", "show one garden", *unit, cs.get_garden, _CODE_ONLY),
            _cf.status_leaf(
                "status",
                "draft/open/suspended/closed/retired",
                "cs_garden",
                cs.set_garden_status,
                cs.GARDEN_STATUSES,
                (_ON,),
            ),
            lines_report_command(
                "report",
                "carve-out position by garden",
                "cs_garden_report",
                cs_reports.garden_report,
                (_F("--site", kw="site_code"), _F("--as-of")),
                _garden_lines,
                negative="has_carveout_shortfall",
            ),
        ),
    )


def _subscriber_group(sub: SubParsers) -> None:
    unit = ("cs_subscriber", _SUBSCRIBER)
    command_group(
        sub,
        "cssubscriber",
        "community solar subscriber register",
        (
            _E(
                "add",
                "register a subscriber (pending verification)",
                *unit,
                cs.add_subscriber,
                (
                    _F("code"),
                    _F("--name", **REQ),
                    _F("--kind", choices=cs.SUBSCRIBER_KINDS, **REQ),
                    _F("--utility-account", **REQ),
                    _F("--email", **REQ),
                    _F("--service-address", **REQ),
                    _F("--income-verified", action="store_true"),
                    _NOTE,
                ),
            ),
            _L(
                "list",
                "list subscribers with live subscription totals",
                "cs_subscribers",
                _SUBSCRIBER,
                cs.list_subscribers,
                (
                    _F("--status", choices=cs.SUBSCRIBER_STATUSES),
                    _F("--kind", choices=cs.SUBSCRIBER_KINDS),
                ),
            ),
            _R("show", "show one subscriber", *unit, cs.get_subscriber, _CODE_ONLY),
            _cf.status_leaf(
                "status",
                "pending/verified (second person)/suspended/closed",
                "cs_subscriber",
                cs.set_subscriber_status,
                cs.SUBSCRIBER_STATUSES,
                (_ON, _F("--income-verified", action="store_true")),
            ),
        ),
    )


def _subscription_group(sub: SubParsers) -> None:
    unit = ("cs_subscription", _SUBSCRIPTION)
    command_group(
        sub,
        "cssubscription",
        "subscriber shares and allocations",
        (
            _E(
                "add",
                "enrol a verified subscriber for whole shares",
                *unit,
                cs_subscriptions.add_subscription,
                (
                    _F("code"),
                    _GARDEN_REQ,
                    _SUBSCRIBER_REQ,
                    _F("--shares", type=int, **REQ),
                    _F("--starts-on", **REQ),
                    _F("--ends-on"),
                    _NOTE,
                ),
            ),
            _L(
                "list",
                "list subscriptions with credit totals",
                "cs_subscriptions",
                _SUBSCRIPTION,
                cs_subscriptions.list_subscriptions,
                (
                    _GARDEN_FILTER,
                    _SUBSCRIBER_FILTER,
                    _F("--status", choices=cs_subscriptions.SUBSCRIPTION_STATUSES),
                ),
            ),
            _R(
                "show",
                "show one subscription",
                *unit,
                cs_subscriptions.get_subscription,
                _CODE_ONLY,
            ),
            _cf.status_leaf(
                "status",
                "pending/active (second person)/suspended/churned/cancelled",
                "cs_subscription",
                cs_subscriptions.set_subscription_status,
                cs_subscriptions.SUBSCRIPTION_STATUSES,
                (_ON, _F("--reason", conv=or_empty)),
            ),
            _E(
                "transfer",
                "transfer an active subscription to another subscriber",
                *unit,
                cs_subscriptions.transfer_subscription,
                (
                    _F("code"),
                    _F("--new-code", **REQ),
                    _F("--to-subscriber", kw="to_subscriber_code", **REQ),
                    _ON,
                    _F("--reason", conv=or_empty),
                ),
            ),
            lines_report_command(
                "report",
                "subscription mix, churn and waitlist ageing",
                "cs_subscription_report",
                cs_reports.subscription_report,
                (_GARDEN_FILTER, _F("--as-of")),
                _subscription_lines,
                negative="has_expired_offers",
            ),
        ),
    )


def _waitlist_group(sub: SubParsers) -> None:
    unit = ("cs_waitlist_entry", _WAITLIST)
    command_group(
        sub,
        "cswaitlist",
        "garden waitlist and share offers",
        (
            _E(
                "add",
                "join a garden waitlist",
                *unit,
                cs_waitlist.add_waitlist,
                (
                    _F("code"),
                    _GARDEN_REQ,
                    _SUBSCRIBER_REQ,
                    _F("--requested-shares", type=int, **REQ),
                    _F("--joined-on", **REQ),
                    _NOTE,
                ),
            ),
            _L(
                "list",
                "list waitlist in service order (low-income first)",
                "cs_waitlist",
                _WAITLIST,
                cs_waitlist.list_waitlist,
                (
                    _GARDEN_FILTER,
                    _SUBSCRIBER_FILTER,
                    _F("--status", choices=cs_waitlist.WAITLIST_STATUSES),
                ),
            ),
            _R("show", "show one waitlist entry", *unit, cs_waitlist.get_waitlist, _CODE_ONLY),
            _cf.status_leaf(
                "status",
                "waiting/offered/declined/expired/withdrawn",
                "cs_waitlist_entry",
                cs_waitlist.set_waitlist_status,
                cs_waitlist.WAITLIST_STATUSES,
                (_ON, _F("--offer-expires-on")),
            ),
            _E(
                "accept",
                "accept an offer, creating the subscription",
                "cs_subscription",
                _SUBSCRIPTION,
                cs_waitlist.accept_waitlist,
                (
                    _F("code"),
                    _F("--subscription", kw="subscription_code", **REQ),
                    _F("--starts-on", **REQ),
                    _ON,
                ),
            ),
        ),
    )


def register(sub: SubParsers) -> None:
    from solvara import cli_cs_billing

    _garden_group(sub)
    _subscriber_group(sub)
    _subscription_group(sub)
    _waitlist_group(sub)
    cli_cs_billing.register(sub)
