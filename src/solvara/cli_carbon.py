"""CLI for the carbon registry: projects, credits, movements, emissions."""

from __future__ import annotations

from solvara import carbon, carbon_ops, carbon_reports, emissions
from solvara.cli_common import Columns, SubParsers, command_group
from solvara.cli_fields import (
    REQ,
    entity_command,
    field,
    lines_report_command,
    list_command,
    milli,
    or_empty,
    read_command,
    report_command,
    status_command,
)
from solvara.render import Payload, table

_E, _L, _R, _F = entity_command, list_command, read_command, field

_PROJECT: Columns = [
    "code",
    "site",
    "standard",
    "project_type",
    "vintage_start",
    "vintage_end",
    ("expected_annual_tco2e", "expected/yr tCO2e"),
    "status",
    "validator",
    ("batch_count", "batches"),
    ("issued_tco2e", "issued"),
    ("available_tco2e", "available"),
    ("transferred_tco2e", "transferred"),
    ("retired_tco2e", "retired"),
]
_BATCH: Columns = [
    "code",
    "project",
    "site",
    ("vintage_year", "vintage"),
    ("quantity_tco2e", "quantity"),
    "serial_start",
    "serial_end",
    "status",
    ("available_tco2e", "available"),
    ("reserved_tco2e", "reserved"),
    ("transferred_tco2e", "transferred"),
    ("retired_tco2e", "retired"),
    "issued_on",
]
_TRANSFER: Columns = [
    "code",
    "batch",
    "project",
    ("quantity_tco2e", "quantity"),
    "counterparty",
    "transfer_on",
    "status",
    "requested_by",
    "approved_by",
    "completed_on",
]
_RETIREMENT: Columns = [
    "code",
    "batch",
    "project",
    ("quantity_tco2e", "quantity"),
    "beneficiary",
    "purpose",
    "retired_on",
    "certificate_ref",
    "status",
    "recorded_by",
]
_EMISSIONS: Columns = [
    "code",
    "site",
    "period",
    "scope",
    "category",
    ("tco2e", "tCO2e"),
    "methodology",
    "status",
    "created_by",
    "verified_by",
]
_NOTE = _F("--note", conv=or_empty)
_ON = _F("--on")
_QTY = _F("--quantity-tco2e", type=int, **REQ)


def _summary_lines(report: Payload) -> list[str]:
    lines = [
        f"issued {report['issued_tco2e']} tCO2e, available"
        f" {report['available_tco2e']}, transferred {report['transferred_tco2e']},"
        f" retired {report['retired_tco2e']} across {report['batch_count']} batches"
    ]
    lines += table(
        list(report["projects"]),
        [
            "project",
            "site",
            "standard",
            "status",
            ("issued_tco2e", "issued"),
            ("available_tco2e", "available"),
            ("transferred_tco2e", "transferred"),
            ("retired_tco2e", "retired"),
        ],
    )
    lines += table(
        list(report["vintages"]),
        [
            ("vintage_year", "vintage"),
            ("issued_tco2e", "issued"),
            ("available_tco2e", "available"),
            ("transferred_tco2e", "transferred"),
            ("retired_tco2e", "retired"),
        ],
    )
    return lines


def _aging_lines(report: Payload) -> list[str]:
    lines = [
        f"{report['batch_count']} live batches holding"
        f" {report['available_tco2e']} tCO2e as of {report['as_of']}"
    ]
    lines += table(
        list(report["batches"]),
        [
            "batch",
            "project",
            ("vintage_year", "vintage"),
            "age_years",
            "status",
            ("available_tco2e", "available"),
        ],
    )
    return lines


def _ledger_lines(report: Payload) -> list[str]:
    lines = [
        f"{report['count']} ledger entries; completed transfers"
        f" {report['completed_transfer_tco2e']} tCO2e, recorded retirements"
        f" {report['recorded_retirement_tco2e']} tCO2e"
    ]
    lines += table(
        list(report["entries"]),
        ["date", "kind", "code", "batch", ("quantity_tco2e", "quantity"), "counterparty", "status"],
    )
    return lines


def _carbon_group(sub: SubParsers) -> None:
    project = ("carbon_project", _PROJECT)
    command_group(
        sub,
        "carbon",
        "carbon credit projects and registry reports",
        (
            _E(
                "project-add",
                "register a carbon project at a site",
                *project,
                carbon.add_project,
                (
                    _F("code"),
                    _F("--site", kw="site_code", **REQ),
                    _F("--standard", choices=carbon.STANDARDS, **REQ),
                    _F("--project-type", choices=carbon.PROJECT_TYPES, **REQ),
                    _F("--vintage-start", type=int, **REQ),
                    _F("--vintage-end", type=int, **REQ),
                    _F("--expected-annual-tco2e", type=int, **REQ),
                    _F("--validator", conv=or_empty),
                    _NOTE,
                ),
            ),
            _L(
                "project-list",
                "list carbon projects with credit totals",
                "carbon_projects",
                _PROJECT,
                carbon.list_projects,
                (
                    _F("--site", kw="site_code"),
                    _F("--status", choices=carbon.PROJECT_STATUSES),
                    _F("--standard", choices=carbon.STANDARDS),
                ),
            ),
            _R(
                "project-show",
                "show one carbon project with credit totals",
                *project,
                carbon.get_project,
                (_F("code"),),
            ),
            status_command(
                "project-status",
                "move a project: registered/validated/verified/suspended/closed",
                "carbon_project",
                carbon.set_project_status,
                (_F("code"), _F("status", choices=carbon.PROJECT_STATUSES)),
            ),
            lines_report_command(
                "summary",
                "issued/available/transferred/retired per project and vintage",
                "carbon_summary",
                carbon_reports.carbon_summary,
                (_F("--project", kw="project_code"), _F("--site", kw="site_code")),
                _summary_lines,
            ),
            report_command(
                "net-position",
                "one month's emissions vs retirements; exit 1 while uncovered/partial",
                "net_position",
                carbon_reports.net_position,
                (_F("--period", **REQ), _F("--site", kw="site_code")),
                negative=lambda r: bool(r["uncovered"] or r["partial"]),
            ),
            lines_report_command(
                "aging",
                "live batches by vintage age; exit 1 while >3y credits remain",
                "carbon_aging",
                carbon_reports.aging_report,
                (_F("--as-of", **REQ), _F("--min-age-years", type=int, default=0)),
                _aging_lines,
                negative="stale",
            ),
            lines_report_command(
                "ledger",
                "chronological transfer/retirement ledger export",
                "carbon_ledger",
                carbon_reports.ledger_export,
                (
                    _F("--project", kw="project_code"),
                    _F("--from", dest="from_on", kw="from_on"),
                    _F("--to", dest="to_on", kw="to_on"),
                ),
                _ledger_lines,
            ),
        ),
    )


def _credit_group(sub: SubParsers) -> None:
    batch = ("credit_batch", _BATCH)
    command_group(
        sub,
        "credit",
        "issued credit batches and serial lookup",
        (
            _E(
                "issue",
                "issue a serialised credit batch to a verified project",
                *batch,
                carbon.issue_batch,
                (
                    _F("code"),
                    _F("--project", kw="project_code", **REQ),
                    _F("--vintage-year", type=int, **REQ),
                    _QTY,
                    _F("--serial-start", type=int, **REQ),
                    _F("--serial-end", type=int, **REQ),
                    _F("--issued-on", **REQ),
                    _NOTE,
                ),
            ),
            _L(
                "list",
                "list credit batches with movement totals",
                "credit_batches",
                _BATCH,
                carbon.list_batches,
                (
                    _F("--project", kw="project_code"),
                    _F("--site", kw="site_code"),
                    _F("--status", choices=carbon.BATCH_STATUSES),
                    _F("--vintage-year", type=int),
                ),
            ),
            _R("show", "show one credit batch", *batch, carbon.get_batch, (_F("code"),)),
            _E(
                "activate",
                "make an issued batch available for movements",
                *batch,
                lambda s, actor, code: carbon.activate_batch(s, actor, code),
                (_F("code"),),
            ),
            _R(
                "serial",
                "which batch holds one serial number",
                "serial",
                [*_BATCH, "serial", "offset_in_batch"],
                carbon.serial_lookup,
                (_F("serial", type=int),),
            ),
        ),
    )


def _transfer_group(sub: SubParsers) -> None:
    transfer = ("credit_transfer", _TRANSFER)
    command_group(
        sub,
        "transfer",
        "credit transfers out (second-person approval)",
        (
            _E(
                "add",
                "request a credit transfer to a counterparty",
                *transfer,
                carbon_ops.request_transfer,
                (
                    _F("code"),
                    _F("--batch", kw="batch_code", **REQ),
                    _QTY,
                    _F("--counterparty", **REQ),
                    _F("--transfer-on", **REQ),
                    _NOTE,
                ),
            ),
            _L(
                "list",
                "list credit transfers",
                "credit_transfers",
                _TRANSFER,
                carbon_ops.list_transfers,
                (
                    _F("--batch", kw="batch_code"),
                    _F("--project", kw="project_code"),
                    _F("--status", choices=carbon_ops.TRANSFER_STATUSES),
                ),
            ),
            _R(
                "show",
                "show one credit transfer",
                *transfer,
                carbon_ops.get_transfer,
                (_F("code"),),
            ),
            _E(
                "approve",
                "approve a pending transfer (second person, reserves credits)",
                *transfer,
                carbon_ops.approve_transfer,
                (_F("code"), _ON),
            ),
            _E(
                "reject",
                "reject a pending/approved transfer (second person)",
                *transfer,
                carbon_ops.reject_transfer,
                (_F("code"), _ON),
            ),
            _E(
                "complete",
                "complete an approved transfer; credits leave the batch",
                *transfer,
                carbon_ops.complete_transfer,
                (_F("code"), _ON),
            ),
        ),
    )


def _retire_group(sub: SubParsers) -> None:
    retirement = ("credit_retirement", _RETIREMENT)
    command_group(
        sub,
        "retire",
        "credit retirements for beneficiaries",
        (
            _E(
                "add",
                "retire credits for a beneficiary and purpose",
                *retirement,
                carbon_ops.record_retirement,
                (
                    _F("code"),
                    _F("--batch", kw="batch_code", **REQ),
                    _QTY,
                    _F("--beneficiary", **REQ),
                    _F("--purpose", choices=carbon_ops.PURPOSES, **REQ),
                    _F("--retired-on", **REQ),
                    _F("--certificate-ref", conv=or_empty),
                    _NOTE,
                ),
            ),
            _L(
                "list",
                "list credit retirements",
                "credit_retirements",
                _RETIREMENT,
                carbon_ops.list_retirements,
                (
                    _F("--batch", kw="batch_code"),
                    _F("--project", kw="project_code"),
                    _F("--status", choices=carbon_ops.RETIREMENT_STATUSES),
                    _F("--purpose", choices=carbon_ops.PURPOSES),
                ),
            ),
            _R(
                "show",
                "show one credit retirement",
                *retirement,
                carbon_ops.get_retirement,
                (_F("code"),),
            ),
            _E(
                "cancel",
                "cancel a retirement (second person); credits return",
                *retirement,
                carbon_ops.cancel_retirement,
                (_F("code"), _ON),
            ),
        ),
    )


def _emissions_group(sub: SubParsers) -> None:
    entry = ("emissions_entry", _EMISSIONS)
    command_group(
        sub,
        "emissions",
        "scope 1/2/3 emissions inventory",
        (
            _E(
                "add",
                "record one month's emissions for a site/scope/category",
                *entry,
                emissions.add_entry,
                (
                    _F("code"),
                    _F("--site", kw="site_code", **REQ),
                    _F("--period", **REQ),
                    _F("--scope", type=int, choices=emissions.SCOPES, **REQ),
                    _F("--category", **REQ),
                    _F("--tco2e", kw="tco2e_milli", conv=milli("tco2e"), **REQ),
                    _F("--methodology", conv=or_empty),
                    _NOTE,
                ),
            ),
            _L(
                "list",
                "list emissions entries",
                "emissions_inventory",
                _EMISSIONS,
                emissions.list_entries,
                (
                    _F("--site", kw="site_code"),
                    _F("--period"),
                    _F("--scope"),
                    _F("--status", choices=emissions.STATUSES),
                ),
            ),
            _R(
                "show",
                "show one emissions entry",
                *entry,
                emissions.get_entry,
                (_F("code"),),
            ),
            status_command(
                "status",
                "draft -> verified (second person) -> locked",
                "emissions_entry",
                emissions.set_entry_status,
                (
                    _F("code"),
                    _F("status", choices=emissions.STATUSES),
                    _F("--on", kw="on"),
                ),
            ),
        ),
    )


def register(sub: SubParsers) -> None:
    _carbon_group(sub)
    _credit_group(sub)
    _transfer_group(sub)
    _retire_group(sub)
    _emissions_group(sub)
