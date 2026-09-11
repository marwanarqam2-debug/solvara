"""CLI for recovery, custody, hazardous lots, certificates, reports."""

from __future__ import annotations  # noqa: I001

from solvara import cli_fields as _cf
from solvara import (
    recycling_certs,
    recycling_custody,
    recycling_haz,
    recycling_reports,
)
from solvara.cli_common import SubParsers, command_group

from solvara.cli_recycling_ops_fields import (
    _E as _E,
    _L as _L,
    _R as _R,
    _F as _F,
    REQ as REQ,
    FROM_TO_FIELDS as FROM_TO_FIELDS,
    mass as mass,
    money as money,
    opt as opt,
    or_empty as or_empty,
    percent as percent,
    lines_report_command as lines_report_command,
    headline_lines as headline_lines,
    _RECOVERY as _RECOVERY,
    _CUSTODY as _CUSTODY,
    _HAZARD as _HAZARD,
    _CERT as _CERT,
    _BATCH_REQ as _BATCH_REQ,
    _BATCH_FILTER as _BATCH_FILTER,
    _CONTRACT_FILTER as _CONTRACT_FILTER,
    _recovery_lines as _recovery_lines,
    _custody_lines as _custody_lines,
    _hazard_lines as _hazard_lines,
    _summary_lines as _summary_lines,
    _recovery_group as _recovery_group,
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
                    _cf.NOTE_FIELD,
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
                    _cf.SITE_FILTER_FIELD,
                    _CONTRACT_FILTER,
                    _F("--status", choices=recycling_custody.CUSTODY_STATUSES),
                ),
            ),
            _R(
                "show",
                "show one custody transfer",
                *unit,
                recycling_custody.get_custody,
                _cf.CODE_ONLY_FIELDS,
            ),
            _cf.status_leaf(
                "status",
                "prepared/dispatched/received (second person)/rejected/cancelled",
                "custody_transfer",
                recycling_custody.set_custody_status,
                recycling_custody.CUSTODY_STATUSES,
                (
                    _cf.ON_FIELD,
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
                    _cf.SITE_FILTER_FIELD,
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
                    _cf.NOTE_FIELD,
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
                    _cf.SITE_FILTER_FIELD,
                    _F("--hazard-class", choices=recycling_haz.HAZARD_CLASSES),
                    _F("--status", choices=recycling_haz.HAZARD_STATUSES),
                ),
            ),
            _R(
                "show",
                "show one hazardous lot",
                *unit,
                recycling_haz.get_hazard,
                _cf.CODE_ONLY_FIELDS,
            ),
            _cf.status_leaf(
                "status",
                "identified/contained/in_transit/treated/disposed/quarantined",
                "hazardous_lot",
                recycling_haz.set_hazard_status,
                recycling_haz.HAZARD_STATUSES,
                (_cf.ON_FIELD, _F("--disposal-ref", conv=or_empty)),
            ),
            lines_report_command(
                "summary",
                "open hazardous lots by class; exit 1 on overdue storage",
                "hazardous_summary",
                recycling_reports.hazardous_summary,
                (
                    _F("--as-of", **REQ),
                    _F("--max-storage-days", type=int, default=180),
                    _cf.SITE_FILTER_FIELD,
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
                    _cf.NOTE_FIELD,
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
                    _cf.SITE_FILTER_FIELD,
                    _CONTRACT_FILTER,
                    _F("--status", choices=recycling_certs.CERT_STATUSES),
                ),
            ),
            _R(
                "show",
                "show one certificate",
                *unit,
                recycling_certs.get_cert,
                _cf.CODE_ONLY_FIELDS,
            ),
            _cf.status_leaf(
                "status",
                "issued/verified/revoked (second person, reason to revoke)",
                "recycled_certificate",
                recycling_certs.set_cert_status,
                recycling_certs.CERT_STATUSES,
                (_cf.ON_FIELD, _F("--reason", conv=or_empty)),
            ),
            lines_report_command(
                "summary",
                "fleet circularity summary by source kind and status",
                "circularity_summary",
                recycling_reports.circularity_summary,
                (_cf.SITE_FILTER_FIELD, *FROM_TO_FIELDS),
                _summary_lines,
            ),
        ),
    )


def register(sub: SubParsers) -> None:
    _recovery_group(sub)
    _custody_group(sub)
    _hazard_group(sub)
    _cert_group(sub)
