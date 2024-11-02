"""CLI for work-order cost entries and rollups."""

from __future__ import annotations

from solvara import cli_common as cc
from solvara import cost_reports, cost_variance, costing
from solvara.units import (
    parse_milliunits,
    parse_money_cents,
    parse_optional_money_cents,
    parse_percent_bp,
)

_COST: cc.Columns = [
    "code",
    "work_order",
    "contractor",
    "kind",
    "description",
    "quantity",
    "unit_rate_usd",
    "amount_usd",
    "status",
    "incurred_on",
]

_REQ = cc.REQUIRED
_E, _L, _S, _A, _C = (cc.entity_handler, cc.list_handler, cc.show_handler, cc.arg, cc.CODE_ARG)


def register(sub: cc.SubParsers) -> None:
    cc.command_group(
        sub,
        "cost",
        "work-order cost entries and rollups",
        (
            (
                "add",
                "add an estimated or actual cost entry",
                _E(
                    "cost_entry",
                    _COST,
                    lambda a, s, u: costing.add_cost(
                        s,
                        u,
                        code=a.code,
                        work_order_code=a.work_order,
                        kind=a.kind,
                        description=a.description,
                        quantity_milli=parse_milliunits(a.quantity, "quantity"),
                        unit_rate_cents=parse_money_cents(a.unit_rate_usd, "unit_rate"),
                        incurred_on=a.incurred_on,
                        contractor_code=a.contractor,
                        status=a.status,
                    ),
                ),
                (
                    _C,
                    cc.WORK_ORDER_ARG,
                    _A("--kind", choices=costing.COST_KINDS, **_REQ),
                    _A("--description", **_REQ),
                    _A("--quantity", **_REQ),
                    _A("--unit-rate-usd", **_REQ),
                    _A("--incurred-on", **_REQ),
                    _A("--contractor"),
                    _A("--status", choices=("estimated", "actual"), default="estimated"),
                ),
            ),
            (
                "list",
                "list cost entries",
                _L(
                    "cost_entries",
                    _COST,
                    lambda a, s: costing.list_costs(
                        s,
                        work_order_code=a.work_order,
                        contractor_code=a.contractor,
                        status=a.status,
                        kind=a.kind,
                    ),
                ),
                (
                    _A("--work-order"),
                    _A("--contractor"),
                    _A("--status", choices=costing.COST_STATUSES),
                    _A("--kind", choices=costing.COST_KINDS),
                ),
            ),
            ("show", "show one cost entry", _S("cost_entry", _COST, costing.get_cost), (_C,)),
            (
                "actualize",
                "turn an estimate into an actual, optionally repriced",
                _E(
                    "cost_entry",
                    _COST,
                    lambda a, s, u: costing.actualize_cost(
                        s,
                        u,
                        a.code,
                        quantity_milli=parse_milliunits(a.quantity, "quantity")
                        if a.quantity
                        else None,
                        unit_rate_cents=parse_optional_money_cents(a.unit_rate_usd, "unit_rate"),
                        incurred_on=a.incurred_on,
                    ),
                ),
                (_C, _A("--quantity"), _A("--unit-rate-usd"), _A("--incurred-on")),
            ),
            (
                "approve",
                "approve an actual cost (second person)",
                _E("cost_entry", _COST, lambda a, s, u: costing.approve_cost(s, u, a.code)),
                (_C,),
            ),
            (
                "void",
                "void an estimated or actual cost entry",
                _E("cost_entry", _COST, lambda a, s, u: costing.void_cost(s, u, a.code)),
                (_C,),
            ),
            (
                "summary",
                "estimated vs actual vs approved for a work order",
                cc.report_handler(
                    "summary",
                    lambda a, s: costing.work_order_costs(s, a.code),
                ),
                (_C,),
            ),
            (
                "report",
                "period costs by kind, status and contractor",
                cc.report_handler(
                    "report",
                    lambda a, s: cost_reports.cost_report(
                        s, from_on=a.from_on, to_on=a.to_on, site_code=a.site
                    ),
                ),
                (
                    _A("--from", dest="from_on", **_REQ),
                    _A("--to", dest="to_on", **_REQ),
                    _A("--site"),
                ),
            ),
            (
                "variance",
                "estimated vs actual variance by kind, contractor and site",
                cc.report_handler(
                    "variance",
                    lambda a, s: cost_variance.cost_variance(
                        s,
                        from_on=a.from_on,
                        to_on=a.to_on,
                        site_code=a.site,
                        threshold_bp=parse_percent_bp(a.threshold_percent, "threshold_percent"),
                        top=a.top,
                    ),
                    negative="over_threshold",
                ),
                (
                    _A("--from", dest="from_on", **_REQ),
                    _A("--to", dest="to_on", **_REQ),
                    _A("--site"),
                    _A("--threshold-percent", default="10"),
                    _A("--top", type=int, default=5),
                ),
            ),
        ),
    )
