"""CLI for price indices, escalation clauses, disputes, adjustments."""

from __future__ import annotations

from solvara import cli_common as cc
from solvara import disputes as dp
from solvara import indexation as ix
from solvara.units import parse_milliunits, parse_money_cents, parse_price_cents_per_kwh

_IDX: cc.Columns = ["code", "name", "publisher", "values", "first_period", "last_period"]
_CLAUSE: cc.Columns = [
    "code",
    "contract",
    "index",
    "base_period",
    "cap_bp",
    "floor_bp",
    "applies_to",
    "status",
]
_DISPUTE: cc.Columns = ["code", "settlement", "status", "disputed_usd", "raised_by", "reviewed_by"]
_ADJ: cc.Columns = [
    "code",
    "billing_period",
    "dispute",
    "kind",
    "amount_usd",
    "status",
    "created_by",
]
_E, _L, _S, _A = cc.entity_handler, cc.list_handler, cc.show_handler, cc.arg
_C = cc.CODE_ARG
_REQ = {"required": True}


def register(sub: cc.SubParsers) -> None:
    cc.command_group(
        sub,
        "index",
        "price indices",
        (
            (
                "add",
                "create a price index",
                _E(
                    "index",
                    _IDX[:3],
                    lambda a, s, u: ix.add_index(
                        s, u, code=a.code, name=a.name, publisher=a.publisher or ""
                    ),
                ),
                (_C, _A("name"), _A("--publisher")),
            ),
            (
                "list",
                "list price indices",
                _L("indices", _IDX, lambda a, s: ix.list_indices(s)),
                (),
            ),
            (
                "value-add",
                "record one monthly index value",
                _E(
                    "index_value",
                    [],
                    lambda a, s, u: ix.record_value(
                        s,
                        u,
                        index_code=a.code,
                        period=a.period,
                        value_milli=parse_milliunits(a.value, "value"),
                    ),
                ),
                (_C, _A("period"), _A("value")),
            ),
            (
                "values",
                "list index values with month change",
                _L(
                    "values",
                    ["index", "period", "value", "change_bp"],
                    lambda a, s: ix.list_values(s, a.code),
                ),
                (_C,),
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
                _E(
                    "clause",
                    _CLAUSE,
                    lambda a, s, u: ix.add_clause(
                        s,
                        u,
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
                    _C,
                    _A("--contract", **_REQ),
                    _A("--index", **_REQ),
                    _A("--base-period", **_REQ),
                    _A("--applies-to", choices=ix.APPLIES_TO, default="fixed_fee"),
                    _A("--cap-bp", type=int),
                    _A("--floor-bp", type=int),
                ),
            ),
            (
                "list",
                "list escalation clauses",
                _L(
                    "clauses",
                    _CLAUSE,
                    lambda a, s: ix.list_clauses(s, contract_code=a.contract, status=a.status),
                ),
                (_A("--contract"), _A("--status", choices=ix.CLAUSE_STATUSES)),
            ),
            ("show", "show one escalation clause", _S("clause", _CLAUSE, ix.get_clause), (_C,)),
            (
                "end",
                "end an escalation clause",
                _E("clause", _CLAUSE, lambda a, s, u: ix.end_clause(s, u, a.code)),
                (_C,),
            ),
            (
                "evaluate",
                "evaluate a clause for one period",
                _E(
                    "evaluation",
                    [],
                    lambda a, s, u: ix.evaluate_clause(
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
                    _C,
                    _A("--period", **_REQ),
                    _A("--base-amount-usd"),
                    _A("--base-price-usd-per-kwh"),
                ),
            ),
            (
                "schedule",
                "month-by-month clause evaluation",
                _E(
                    "schedule", [], lambda a, s, u: ix.clause_schedule(s, a.code, periods=a.periods)
                ),
                (_C, _A("--periods", type=int, default=12)),
            ),
            (
                "fee",
                "fixed fee for a contract period start",
                _E(
                    "fee",
                    [],
                    lambda a, s, u: ix.contract_fee_for_period(s, a.contract, a.period_start),
                ),
                (_A("--contract", **_REQ), _A("--period-start", **_REQ)),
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
                _E(
                    "dispute",
                    _DISPUTE,
                    lambda a, s, u: dp.raise_dispute(
                        s,
                        u,
                        code=a.code,
                        settlement_code=a.settlement,
                        reason=a.reason,
                        disputed_cents=parse_money_cents(a.disputed_usd, "disputed"),
                    ),
                ),
                (
                    _C,
                    _A("--settlement", **_REQ),
                    _A("--reason", **_REQ),
                    _A("--disputed-usd", **_REQ),
                ),
            ),
            (
                "list",
                "list settlement disputes",
                _L(
                    "disputes",
                    _DISPUTE,
                    lambda a, s: dp.list_disputes(s, settlement_code=a.settlement, status=a.status),
                ),
                (_A("--settlement"), _A("--status", choices=dp.DISPUTE_STATUSES)),
            ),
            ("show", "show one dispute", _S("dispute", _DISPUTE, dp.get_dispute), (_C,)),
            (
                "review",
                "start review (not the raiser)",
                _E("dispute", _DISPUTE, lambda a, s, u: dp.review_dispute(s, u, a.code)),
                (_C,),
            ),
            (
                "accept",
                "accept a dispute under review",
                _E(
                    "dispute",
                    _DISPUTE,
                    lambda a, s, u: dp.decide_dispute(
                        s, u, a.code, accept=True, resolution=a.resolution
                    ),
                ),
                (_C, _A("--resolution", **_REQ)),
            ),
            (
                "reject",
                "reject a dispute under review",
                _E(
                    "dispute",
                    _DISPUTE,
                    lambda a, s, u: dp.decide_dispute(
                        s, u, a.code, accept=False, resolution=a.resolution
                    ),
                ),
                (_C, _A("--resolution", **_REQ)),
            ),
            (
                "resolve",
                "close with the adjustment granted",
                _E(
                    "dispute",
                    _DISPUTE,
                    lambda a, s, u: dp.resolve_dispute(
                        s,
                        u,
                        a.code,
                        adjustment_cents=parse_money_cents(a.adjustment_usd, "adjustment"),
                    ),
                ),
                (_C, _A("--adjustment-usd", **_REQ)),
            ),
            (
                "summary",
                "open dispute exposure",
                _E("summary", [], lambda a, s, u: dp.dispute_summary(s)),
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
                _E(
                    "adjustment",
                    _ADJ,
                    lambda a, s, u: dp.add_adjustment(
                        s,
                        u,
                        code=a.code,
                        billing_period_code=a.billing_period,
                        kind=a.kind,
                        amount_cents=parse_money_cents(a.amount_usd, "amount"),
                        reason=a.reason,
                        dispute_code=a.dispute,
                    ),
                ),
                (
                    _C,
                    _A("--billing-period", **_REQ),
                    _A("--kind", choices=dp.ADJUSTMENT_KINDS, **_REQ),
                    _A("--amount-usd", **_REQ),
                    _A("--reason", **_REQ),
                    _A("--dispute"),
                ),
            ),
            (
                "list",
                "list billing adjustments",
                _L(
                    "adjustments",
                    _ADJ,
                    lambda a, s: dp.list_adjustments(
                        s, billing_period_code=a.billing_period, status=a.status
                    ),
                ),
                (_A("--billing-period"), _A("--status", choices=dp.ADJUSTMENT_STATUSES)),
            ),
            ("show", "show one adjustment", _S("adjustment", _ADJ, dp.get_adjustment), (_C,)),
            (
                "approve",
                "approve an adjustment (not the creator)",
                _E("adjustment", _ADJ, lambda a, s, u: dp.approve_adjustment(s, u, a.code)),
                (_C,),
            ),
            (
                "reject",
                "reject an adjustment",
                _E("adjustment", _ADJ, lambda a, s, u: dp.reject_adjustment(s, u, a.code)),
                (_C,),
            ),
            (
                "apply",
                "apply an approved adjustment to the period",
                _E("adjustment", [], lambda a, s, u: dp.apply_adjustment(s, u, a.code)),
                (_C,),
            ),
        ),
    )
