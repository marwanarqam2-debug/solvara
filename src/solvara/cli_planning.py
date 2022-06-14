"""CLI for preventive maintenance plans."""

from __future__ import annotations

from solvara import cli_common as cc
from solvara import planning as pl
from solvara.maintenance import PRIORITIES
from solvara.units import parse_milliunits

_PLAN: cc.Columns = [
    "code",
    "asset",
    "site",
    "title",
    "interval_days",
    "interval_months",
    "starts_on",
    "ends_on",
    "lead_days",
    "priority",
    "estimated_hours",
    "status",
]
_E, _L, _S, _A = cc.entity_handler, cc.list_handler, cc.show_handler, cc.arg
_C = cc.CODE_ARG
_REQ = {"required": True}


def register(sub: cc.SubParsers) -> None:
    cc.command_group(
        sub,
        "plan",
        "preventive maintenance plans",
        (
            (
                "add",
                "create a maintenance plan",
                _E(
                    "plan",
                    _PLAN,
                    lambda a, s, u: pl.add_plan(
                        s,
                        u,
                        code=a.code,
                        asset_code=a.asset,
                        title=a.title,
                        starts_on=a.starts_on,
                        interval_days=a.interval_days,
                        interval_months=a.interval_months,
                        ends_on=a.ends_on,
                        lead_days=a.lead_days,
                        priority=a.priority,
                        requires_permit=a.requires_permit,
                        estimated_hours_milli=parse_milliunits(
                            a.estimated_hours, "estimated_hours"
                        ),
                        assigned_to=a.assigned_to or "",
                    ),
                ),
                (
                    _C,
                    _A("--asset", **_REQ),
                    _A("--title", **_REQ),
                    _A("--starts-on", **_REQ),
                    _A("--interval-days", type=int),
                    _A("--interval-months", type=int),
                    _A("--ends-on"),
                    _A("--lead-days", type=int, default=7),
                    _A("--priority", choices=PRIORITIES, default="normal"),
                    _A("--requires-permit", action="store_true"),
                    _A("--estimated-hours", default="0"),
                    _A("--assigned-to"),
                ),
            ),
            (
                "list",
                "list maintenance plans",
                _L(
                    "plans",
                    _PLAN,
                    lambda a, s: pl.list_plans(
                        s, asset_code=a.asset, site_code=a.site, status=a.status
                    ),
                ),
                (_A("--asset"), _A("--site"), _A("--status", choices=pl.PLAN_STATUSES)),
            ),
            ("show", "show one plan with occurrence counts", _S("plan", [], pl.get_plan), (_C,)),
            (
                "status",
                "pause, resume or end a plan",
                _E("plan", _PLAN, lambda a, s, u: pl.set_plan_status(s, u, a.code, a.status)),
                (_C, _A("status", choices=pl.PLAN_STATUSES)),
            ),
            (
                "generate",
                "materialise occurrences to a horizon date",
                _E(
                    "generation",
                    [],
                    lambda a, s, u: pl.generate_occurrences(
                        s, u, a.code, horizon_end=a.horizon_end
                    ),
                ),
                (_C, _A("--horizon-end", **_REQ)),
            ),
            (
                "due",
                "open occurrences due soon or overdue",
                _E(
                    "due",
                    [],
                    lambda a, s, u: pl.due_report(
                        s, as_of=a.as_of, within_days=a.within_days, site_code=a.site
                    ),
                ),
                (_A("--as-of", **_REQ), _A("--within-days", type=int, default=30), _A("--site")),
            ),
            (
                "compliance",
                "preventive compliance as of a date",
                _E(
                    "compliance",
                    [],
                    lambda a, s, u: pl.compliance_report(s, as_of=a.as_of, site_code=a.site),
                ),
                (_A("--as-of", **_REQ), _A("--site")),
            ),
            (
                "workload",
                "estimated preventive hours by due month",
                _E(
                    "workload",
                    [],
                    lambda a, s, u: pl.workload_forecast(
                        s, from_month=a.from_month, months=a.months, site_code=a.site
                    ),
                ),
                (_A("--from-month", **_REQ), _A("--months", type=int, default=6), _A("--site")),
            ),
            (
                "skip",
                "skip one open occurrence by work order code",
                _E("occurrence", [], lambda a, s, u: pl.skip_occurrence(s, u, a.work_order)),
                (_A("work_order"),),
            ),
        ),
    )
