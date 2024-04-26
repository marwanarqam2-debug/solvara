"""CLI for building retrofit and energy-efficiency programmes."""

from __future__ import annotations

from solvara import cli_fields as _cf
from solvara import (
    retrofit_buildings,
    retrofit_comfort,
    retrofit_delivery,
    retrofit_measures,
    retrofit_mv,
    retrofit_reports,
)
from solvara.cli_common import Columns, SubParsers, command_group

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
_INSTALL: Columns = [
    "code",
    "package",
    "building",
    "contractor",
    "starts_on",
    "ends_on",
    "measures_completed",
    "measures_total",
    "actual_cost_cents",
    "status",
]
_MV: Columns = [
    "code",
    "building",
    "package",
    "method",
    "period_start",
    "period_end",
    "baseline_wh",
    "actual_wh",
    "saving_wh",
    "saving_bp",
    "realisation_bp",
    "status",
]
_INCENTIVE: Columns = [
    "code",
    "building",
    "package",
    "programme",
    "kind",
    "applied_cents",
    "approved_cents",
    "paid_cents",
    "status",
]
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
_savings_lines = _cf.report_lines(
    "{record_count} verified M&V records as of {as_of}: saving"
    " {saving_wh} Wh ({saving_bp} bp of baseline), realisation"
    " {realisation_bp} bp of package estimates",
    (
        "records",
        ["mv_record", "building", "package", "saving_wh", "saving_bp", "realisation_bp"],
    ),
)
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
                retrofit_measures.add_package,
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
                retrofit_measures.list_packages,
                (
                    _BUILDING_FILTER,
                    _F("--status", choices=retrofit_measures.PACKAGE_STATUSES),
                ),
            ),
            _R("show", "show one package", *unit, retrofit_measures.get_package, _CODE_ONLY),
            _E(
                "measure-add",
                "bundle an approved measure into a draft package",
                *unit,
                retrofit_measures.add_package_measure,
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
                retrofit_measures.remove_package_measure,
                (_F("code"), _F("--measure", kw="measure_code", **REQ)),
            ),
            _cf.status_leaf(
                "status",
                "draft/approved (second person)/in_progress/completed/cancelled",
                "retrofit_package",
                retrofit_measures.set_package_status,
                retrofit_measures.PACKAGE_STATUSES,
                (_ON,),
            ),
        ),
    )


def _install_group(sub: SubParsers) -> None:
    unit = ("retrofit_installation", _INSTALL)
    command_group(
        sub,
        "rbinstall",
        "contractor installations of retrofit packages",
        (
            _E(
                "add",
                "plan a contractor installation of an approved package",
                *unit,
                retrofit_delivery.add_installation,
                (
                    _F("code"),
                    _PACKAGE_REQ,
                    _CONTRACTOR_REQ,
                    _F("--starts-on", **REQ),
                    _F("--ends-on", **REQ),
                    _NOTE,
                ),
            ),
            _L(
                "list",
                "list installations with progress and cost variance",
                "retrofit_installations",
                _INSTALL,
                retrofit_delivery.list_installations,
                (
                    _PACKAGE_FILTER,
                    _CONTRACTOR_FILTER,
                    _F("--status", choices=retrofit_delivery.INSTALLATION_STATUSES),
                ),
            ),
            _R(
                "show",
                "show one installation",
                *unit,
                retrofit_delivery.get_installation,
                _CODE_ONLY,
            ),
            _E(
                "progress",
                "record measures finished so far",
                *unit,
                retrofit_delivery.record_progress,
                (_F("code"), _F("--measures-completed", type=int, **REQ)),
            ),
            _cf.status_leaf(
                "status",
                "planned/in_progress/completed/verified (second person)/cancelled",
                "retrofit_installation",
                retrofit_delivery.set_installation_status,
                retrofit_delivery.INSTALLATION_STATUSES,
                (
                    _ON,
                    _F(
                        "--actual-cost-usd",
                        kw="actual_cost_cents",
                        conv=opt(money("actual_cost"), None),
                    ),
                ),
            ),
        ),
    )


def _mv_group(sub: SubParsers) -> None:
    unit = ("retrofit_mv_record", _MV)
    command_group(
        sub,
        "rbmv",
        "measured savings (measurement and verification)",
        (
            _E(
                "add",
                "record measured savings over a period",
                *unit,
                retrofit_mv.add_mv,
                (
                    _F("code"),
                    _BUILDING_REQ,
                    _PACKAGE_FILTER,
                    _F("--method", choices=retrofit_mv.MV_METHODS, **REQ),
                    _F("--period-start", **REQ),
                    _F("--period-end", **REQ),
                    _F(
                        "--baseline-kwh",
                        kw="baseline_wh",
                        conv=energy("baseline"),
                        **REQ,
                    ),
                    _F("--actual-kwh", kw="actual_wh", conv=energy("actual"), **REQ),
                    _F(
                        "--adjustment-kwh",
                        kw="adjustment_wh",
                        conv=opt(energy("adjustment"), 0),
                    ),
                    _NOTE,
                ),
            ),
            _L(
                "list",
                "list M&V records with derived saving and realisation",
                "retrofit_mv_records",
                _MV,
                retrofit_mv.list_mv,
                (
                    _BUILDING_FILTER,
                    _PACKAGE_FILTER,
                    _F("--status", choices=retrofit_mv.MV_STATUSES),
                    _F("--method", choices=retrofit_mv.MV_METHODS),
                ),
            ),
            _R("show", "show one M&V record", *unit, retrofit_mv.get_mv, _CODE_ONLY),
            _cf.status_leaf(
                "status",
                "recorded/verified (second person)/void",
                "retrofit_mv_record",
                retrofit_mv.set_mv_status,
                retrofit_mv.MV_STATUSES,
                (_ON,),
            ),
            lines_report_command(
                "report",
                "verified saving and realisation against package estimates",
                "retrofit_savings_report",
                retrofit_reports.savings_report,
                (_BUILDING_FILTER, _F("--as-of")),
                _savings_lines,
                negative="has_savings_concern",
            ),
        ),
    )


def _incentive_group(sub: SubParsers) -> None:
    unit = ("retrofit_incentive", _INCENTIVE)
    command_group(
        sub,
        "rbincentive",
        "retrofit incentives and grants",
        (
            _E(
                "add",
                "record an incentive application",
                *unit,
                retrofit_delivery.add_incentive,
                (
                    _F("code"),
                    _BUILDING_REQ,
                    _PACKAGE_FILTER,
                    _F("--programme", **REQ),
                    _F("--kind", choices=retrofit_delivery.INCENTIVE_KINDS, **REQ),
                    _F(
                        "--applied-usd",
                        kw="applied_cents",
                        conv=money("applied"),
                        **REQ,
                    ),
                    _F("--applied-on", **REQ),
                    _NOTE,
                ),
            ),
            _L(
                "list",
                "list incentives with applied/approved/paid money",
                "retrofit_incentives",
                _INCENTIVE,
                retrofit_delivery.list_incentives,
                (
                    _BUILDING_FILTER,
                    _F("--status", choices=retrofit_delivery.INCENTIVE_STATUSES),
                    _F("--kind", choices=retrofit_delivery.INCENTIVE_KINDS),
                ),
            ),
            _R(
                "show",
                "show one incentive",
                *unit,
                retrofit_delivery.get_incentive,
                _CODE_ONLY,
            ),
            _cf.status_leaf(
                "status",
                "applied/approved (second person)/paid/rejected/expired",
                "retrofit_incentive",
                retrofit_delivery.set_incentive_status,
                retrofit_delivery.INCENTIVE_STATUSES,
                (
                    _ON,
                    _F(
                        "--approved-usd",
                        kw="approved_cents",
                        conv=opt(money("approved"), None),
                    ),
                    _F("--paid-usd", kw="paid_cents", conv=opt(money("paid"), None)),
                ),
            ),
        ),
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


def register(sub: SubParsers) -> None:
    _building_group(sub)
    _audit_group(sub)
    _measure_group(sub)
    _package_group(sub)
    _install_group(sub)
    _mv_group(sub)
    _incentive_group(sub)
    _epc_group(sub)
    _comfort_group(sub)
