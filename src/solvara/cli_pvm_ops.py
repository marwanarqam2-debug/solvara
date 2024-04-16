"""CLI for PV module certifications, shipments, claims, scorecards.

Split from cli_pvm.py at the factory-gate seam: lines, stations,
batches and quality stay there; everything after a batch leaves the
line registers here.
"""

from __future__ import annotations

from solvara import cli_fields as _cf
from solvara import pvm_claims, pvm_reports, pvm_scorecards, pvm_shipments
from solvara.cli_common import Columns, SubParsers, command_group
from solvara.render import Payload

_E, _L, _R, _F = _cf.entity_command, _cf.list_command, _cf.read_command, _cf.field
REQ = _cf.REQ
money, opt, or_empty, percent = _cf.money, _cf.opt, _cf.or_empty, _cf.percent
headline_lines = _cf.headline_lines
lines_report_command = _cf.lines_report_command

_CERT: Columns = [
    "code",
    "batch",
    "model",
    "standard",
    "cert_body",
    "certificate_no",
    "expires_on",
    "status",
]
_SHIPMENT: Columns = [
    "code",
    "batch",
    "model",
    "site",
    "modules",
    "carrier",
    "shipped_on",
    "delivered_on",
    "status",
]
_CLAIM: Columns = [
    "code",
    "batch",
    "site",
    "claim_type",
    "modules_affected",
    "reported_on",
    "claim_amount_cents",
    "approved_amount_cents",
    "remedy",
    "rma_code",
    "status",
]
_SCORECARD: Columns = [
    "code",
    "supplier",
    "period",
    "lots_received",
    "lots_rejected",
    "defect_ppm",
    "on_time_bp",
    "grade",
    "status",
]
_NOTE = _F("--note", conv=or_empty)
_ON = _F("--on")
_CODE_ONLY = (_F("code"),)
_SITE_REQ = _F("--site", kw="site_code", **REQ)
_SITE_FILTER = _F("--site", kw="site_code")
_BATCH_REQ = _F("--batch", kw="batch_code", **REQ)
_BATCH_FILTER = _F("--batch", kw="batch_code")


def _cert_lines(report: Payload) -> list[str]:
    return headline_lines(
        f"{report['certification_count']} live certifications as of"
        f" {report['as_of']}: {len(report['expired'])} expired,"
        f" {len(report['expiring'])} expiring within"
        f" {report['within_days']} days",
        (
            list(report["certifications"]),
            ["certification", "batch", "standard", "status", "expires_on", "days_to_expiry"],
        ),
    )


def _warranty_lines(report: Payload) -> list[str]:
    return headline_lines(
        f"{report['claim_count']} claims as of {report['as_of']}:"
        f" {report['open_count']} open, {report['undecided_count']} undecided,"
        f" approved {report['approved_amount_cents']} of"
        f" {report['claim_amount_cents']} cents claimed",
        (list(report["by_status"]), ["status", "claims", "modules_affected"]),
        (list(report["by_type"]), ["claim_type", "claims", "modules_affected", "open"]),
    )


def _supplier_lines(report: Payload) -> list[str]:
    return headline_lines(
        f"{report['supplier_count']} suppliers graded as of {report['as_of']}:"
        f" {len(report['below_standard_suppliers'])} below standard",
        (
            list(report["suppliers"]),
            ["supplier", "period", "grade", "reject_bp", "defect_ppm", "on_time_bp"],
        ),
    )


def _cert_group(sub: SubParsers) -> None:
    unit = ("pvm_certification", _CERT)
    command_group(
        sub,
        "pvcert",
        "module product certifications",
        (
            _E(
                "add",
                "record a batch certification (draft)",
                *unit,
                pvm_shipments.add_cert,
                (
                    _F("code"),
                    _BATCH_REQ,
                    _F("--standard", choices=pvm_shipments.STANDARDS, **REQ),
                    _F("--cert-body", **REQ),
                    _F("--certificate-no", **REQ),
                    _F("--issued-on", **REQ),
                    _F("--expires-on", **REQ),
                    _NOTE,
                ),
            ),
            _L(
                "list",
                "list certifications by expiry",
                "pvm_certifications",
                _CERT,
                pvm_shipments.list_certs,
                (
                    _BATCH_FILTER,
                    _F("--standard", choices=pvm_shipments.STANDARDS),
                    _F("--status", choices=pvm_shipments.CERT_STATUSES),
                ),
            ),
            _R("show", "show one certification", *unit, pvm_shipments.get_cert, _CODE_ONLY),
            _cf.status_leaf(
                "status",
                "draft/active (second person)/suspended/expired/withdrawn",
                "pvm_certification",
                pvm_shipments.set_cert_status,
                pvm_shipments.CERT_STATUSES,
                (_ON,),
            ),
            lines_report_command(
                "report",
                "certifications expired or expiring soon",
                "pvm_certification_report",
                pvm_reports.certification_report,
                (_F("--as-of"), _F("--within-days", type=int, default=90)),
                _cert_lines,
                negative="has_expiry_concern",
            ),
        ),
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
