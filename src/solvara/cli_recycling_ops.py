"""CLI for recovery, custody, hazardous lots, certificates, reports."""

from __future__ import annotations

from solvara import cli_fields as _cf
from solvara import (
    recycling,
    recycling_certs,
    recycling_custody,
    recycling_haz,
    recycling_ops,
    recycling_reports,
)
from solvara.cli_common import Columns, SubParsers, command_group
from solvara.render import Payload

_E, _L, _R, _F = _cf.entity_command, _cf.list_command, _cf.read_command, _cf.field
REQ, FROM_TO_FIELDS = _cf.REQ, _cf.FROM_TO_FIELDS
mass, money, opt, or_empty, percent = _cf.mass, _cf.money, _cf.opt, _cf.or_empty, _cf.percent
lines_report_command = _cf.lines_report_command
headline_lines = _cf.headline_lines

_RECOVERY: Columns = [
    "code",
    "batch",
    "site",
    "material",
    "disposition",
    "mass_kg",
    "purity_bp",
    "value",
    "recovered_on",
    "status",
]
_CUSTODY: Columns = [
    "code",
    "batch",
    "site",
    "contract",
    "from_party",
    "to_party",
    "dispatched_on",
    "received_on",
    "dispatched_mass_kg",
    "received_mass_kg",
    "discrepancy_bp",
    "status",
]
_HAZARD: Columns = [
    "code",
    "batch",
    "site",
    "hazard_class",
    "mass_kg",
    "containment",
    "storage_location",
    "identified_on",
    "status",
    "storage_days",
]
_CERT: Columns = [
    "code",
    "batch",
    "site",
    "contract",
    "issuer",
    "issued_on",
    "input_mass_kg",
    "recovered_mass_kg",
    "recovery_rate_bp",
    "recycled_content_bp",
    "meets_target",
    "status",
]
_NOTE = _F("--note", conv=or_empty)
_ON = _F("--on")
_CODE_ONLY = (_F("code"),)
_SITE_FILTER = _F("--site", kw="site_code")
_BATCH_REQ = _F("--batch", kw="batch_code", **REQ)
_BATCH_FILTER = _F("--batch", kw="batch_code")
_CONTRACT_FILTER = _F("--contract", kw="contract_code")


def _recovery_lines(report: Payload) -> list[str]:
    return headline_lines(
        f"recovery rate {report['recovery_rate_bp']} bp"
        f" (judged {report['judged_recovery_rate_bp']} bp"
        f" against {report['target_bp']} bp target);"
        f" {report['recovered_kg']} of {report['input_kg']} kg recovered,"
        f" diversion {report['diversion_bp']} bp",
        (
            list(report["by_material"]),
            ["material", "records", "mass_kg", "recovered_grams", "recovered_bp", "value_cents"],
        ),
        (
            list(report["by_site"]),
            ["site", "batch_count", "input_kg", "recovered_kg", "recovery_rate_bp"],
        ),
    )


def _custody_lines(report: Payload) -> list[str]:
    return headline_lines(
        f"{report['open_count']} open custody transfers as of {report['as_of']};"
        f" {report['overdue_count']} overdue past {report['max_days']} days;"
        f" {report['received_count']} received",
        (
            list(report["transfers"]),
            [
                "transfer",
                "batch",
                "site",
                "status",
                "from_party",
                "to_party",
                "dispatched_on",
                "age_days",
                "overdue",
            ],
        ),
    )


def _hazard_lines(report: Payload) -> list[str]:
    return headline_lines(
        f"{report['open_count']} open hazardous lots as of {report['as_of']};"
        f" {report['overdue_count']} stored past {report['max_storage_days']} days",
        (
            list(report["lots"]),
            [
                "lot",
                "batch",
                "site",
                "hazard_class",
                "mass_kg",
                "containment",
                "identified_on",
                "status",
                "age_days",
                "overdue",
            ],
        ),
    )


def _summary_lines(report: Payload) -> list[str]:
    return headline_lines(
        f"{report['batch_count']} batches, {report['unit_count']} units,"
        f" {report['input_kg']} kg input, {report['recovered_kg']} kg recovered"
        f" ({report['recovery_rate_bp']} bp);"
        f" {report['certificates']} certificates,"
        f" {report['open_hazardous_lots']} open hazardous lots,"
        f" {report['open_custody']} open custody transfers",
        (
            list(report["by_source_kind"]),
            ["source_kind", "batch_count", "input_kg", "recovered_kg", "recovery_rate_bp"],
        ),
    )


def _recovery_group(sub: SubParsers) -> None:
    unit = ("material_recovery", _RECOVERY)
    command_group(
        sub,
        "recovery",
        "material recovery records and recovery-rate reporting",
        (
            _E(
                "add",
                "record one recovered material stream from a batch",
                *unit,
                recycling_ops.add_recovery,
                (
                    _F("code"),
                    _BATCH_REQ,
                    _F("--material", choices=recycling.MATERIALS, **REQ),
                    _F("--disposition", choices=recycling_ops.DISPOSITIONS, **REQ),
                    _F("--mass-kg", kw="mass_grams", conv=mass("mass_kg"), **REQ),
                    _F("--recovered-on", **REQ),
                    _F(
                        "--purity-percent",
                        kw="purity_bp",
                        conv=opt(percent("purity"), None),
                    ),
                    _F(
                        "--price-per-tonne",
                        kw="price_cents_per_tonne",
                        conv=opt(money("price_per_tonne"), None),
                    ),
                    _F("--value", kw="value_cents", conv=opt(money("value"), None)),
                    _NOTE,
                ),
            ),
            _L(
                "list",
                "list material recovery records",
                "material_recoveries",
                _RECOVERY,
                recycling_ops.list_recoveries,
                (
                    _BATCH_FILTER,
                    _SITE_FILTER,
                    _CONTRACT_FILTER,
                    _F("--material", choices=recycling.MATERIALS),
                    _F("--disposition", choices=recycling_ops.DISPOSITIONS),
                    _F("--status", choices=recycling_ops.RECOVERY_STATUSES),
                ),
            ),
            _R("show", "show one recovery record", *unit, recycling_ops.get_recovery, _CODE_ONLY),
            _cf.status_leaf(
                "status",
                "recorded/verified/rejected (second person)",
                "material_recovery",
                recycling_ops.set_recovery_status,
                recycling_ops.RECOVERY_STATUSES,
                (_ON,),
            ),
            lines_report_command(
                "rate",
                "recovery rate by site/source/material; exit 1 below target",
                "recovery_rate",
                recycling_reports.recovery_rate,
                (
                    _SITE_FILTER,
                    _CONTRACT_FILTER,
                    _F("--source-kind", choices=recycling.SOURCE_KINDS),
                    _F(
                        "--target-percent",
                        kw="target_bp",
                        conv=percent("target"),
                        default="85",
                    ),
                ),
                _recovery_lines,
                negative="below_target",
            ),
        ),
    )


def _custody_group(sub: SubParsers) -> None:
    unit = ("custody_transfer", _CUSTODY)
    command_group(
        sub,
        "custody",
        "chain-of-custody transfers and custody aging",
        (
            _E(
                "add",
                "prepare a custody transfer for an assigned batch",
                *unit,
                recycling_custody.add_custody,
                (
                    _F("code"),
                    _BATCH_REQ,
                    _CONTRACT_FILTER,
                    _F("--from-party", **REQ),
                    _F("--to-party", **REQ),
                    _F(
                        "--dispatched-mass-kg",
                        kw="dispatched_mass_grams",
                        conv=mass("dispatched_mass_kg"),
                        **REQ,
                    ),
                    _F("--vehicle-ref", conv=or_empty),
                    _F("--seal-ref", conv=or_empty),
                    _NOTE,
                ),
            ),
            _L(
                "list",
                "list custody transfers with discrepancy figures",
                "custody_transfers",
                _CUSTODY,
                recycling_custody.list_custody,
                (
                    _BATCH_FILTER,
                    _SITE_FILTER,
                    _CONTRACT_FILTER,
                    _F("--status", choices=recycling_custody.CUSTODY_STATUSES),
                ),
            ),
            _R(
                "show",
                "show one custody transfer",
                *unit,
                recycling_custody.get_custody,
                _CODE_ONLY,
            ),
            _cf.status_leaf(
                "status",
                "prepared/dispatched/received (second person)/rejected/cancelled",
                "custody_transfer",
                recycling_custody.set_custody_status,
                recycling_custody.CUSTODY_STATUSES,
                (
                    _ON,
                    _F(
                        "--received-mass-kg",
                        kw="received_mass_grams",
                        conv=opt(mass("received_mass_kg"), None),
                    ),
                    _F("--accept-discrepancy", action="store_true"),
                ),
            ),
            lines_report_command(
                "aging",
                "open custody transfers by age; exit 1 past the allowance",
                "custody_aging",
                recycling_reports.custody_aging,
                (
                    _F("--as-of", **REQ),
                    _F("--max-days", type=int, default=30),
                    _SITE_FILTER,
                ),
                _custody_lines,
                negative="overdue_found",
            ),
        ),
    )


def _hazard_group(sub: SubParsers) -> None:
    unit = ("hazardous_lot", _HAZARD)
    command_group(
        sub,
        "hazlot",
        "hazardous fraction lots and overdue storage",
        (
            _E(
                "add",
                "identify a segregated hazardous fraction of a batch",
                *unit,
                recycling_haz.add_hazard,
                (
                    _F("code"),
                    _BATCH_REQ,
                    _F("--hazard-class", choices=recycling_haz.HAZARD_CLASSES, **REQ),
                    _F("--mass-kg", kw="mass_grams", conv=mass("mass_kg"), **REQ),
                    _F("--containment", choices=recycling_haz.CONTAINMENTS, **REQ),
                    _F("--storage-location", **REQ),
                    _F("--identified-on", **REQ),
                    _NOTE,
                ),
            ),
            _L(
                "list",
                "list hazardous lots with storage age",
                "hazardous_lots",
                _HAZARD,
                recycling_haz.list_hazards,
                (
                    _BATCH_FILTER,
                    _SITE_FILTER,
                    _F("--hazard-class", choices=recycling_haz.HAZARD_CLASSES),
                    _F("--status", choices=recycling_haz.HAZARD_STATUSES),
                ),
            ),
            _R("show", "show one hazardous lot", *unit, recycling_haz.get_hazard, _CODE_ONLY),
            _cf.status_leaf(
                "status",
                "identified/contained/in_transit/treated/disposed/quarantined",
                "hazardous_lot",
                recycling_haz.set_hazard_status,
                recycling_haz.HAZARD_STATUSES,
                (_ON, _F("--disposal-ref", conv=or_empty)),
            ),
            lines_report_command(
                "summary",
                "open hazardous lots by class; exit 1 on overdue storage",
                "hazardous_summary",
                recycling_reports.hazardous_summary,
                (
                    _F("--as-of", **REQ),
                    _F("--max-storage-days", type=int, default=180),
                    _SITE_FILTER,
                ),
                _hazard_lines,
                negative="overdue_found",
            ),
        ),
    )


def _cert_group(sub: SubParsers) -> None:
    unit = ("recycled_certificate", _CERT)
    command_group(
        sub,
        "recyclecert",
        "recycled-content certificates and circularity summary",
        (
            _E(
                "add",
                "issue a recycled-content certificate for a processed batch",
                *unit,
                recycling_certs.add_cert,
                (
                    _F("code"),
                    _BATCH_REQ,
                    _F("--issuer", **REQ),
                    _F("--issued-on", **REQ),
                    _NOTE,
                ),
            ),
            _L(
                "list",
                "list recycled-content certificates",
                "recycled_certificates",
                _CERT,
                recycling_certs.list_certs,
                (
                    _BATCH_FILTER,
                    _SITE_FILTER,
                    _CONTRACT_FILTER,
                    _F("--status", choices=recycling_certs.CERT_STATUSES),
                ),
            ),
            _R("show", "show one certificate", *unit, recycling_certs.get_cert, _CODE_ONLY),
            _cf.status_leaf(
                "status",
                "issued/verified/revoked (second person, reason to revoke)",
                "recycled_certificate",
                recycling_certs.set_cert_status,
                recycling_certs.CERT_STATUSES,
                (_ON, _F("--reason", conv=or_empty)),
            ),
            lines_report_command(
                "summary",
                "fleet circularity summary by source kind and status",
                "circularity_summary",
                recycling_reports.circularity_summary,
                (_SITE_FILTER, *FROM_TO_FIELDS),
                _summary_lines,
            ),
        ),
    )


def register(sub: SubParsers) -> None:
    _recovery_group(sub)
    _custody_group(sub)
    _hazard_group(sub)
    _cert_group(sub)
