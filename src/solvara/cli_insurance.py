"""CLI for insurance policies and claims against them."""

from __future__ import annotations

from solvara import cli_common as cc
from solvara import cli_fields as cf
from solvara import insurance, insurance_claims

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
_F, _E, _L, _R = cf.field, cf.entity_command, cf.list_command, cf.read_command


def _policy_group(sub: cc.SubParsers) -> None:
    cc.command_group(
        sub,
        "policy",
        "insurance policies",
        (
            _E(
                "add",
                "add an active insurance policy",
                "policy",
                _POLICY,
                insurance.add_policy,
                (
                    _F("code"),
                    _F("--site", kw="site_code"),
                    _F("--asset", kw="asset_code"),
                    _F("--insurer", **cf.REQ),
                    _F("--kind", choices=insurance.POLICY_KINDS, **cf.REQ),
                    _F("--starts-on", **cf.REQ),
                    _F("--ends-on", **cf.REQ),
                    _F("--premium-usd", kw="premium_cents", conv=cf.money("premium"), **cf.REQ),
                    _F(
                        "--deductible-usd",
                        kw="deductible_cents",
                        conv=cf.money("deductible"),
                        default="0",
                    ),
                    _F(
                        "--cover-limit-usd",
                        kw="cover_limit_cents",
                        conv=cf.money("cover_limit"),
                        **cf.REQ,
                    ),
                ),
            ),
            _L(
                "list",
                "list insurance policies with remaining cover",
                "policies",
                _POLICY,
                insurance.list_policies,
                (
                    _F("--as-of", **cf.REQ),
                    _F("--site", kw="site_code"),
                    _F("--asset", kw="asset_code"),
                    _F("--kind", choices=insurance.POLICY_KINDS),
                    _F("--status", choices=insurance.POLICY_STATUSES),
                ),
            ),
            _R(
                "show",
                "show one insurance policy",
                "policy",
                _POLICY,
                insurance.get_policy,
                (_F("code"), _F("--as-of", **cf.REQ)),
            ),
            _E(
                "status",
                "void or expire an insurance policy",
                "policy",
                _POLICY,
                insurance.set_policy_status,
                (
                    _F("code"),
                    _F("status", choices=insurance.POLICY_STATUSES),
                    _F("--on"),
                ),
            ),
            cf.report_command(
                "expiring",
                "active policies ending soon or already lapsed",
                "expiring",
                insurance.expiring_policies,
                (_F("--as-of", **cf.REQ), _F("--within-days", type=int, default=90)),
                negative=lambda r: r["lapsed_count"] > 0,
            ),
            cf.report_command(
                "coverage",
                "uninsured operating assets and liability gaps",
                "coverage",
                insurance.coverage_report,
                (_F("--as-of", **cf.REQ),),
                negative=lambda r: r["uninsured_count"] > 0
                or len(r["sites_without_liability"]) > 0,
            ),
        ),
    )


def _claim_group(sub: cc.SubParsers) -> None:
    cc.command_group(
        sub,
        "insclaim",
        "insurance claims",
        (
            _E(
                "add",
                "draft an insurance claim",
                "insclaim",
                _CLAIM,
                insurance_claims.add_claim,
                (
                    _F("code"),
                    _F("--policy", kw="policy_code", **cf.REQ),
                    _F("--title", **cf.REQ),
                    _F("--claimed-usd", kw="claimed_cents", conv=cf.money("claimed"), **cf.REQ),
                    _F("--incident-ref", conv=cf.or_empty),
                ),
            ),
            _L(
                "list",
                "list insurance claims",
                "insclaims",
                _CLAIM,
                insurance_claims.list_claims,
                (
                    _F("--policy", kw="policy_code"),
                    _F("--status", choices=insurance_claims.CLAIM_STATUSES),
                ),
            ),
            _R(
                "show",
                "show one insurance claim",
                "insclaim",
                _CLAIM,
                insurance_claims.get_claim,
                (_F("code"),),
            ),
            _E(
                "submit",
                "submit inside the policy window",
                "insclaim",
                _CLAIM,
                insurance_claims.submit_claim,
                (_F("code"), _F("--on", **cf.REQ)),
            ),
            _E(
                "approve",
                "approve a submitted claim (deductible applied)",
                "insclaim",
                _CLAIM,
                insurance_claims.decide_claim,
                (
                    _F("code"),
                    cf.const("approve", True),
                    _F("--on", kw="decided_on", **cf.REQ),
                    _F("--approved-usd", kw="approved_cents", conv=cf.opt_money("approved")),
                    _F("--note", conv=cf.or_empty),
                ),
            ),
            _E(
                "reject",
                "reject a submitted claim",
                "insclaim",
                _CLAIM,
                insurance_claims.decide_claim,
                (
                    _F("code"),
                    cf.const("approve", False),
                    _F("--on", kw="decided_on", **cf.REQ),
                    _F("--note", conv=cf.or_empty),
                ),
            ),
            _E(
                "settle",
                "settle an approved claim",
                "insclaim",
                _CLAIM,
                insurance_claims.settle_claim,
                (_F("code"), _F("--on")),
            ),
            cf.report_command(
                "ageing",
                "open claims by age bucket",
                "ageing",
                insurance_claims.ageing_report,
                (_F("--as-of", **cf.REQ),),
                negative=lambda r: r["stale_count"] > 0,
            ),
            _E(
                "withdraw",
                "withdraw a draft or submitted claim",
                "insclaim",
                _CLAIM,
                insurance_claims.withdraw_claim,
                (_F("code"),),
            ),
        ),
    )


def register(sub: cc.SubParsers) -> None:
    _policy_group(sub)
    _claim_group(sub)
