"""CLI for recovery, custody, hazardous lots, certificates, reports.

Split from ``cli_recycling_ops`` at the head seam: field specs and report-line declarations
live here; mutations stay in ``cli_recycling_ops``, which
import surface.
"""

from __future__ import annotations

from solvara import cli_fields as _cf
from solvara import (
    recycling,
    recycling_ops,
    recycling_reports,
)
from solvara.cli_common import Columns, SubParsers, command_group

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
_BATCH_REQ, _BATCH_FILTER = _cf.ref_fields("batch")
_CONTRACT_FILTER = _F("--contract", kw="contract_code")


_recovery_lines = _cf.report_lines(
    "recovery rate {recovery_rate_bp} bp (judged {judged_recovery_rate_bp} bp against "
    "{target_bp} bp target); {recovered_kg} of {input_kg} kg recovered, diversion "
    "{diversion_bp} bp",
    (
        "by_material",
        ["material", "records", "mass_kg", "recovered_grams", "recovered_bp", "value_cents"],
    ),
    ("by_site", ["site", "batch_count", "input_kg", "recovered_kg", "recovery_rate_bp"]),
)


_custody_lines = _cf.report_lines(
    "{open_count} open custody transfers as of {as_of}; {overdue_count} overdue past "
    "{max_days} days; {received_count} received",
    (
        "transfers",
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


_hazard_lines = _cf.report_lines(
    "{open_count} open hazardous lots as of {as_of}; {overdue_count} stored past "
    "{max_storage_days} days",
    (
        "lots",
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


_summary_lines = _cf.report_lines(
    "{batch_count} batches, {unit_count} units, {input_kg} kg input, {recovered_kg} kg "
    "recovered ({recovery_rate_bp} bp); {certificates} certificates, {open_hazardous_lots} "
    "open hazardous lots, {open_custody} open custody transfers",
    (
        "by_source_kind",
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
                    _cf.NOTE_FIELD,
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
                    _cf.SITE_FILTER_FIELD,
                    _CONTRACT_FILTER,
                    _F("--material", choices=recycling.MATERIALS),
                    _F("--disposition", choices=recycling_ops.DISPOSITIONS),
                    _F("--status", choices=recycling_ops.RECOVERY_STATUSES),
                ),
            ),
            _R(
                "show",
                "show one recovery record",
                *unit,
                recycling_ops.get_recovery,
                _cf.CODE_ONLY_FIELDS,
            ),
            _cf.status_leaf(
                "status",
                "recorded/verified/rejected (second person)",
                "material_recovery",
                recycling_ops.set_recovery_status,
                recycling_ops.RECOVERY_STATUSES,
                (_cf.ON_FIELD,),
            ),
            lines_report_command(
                "rate",
                "recovery rate by site/source/material; exit 1 below target",
                "recovery_rate",
                recycling_reports.recovery_rate,
                (
                    _cf.SITE_FILTER_FIELD,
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
