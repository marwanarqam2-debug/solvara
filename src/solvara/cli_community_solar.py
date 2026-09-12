"""CLI for community solar gardens, subscribers, subscriptions, waitlist."""

from __future__ import annotations  # noqa: I001

from solvara import cli_fields as _cf
from solvara import community_solar as cs
from solvara import cs_reports, cs_subscriptions, cs_waitlist
from solvara.cli_common import SubParsers, command_group

from solvara.cli_community_solar_fields import (
    _E as _E,
    _L as _L,
    _R as _R,
    _F as _F,
    REQ as REQ,
    money as money,
    or_empty as or_empty,
    percent as percent,
    power as power,
    price as price,
    lines_report_command as lines_report_command,
    _GARDEN as _GARDEN,
    _SUBSCRIBER as _SUBSCRIBER,
    _SUBSCRIPTION as _SUBSCRIPTION,
    _WAITLIST as _WAITLIST,
    _NOTE as _NOTE,
    _ON as _ON,
    _CODE_ONLY as _CODE_ONLY,
    _GARDEN_REQ as _GARDEN_REQ,
    _GARDEN_FILTER as _GARDEN_FILTER,
    _SUBSCRIBER_REQ as _SUBSCRIBER_REQ,
    _SUBSCRIBER_FILTER as _SUBSCRIBER_FILTER,
    _garden_lines as _garden_lines,
    _subscription_lines as _subscription_lines,
    _garden_group as _garden_group,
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
