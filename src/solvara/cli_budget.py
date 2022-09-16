"""CLI for O&M budgets, allocations and variance reporting."""

from __future__ import annotations

import argparse
from collections.abc import Callable

from solvara import budget_reports, budgets
from solvara import cli_common as cc
from solvara.render import Payload
from solvara.store import Store
from solvara.units import parse_money_cents

_BUDGET: cc.Columns = [
    "code",
    "site",
    "year",
    "amount_usd",
    "allocated_cents",
    "unallocated_cents",
    "status",
    "created_by",
    "approved_by",
]
_REQ = cc.REQUIRED
_E, _L, _S, _A, _C = (cc.entity_handler, cc.list_handler, cc.show_handler, cc.arg, cc.CODE_ARG)

_AmountBuild = Callable[[argparse.Namespace, Store, str, int], Payload]


def _amount_command(
    name: str, help_text: str, build: _AmountBuild, specs: tuple[cc.ArgSpec, ...]
) -> cc.CommandSpec:
    """Budget mutation carrying a required --amount-usd, parsed once."""
    handler = _E(
        "budget",
        _BUDGET,
        lambda a, s, u: build(a, s, u, parse_money_cents(a.amount_usd, "amount")),
    )
    return name, help_text, handler, (*specs, _A("--amount-usd", **_REQ))


def register(sub: cc.SubParsers) -> None:
    cc.command_group(
        sub,
        "budget",
        "annual O&M budgets versus actuals",
        (
            _amount_command(
                "add",
                "add a draft annual budget (fleet when no site)",
                lambda a, s, u, cents: budgets.add_budget(
                    s, u, code=a.code, year=a.year, amount_cents=cents, site_code=a.site
                ),
                (_C, _A("--year", type=int, **_REQ), _A("--site")),
            ),
            (
                "list",
                "list budgets",
                _L(
                    "budgets",
                    _BUDGET,
                    lambda a, s: budgets.list_budgets(
                        s, site_code=a.site, status=a.status, year=a.year
                    ),
                ),
                (
                    _A("--site"),
                    _A("--status", choices=budgets.BUDGET_STATUSES),
                    _A("--year", type=int),
                ),
            ),
            (
                "show",
                "show one budget with allocations",
                _S("budget", _BUDGET, budgets.get_budget),
                (_C,),
            ),
            _amount_command(
                "allocate",
                "set one category/month allocation",
                lambda a, s, u, cents: budgets.allocate_budget(
                    s, u, a.code, category=a.category, month=a.month, amount_cents=cents
                ),
                (
                    _C,
                    _A("--category", choices=budgets.BUDGET_CATEGORIES, **_REQ),
                    _A("--month", type=int, **_REQ),
                ),
            ),
            _amount_command(
                "phase",
                "phase a category total evenly over twelve months",
                lambda a, s, u, cents: budgets.phase_budget(
                    s, u, a.code, category=a.category, amount_cents=cents
                ),
                (_C, _A("--category", choices=budgets.BUDGET_CATEGORIES, **_REQ)),
            ),
            (
                "approve",
                "approve a fully allocated budget (second person)",
                _E("budget", _BUDGET, lambda a, s, u: budgets.approve_budget(s, u, a.code)),
                (_C,),
            ),
            (
                "lock",
                "lock an approved budget",
                _E("budget", _BUDGET, lambda a, s, u: budgets.lock_budget(s, u, a.code)),
                (_C,),
            ),
            (
                "variance",
                "budget versus actual by category and month",
                cc.report_handler(
                    "variance",
                    lambda a, s: budget_reports.budget_variance(s, a.code, as_of=a.as_of),
                    negative="overspent",
                ),
                (_C, cc.AS_OF_ARG),
            ),
            (
                "overspend",
                "approved budgets with an overspent category",
                cc.report_handler(
                    "overspend",
                    lambda a, s: budget_reports.overspend_report(s, year=a.year, as_of=a.as_of),
                    negative="overspent",
                ),
                (_A("--year", type=int, **_REQ), cc.AS_OF_ARG),
            ),
        ),
    )
