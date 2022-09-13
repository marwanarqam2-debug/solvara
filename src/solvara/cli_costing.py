"""CLI for contractors, assignments and work-order costing."""

from __future__ import annotations

import argparse
from collections.abc import Callable

from solvara import assignments, contractors, cost_reports, costing
from solvara import cli_common as cc
from solvara.render import Payload, kv
from solvara.store import Store
from solvara.units import (
    parse_milliunits,
    parse_money_cents,
    parse_optional_money_cents,
    parse_percent_bp,
)

_CONTRACTOR: cc.Columns = [
    "code",
    "name",
    "kind",
    "status",
    "day_rate_usd",
    "hourly_rate_usd",
    "insurance_expiry_on",
    "rating_bp",
    "open_assignments",
    "approved_cents",
]
_ASSIGNMENT: cc.Columns = [
    "code",
    "work_order",
    "contractor",
    "asset",
    "site",
    "role",
    "starts_on",
    "ends_on",
    "status",
]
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
_REQ = {"required": True}
_E, _L, _S, _A, _C = (cc.entity_handler, cc.list_handler, cc.show_handler, cc.arg, cc.CODE_ARG)
_AS_OF = _A("--as-of", **_REQ)


def _rating(text: str | None) -> int | None:
    return parse_percent_bp(text, "rating_percent") if text else None


def _report(
    key: str,
    build: Callable[[argparse.Namespace, Store], Payload],
    negative: str | None = None,
) -> cc.HandlerFn:
    """Read-only report handler; exit 1 when the negative flag is set."""

    def handler(args: argparse.Namespace, store: Store) -> tuple[Payload, list[str], int]:
        result = build(args, store)
        status = 1 if negative and result.get(negative) else 0
        return {key: result}, kv(result, cc.all_keys(result)), status

    return handler


def register(sub: cc.SubParsers) -> None:
    cc.command_group(
        sub,
        "contractor",
        "external contractors and rates",
        (
            (
                "add",
                "add a contractor",
                _E(
                    "contractor",
                    _CONTRACTOR,
                    lambda a, s, u: contractors.add_contractor(
                        s,
                        u,
                        code=a.code,
                        name=a.name,
                        kind=a.kind,
                        contact_email=a.contact_email,
                        day_rate_cents=parse_optional_money_cents(a.day_rate_usd, "day_rate") or 0,
                        hourly_rate_cents=parse_optional_money_cents(
                            a.hourly_rate_usd, "hourly_rate"
                        )
                        or 0,
                        insurance_expiry_on=a.insurance_expiry_on,
                        rating_bp=_rating(a.rating_percent),
                    ),
                ),
                (
                    _C,
                    _A("--name", **_REQ),
                    _A("--kind", choices=contractors.CONTRACTOR_KINDS, **_REQ),
                    _A("--contact-email"),
                    _A("--day-rate-usd"),
                    _A("--hourly-rate-usd"),
                    _A("--insurance-expiry-on"),
                    _A("--rating-percent"),
                ),
            ),
            (
                "list",
                "list contractors",
                _L(
                    "contractors",
                    _CONTRACTOR,
                    lambda a, s: contractors.list_contractors(s, kind=a.kind, status=a.status),
                ),
                (
                    _A("--kind", choices=contractors.CONTRACTOR_KINDS),
                    _A("--status", choices=contractors.CONTRACTOR_STATUSES),
                ),
            ),
            (
                "show",
                "show one contractor",
                _S("contractor", _CONTRACTOR, contractors.get_contractor),
                (_C,),
            ),
            (
                "status",
                "suspend, reactivate or terminate a contractor",
                cc.status_handler("contractor", contractors.set_contractor_status),
                (_C, _A("status", choices=contractors.CONTRACTOR_STATUSES)),
            ),
            (
                "update",
                "amend rates, contact, insurance or rating",
                _E(
                    "contractor",
                    _CONTRACTOR,
                    lambda a, s, u: contractors.update_contractor(
                        s,
                        u,
                        a.code,
                        contact_email=a.contact_email,
                        day_rate_cents=parse_optional_money_cents(a.day_rate_usd, "day_rate"),
                        hourly_rate_cents=parse_optional_money_cents(
                            a.hourly_rate_usd, "hourly_rate"
                        ),
                        insurance_expiry_on=a.insurance_expiry_on,
                        rating_bp=_rating(a.rating_percent),
                        clear_insurance=a.clear_insurance,
                        clear_rating=a.clear_rating,
                    ),
                ),
                (
                    _C,
                    _A("--contact-email"),
                    _A("--day-rate-usd"),
                    _A("--hourly-rate-usd"),
                    _A("--insurance-expiry-on"),
                    _A("--rating-percent"),
                    _A("--clear-insurance", action="store_true"),
                    _A("--clear-rating", action="store_true"),
                ),
            ),
            (
                "performance",
                "assignments, completion, on-time and cost variance",
                _report(
                    "performance",
                    lambda a, s: cost_reports.contractor_performance(s, a.code, as_of=a.as_of),
                ),
                (_C, _AS_OF),
            ),
            (
                "expiring",
                "insurance expiring soon or already expired",
                _report(
                    "expiring",
                    lambda a, s: contractors.expiring_insurance(
                        s, as_of=a.as_of, within_days=a.within_days
                    ),
                    negative="expired_count",
                ),
                (_AS_OF, _A("--within-days", type=int, default=90)),
            ),
        ),
    )
    cc.command_group(
        sub,
        "assignment",
        "contractor assignments to work orders",
        (
            (
                "add",
                "assign a contractor to a work order",
                _E(
                    "assignment",
                    _ASSIGNMENT,
                    lambda a, s, u: assignments.add_assignment(
                        s,
                        u,
                        code=a.code,
                        work_order_code=a.work_order,
                        contractor_code=a.contractor,
                        role=a.role,
                        starts_on=a.starts_on,
                        ends_on=a.ends_on,
                    ),
                ),
                (
                    _C,
                    cc.WORK_ORDER_ARG,
                    _A("--contractor", **_REQ),
                    _A("--role", choices=assignments.ASSIGNMENT_ROLES, default="lead"),
                    _A("--starts-on", **_REQ),
                    _A("--ends-on"),
                ),
            ),
            (
                "list",
                "list assignments",
                _L(
                    "assignments",
                    _ASSIGNMENT,
                    lambda a, s: assignments.list_assignments(
                        s,
                        contractor_code=a.contractor,
                        work_order_code=a.work_order,
                        status=a.status,
                    ),
                ),
                (
                    _A("--contractor"),
                    _A("--work-order"),
                    _A("--status", choices=assignments.ASSIGNMENT_STATUSES),
                ),
            ),
            (
                "show",
                "show one assignment",
                _S("assignment", _ASSIGNMENT, assignments.get_assignment),
                (_C,),
            ),
            (
                "status",
                "complete or cancel an assignment",
                cc.status_handler("assignment", assignments.set_assignment_status),
                (_C, _A("status", choices=("completed", "cancelled"))),
            ),
        ),
    )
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
                _report(
                    "summary",
                    lambda a, s: costing.work_order_costs(s, a.code),
                ),
                (_C,),
            ),
            (
                "report",
                "period costs by kind, status and contractor",
                _report(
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
        ),
    )
