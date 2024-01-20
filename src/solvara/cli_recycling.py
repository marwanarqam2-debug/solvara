"""CLI for recycler contracts, end-of-life batches and composition."""

from __future__ import annotations

from solvara import cli_fields as _cf
from solvara import recycling, recycling_batches, recycling_composition, recycling_reports
from solvara.cli_common import Columns, SubParsers, command_group
from solvara.render import Payload

_E, _L, _R, _F = _cf.entity_command, _cf.list_command, _cf.read_command, _cf.field
REQ = _cf.REQ
mass, money, opt, or_empty, percent = _cf.mass, _cf.money, _cf.opt, _cf.or_empty, _cf.percent
lines_report_command = _cf.lines_report_command
headline_lines = _cf.headline_lines

_CONTRACT: Columns = [
    "code",
    "recycler",
    "facility",
    "scope",
    "starts_on",
    "ends_on",
    "target_recovery_bp",
    "gate_fee_per_tonne",
    "hazardous_licensed",
    "status",
    "batch_count",
]
_BATCH: Columns = [
    "code",
    "site",
    "asset",
    "contract",
    "source_kind",
    "origin",
    "unit_count",
    "input_mass_kg",
    "retired_on",
    "status",
    "accounted_bp",
    "recovery_rate_bp",
]
_COMPOSITION: Columns = [
    "code",
    "batch",
    "site",
    "material",
    "expected_mass_kg",
    "share_bp",
    "recovered_grams",
    "status",
]
_NOTE = _F("--note", conv=or_empty)
_ON = _F("--on")
_CODE_ONLY = (_F("code"),)
_SITE_REQ = _F("--site", kw="site_code", **REQ)
_SITE_FILTER = _F("--site", kw="site_code")
_BATCH_REQ = _F("--batch", kw="batch_code", **REQ)
_BATCH_FILTER = _F("--batch", kw="batch_code")
_CONTRACT_FILTER = _F("--contract", kw="contract_code")


def _performance_lines(report: Payload) -> list[str]:
    return headline_lines(
        f"{report['contract_count']} recycler contracts;"
        f" {report['below_target_count']} below their recovery target",
        (
            list(report["contracts"]),
            [
                "contract",
                "recycler",
                "scope",
                "status",
                "target_recovery_bp",
                "judged_recovery_rate_bp",
                "input_kg",
                "recovered_kg",
                "gate_fees",
                "net_cents",
                "certificate_count",
            ],
        ),
    )


def _mass_balance_lines(report: Payload) -> list[str]:
    return headline_lines(
        f"{report['batch_count']} batches;"
        f" {report['incomplete_count']} processed with incomplete mass balance"
        f" (tolerance {report['tolerance_bp']} bp)",
        (
            list(report["batches"]),
            [
                "batch",
                "site",
                "contract",
                "source_kind",
                "status",
                "input_kg",
                "accounted_bp",
                "recovery_rate_bp",
                "complete",
            ],
        ),
    )


def _recycler_group(sub: SubParsers) -> None:
    unit = ("recycling_contract", _CONTRACT)
    command_group(
        sub,
        "recycler",
        "recycler contracts and contract performance",
        (
            _E(
                "add",
                "draft a recycler contract with a recovery target",
                *unit,
                recycling.add_contract,
                (
                    _F("code"),
                    _F("--recycler", **REQ),
                    _F("--facility", **REQ),
                    _F("--permit-ref", **REQ),
                    _F("--scope", choices=recycling.CONTRACT_SCOPES, **REQ),
                    _F("--starts-on", **REQ),
                    _F("--ends-on", **REQ),
                    _F(
                        "--target-recovery-percent",
                        kw="target_recovery_bp",
                        conv=percent("target_recovery"),
                        **REQ,
                    ),
                    _F(
                        "--gate-fee-per-tonne",
                        kw="gate_fee_cents_per_tonne",
                        conv=opt(money("gate_fee_per_tonne"), 0),
                    ),
                    _F("--hazardous-licensed", action="store_true"),
                    _NOTE,
                ),
            ),
            _L(
                "list",
                "list recycler contracts with batch rollups",
                "recycling_contracts",
                _CONTRACT,
                recycling.list_contracts,
                (
                    _F("--status", choices=recycling.CONTRACT_STATUSES),
                    _F("--scope", choices=recycling.CONTRACT_SCOPES),
                    _F("--recycler"),
                ),
            ),
            _R("show", "show one recycler contract", *unit, recycling.get_contract, _CODE_ONLY),
            _cf.status_leaf(
                "status",
                "draft/active (second-person approval)/suspended/expired/terminated",
                "recycling_contract",
                recycling.set_contract_status,
                recycling.CONTRACT_STATUSES,
                (_ON,),
            ),
            lines_report_command(
                "performance",
                "recovery against each contract target; exit 1 below target",
                "contract_performance",
                recycling_reports.contract_performance,
                (_CONTRACT_FILTER,),
                _performance_lines,
                negative="below_target",
            ),
        ),
    )


def _batch_group(sub: SubParsers) -> None:
    unit = ("eol_batch", _BATCH)
    command_group(
        sub,
        "eolbatch",
        "end-of-life batches, assignment and mass balance",
        (
            _E(
                "add",
                "collect a counted, weighed end-of-life batch at a site",
                *unit,
                recycling_batches.add_batch,
                (
                    _F("code"),
                    _SITE_REQ,
                    _F("--asset", kw="asset_code"),
                    _F("--source-kind", choices=recycling.SOURCE_KINDS, **REQ),
                    _F("--origin", choices=recycling.ORIGINS, **REQ),
                    _F("--unit-count", type=int, **REQ),
                    _F(
                        "--unit-mass-kg",
                        kw="unit_mass_grams",
                        conv=mass("unit_mass_kg"),
                        **REQ,
                    ),
                    _F("--retired-on", **REQ),
                    _NOTE,
                ),
            ),
            _L(
                "list",
                "list end-of-life batches with mass-balance rollups",
                "eol_batches",
                _BATCH,
                recycling_batches.list_batches,
                (
                    _SITE_FILTER,
                    _CONTRACT_FILTER,
                    _F("--status", choices=recycling.BATCH_STATUSES),
                    _F("--source-kind", choices=recycling.SOURCE_KINDS),
                    _F("--origin", choices=recycling.ORIGINS),
                ),
            ),
            _R(
                "show", "show one end-of-life batch", *unit, recycling_batches.get_batch, _CODE_ONLY
            ),
            _E(
                "assign",
                "assign an active recycler contract before dispatch",
                *unit,
                recycling_batches.assign_batch,
                (
                    _F("code"),
                    _F("--contract", kw="contract_code", **REQ),
                    _ON,
                ),
            ),
            _cf.status_leaf(
                "status",
                "collected/stored/processing/processed/quarantined/closed/cancelled",
                "eol_batch",
                recycling_batches.set_batch_status,
                recycling.BATCH_STATUSES,
                (_ON,),
            ),
            lines_report_command(
                "mass-balance",
                "per-batch accounted share; exit 1 on incomplete processed batches",
                "mass_balance",
                recycling_reports.mass_balance_report,
                (_SITE_FILTER, _CONTRACT_FILTER),
                _mass_balance_lines,
                negative="incomplete_found",
            ),
        ),
    )


def _composition_group(sub: SubParsers) -> None:
    unit = ("batch_composition", _COMPOSITION)
    command_group(
        sub,
        "composition",
        "declared material composition of end-of-life batches",
        (
            _E(
                "add",
                "declare one material line of a batch composition",
                *unit,
                recycling_composition.add_composition,
                (
                    _F("code"),
                    _BATCH_REQ,
                    _F("--material", choices=recycling.MATERIALS, **REQ),
                    _F(
                        "--expected-mass-kg",
                        kw="expected_mass_grams",
                        conv=mass("expected_mass_kg"),
                        **REQ,
                    ),
                    _NOTE,
                ),
            ),
            _L(
                "list",
                "list composition lines with recovery against expectation",
                "batch_compositions",
                _COMPOSITION,
                recycling_composition.list_compositions,
                (
                    _BATCH_FILTER,
                    _SITE_FILTER,
                    _F("--material", choices=recycling.MATERIALS),
                    _F("--status", choices=recycling.COMPOSITION_STATUSES),
                ),
            ),
            _R(
                "show",
                "show one composition line",
                *unit,
                recycling_composition.get_composition,
                _CODE_ONLY,
            ),
            _cf.status_leaf(
                "status",
                "declared/verified (second person)",
                "batch_composition",
                recycling_composition.set_composition_status,
                recycling.COMPOSITION_STATUSES,
                (_ON,),
            ),
        ),
    )


def register(sub: SubParsers) -> None:
    _recycler_group(sub)
    _batch_group(sub)
    _composition_group(sub)
