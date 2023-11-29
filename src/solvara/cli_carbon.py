"""CLI for the carbon registry: projects, credits, movements, emissions."""

from __future__ import annotations

from solvara import carbon, carbon_reports
from solvara.cli_common import Columns, SubParsers, command_group
from solvara.cli_fields import (
    FROM_TO_FIELDS,
    REQ,
    entity_command,
    field,
    headline_lines,
    lines_report_command,
    list_command,
    or_empty,
    read_command,
    report_command,
    status_command,
)
from solvara.render import Payload

_E, _L, _R, _F = entity_command, list_command, read_command, field

_TOTALS: Columns = [
    ("issued_tco2e", "issued"),
    ("available_tco2e", "available"),
    ("transferred_tco2e", "transferred"),
    ("retired_tco2e", "retired"),
]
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
    *_TOTALS,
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
_MOVEMENT_HEAD: Columns = ["code", "batch", "project", ("quantity_tco2e", "quantity")]
_TRANSFER: Columns = [
    *_MOVEMENT_HEAD,
    "counterparty",
    "transfer_on",
    "status",
    "requested_by",
    "approved_by",
    "completed_on",
]
_RETIREMENT: Columns = [
    *_MOVEMENT_HEAD,
    "beneficiary",
    "purpose",
    "status",
    "retired_on",
    "certificate_ref",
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
_PROJECT_FILTER = _F("--project", kw="project_code")
_SITE_FILTER = _F("--site", kw="site_code")
_BATCH_FILTER = _F("--batch", kw="batch_code")
_CODE_ONLY = (_F("code"),)
_CODE_ON = (_F("code"), _ON)


def _summary_lines(report: Payload) -> list[str]:
    return headline_lines(
        f"issued {report['issued_tco2e']} tCO2e, available"
        f" {report['available_tco2e']}, transferred {report['transferred_tco2e']},"
        f" retired {report['retired_tco2e']} across {report['batch_count']} batches",
        (list(report["projects"]), ["project", "site", "standard", "status", *_TOTALS]),
        (list(report["vintages"]), [("vintage_year", "vintage"), *_TOTALS]),
    )


def _aging_lines(report: Payload) -> list[str]:
    return headline_lines(
        f"{report['batch_count']} live batches holding"
        f" {report['available_tco2e']} tCO2e as of {report['as_of']}",
        (
            list(report["batches"]),
            [
                "batch",
                "project",
                ("vintage_year", "vintage"),
                "age_years",
                "status",
                ("available_tco2e", "available"),
            ],
        ),
    )


def _ledger_lines(report: Payload) -> list[str]:
    return headline_lines(
        f"{report['count']} ledger entries; completed transfers"
        f" {report['completed_transfer_tco2e']} tCO2e, recorded retirements"
        f" {report['recorded_retirement_tco2e']} tCO2e",
        (
            list(report["entries"]),
            [
                "date",
                "kind",
                "code",
                "batch",
                ("quantity_tco2e", "quantity"),
                "counterparty",
                "status",
            ],
        ),
    )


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
                    _SITE_FILTER,
                    _F("--status", choices=carbon.PROJECT_STATUSES),
                    _F("--standard", choices=carbon.STANDARDS),
                ),
            ),
            _R(
                "project-show",
                "show one carbon project with credit totals",
                *project,
                carbon.get_project,
                _CODE_ONLY,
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
                (_PROJECT_FILTER, _F("--site", kw="site_code")),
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
                    _PROJECT_FILTER,
                    *FROM_TO_FIELDS,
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
                    _PROJECT_FILTER,
                    _SITE_FILTER,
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
                _CODE_ONLY,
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


def register(sub: SubParsers) -> None:
    from solvara import cli_carbon_ops

    _carbon_group(sub)
    _credit_group(sub)
    cli_carbon_ops.register(sub)
