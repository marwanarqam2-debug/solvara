"""CLI for the carbon registry: projects, credits, movements, emissions."""

from __future__ import annotations

from solvara import carbon, carbon_avoided, carbon_reports
from solvara.cli_common import Columns, SubParsers, command_group
from solvara.cli_fields import (
    CODE_ONLY_FIELDS,
    FROM_TO_FIELDS,
    NOTE_FIELD,
    REQ,
    SITE_FILTER_FIELD,
    converted_field,
    entity_command,
    field,
    lines_report_command,
    list_command,
    milli,
    or_empty,
    read_command,
    report_command,
    report_lines,
    status_command,
)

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
_QTY = _F("--quantity-tco2e", type=int, **REQ)
_PROJECT_FILTER = _F("--project", kw="project_code")
_BATCH_FILTER = _F("--batch", kw="batch_code")


_summary_lines = report_lines(
    "issued {issued_tco2e} tCO2e, available {available_tco2e}, transferred "
    "{transferred_tco2e}, retired {retired_tco2e} across {batch_count} batches",
    ("projects", ["project", "site", "standard", "status", *_TOTALS]),
    ("vintages", [("vintage_year", "vintage"), *_TOTALS]),
)


_aging_lines = report_lines(
    "{batch_count} live batches holding {available_tco2e} tCO2e as of {as_of}",
    (
        "batches",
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


_ledger_lines = report_lines(
    "{count} ledger entries; completed transfers {completed_transfer_tco2e} tCO2e, recorded "
    "retirements {recorded_retirement_tco2e} tCO2e",
    (
        "entries",
        ["date", "kind", "code", "batch", ("quantity_tco2e", "quantity"), "counterparty", "status"],
    ),
)


_avoided_lines = report_lines(
    "{site_count} sites, {row_count} site/kind rows over {days} days at "
    "{factor_kg_co2e_per_mwh} kg CO2e/MWh (caller-supplied); "
    "{partial_rows} partial rows",
    (
        "kinds",
        [
            "kind",
            "energy_kwh",
            ("avoided_co2e_kg", "avoided kg"),
            ("avoided_co2e_tonnes", "avoided t"),
            "certificates",
            "certificates_by_site",
            "partial",
        ],
    ),
    (
        "rows",
        [
            "site",
            "kind",
            "energy_kwh",
            ("avoided_co2e_kg", "avoided kg"),
            "certificates",
            "certificate_remainder_wh",
            "share_bp",
            "partial",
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
                    NOTE_FIELD,
                ),
            ),
            _L(
                "project-list",
                "list carbon projects with credit totals",
                "carbon_projects",
                _PROJECT,
                carbon.list_projects,
                (
                    SITE_FILTER_FIELD,
                    _F("--status", choices=carbon.PROJECT_STATUSES),
                    _F("--standard", choices=carbon.STANDARDS),
                ),
            ),
            _R(
                "project-show",
                "show one carbon project with credit totals",
                *project,
                carbon.get_project,
                CODE_ONLY_FIELDS,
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
            lines_report_command(
                "avoided",
                "avoided CO2e per site/kind at a caller-supplied factor; "
                "exit 1 only on partial metering",
                "carbon_avoided",
                carbon_avoided.avoided_report,
                (
                    _F("--from", dest="from_on", kw="from_on", **REQ),
                    _F("--to", dest="to_on", kw="to_on", **REQ),
                    converted_field(milli)(
                        "--factor-kg-per-mwh", "factor_milli", "factor_kg_per_mwh"
                    ),
                    SITE_FILTER_FIELD,
                    _F("--kind", choices=carbon_avoided.KIND_CHOICES, default="both"),
                    _F("--factor-source", conv=or_empty),
                ),
                _avoided_lines,
                negative="partial",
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
                    NOTE_FIELD,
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
                    SITE_FILTER_FIELD,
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
                CODE_ONLY_FIELDS,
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
