"""CLI for retrofit EPC contracts and comfort complaints.

Split from cli_retrofit at the guarantee/comfort seam: buildings,
audits, measures, packages, installations, M&V and incentives stay
there; EPC guarantees and occupant complaints register here.
"""

from __future__ import annotations

from solvara import cli_fields as _cf
from solvara import retrofit_comfort, retrofit_mv, retrofit_reports
from solvara.cli_common import Columns, SubParsers, command_group

_E, _L, _R, _F = _cf.entity_command, _cf.list_command, _cf.read_command, _cf.field
REQ = _cf.REQ
money, energy = _cf.money, _cf.energy
lines_report_command = _cf.lines_report_command
_NOTE, _ON, _CODE_ONLY = _cf.NOTE_FIELD, _cf.ON_FIELD, _cf.CODE_ONLY_FIELDS
_BUILDING_REQ, _BUILDING_FILTER = _cf.ref_fields("building")
_CONTRACTOR_REQ, _CONTRACTOR_FILTER = _cf.ref_fields("contractor")

_EPC: Columns = [
    "code",
    "building",
    "contractor",
    "guaranteed_annual_saving_wh",
    "annual_fee_cents",
    "starts_on",
    "ends_on",
    "verified_saving_wh",
    "status",
]

_COMPLAINT: Columns = [
    "code",
    "building",
    "category",
    "severity",
    "reported_on",
    "status",
    "resolved_on",
]

_epc_lines = _cf.report_lines(
    "{contract_count} live EPC contracts as of {as_of}: guaranteed"
    " {guaranteed_to_date_wh} Wh to date, verified {verified_saving_wh} Wh",
    (
        "contracts",
        [
            "epc",
            "building",
            "contractor",
            "guaranteed_to_date_wh",
            "verified_saving_wh",
            "shortfall_wh",
        ],
    ),
)

_comfort_lines = _cf.report_lines(
    "{open_count} open comfort complaints as of {as_of},"
    " {severe_open_count} severe; mean age {mean_open_age_days} days",
    ("complaints", ["complaint", "building", "category", "severity", "age_days"]),
    ("by_category", ["category", "complaints", "severe"]),
)


def _epc_group(sub: SubParsers) -> None:
    unit = ("retrofit_epc_contract", _EPC)
    command_group(
        sub,
        "rbepc",
        "energy-performance contracts with guaranteed savings",
        (
            _E(
                "add",
                "draft an EPC contract for a building",
                *unit,
                retrofit_mv.add_epc,
                (
                    _F("code"),
                    _BUILDING_REQ,
                    _CONTRACTOR_REQ,
                    _F(
                        "--guaranteed-annual-saving-kwh",
                        kw="guaranteed_annual_saving_wh",
                        conv=energy("guaranteed_annual_saving"),
                        **REQ,
                    ),
                    _F(
                        "--annual-fee-usd",
                        kw="annual_fee_cents",
                        conv=money("annual_fee"),
                        **REQ,
                    ),
                    _F("--starts-on", **REQ),
                    _F("--ends-on", **REQ),
                    _NOTE,
                ),
            ),
            _L(
                "list",
                "list EPC contracts with verified saving to date",
                "retrofit_epc_contracts",
                _EPC,
                retrofit_mv.list_epc,
                (
                    _BUILDING_FILTER,
                    _CONTRACTOR_FILTER,
                    _F("--status", choices=retrofit_mv.EPC_STATUSES),
                ),
            ),
            _R("show", "show one EPC contract", *unit, retrofit_mv.get_epc, _CODE_ONLY),
            _cf.status_leaf(
                "status",
                "draft/active/suspended/expired/terminated",
                "retrofit_epc_contract",
                retrofit_mv.set_epc_status,
                retrofit_mv.EPC_STATUSES,
            ),
            lines_report_command(
                "report",
                "guarantees against prorated verified saving",
                "retrofit_epc_report",
                retrofit_reports.epc_report,
                (_F("--as-of"),),
                _epc_lines,
                negative="has_epc_concern",
            ),
        ),
    )


def _comfort_group(sub: SubParsers) -> None:
    unit = ("retrofit_complaint", _COMPLAINT)
    command_group(
        sub,
        "rbcomfort",
        "occupant comfort complaints",
        (
            _E(
                "add",
                "log a comfort complaint against a building",
                *unit,
                retrofit_comfort.add_complaint,
                (
                    _F("code"),
                    _BUILDING_REQ,
                    _F(
                        "--category",
                        choices=retrofit_comfort.COMPLAINT_CATEGORIES,
                        **REQ,
                    ),
                    _F(
                        "--severity",
                        choices=retrofit_comfort.COMPLAINT_SEVERITIES,
                        **REQ,
                    ),
                    _F("--reported-on", **REQ),
                    _F("--description", **REQ),
                    _NOTE,
                ),
            ),
            _L(
                "list",
                "list comfort complaints",
                "retrofit_complaints",
                _COMPLAINT,
                retrofit_comfort.list_complaints,
                (
                    _BUILDING_FILTER,
                    _F("--status", choices=retrofit_comfort.COMPLAINT_STATUSES),
                    _F("--category", choices=retrofit_comfort.COMPLAINT_CATEGORIES),
                    _F("--severity", choices=retrofit_comfort.COMPLAINT_SEVERITIES),
                ),
            ),
            _R(
                "show",
                "show one complaint",
                *unit,
                retrofit_comfort.get_complaint,
                _CODE_ONLY,
            ),
            _cf.status_leaf(
                "status",
                "open/investigating/resolved (second person)/closed",
                "retrofit_complaint",
                retrofit_comfort.set_complaint_status,
                retrofit_comfort.COMPLAINT_STATUSES,
                (_ON, _F("--resolution", conv=_cf.or_empty)),
            ),
            lines_report_command(
                "report",
                "open comfort complaints, ageing and stale cases",
                "retrofit_comfort_report",
                retrofit_reports.comfort_report,
                (_BUILDING_FILTER, _F("--as-of")),
                _comfort_lines,
                negative="has_comfort_concern",
            ),
        ),
    )


def register_epc_comfort(sub: SubParsers) -> None:
    _epc_group(sub)
    _comfort_group(sub)
