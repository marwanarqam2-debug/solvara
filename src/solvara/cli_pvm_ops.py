"""CLI for PV certifications, shipments, warranty claims, scorecards.

Split from ``cli_pvm`` (lines, stations, batches, flash tests,
defects) at the operations seam.
"""

from __future__ import annotations  # noqa: I001

from solvara import cli_fields as _cf
from solvara import pvm_claims, pvm_reports, pvm_scorecards, pvm_shipments
from solvara.cli_common import SubParsers, command_group
from solvara.cli_pvm import (
    _BATCH_FILTER,
    _BATCH_REQ,
    _CODE_ONLY,
    _NOTE,
    _ON,
    _SITE_FILTER,
    _SITE_REQ,
)

from solvara.cli_pvm_ops_fields import (
    _E as _E,
    _L as _L,
    _R as _R,
    _F as _F,
    REQ as REQ,
    money as money,
    opt as opt,
    percent as percent,
    headline_lines as headline_lines,
    lines_report_command as lines_report_command,
    _CERT as _CERT,
    _SHIPMENT as _SHIPMENT,
    _CLAIM as _CLAIM,
    _SCORECARD as _SCORECARD,
    _cert_lines as _cert_lines,
    _warranty_lines as _warranty_lines,
    _supplier_lines as _supplier_lines,
    _cert_group as _cert_group,
)


def _shipment_group(sub: SubParsers) -> None:
    unit = ("pvm_shipment", _SHIPMENT)
    command_group(
        sub,
        "pvshipment",
        "module shipments from batch to site",
        (
            _E(
                "add",
                "plan a shipment of certified modules to a site",
                *unit,
                pvm_shipments.add_shipment,
                (
                    _F("code"),
                    _BATCH_REQ,
                    _SITE_REQ,
                    _F("--modules", type=int, **REQ),
                    _F("--carrier", **REQ),
                    _ON,
                    _NOTE,
                ),
            ),
            _L(
                "list",
                "list shipments with batch availability",
                "pvm_shipments",
                _SHIPMENT,
                pvm_shipments.list_shipments,
                (
                    _BATCH_FILTER,
                    _SITE_FILTER,
                    _F("--status", choices=pvm_shipments.SHIPMENT_STATUSES),
                ),
            ),
            _R(
                "show",
                "show one shipment",
                *unit,
                pvm_shipments.get_shipment,
                _CODE_ONLY,
            ),
            _cf.status_leaf(
                "status",
                "planned/dispatched/in_transit/delivered/rejected/cancelled",
                "pvm_shipment",
                pvm_shipments.set_shipment_status,
                pvm_shipments.SHIPMENT_STATUSES,
                (_ON,),
            ),
        ),
    )


def _claim_group(sub: SubParsers) -> None:
    unit = ("pvm_claim", _CLAIM)
    command_group(
        sub,
        "pvclaim",
        "module warranty claims and RMA",
        (
            _E(
                "add",
                "file a warranty claim against a shipped batch",
                *unit,
                pvm_claims.add_claim,
                (
                    _F("code"),
                    _BATCH_REQ,
                    _SITE_REQ,
                    _F("--shipment", kw="shipment_code"),
                    _F("--claim-type", choices=pvm_claims.CLAIM_TYPES, **REQ),
                    _F("--modules-affected", type=int, **REQ),
                    _F("--reported-on", **REQ),
                    _F(
                        "--measured-loss-percent",
                        kw="measured_loss_bp",
                        conv=opt(percent("measured_loss"), None),
                    ),
                    _F(
                        "--claim-amount-usd",
                        kw="claim_amount_cents",
                        conv=money("claim_amount"),
                        **REQ,
                    ),
                    _NOTE,
                ),
            ),
            _L(
                "list",
                "list warranty claims with warranty position",
                "pvm_claims",
                _CLAIM,
                pvm_claims.list_claims,
                (
                    _BATCH_FILTER,
                    _SITE_FILTER,
                    _F("--claim-type", choices=pvm_claims.CLAIM_TYPES),
                    _F("--status", choices=pvm_claims.CLAIM_STATUSES),
                ),
            ),
            _R("show", "show one claim", *unit, pvm_claims.get_claim, _CODE_ONLY),
            _cf.status_leaf(
                "status",
                "submitted/under_review/approved/rejected/rma_issued/replaced/closed",
                "pvm_claim",
                pvm_claims.set_claim_status,
                pvm_claims.CLAIM_STATUSES,
                (
                    _ON,
                    _F(
                        "--approved-amount-usd",
                        kw="approved_amount_cents",
                        conv=opt(money("approved_amount"), None),
                    ),
                    _F("--remedy", choices=pvm_claims.REMEDIES),
                    _F("--rma-code"),
                ),
            ),
            lines_report_command(
                "report",
                "claim ageing, approval money and degradation breaches",
                "pvm_warranty_report",
                pvm_reports.warranty_report,
                (_SITE_FILTER, _F("--as-of")),
                _warranty_lines,
                negative="has_warranty_concern",
            ),
        ),
    )


def _scorecard_group(sub: SubParsers) -> None:
    unit = ("pvm_scorecard", _SCORECARD)
    command_group(
        sub,
        "pvscorecard",
        "supplier quality scorecards",
        (
            _E(
                "add",
                "record a monthly supplier quality scorecard",
                *unit,
                pvm_scorecards.add_scorecard,
                (
                    _F("code"),
                    _F("--supplier", kw="supplier_code", **REQ),
                    _F("--period", **REQ),
                    _F("--lots-received", type=int, **REQ),
                    _F("--lots-rejected", type=int, **REQ),
                    _F("--defect-ppm", type=int, **REQ),
                    _F(
                        "--on-time-percent",
                        kw="on_time_bp",
                        conv=percent("on_time"),
                        **REQ,
                    ),
                    _NOTE,
                ),
            ),
            _L(
                "list",
                "list scorecards with derived grades",
                "pvm_scorecards",
                _SCORECARD,
                pvm_scorecards.list_scorecards,
                (
                    _F("--supplier", kw="supplier_code"),
                    _F("--period"),
                    _F("--status", choices=pvm_scorecards.SCORECARD_STATUSES),
                ),
            ),
            _R(
                "show",
                "show one scorecard",
                *unit,
                pvm_scorecards.get_scorecard,
                _CODE_ONLY,
            ),
            _cf.status_leaf(
                "status",
                "draft/confirmed (second person)/locked",
                "pvm_scorecard",
                pvm_scorecards.set_scorecard_status,
                pvm_scorecards.SCORECARD_STATUSES,
                (_ON,),
            ),
            lines_report_command(
                "report",
                "latest confirmed supplier grades",
                "pvm_supplier_report",
                pvm_reports.supplier_report,
                (_F("--supplier", kw="supplier_code"), _F("--as-of")),
                _supplier_lines,
                negative="has_supplier_concern",
            ),
        ),
    )


def register(sub: SubParsers) -> None:
    _cert_group(sub)
    _shipment_group(sub)
    _claim_group(sub)
    _scorecard_group(sub)
