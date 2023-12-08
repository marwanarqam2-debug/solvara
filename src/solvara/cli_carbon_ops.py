"""CLI for carbon movements: transfers, retirements, emissions.

Split from ``cli_carbon`` (projects and credit batches) at the
operations seam, like ``cli_agri_ops``; shared columns and field
specs are imported from there so both halves present identically.
"""

from __future__ import annotations

from solvara import carbon_ops, emissions
from solvara import cli_fields as _cf
from solvara.cli_carbon import (
    _BATCH_FILTER,
    _EMISSIONS,
    _PROJECT_FILTER,
    _QTY,
    _RETIREMENT,
    _TRANSFER,
)
from solvara.cli_common import SubParsers, command_group

_E, _L, _R, _F = _cf.entity_command, _cf.list_command, _cf.read_command, _cf.field
REQ = _cf.REQ
milli, or_empty = _cf.milli, _cf.or_empty
status_command = _cf.status_command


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
                    _cf.NOTE_FIELD,
                ),
            ),
            _L(
                "list",
                "list credit transfers",
                "credit_transfers",
                _TRANSFER,
                carbon_ops.list_transfers,
                (
                    _BATCH_FILTER,
                    _PROJECT_FILTER,
                    _F("--status", choices=carbon_ops.TRANSFER_STATUSES),
                ),
            ),
            _R(
                "show",
                "show one credit transfer",
                *transfer,
                carbon_ops.get_transfer,
                _cf.CODE_ONLY_FIELDS,
            ),
            _E(
                "approve",
                "approve a pending transfer (second person, reserves credits)",
                *transfer,
                carbon_ops.approve_transfer,
                _cf.CODE_ON_FIELDS,
            ),
            _E(
                "reject",
                "reject a pending/approved transfer (second person)",
                *transfer,
                carbon_ops.reject_transfer,
                _cf.CODE_ON_FIELDS,
            ),
            _E(
                "complete",
                "complete an approved transfer; credits leave the batch",
                *transfer,
                carbon_ops.complete_transfer,
                _cf.CODE_ON_FIELDS,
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
                    _cf.NOTE_FIELD,
                ),
            ),
            _L(
                "list",
                "list credit retirements",
                "credit_retirements",
                _RETIREMENT,
                carbon_ops.list_retirements,
                (
                    _BATCH_FILTER,
                    _PROJECT_FILTER,
                    _F("--status", choices=carbon_ops.RETIREMENT_STATUSES),
                    _F("--purpose", choices=carbon_ops.PURPOSES),
                ),
            ),
            _R(
                "show",
                "show one credit retirement",
                *retirement,
                carbon_ops.get_retirement,
                _cf.CODE_ONLY_FIELDS,
            ),
            _E(
                "cancel",
                "cancel a retirement (second person); credits return",
                *retirement,
                carbon_ops.cancel_retirement,
                _cf.CODE_ON_FIELDS,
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
                    _cf.NOTE_FIELD,
                ),
            ),
            _L(
                "list",
                "list emissions entries",
                "emissions_inventory",
                _EMISSIONS,
                emissions.list_entries,
                (
                    _cf.SITE_FILTER_FIELD,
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
                _cf.CODE_ONLY_FIELDS,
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
    _transfer_group(sub)
    _retire_group(sub)
    _emissions_group(sub)
