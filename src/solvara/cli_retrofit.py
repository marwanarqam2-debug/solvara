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
from solvara.cli_common import Columns, SubParsers

_E, _F = _cf.entity_command, _cf.field
REQ = _cf.REQ
money, opt, percent, energy = _cf.money, _cf.opt, _cf.percent, _cf.energy
lines_report_command = _cf.lines_report_command
_NOTE, _ON = _cf.NOTE_FIELD, _cf.ON_FIELD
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


def register(sub: SubParsers) -> None:
    _cf.register_group(
        sub,
        "rbbuilding",
        "retrofit building register",
        "retrofit_building",
        _BUILDING,
        label="building",
        add=(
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
        list_filters=(
            _cf.SITE_FILTER_FIELD,
            _F("--status", choices=retrofit_buildings.BUILDING_STATUSES),
            _F("--kind", choices=retrofit_buildings.BUILDING_KINDS),
        ),
        get_one=retrofit_buildings.get_building,
        list_fn=retrofit_buildings.list_buildings,
        status=(
            retrofit_buildings.set_building_status,
            retrofit_buildings.BUILDING_STATUSES,
            (_ON,),
        ),
        extra=(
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
    _cf.register_group(
        sub,
        "rbaudit",
        "building energy audits",
        "retrofit_audit",
        _AUDIT,
        label="audit",
        add=(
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
        list_filters=(
            _BUILDING_FILTER,
            _F("--status", choices=retrofit_buildings.AUDIT_STATUSES),
            _F("--audit-level", choices=retrofit_buildings.AUDIT_LEVELS),
        ),
        get_one=retrofit_buildings.get_audit,
        list_fn=retrofit_buildings.list_audits,
        status=(retrofit_buildings.set_audit_status, retrofit_buildings.AUDIT_STATUSES, (_ON,)),
    )
    _cf.register_group(
        sub,
        "rbmeasure",
        "retrofit measures for a building",
        "retrofit_measure",
        _MEASURE,
        label="measure",
        add=(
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
        list_filters=(
            _BUILDING_FILTER,
            _F("--status", choices=retrofit_measures.MEASURE_STATUSES),
            _F("--kind", choices=retrofit_measures.MEASURE_KINDS),
        ),
        get_one=retrofit_measures.get_measure,
        list_fn=retrofit_measures.list_measures,
        status=(retrofit_measures.set_measure_status, retrofit_measures.MEASURE_STATUSES, (_ON,)),
    )
    _cf.register_group(
        sub,
        "rbpackage",
        "retrofit measure packages",
        "retrofit_package",
        _PACKAGE,
        label="package",
        add=(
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
        list_filters=(
            _BUILDING_FILTER,
            _F("--status", choices=retrofit_measures.PACKAGE_STATUSES),
        ),
        get_one=retrofit_measures.get_package,
        list_fn=retrofit_measures.list_packages,
        status=(retrofit_measures.set_package_status, retrofit_measures.PACKAGE_STATUSES, (_ON,)),
        extra=(
            _E(
                "measure-add",
                "bundle an approved measure into a draft package",
                "retrofit_package",
                _PACKAGE,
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
                "retrofit_package",
                _PACKAGE,
                retrofit_measures.remove_package_measure,
                (_F("code"), _F("--measure", kw="measure_code", **REQ)),
            ),
        ),
    )
    _cf.register_group(
        sub,
        "rbinstall",
        "contractor installations of retrofit packages",
        "retrofit_installation",
        _INSTALL,
        label="installation",
        add=(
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
        list_filters=(
            _PACKAGE_FILTER,
            _CONTRACTOR_FILTER,
            _F("--status", choices=retrofit_delivery.INSTALLATION_STATUSES),
        ),
        get_one=retrofit_delivery.get_installation,
        list_fn=retrofit_delivery.list_installations,
        status=(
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
        extra=(
            _E(
                "progress",
                "record measures finished so far",
                "retrofit_installation",
                _INSTALL,
                retrofit_delivery.record_progress,
                (_F("code"), _F("--measures-completed", type=int, **REQ)),
            ),
        ),
    )
    _cf.register_group(
        sub,
        "rbmv",
        "measured savings (measurement and verification)",
        "retrofit_mv_record",
        _MV,
        label="M&V record",
        add=(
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
        list_filters=(
            _BUILDING_FILTER,
            _PACKAGE_FILTER,
            _F("--status", choices=retrofit_mv.MV_STATUSES),
            _F("--method", choices=retrofit_mv.MV_METHODS),
        ),
        get_one=retrofit_mv.get_mv,
        list_fn=retrofit_mv.list_mv,
        status=(retrofit_mv.set_mv_status, retrofit_mv.MV_STATUSES, (_ON,)),
        extra=(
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
    _cf.register_group(
        sub,
        "rbincentive",
        "retrofit incentives and grants",
        "retrofit_incentive",
        _INCENTIVE,
        label="incentive",
        add=(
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
        list_filters=(
            _BUILDING_FILTER,
            _F("--status", choices=retrofit_delivery.INCENTIVE_STATUSES),
            _F("--kind", choices=retrofit_delivery.INCENTIVE_KINDS),
        ),
        get_one=retrofit_delivery.get_incentive,
        list_fn=retrofit_delivery.list_incentives,
        status=(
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
    )
    _cf.register_group(
        sub,
        "rbepc",
        "energy-performance contracts with guaranteed savings",
        "retrofit_epc_contract",
        _EPC,
        label="EPC contract",
        add=(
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
        list_filters=(
            _BUILDING_FILTER,
            _CONTRACTOR_FILTER,
            _F("--status", choices=retrofit_mv.EPC_STATUSES),
        ),
        get_one=retrofit_mv.get_epc,
        list_fn=retrofit_mv.list_epc,
        status=(retrofit_mv.set_epc_status, retrofit_mv.EPC_STATUSES, ()),
        extra=(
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
    _cf.register_group(
        sub,
        "rbcomfort",
        "occupant comfort complaints",
        "retrofit_complaint",
        _COMPLAINT,
        label="complaint",
        add=(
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
        list_filters=(
            _BUILDING_FILTER,
            _F("--status", choices=retrofit_comfort.COMPLAINT_STATUSES),
            _F("--category", choices=retrofit_comfort.COMPLAINT_CATEGORIES),
            _F("--severity", choices=retrofit_comfort.COMPLAINT_SEVERITIES),
        ),
        get_one=retrofit_comfort.get_complaint,
        list_fn=retrofit_comfort.list_complaints,
        status=(
            retrofit_comfort.set_complaint_status,
            retrofit_comfort.COMPLAINT_STATUSES,
            (_ON, _F("--resolution", conv=_cf.or_empty)),
        ),
        extra=(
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
