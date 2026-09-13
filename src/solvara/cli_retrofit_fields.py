"""CLI for building retrofit and energy-efficiency programmes.

Split from ``cli_retrofit`` at the head seam: field specs and report-line declarations
live here; mutations stay in ``cli_retrofit``, which
import surface.
"""

from __future__ import annotations

from solvara import cli_fields as _cf
from solvara import (
    retrofit_buildings,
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
