"""Shared CLI field specs and report lines for battery second-life.

Split from cli_secondlife.py so the register halves in cli_secondlife and
cli_secondlife_ops share one definition of every flag and report line.
"""

from __future__ import annotations

from solvara import cli_fields as _cf
from solvara.cli_common import Columns, CommandSpec, SubParsers, command_group

_E, _L, _R, _F = _cf.entity_command, _cf.list_command, _cf.read_command, _cf.field
REQ = _cf.REQ
energy, mass, milli, money, opt = _cf.energy, _cf.mass, _cf.milli, _cf.money, _cf.opt
or_empty, percent = _cf.or_empty, _cf.percent
lines_report_command = _cf.lines_report_command

_NOTE = _F("--note", conv=or_empty)
_ON = _F("--on")
_CODE_ONLY = (_F("code"),)
_SITE_REQ, _SITE_FILTER = _cf.ref_fields("site")
_PACK_REQ, _PACK_FILTER = _cf.ref_fields("pack")
_MODULE_REQ, _MODULE_FILTER = _cf.ref_fields("module")
_LINE_REQ, _LINE_FILTER = _cf.ref_fields("line")
_BATCH_REQ, _BATCH_FILTER = _cf.ref_fields("batch")
_DEPLOYMENT_REQ, _DEPLOYMENT_FILTER = _cf.ref_fields("deployment")
_WARRANTY_REQ, _WARRANTY_FILTER = _cf.ref_fields("warranty")


def _group(
    sub: SubParsers,
    name: str,
    help_text: str,
    key: str,
    columns: Columns,
    *,
    add: tuple[object, tuple[_cf.FieldSpec, ...]],
    list_filters: tuple[_cf.FieldSpec, ...],
    get_one: object,
    list_fn: object,
    status: tuple[object, tuple[str, ...], tuple[_cf.FieldSpec, ...]],
    plural: str | None = None,
    extra: tuple[CommandSpec, ...] = (),
) -> None:
    """One register group: add/list/show/status (+ extra leaves)."""
    unit = (key, columns)
    add_fn, add_fields = add
    status_fn, choices, status_extra = status
    command_group(
        sub,
        name,
        help_text,
        (
            _E("add", f"register a {help_text}", *unit, add_fn, add_fields),
            _L("list", f"list {name} records", plural or f"{key}s", columns, list_fn, list_filters),
            _R("show", f"show one {help_text}", *unit, get_one, _CODE_ONLY),
            _cf.status_leaf(
                "status",
                "/".join(choices),
                key,
                status_fn,  # type: ignore[arg-type]
                choices,
                status_extra,
            ),
            *extra,
        ),
    )


_intake_lines = _cf.report_lines(
    "{pack_count} retired packs as of {as_of}: {graded_count} graded, "
    "{rejected_count} rejected, usable {usable_capacity_wh} Wh, "
    "{open_critical_incidents} open critical incidents",
    ("packs", ["pack", "site", "chemistry", "status", "grade", "soh_bp"]),
)
_production_lines = _cf.report_lines(
    "{line_count} repurposing lines, {batch_count} batches as of {as_of}: "
    "{certified_count} certified, usable {usable_capacity_wh} Wh",
    ("lines", ["line", "site", "process", "status", "open_batch_count"]),
    ("batches", ["batch", "line", "application", "status", "target_met"]),
)
_commercial_lines = _cf.report_lines(
    "{deployment_count} deployments as of {as_of}: "
    "{active_deployment_count} active, contract value "
    "{contract_value_cents} cents, {open_claim_count} open claims, "
    "{open_critical_incidents} open critical incidents",
    ("deployments", ["deployment", "batch", "customer", "status"]),
    ("contracts", ["contract", "deployment", "kind", "status", "expired_live"]),
    ("warranties", ["warranty", "deployment", "status", "open_claim_count"]),
)
