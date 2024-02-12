"""CLI for community solar generation periods and bill credits.

Split from ``cli_community_solar`` (gardens, subscribers,
subscriptions, waitlist) at the billing seam.
"""

from __future__ import annotations

from solvara import cli_fields as _cf
from solvara import cs_billing, cs_credits, cs_reports
from solvara.cli_common import Columns, SubParsers, command_group
from solvara.cli_community_solar import _CODE_ONLY, _GARDEN_FILTER, _GARDEN_REQ, _NOTE, _ON
from solvara.render import Payload

_E, _L, _R, _F = _cf.entity_command, _cf.list_command, _cf.read_command, _cf.field
REQ = _cf.REQ
energy, money = _cf.energy, _cf.money
headline_lines = _cf.headline_lines
lines_report_command = _cf.lines_report_command

_PERIOD: Columns = [
    "code",
    "garden",
    "period_start",
    "period_end",
    ("generated_kwh", "gen kWh"),
    "capacity_factor_bp",
    "status",
    "credit_count",
    "net_cents",
    "unallocated_wh",
]
_CREDIT: Columns = [
    "period",
    "subscription",
    "garden",
    "subscriber",
    ("allocated_kwh", "kWh"),
    "credit_cents",
    "fee_cents",
    "net_cents",
    "applied_cents",
    "status",
]
_CREDIT_ID = (_F("period_code"), _F("subscription_code"))


def _ledger_lines(report: Payload) -> list[str]:
    return headline_lines(
        f"{report['credit_count']} bill credits, {report['allocated_wh']} Wh allocated;"
        f" credit {report['credit_cents']} cents, fees {report['fee_cents']} cents,"
        f" net {report['net_cents']} cents, outstanding {report['outstanding_cents']} cents;"
        f" {report['negative_count']} negative",
        (
            list(report["by_status"]),
            ["status", "credits", "allocated_wh", "net_cents", "applied_cents"],
        ),
        (
            list(report["by_garden"]),
            ["garden", "credits", "allocated_wh", "net_cents", "applied_cents"],
        ),
    )


def _period_group(sub: SubParsers) -> None:
    unit = ("cs_period", _PERIOD)
    command_group(
        sub,
        "csperiod",
        "garden generation periods and allocation",
        (
            _E(
                "add",
                "record metered generation for a period",
                *unit,
                cs_billing.add_period,
                (
                    _F("code"),
                    _GARDEN_REQ,
                    _F("--period-start", **REQ),
                    _F("--period-end", **REQ),
                    _F("--generated-kwh", kw="generated_wh", conv=energy("generated_kwh"), **REQ),
                    _NOTE,
                ),
            ),
            _L(
                "list",
                "list generation periods with allocation totals",
                "cs_periods",
                _PERIOD,
                cs_billing.list_periods,
                (_GARDEN_FILTER, _F("--status", choices=cs_billing.PERIOD_STATUSES)),
            ),
            _R("show", "show one generation period", *unit, cs_billing.get_period, _CODE_ONLY),
            _cf.status_leaf(
                "status",
                "draft/confirmed/allocated/settled/void (segregated hands)",
                "cs_period",
                cs_billing.set_period_status,
                cs_billing.PERIOD_STATUSES,
                (_ON,),
            ),
        ),
    )


def _credit_group(sub: SubParsers) -> None:
    unit = ("cs_bill_credit", _CREDIT)
    command_group(
        sub,
        "cscredit",
        "subscriber bill credits",
        (
            _L(
                "list",
                "list bill credits",
                "cs_bill_credits",
                _CREDIT,
                cs_credits.list_credits,
                (
                    _GARDEN_FILTER,
                    _F("--subscriber", kw="subscriber_code"),
                    _F("--period", kw="period_code"),
                    _F("--subscription", kw="subscription_code"),
                    _F("--status", choices=cs_credits.CREDIT_STATUSES),
                ),
            ),
            _R(
                "show",
                "show one bill credit by period and subscription",
                *unit,
                cs_credits.get_credit,
                _CREDIT_ID,
            ),
            _E(
                "apply",
                "apply settled credit to a utility bill",
                *unit,
                cs_credits.apply_credit,
                (
                    *_CREDIT_ID,
                    _F("--amount-usd", kw="amount_cents", conv=money("amount"), **REQ),
                    _ON,
                ),
            ),
            _E(
                "void",
                "void a pending credit before settlement",
                *unit,
                cs_credits.void_credit,
                _CREDIT_ID,
            ),
            lines_report_command(
                "ledger",
                "bill-credit money by status and garden",
                "cs_credit_ledger",
                cs_reports.credit_ledger,
                (
                    _GARDEN_FILTER,
                    _F("--from", dest="from_on", kw="from_on"),
                    _F("--to", dest="to_on", kw="to_on"),
                ),
                _ledger_lines,
                negative="has_negative_credits",
            ),
        ),
    )


def register(sub: SubParsers) -> None:
    _period_group(sub)
    _credit_group(sub)
