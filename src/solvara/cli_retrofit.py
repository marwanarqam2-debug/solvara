"""CLI for building retrofit and energy-efficiency programmes."""

from __future__ import annotations

from solvara import cli_fields as _cf
from solvara import (
    retrofit_buildings,
    retrofit_measures,
    retrofit_packages,
    retrofit_reports,
)
from solvara.cli_common import Columns, SubParsers, command_group
from solvara.cli_retrofit_delivery import register_delivery as register_delivery

_E, _L, _R, _F = _cf.entity_command, _cf.list_command, _cf.read_command, _cf.field
REQ = _cf.REQ
money, opt, percent, energy = _cf.money, _cf.opt, _cf.percent, _cf.energy
lines_report_command = _cf.lines_report_command
_NOTE, _ON, _CODE_ONLY = _cf.NOTE_FIELD, _cf.ON_FIELD, _cf.CODE_ONLY_FIELDS
_BUILDING_REQ, _BUILDING_FILTER = _cf.ref_fields("building")
_PACKAGE_REQ, _PACKAGE_FILTER = _cf.ref_fields("package")
_CONTRACTOR_REQ, _CONTRACTOR_FILTER = _cf.ref_fields("contractor")

_BUILDING: Columns = [
    "code",
    "site",
    "name",
    "kind",
    "floor_area_m2",
    "baseline_energy_wh",
    "baseline_intensity_wh_per_m2",
    "verified_audits",
    "installed_measures",
    "verified_saving_bp",
    "open_complaints",
    "status",
]
_AUDIT: Columns = [
    "code",
    "building",
    "audit_level",
    "auditor",
    "audited_on",
    "baseline_wh",
    "recommended_saving_bp",
    "recommended_saving_wh",
    "status",
]
_MEASURE: Columns = [
    "code",
    "building",
    "kind",
    "name",
    "est_cost_cents",
    "est_annual_saving_wh",
    "saving_bp_of_baseline",
    "cost_cents_per_annual_kwh",
    "status",
]
_PACKAGE: Columns = [
    "code",
    "building",
    "name",
    "measures",
    "est_cost_cents",
    "budget_cents",
    "est_saving_bp",
    "target_saving_bp",
    "status",
]
_portfolio_lines = _cf.report_lines(
    "{building_count} buildings as of {as_of}: baseline"
    " {baseline_energy_wh} Wh, verified saving {verified_saving_wh} Wh"
    " ({verified_saving_bp} bp), net invested {net_invested_cents} cents,"
    " {open_complaints} open comfort complaints",
    (
        "buildings",
        [
            "building",
            "site",
            "kind",
            "status",
            "baseline_intensity_wh_per_m2",
            "verified_saving_bp",
            "open_complaints",
        ],
    ),
)


def _building_group(sub: SubParsers) -> None:
    unit = ("retrofit_building", _BUILDING)
    command_group(
        sub,
        "rbbuilding",
        "retrofit building register",
        (
            _E(
                "add",
                "register a building for retrofit",
                *unit,
                retrofit_buildings.add_building,
                (
                    _F("code"),
                    _cf.SITE_FIELD,
                    _F("--name", **REQ),
                    _F("--kind", choices=retrofit_buildings.BUILDING_KINDS, **REQ),
                    _F("--floor-area-m2", type=int, **REQ),
                    _F("--year-built", type=int, **REQ),
                    _F(
                        "--baseline-energy-kwh",
                        kw="baseline_energy_wh",
                        conv=energy("baseline_energy"),
                        **REQ,
                    ),
                    _F("--baseline-year", type=int, **REQ),
                    _F(
                        "--heating-fuel",
                        choices=retrofit_buildings.HEATING_FUELS,
                        **REQ,
                    ),
                    _NOTE,
                ),
            ),
            _L(
                "list",
                "list buildings with audit, saving and comfort position",
                "retrofit_buildings",
                _BUILDING,
                retrofit_buildings.list_buildings,
                (
                    _cf.SITE_FILTER_FIELD,
                    _F("--status", choices=retrofit_buildings.BUILDING_STATUSES),
                    _F("--kind", choices=retrofit_buildings.BUILDING_KINDS),
                ),
            ),
            _R("show", "show one building", *unit, retrofit_buildings.get_building, _CODE_ONLY),
            _cf.status_leaf(
                "status",
                "draft/active/suspended/retired",
                "retrofit_building",
                retrofit_buildings.set_building_status,
                retrofit_buildings.BUILDING_STATUSES,
                (_ON,),
            ),
            lines_report_command(
                "report",
                "portfolio baseline, verified saving and comfort position",
                "retrofit_portfolio_report",
                retrofit_reports.portfolio_report,
                (_cf.SITE_FILTER_FIELD, _F("--as-of")),
                _portfolio_lines,
                negative="has_portfolio_concern",
            ),
        ),
    )


def _audit_group(sub: SubParsers) -> None:
    unit = ("retrofit_audit", _AUDIT)
    command_group(
        sub,
        "rbaudit",
        "building energy audits",
        (
            _E(
                "add",
                "record an energy audit of a building",
                *unit,
                retrofit_buildings.add_audit,
                (
                    _F("code"),
                    _BUILDING_REQ,
                    _F("--audit-level", choices=retrofit_buildings.AUDIT_LEVELS, **REQ),
                    _F("--auditor", **REQ),
                    _F("--audited-on", **REQ),
                    _F(
                        "--baseline-kwh",
                        kw="baseline_wh",
                        conv=energy("baseline"),
                        **REQ,
                    ),
                    _F(
                        "--recommended-saving-percent",
                        kw="recommended_saving_bp",
                        conv=percent("recommended_saving"),
                        **REQ,
                    ),
                    _F("--cost-usd", kw="cost_cents", conv=money("cost"), **REQ),
                    _NOTE,
                ),
            ),
            _L(
                "list",
                "list energy audits",
                "retrofit_audits",
                _AUDIT,
                retrofit_buildings.list_audits,
                (
                    _BUILDING_FILTER,
                    _F("--status", choices=retrofit_buildings.AUDIT_STATUSES),
                    _F("--audit-level", choices=retrofit_buildings.AUDIT_LEVELS),
                ),
            ),
            _R("show", "show one audit", *unit, retrofit_buildings.get_audit, _CODE_ONLY),
            _cf.status_leaf(
                "status",
                "recorded/verified (second person)/void",
                "retrofit_audit",
                retrofit_buildings.set_audit_status,
                retrofit_buildings.AUDIT_STATUSES,
                (_ON,),
            ),
        ),
    )


def _measure_group(sub: SubParsers) -> None:
    unit = ("retrofit_measure", _MEASURE)
    command_group(
        sub,
        "rbmeasure",
        "retrofit measures for a building",
        (
            _E(
                "add",
                "propose a retrofit measure",
                *unit,
                retrofit_measures.add_measure,
                (
                    _F("code"),
                    _BUILDING_REQ,
                    _F("--audit", kw="audit_code"),
                    _F("--kind", choices=retrofit_measures.MEASURE_KINDS, **REQ),
                    _F("--name", **REQ),
                    _F(
                        "--est-cost-usd",
                        kw="est_cost_cents",
                        conv=money("est_cost"),
                        **REQ,
                    ),
                    _F(
                        "--est-annual-saving-kwh",
                        kw="est_annual_saving_wh",
                        conv=energy("est_annual_saving"),
                        **REQ,
                    ),
                    _F("--lifetime-years", type=int, **REQ),
                    _NOTE,
                ),
            ),
            _L(
                "list",
                "list measures with cost-effectiveness",
                "retrofit_measures",
                _MEASURE,
                retrofit_measures.list_measures,
                (
                    _BUILDING_FILTER,
                    _F("--status", choices=retrofit_measures.MEASURE_STATUSES),
                    _F("--kind", choices=retrofit_measures.MEASURE_KINDS),
                ),
            ),
            _R("show", "show one measure", *unit, retrofit_measures.get_measure, _CODE_ONLY),
            _cf.status_leaf(
                "status",
                "proposed/approved/rejected (second person)/superseded",
                "retrofit_measure",
                retrofit_measures.set_measure_status,
                retrofit_measures.MEASURE_STATUSES,
                (_ON,),
            ),
        ),
    )


def _package_group(sub: SubParsers) -> None:
    unit = ("retrofit_package", _PACKAGE)
    command_group(
        sub,
        "rbpackage",
        "retrofit measure packages",
        (
            _E(
                "add",
                "draft a retrofit package for a building",
                *unit,
                retrofit_packages.add_package,
                (
                    _F("code"),
                    _BUILDING_REQ,
                    _F("--name", **REQ),
                    _F(
                        "--target-saving-percent",
                        kw="target_saving_bp",
                        conv=percent("target_saving"),
                        **REQ,
                    ),
                    _F("--budget-usd", kw="budget_cents", conv=money("budget"), **REQ),
                    _NOTE,
                ),
            ),
            _L(
                "list",
                "list packages with estimate, budget and target position",
                "retrofit_packages",
                _PACKAGE,
                retrofit_packages.list_packages,
                (
                    _BUILDING_FILTER,
                    _F("--status", choices=retrofit_packages.PACKAGE_STATUSES),
                ),
            ),
            _R("show", "show one package", *unit, retrofit_packages.get_package, _CODE_ONLY),
            _E(
                "measure-add",
                "bundle an approved measure into a draft package",
                *unit,
                retrofit_packages.add_package_measure,
                (
                    _F("code"),
                    _F("--measure", kw="measure_code", **REQ),
                    _F("--sequence", type=int, **REQ),
                ),
            ),
            _E(
                "measure-remove",
                "remove a measure from a draft package",
                *unit,
                retrofit_packages.remove_package_measure,
                (_F("code"), _F("--measure", kw="measure_code", **REQ)),
            ),
            _cf.status_leaf(
                "status",
                "draft/approved (second person)/in_progress/completed/cancelled",
                "retrofit_package",
                retrofit_packages.set_package_status,
                retrofit_packages.PACKAGE_STATUSES,
                (_ON,),
            ),
        ),
    )


def register(sub: SubParsers) -> None:
    _building_group(sub)
    _audit_group(sub)
    _measure_group(sub)
    _package_group(sub)
    register_delivery(sub)
    from solvara.cli_retrofit_ops import register_epc_comfort

    register_epc_comfort(sub)
