"""CLI for insurance policies and claims against them."""

from __future__ import annotations

from solvara import cli_common as cc
from solvara import insurance, insurance_claims
from solvara.units import parse_money_cents, parse_optional_money_cents

_POLICY: cc.Columns = [
    "code",
    "site",
    "asset",
    "insurer",
    "kind",
    "status",
    "starts_on",
    "ends_on",
    "premium_usd",
    "deductible_cents",
    "cover_limit_usd",
    "remaining_cents",
    "in_force",
]
_CLAIM: cc.Columns = [
    "code",
    "policy",
    "title",
    "status",
    "claimed_usd",
    "approved_cents",
    "deductible_cents",
    "net_payable_usd",
    "submitted_by",
    "decided_by",
]
_E, _L, _A, _C = cc.entity_handler, cc.list_handler, cc.arg, cc.CODE_ARG


def _policy_group(sub: cc.SubParsers) -> None:
    cc.command_group(
        sub,
        "policy",
        "insurance policies",
        (
            (
                "add",
                "add an active insurance policy",
                _E(
                    "policy",
                    _POLICY,
                    lambda a, s, u: insurance.add_policy(
                        s,
                        u,
                        code=a.code,
                        site_code=a.site,
                        asset_code=a.asset,
                        insurer=a.insurer,
                        kind=a.kind,
                        starts_on=a.starts_on,
                        ends_on=a.ends_on,
                        premium_cents=parse_money_cents(a.premium_usd, "premium"),
                        deductible_cents=parse_money_cents(a.deductible_usd, "deductible"),
                        cover_limit_cents=parse_money_cents(a.cover_limit_usd, "cover_limit"),
                    ),
                ),
                (
                    _C,
                    _A("--site"),
                    _A("--asset"),
                    _A("--insurer", required=True),
                    _A("--kind", choices=insurance.POLICY_KINDS, required=True),
                    _A("--starts-on", required=True),
                    _A("--ends-on", required=True),
                    _A("--premium-usd", required=True),
                    _A("--deductible-usd", default="0"),
                    _A("--cover-limit-usd", required=True),
                ),
            ),
            (
                "list",
                "list insurance policies with remaining cover",
                _L(
                    "policies",
                    _POLICY,
                    lambda a, s: insurance.list_policies(
                        s,
                        as_of=a.as_of,
                        site_code=a.site,
                        asset_code=a.asset,
                        kind=a.kind,
                        status=a.status,
                    ),
                ),
                (
                    cc.AS_OF_ARG,
                    _A("--site"),
                    _A("--asset"),
                    _A("--kind", choices=insurance.POLICY_KINDS),
                    _A("--status", choices=insurance.POLICY_STATUSES),
                ),
            ),
            (
                "show",
                "show one insurance policy",
                cc.read_handler(
                    "policy", _POLICY, lambda a, s: insurance.get_policy(s, a.code, as_of=a.as_of)
                ),
                (_C, cc.AS_OF_ARG),
            ),
            (
                "status",
                "void or expire an insurance policy",
                _E(
                    "policy",
                    _POLICY,
                    lambda a, s, u: insurance.set_policy_status(s, u, a.code, a.status, on=a.on),
                ),
                (_C, _A("status", choices=insurance.POLICY_STATUSES), _A("--on")),
            ),
            (
                "expiring",
                "active policies ending soon or already lapsed",
                cc.report_handler(
                    "expiring",
                    lambda a, s: insurance.expiring_policies(
                        s, as_of=a.as_of, within_days=a.within_days
                    ),
                    lambda r: r["lapsed_count"] > 0,
                ),
                (cc.AS_OF_ARG, cc.WITHIN_DAYS_ARG),
            ),
            (
                "coverage",
                "uninsured operating assets and liability gaps",
                cc.report_handler(
                    "coverage",
                    lambda a, s: insurance.coverage_report(s, as_of=a.as_of),
                    lambda r: r["uninsured_count"] > 0 or len(r["sites_without_liability"]) > 0,
                ),
                (cc.AS_OF_ARG,),
            ),
        ),
    )


def _claim_group(sub: cc.SubParsers) -> None:
    cc.command_group(
        sub,
        "insclaim",
        "insurance claims",
        (
            (
                "add",
                "draft an insurance claim",
                _E(
                    "insclaim",
                    _CLAIM,
                    lambda a, s, u: insurance_claims.add_claim(
                        s,
                        u,
                        code=a.code,
                        policy_code=a.policy,
                        title=a.title,
                        claimed_cents=parse_money_cents(a.claimed_usd, "claimed"),
                        incident_ref=a.incident_ref or "",
                    ),
                ),
                (
                    _C,
                    _A("--policy", required=True),
                    _A("--title", required=True),
                    _A("--claimed-usd", required=True),
                    _A("--incident-ref"),
                ),
            ),
            (
                "list",
                "list insurance claims",
                _L(
                    "insclaims",
                    _CLAIM,
                    lambda a, s: insurance_claims.list_claims(
                        s, policy_code=a.policy, status=a.status
                    ),
                ),
                (_A("--policy"), _A("--status", choices=insurance_claims.CLAIM_STATUSES)),
            ),
            (
                "show",
                "show one insurance claim",
                cc.read_handler(
                    "insclaim", _CLAIM, lambda a, s: insurance_claims.get_claim(s, a.code)
                ),
                (_C,),
            ),
            (
                "submit",
                "submit inside the policy window",
                _E(
                    "insclaim",
                    _CLAIM,
                    lambda a, s, u: insurance_claims.submit_claim(s, u, a.code, on=a.on),
                ),
                (_C, _A("--on", required=True)),
            ),
            (
                "approve",
                "approve a submitted claim (deductible applied)",
                _E(
                    "insclaim",
                    _CLAIM,
                    lambda a, s, u: insurance_claims.decide_claim(
                        s,
                        u,
                        a.code,
                        approve=True,
                        decided_on=a.on,
                        approved_cents=parse_optional_money_cents(a.approved_usd, "approved"),
                        note=a.note or "",
                    ),
                ),
                (_C, _A("--on", required=True), _A("--approved-usd"), cc.NOTE_ARG),
            ),
            (
                "reject",
                "reject a submitted claim",
                _E(
                    "insclaim",
                    _CLAIM,
                    lambda a, s, u: insurance_claims.decide_claim(
                        s, u, a.code, approve=False, decided_on=a.on, note=a.note or ""
                    ),
                ),
                (_C, _A("--on", required=True), cc.NOTE_ARG),
            ),
            (
                "settle",
                "settle an approved claim",
                _E(
                    "insclaim",
                    _CLAIM,
                    lambda a, s, u: insurance_claims.settle_claim(s, u, a.code, on=a.on),
                ),
                (_C, _A("--on")),
            ),
            (
                "ageing",
                "open claims by age bucket",
                cc.report_handler(
                    "ageing",
                    lambda a, s: insurance_claims.ageing_report(s, as_of=a.as_of),
                    lambda r: r["stale_count"] > 0,
                ),
                (cc.AS_OF_ARG,),
            ),
            (
                "withdraw",
                "withdraw a draft or submitted claim",
                _E(
                    "insclaim",
                    _CLAIM,
                    lambda a, s, u: insurance_claims.withdraw_claim(s, u, a.code),
                ),
                (_C,),
            ),
        ),
    )


def register(sub: cc.SubParsers) -> None:
    _policy_group(sub)
    _claim_group(sub)
