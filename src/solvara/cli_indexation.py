"""CLI for price indices, escalation clauses, disputes, adjustments."""

from __future__ import annotations

from solvara import cli_common as cc
from solvara import disputes, indexation
from solvara.units import parse_milliunits, parse_money_cents, parse_price_cents_per_kwh

_INDEX_COLUMNS: cc.Columns = ["code", "name", "publisher", "values", "first_period", "last_period"]
_CLAUSE_COLUMNS: cc.Columns = [
    "code",
    "contract",
    "index",
    "base_period",
    "cap_bp",
    "floor_bp",
    "applies_to",
    "status",
]
_DISPUTE_COLUMNS: cc.Columns = [
    "code",
    "settlement",
    "status",
    "disputed_usd",
    "raised_by",
    "reviewed_by",
]
_ADJUSTMENT_COLUMNS: cc.Columns = [
    "code",
    "billing_period",
    "dispute",
    "kind",
    "amount_usd",
    "status",
    "created_by",
]


def register(sub: cc.SubParsers) -> None:
    cc.command_group(
        sub,
        "index",
        "price indices",
        (
            (
                "add",
                "create a price index",
                cc.entity_handler(
                    "index",
                    _INDEX_COLUMNS[:3],
                    lambda a, s, actor: indexation.add_index(
                        s, actor, code=a.code, name=a.name, publisher=a.publisher or ""
                    ),
                ),
                (cc.CODE_ARG, cc.arg("name"), cc.arg("--publisher")),
            ),
            (
                "list",
                "list price indices",
                cc.list_handler("indices", _INDEX_COLUMNS, lambda a, s: indexation.list_indices(s)),
                (),
            ),
            (
                "value-add",
                "record one monthly index value",
                cc.entity_handler(
                    "index_value",
                    [],
                    lambda a, s, actor: indexation.record_value(
                        s,
                        actor,
                        index_code=a.code,
                        period=a.period,
                        value_milli=parse_milliunits(a.value, "value"),
                    ),
                ),
                (cc.CODE_ARG, cc.arg("period"), cc.arg("value")),
            ),
            (
                "values",
                "list index values with month change",
                cc.list_handler(
                    "values",
                    ["index", "period", "value", "change_bp"],
                    lambda a, s: indexation.list_values(s, a.code),
                ),
                (cc.CODE_ARG,),
            ),
        ),
    )
    cc.command_group(
        sub,
        "clause",
        "contract escalation clauses",
        (
            (
                "add",
                "bind a contract to an index",
                cc.entity_handler(
                    "clause",
                    _CLAUSE_COLUMNS,
                    lambda a, s, actor: indexation.add_clause(
                        s,
                        actor,
                        code=a.code,
                        contract_code=a.contract,
                        index_code=a.index,
                        base_period=a.base_period,
                        applies_to=a.applies_to,
                        cap_bp=a.cap_bp,
                        floor_bp=a.floor_bp,
                    ),
                ),
                (
                    cc.CODE_ARG,
                    cc.arg("--contract", required=True),
                    cc.arg("--index", required=True),
                    cc.arg("--base-period", required=True),
                    cc.arg("--applies-to", choices=indexation.APPLIES_TO, default="fixed_fee"),
                    cc.arg("--cap-bp", type=int),
                    cc.arg("--floor-bp", type=int),
                ),
            ),
            (
                "list",
                "list escalation clauses",
                cc.list_handler(
                    "clauses",
                    _CLAUSE_COLUMNS,
                    lambda a, s: indexation.list_clauses(
                        s, contract_code=a.contract, status=a.status
                    ),
                ),
                (
                    cc.arg("--contract"),
                    cc.arg("--status", choices=indexation.CLAUSE_STATUSES),
                ),
            ),
            (
                "show",
                "show one escalation clause",
                cc.show_handler("clause", _CLAUSE_COLUMNS, indexation.get_clause),
                (cc.CODE_ARG,),
            ),
            (
                "end",
                "end an escalation clause",
                cc.entity_handler(
                    "clause",
                    _CLAUSE_COLUMNS,
                    lambda a, s, actor: indexation.end_clause(s, actor, a.code),
                ),
                (cc.CODE_ARG,),
            ),
            (
                "evaluate",
                "evaluate a clause for one period",
                cc.entity_handler(
                    "evaluation",
                    [],
                    lambda a, s, actor: indexation.evaluate_clause(
                        s,
                        a.code,
                        period=a.period,
                        base_amount_cents=(
                            parse_money_cents(a.base_amount_usd, "base_amount")
                            if a.base_amount_usd
                            else None
                        ),
                        base_price_micro_cents=(
                            parse_price_cents_per_kwh(a.base_price_usd_per_kwh, "base_price")
                            if a.base_price_usd_per_kwh
                            else None
                        ),
                    ),
                ),
                (
                    cc.CODE_ARG,
                    cc.arg("--period", required=True),
                    cc.arg("--base-amount-usd"),
                    cc.arg("--base-price-usd-per-kwh"),
                ),
            ),
            (
                "schedule",
                "month-by-month clause evaluation",
                cc.entity_handler(
                    "schedule",
                    [],
                    lambda a, s, actor: indexation.clause_schedule(s, a.code, periods=a.periods),
                ),
                (cc.CODE_ARG, cc.arg("--periods", type=int, default=12)),
            ),
            (
                "fee",
                "fixed fee for a contract period start",
                cc.entity_handler(
                    "fee",
                    [],
                    lambda a, s, actor: indexation.contract_fee_for_period(
                        s, a.contract, a.period_start
                    ),
                ),
                (
                    cc.arg("--contract", required=True),
                    cc.arg("--period-start", required=True),
                ),
            ),
        ),
    )
    cc.command_group(
        sub,
        "dispute",
        "settlement disputes",
        (
            (
                "raise",
                "contest part of a finalized settlement",
                cc.entity_handler(
                    "dispute",
                    _DISPUTE_COLUMNS,
                    lambda a, s, actor: disputes.raise_dispute(
                        s,
                        actor,
                        code=a.code,
                        settlement_code=a.settlement,
                        reason=a.reason,
                        disputed_cents=parse_money_cents(a.disputed_usd, "disputed"),
                    ),
                ),
                (
                    cc.CODE_ARG,
                    cc.arg("--settlement", required=True),
                    cc.arg("--reason", required=True),
                    cc.arg("--disputed-usd", required=True),
                ),
            ),
            (
                "list",
                "list settlement disputes",
                cc.list_handler(
                    "disputes",
                    _DISPUTE_COLUMNS,
                    lambda a, s: disputes.list_disputes(
                        s, settlement_code=a.settlement, status=a.status
                    ),
                ),
                (
                    cc.arg("--settlement"),
                    cc.arg("--status", choices=disputes.DISPUTE_STATUSES),
                ),
            ),
            (
                "show",
                "show one dispute",
                cc.show_handler("dispute", _DISPUTE_COLUMNS, disputes.get_dispute),
                (cc.CODE_ARG,),
            ),
            (
                "review",
                "start review (not the raiser)",
                cc.entity_handler(
                    "dispute",
                    _DISPUTE_COLUMNS,
                    lambda a, s, actor: disputes.review_dispute(s, actor, a.code),
                ),
                (cc.CODE_ARG,),
            ),
            (
                "accept",
                "accept a dispute under review",
                cc.entity_handler(
                    "dispute",
                    _DISPUTE_COLUMNS,
                    lambda a, s, actor: disputes.decide_dispute(
                        s, actor, a.code, accept=True, resolution=a.resolution
                    ),
                ),
                (cc.CODE_ARG, cc.arg("--resolution", required=True)),
            ),
            (
                "reject",
                "reject a dispute under review",
                cc.entity_handler(
                    "dispute",
                    _DISPUTE_COLUMNS,
                    lambda a, s, actor: disputes.decide_dispute(
                        s, actor, a.code, accept=False, resolution=a.resolution
                    ),
                ),
                (cc.CODE_ARG, cc.arg("--resolution", required=True)),
            ),
            (
                "resolve",
                "close with the adjustment granted",
                cc.entity_handler(
                    "dispute",
                    _DISPUTE_COLUMNS,
                    lambda a, s, actor: disputes.resolve_dispute(
                        s,
                        actor,
                        a.code,
                        adjustment_cents=parse_money_cents(a.adjustment_usd, "adjustment"),
                    ),
                ),
                (cc.CODE_ARG, cc.arg("--adjustment-usd", required=True)),
            ),
            (
                "summary",
                "open dispute exposure",
                cc.entity_handler("summary", [], lambda a, s, actor: disputes.dispute_summary(s)),
                (),
            ),
        ),
    )
    cc.command_group(
        sub,
        "adjustment",
        "billing credit/debit notes",
        (
            (
                "add",
                "draft a credit or debit note",
                cc.entity_handler(
                    "adjustment",
                    _ADJUSTMENT_COLUMNS,
                    lambda a, s, actor: disputes.add_adjustment(
                        s,
                        actor,
                        code=a.code,
                        billing_period_code=a.billing_period,
                        kind=a.kind,
                        amount_cents=parse_money_cents(a.amount_usd, "amount"),
                        reason=a.reason,
                        dispute_code=a.dispute,
                    ),
                ),
                (
                    cc.CODE_ARG,
                    cc.arg("--billing-period", required=True),
                    cc.arg("--kind", choices=disputes.ADJUSTMENT_KINDS, required=True),
                    cc.arg("--amount-usd", required=True),
                    cc.arg("--reason", required=True),
                    cc.arg("--dispute"),
                ),
            ),
            (
                "list",
                "list billing adjustments",
                cc.list_handler(
                    "adjustments",
                    _ADJUSTMENT_COLUMNS,
                    lambda a, s: disputes.list_adjustments(
                        s, billing_period_code=a.billing_period, status=a.status
                    ),
                ),
                (
                    cc.arg("--billing-period"),
                    cc.arg("--status", choices=disputes.ADJUSTMENT_STATUSES),
                ),
            ),
            (
                "show",
                "show one adjustment",
                cc.show_handler("adjustment", _ADJUSTMENT_COLUMNS, disputes.get_adjustment),
                (cc.CODE_ARG,),
            ),
            (
                "approve",
                "approve an adjustment (not the creator)",
                cc.entity_handler(
                    "adjustment",
                    _ADJUSTMENT_COLUMNS,
                    lambda a, s, actor: disputes.approve_adjustment(s, actor, a.code),
                ),
                (cc.CODE_ARG,),
            ),
            (
                "reject",
                "reject an adjustment",
                cc.entity_handler(
                    "adjustment",
                    _ADJUSTMENT_COLUMNS,
                    lambda a, s, actor: disputes.reject_adjustment(s, actor, a.code),
                ),
                (cc.CODE_ARG,),
            ),
            (
                "apply",
                "apply an approved adjustment to the period",
                cc.entity_handler(
                    "adjustment",
                    [],
                    lambda a, s, actor: disputes.apply_adjustment(s, actor, a.code),
                ),
                (cc.CODE_ARG,),
            ),
        ),
    )
