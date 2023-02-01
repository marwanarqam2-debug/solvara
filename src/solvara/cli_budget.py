"""CLI for O&M budgets, allocations and variance reporting."""

from __future__ import annotations

from solvara import budget_reports, budgets
from solvara import cli_common as cc
from solvara import cli_fields as cf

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
_F, _E, _L, _R = cf.field, cf.entity_command, cf.list_command, cf.read_command
_AMOUNT = _F("--amount-usd", kw="amount_cents", conv=cf.money("amount"), **cf.REQ)
_CATEGORY = _F("--category", choices=budgets.BUDGET_CATEGORIES, **cf.REQ)


def register(sub: cc.SubParsers) -> None:
    cc.command_group(
        sub,
        "budget",
        "annual O&M budgets versus actuals",
        (
            _E(
                "add",
                "add a draft annual budget (fleet when no site)",
                "budget",
                _BUDGET,
                budgets.add_budget,
                (
                    cf.CODE_FIELD,
                    _F("--year", type=int, **cf.REQ),
                    cf.SITE_FILTER_FIELD,
                    _AMOUNT,
                ),
            ),
            _L(
                "list",
                "list budgets",
                "budgets",
                _BUDGET,
                budgets.list_budgets,
                (
                    cf.SITE_FILTER_FIELD,
                    _F("--status", choices=budgets.BUDGET_STATUSES),
                    _F("--year", type=int),
                ),
            ),
            _R(
                "show",
                "show one budget with allocations",
                "budget",
                _BUDGET,
                budgets.get_budget,
                (cf.CODE_FIELD,),
            ),
            _E(
                "allocate",
                "set one category/month allocation",
                "budget",
                _BUDGET,
                budgets.allocate_budget,
                (
                    cf.CODE_FIELD,
                    _CATEGORY,
                    _F("--month", type=int, **cf.REQ),
                    _AMOUNT,
                ),
            ),
            _E(
                "phase",
                "phase a category total evenly over twelve months",
                "budget",
                _BUDGET,
                budgets.phase_budget,
                (cf.CODE_FIELD, _CATEGORY, _AMOUNT),
            ),
            _E(
                "approve",
                "approve a fully allocated budget (second person)",
                "budget",
                _BUDGET,
                budgets.approve_budget,
                (cf.CODE_FIELD,),
            ),
            _E(
                "lock",
                "lock an approved budget",
                "budget",
                _BUDGET,
                budgets.lock_budget,
                (cf.CODE_FIELD,),
            ),
            cf.report_command(
                "variance",
                "budget versus actual by category and month",
                "variance",
                budget_reports.budget_variance,
                (cf.CODE_FIELD, _F("--as-of", **cf.REQ)),
                negative="overspent",
            ),
            cf.report_command(
                "overspend",
                "approved budgets with an overspent category",
                "overspend",
                budget_reports.overspend_report,
                (_F("--year", type=int, **cf.REQ), _F("--as-of", **cf.REQ)),
                negative="overspent",
            ),
        ),
    )
