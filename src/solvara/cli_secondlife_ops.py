"""Remaining battery second-life CLI command groups.

Split from cli_secondlife.py at the command-group seam; registered
by cli_secondlife.register after its own groups, preserving order.
"""

from __future__ import annotations

from solvara import secondlife_commercial as commercial
from solvara import secondlife_reports as reports
from solvara.cli_common import SubParsers
from solvara.cli_secondlife_fields import (
    _BATCH_FILTER,
    _BATCH_REQ,
    _DEPLOYMENT_FILTER,
    _DEPLOYMENT_REQ,
    _F,
    _NOTE,
    _ON,
    _PACK_FILTER,
    _PACK_REQ,
    _SITE_FILTER,
    _SITE_REQ,
    _WARRANTY_FILTER,
    _WARRANTY_REQ,
    REQ,
    _commercial_lines,
    _group,
    energy,
    lines_report_command,
    mass,
    money,
    opt,
    percent,
)


def register_ops(sub: SubParsers) -> None:
    _group(
        sub,
        "sldeployment",
        "second-life deployment",
        "sl_deployment",
        ["code", "batch", "site", "customer", "contracted_capacity_kwh", "status"],
        add=(
            commercial.add_deployment,
            (
                _F("code"),
                _BATCH_REQ,
                _SITE_REQ,
                _F("--customer", **REQ),
                _F(
                    "--contracted-capacity-kwh",
                    kw="contracted_capacity_wh",
                    conv=energy("contracted_capacity"),
                    **REQ,
                ),
                _F("--installed-on"),
                _NOTE,
            ),
        ),
        list_filters=(
            _BATCH_FILTER,
            _SITE_FILTER,
            _F("--status", choices=commercial.DEPLOYMENT_STATUSES),
        ),
        get_one=commercial.get_deployment,
        list_fn=commercial.list_deployments,
        status=(commercial.set_deployment_status, commercial.DEPLOYMENT_STATUSES, (_ON,)),
        extra=(
            lines_report_command(
                "report",
                "deployment, contract and warranty position",
                "sl_commercial_report",
                reports.commercial_report,
                (_F("--as-of"),),
                _commercial_lines,
                negative="has_commercial_concern",
            ),
        ),
    )
    _group(
        sub,
        "slcontract",
        "second-life contract",
        "sl_contract",
        ["code", "deployment", "kind", "counterparty", "ends_on", "status"],
        add=(
            commercial.add_contract,
            (
                _F("code"),
                _DEPLOYMENT_REQ,
                _F("--kind", choices=commercial.CONTRACT_KINDS, **REQ),
                _F("--counterparty", **REQ),
                _F("--starts-on", **REQ),
                _F("--ends-on", **REQ),
                _F("--price-usd", kw="price_cents", conv=money("price"), **REQ),
                _F(
                    "--deposit-usd",
                    kw="deposit_cents",
                    conv=opt(money("deposit"), 0),
                ),
                _NOTE,
            ),
        ),
        list_filters=(
            _DEPLOYMENT_FILTER,
            _F("--status", choices=commercial.CONTRACT_STATUSES),
            _F("--kind", choices=commercial.CONTRACT_KINDS),
        ),
        get_one=commercial.get_contract,
        list_fn=commercial.list_contracts,
        status=(commercial.set_contract_status, commercial.CONTRACT_STATUSES, ()),
    )
    _group(
        sub,
        "slwarranty",
        "second-life warranty",
        "sl_warranty",
        ["code", "deployment", "provider", "ends_on", "remaining_claim_cents", "status"],
        plural="sl_warranties",
        add=(
            commercial.add_warranty,
            (
                _F("code"),
                _DEPLOYMENT_REQ,
                _F("--provider", **REQ),
                _F("--starts-on", **REQ),
                _F("--ends-on", **REQ),
                _F("--coverage-percent", kw="coverage_bp", conv=percent("coverage"), **REQ),
                _F(
                    "--capacity-floor-percent",
                    kw="capacity_floor_bp",
                    conv=percent("capacity_floor"),
                    **REQ,
                ),
                _F(
                    "--claim-limit-usd",
                    kw="claim_limit_cents",
                    conv=money("claim_limit"),
                    **REQ,
                ),
                _NOTE,
            ),
        ),
        list_filters=(
            _DEPLOYMENT_FILTER,
            _F("--status", choices=commercial.WARRANTY_STATUSES),
        ),
        get_one=commercial.get_warranty,
        list_fn=commercial.list_warranties,
        status=(commercial.set_warranty_status, commercial.WARRANTY_STATUSES, ()),
    )
    _group(
        sub,
        "slclaim",
        "warranty claim",
        "sl_warranty_claim",
        ["code", "warranty", "kind", "claimed_on", "claimed_usd", "status"],
        add=(
            commercial.add_claim,
            (
                _F("code"),
                _WARRANTY_REQ,
                _F("--kind", choices=commercial.CLAIM_KINDS, **REQ),
                _F("--claimed-on", **REQ),
                _F(
                    "--measured-soh-percent",
                    kw="measured_soh_bp",
                    conv=percent("measured_soh"),
                    **REQ,
                ),
                _F("--claimed-usd", kw="claimed_cents", conv=money("claimed"), **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _WARRANTY_FILTER,
            _DEPLOYMENT_FILTER,
            _F("--status", choices=commercial.CLAIM_STATUSES),
            _F("--kind", choices=commercial.CLAIM_KINDS),
        ),
        get_one=commercial.get_claim,
        list_fn=commercial.list_claims,
        status=(commercial.set_claim_status, commercial.CLAIM_STATUSES, (_ON,)),
    )
    _group(
        sub,
        "slincident",
        "safety incident",
        "sl_incident",
        ["code", "pack", "deployment", "kind", "severity", "detected_on", "status"],
        add=(
            commercial.add_incident,
            (
                _F("code"),
                _PACK_FILTER,
                _DEPLOYMENT_FILTER,
                _F("--kind", choices=commercial.INCIDENT_KINDS, **REQ),
                _F("--severity", choices=commercial.INCIDENT_SEVERITIES, **REQ),
                _F("--detected-on", **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _PACK_FILTER,
            _DEPLOYMENT_FILTER,
            _F("--status", choices=commercial.INCIDENT_STATUSES),
            _F("--severity", choices=commercial.INCIDENT_SEVERITIES),
            _F("--kind", choices=commercial.INCIDENT_KINDS),
        ),
        get_one=commercial.get_incident,
        list_fn=commercial.list_incidents,
        status=(commercial.set_incident_status, commercial.INCIDENT_STATUSES, (_ON,)),
    )
    _group(
        sub,
        "sldisposition",
        "pack disposition",
        "sl_disposition",
        ["code", "pack", "method", "occurred_on", "mass_kg", "net_cents", "status"],
        add=(
            commercial.add_disposition,
            (
                _F("code"),
                _PACK_REQ,
                _F("--method", choices=commercial.DISPOSITION_METHODS, **REQ),
                _F("--occurred-on", **REQ),
                _F("--mass-kg", kw="mass_grams", conv=mass("mass"), **REQ),
                _F(
                    "--recovered-percent",
                    kw="recovered_bp",
                    conv=percent("recovered"),
                    **REQ,
                ),
                _F("--proceeds-usd", kw="proceeds_cents", conv=money("proceeds"), **REQ),
                _F("--cost-usd", kw="cost_cents", conv=money("cost"), **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _PACK_FILTER,
            _F("--status", choices=commercial.DISPOSITION_STATUSES),
            _F("--method", choices=commercial.DISPOSITION_METHODS),
        ),
        get_one=commercial.get_disposition,
        list_fn=commercial.list_dispositions,
        status=(commercial.set_disposition_status, commercial.DISPOSITION_STATUSES, (_ON,)),
    )
