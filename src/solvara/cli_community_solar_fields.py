"""CLI for community solar gardens, subscribers, subscriptions, waitlist.

Split from ``cli_community_solar`` at the head seam: field specs and report-line declarations
live here; mutations stay in ``cli_community_solar``, which
import surface.
"""

from __future__ import annotations

from solvara import cli_fields as _cf
from solvara import community_solar as cs
from solvara import cs_reports
from solvara.cli_common import Columns, SubParsers, command_group

_E, _L, _R, _F = _cf.entity_command, _cf.list_command, _cf.read_command, _cf.field
REQ = _cf.REQ
money, or_empty, percent, power, price = _cf.money, _cf.or_empty, _cf.percent, _cf.power, _cf.price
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
_NOTE, _ON, _CODE_ONLY = _cf.NOTE_FIELD, _cf.ON_FIELD, _cf.CODE_ONLY_FIELDS
_GARDEN_REQ = _F("--garden", kw="garden_code", **REQ)
_GARDEN_FILTER = _F("--garden", kw="garden_code")
_SUBSCRIBER_REQ = _F("--subscriber", kw="subscriber_code", **REQ)
_SUBSCRIBER_FILTER = _F("--subscriber", kw="subscriber_code")


_garden_lines = _cf.report_lines(
    "{garden_count} gardens as of {as_of}: {reserved_shares}/{total_shares} "
    "shares reserved, low-income "
    "{low_income_reserved_shares}/{carveout_shares} carve-out shares",
    (
        "gardens",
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


_subscription_lines = _cf.report_lines(
    "{active_count} active subscriptions, {active_shares} shares "
    "({low_income_share_bp} bp low-income); churn {churned_count} "
    "({churn_rate_bp} bp), {waitlisted_count} waiting, {offered_count} "
    "offered",
    ("by_status", ["status", "subscriptions", "shares"]),
    ("by_kind", ["kind", "subscriptions", "shares"]),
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
