"""CLI for building retrofit and energy-efficiency programmes."""

from __future__ import annotations  # noqa: I001

from solvara import cli_fields as _cf
from solvara import (
    retrofit_buildings,
    retrofit_measures,
    retrofit_packages,
)
from solvara.cli_common import SubParsers, command_group
from solvara.cli_retrofit_delivery import register_delivery as register_delivery

from solvara.cli_retrofit_fields import (
    _E as _E,
    _L as _L,
    _R as _R,
    _F as _F,
    REQ as REQ,
    money as money,
    opt as opt,
    percent as percent,
    energy as energy,
    lines_report_command as lines_report_command,
    _NOTE as _NOTE,
    _ON as _ON,
    _CODE_ONLY as _CODE_ONLY,
    _BUILDING_REQ as _BUILDING_REQ,
    _BUILDING_FILTER as _BUILDING_FILTER,
    _PACKAGE_REQ as _PACKAGE_REQ,
    _PACKAGE_FILTER as _PACKAGE_FILTER,
    _CONTRACTOR_REQ as _CONTRACTOR_REQ,
    _CONTRACTOR_FILTER as _CONTRACTOR_FILTER,
    _BUILDING as _BUILDING,
    _AUDIT as _AUDIT,
    _MEASURE as _MEASURE,
    _PACKAGE as _PACKAGE,
    _portfolio_lines as _portfolio_lines,
    _building_group as _building_group,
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
