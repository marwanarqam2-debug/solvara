"""CLI for asset valuations, repowering projects and lifecycle reports."""

from __future__ import annotations

from solvara import lifecycle, repowering, repowering_ops, valuations
from solvara.cli_common import CODE_ARG, Columns, SubParsers, command_group, lines_handler
from solvara.cli_fields import (
    REQ,
    entity_command,
    field,
    headline_lines,
    list_command,
    money,
    opt,
    or_empty,
    percent,
    power,
    read_command,
    report_command,
)
from solvara.render import Payload

_E, _L, _R, _F = entity_command, list_command, read_command, field

_VALUATION: Columns = [
    "code",
    "asset",
    "site",
    "kind",
    "as_of",
    "method",
    ("cost_usd", "cost USD"),
    ("residual_usd", "residual USD"),
    ("useful_life_months", "life months"),
    ("age_months", "age months"),
    ("accumulated_depreciation_usd", "accumulated USD"),
    ("impairment_usd", "impairment USD"),
    ("book_value_usd", "book USD"),
]
_PROJECT: Columns = [
    "code",
    "site",
    "title",
    "status",
    ("capex_usd", "capex USD"),
    ("expected_uplift", "uplift"),
    ("asset_count", "assets"),
    ("capacity_delta_kw", "delta kW"),
    "created_by",
    "approved_by",
    "completed_by",
]
_LIFECYCLE: Columns = [
    "asset",
    "site",
    "kind",
    "status",
    ("rated_kw", "rated kW"),
    "installed_on",
    "age_months",
    "useful_life_months",
    "life_source",
    "remaining_months",
    "end_of_life_on",
    "past_end_of_life",
    ("book_value_usd", "book USD"),
    "open_faults",
    "last_inspection_result",
]
_AS_OF = _F("--as-of", **REQ)
_NOTE = _F("--note", conv=or_empty)


def _schedule_lines(report: Payload) -> list[str]:
    return headline_lines(
        f"{report['code']} {report['method']} schedule for {report['asset']}"
        f" (age {report['age_months']} months, book {report['book_value_cents']} cents)",
        (
            list(report["months"]),
            [
                "month",
                ("charge_cents", "charge cents"),
                ("accumulated_cents", "accumulated cents"),
                ("book_value_cents", "book cents"),
            ],
        ),
    )


def _valuation_group(sub: SubParsers) -> None:
    command_group(
        sub,
        "valuation",
        "asset book-value valuations",
        (
            _E(
                "add",
                "value one asset at a date",
                "valuation",
                _VALUATION,
                valuations.add_valuation,
                (
                    _F("code"),
                    _F("--asset", kw="asset_code", **REQ),
                    _AS_OF,
                    _F("--method", choices=valuations.METHODS, **REQ),
                    _F("--cost-usd", kw="cost_cents", conv=money("cost"), **REQ),
                    _F("--residual-usd", kw="residual_cents", conv=opt(money("residual"), 0)),
                    _F("--useful-life-months", type=int, **REQ),
                    _NOTE,
                ),
            ),
            _L(
                "list",
                "list valuations",
                "valuations",
                _VALUATION,
                valuations.list_valuations,
                (
                    _F("--asset", kw="asset_code"),
                    _F("--site", kw="site_code"),
                    _F("--method", choices=valuations.METHODS),
                ),
            ),
            _R(
                "show",
                "show one valuation",
                "valuation",
                _VALUATION,
                valuations.get_valuation,
                (_F("code"),),
            ),
            (
                "schedule",
                "monthly depreciation schedule behind one valuation",
                lines_handler(
                    "schedule",
                    lambda args, store: valuations.valuation_schedule(store, str(args.code)),
                    _schedule_lines,
                ),
                (CODE_ARG,),
            ),
        ),
    )


def _repower_group(sub: SubParsers) -> None:
    project = ("repowering_project", _PROJECT)
    command_group(
        sub,
        "repower",
        "repowering projects",
        (
            _E(
                "add",
                "draft a repowering project",
                *project,
                repowering.add_project,
                (
                    _F("code"),
                    _F("--site", kw="site_code", **REQ),
                    _F("--title", **REQ),
                    _F("--capex-usd", kw="capex_cents", conv=money("capex"), **REQ),
                    _F(
                        "--expected-uplift-percent",
                        kw="expected_uplift_bp",
                        conv=percent("expected_uplift"),
                        **REQ,
                    ),
                    _NOTE,
                ),
            ),
            _L(
                "list",
                "list repowering projects",
                "repowering_projects",
                _PROJECT,
                repowering.list_projects,
                (_F("--site", kw="site_code"), _F("--status", choices=repowering.STATUSES)),
            ),
            _R(
                "show",
                "show one project with asset lines",
                *project,
                repowering.get_project,
                (_F("code"),),
            ),
            _E(
                "asset-add",
                "add an asset line to a draft project",
                *project,
                repowering.add_project_asset,
                (
                    _F("code"),
                    _F("--asset", kw="asset_code", **REQ),
                    _F("--action", choices=repowering.ACTIONS, **REQ),
                    _F("--new-rated-kw", kw="new_rated_w", conv=opt(power("new_rated_kw"), None)),
                    _NOTE,
                ),
            ),
            _E(
                "asset-remove",
                "remove an asset line from a draft project",
                *project,
                repowering.remove_project_asset,
                (_F("code"), _F("--asset", kw="asset_code", **REQ)),
            ),
            _E(
                "approve",
                "approve a draft (second person)",
                *project,
                repowering_ops.approve_project,
                (_F("code"),),
            ),
            _E(
                "start",
                "start an approved project",
                *project,
                repowering_ops.start_project,
                (_F("code"),),
            ),
            _E(
                "complete",
                "complete and apply asset lines (not the approver)",
                *project,
                repowering_ops.complete_project,
                (_F("code"), _F("--on")),
            ),
            _E(
                "cancel", "cancel a project", *project, repowering_ops.cancel_project, (_F("code"),)
            ),
            report_command(
                "payback",
                "payback months from uplift on trailing export revenue",
                "payback",
                repowering_ops.project_payback,
                (_F("code"), _AS_OF),
                negative="partial",
            ),
        ),
    )


def _lifecycle_group(sub: SubParsers) -> None:
    command_group(
        sub,
        "lifecycle",
        "asset lifecycle and portfolio value",
        (
            _R(
                "show",
                "one asset's age, remaining life and book value",
                "lifecycle",
                _LIFECYCLE,
                lifecycle.asset_lifecycle,
                (_F("asset_code"), _AS_OF),
            ),
            _R(
                "events",
                "merged inspection/fault/valuation/repowering timeline",
                "lifecycle_events",
                ["asset", "site", "count"],
                lifecycle.asset_events,
                (_F("asset_code"),),
            ),
            report_command(
                "report",
                "portfolio book value by site and kind",
                "portfolio_value",
                lifecycle.portfolio_value,
                (_AS_OF, _F("--site", kw="site_code")),
                negative="flagged",
            ),
            report_command(
                "end-of-life",
                "assets past useful life; exits 1 while any are due",
                "end_of_life",
                lifecycle.end_of_life_report,
                (
                    _AS_OF,
                    _F("--site", kw="site_code"),
                    _F("--within-months", type=int, default=0),
                ),
                negative="count",
            ),
        ),
    )


def register(sub: SubParsers) -> None:
    _valuation_group(sub)
    _repower_group(sub)
    _lifecycle_group(sub)
