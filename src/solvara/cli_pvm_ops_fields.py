"""CLI for PV certifications, shipments, warranty claims, scorecards.

Split from ``cli_pvm_ops`` at the head seam: field specs and report-line declarations
live here; mutations stay in ``cli_pvm_ops``, which
import surface.
"""

from __future__ import annotations

from solvara import cli_fields as _cf
from solvara import pvm_reports, pvm_shipments
from solvara.cli_common import Columns, SubParsers, command_group
from solvara.cli_pvm import (
    _BATCH_FILTER,
    _BATCH_REQ,
    _CODE_ONLY,
    _NOTE,
    _ON,
)
from solvara.render import Payload

_E, _L, _R, _F = _cf.entity_command, _cf.list_command, _cf.read_command, _cf.field
REQ = _cf.REQ
money, opt, percent = _cf.money, _cf.opt, _cf.percent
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
