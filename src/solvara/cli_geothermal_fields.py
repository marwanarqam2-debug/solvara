"""CLI for geothermal plants, wells and reservoir monitoring.

Split from ``cli_geothermal`` at the head seam: field specs and report-line declarations
live here; mutations stay in ``cli_geothermal``, which
import surface.
"""

from __future__ import annotations

from solvara import cli_fields as _cf
from solvara import geothermal
from solvara.cli_common import Columns, SubParsers, command_group
from solvara.render import Payload

_E, _L, _R, _F = _cf.entity_command, _cf.list_command, _cf.read_command, _cf.field
REQ = _cf.REQ
milli, opt, or_empty, percent, power = _cf.milli, _cf.opt, _cf.or_empty, _cf.percent, _cf.power
lines_report_command = _cf.lines_report_command
headline_lines = _cf.headline_lines
_NOTE, _CODE, _ON = _cf.NOTE_FIELD, _cf.CODE_FIELD, _F("--on")
_SITE_FILTER = _F("--site", kw="site_code")
_PLANT_REQ, _PLANT_FILTER = _cf.ref_fields("plant")
_WELL_REQ, _WELL_FILTER = _cf.ref_fields("well")

_PLANT: Columns = [
    "code",
    "site",
    "name",
    "plant_kind",
    "status",
    ("rated_kw", "rated kw"),
    ("design_flow_kg_s", "flow kg/s"),
    "reinjection_target_bp",
    "active_well_count",
    "production_flow_share_bp",
    "open_workover_count",
]
_WELL: Columns = [
    "code",
    "plant",
    "well_kind",
    "status",
    ("depth_m", "depth m"),
    ("max_flow_kg_s", "max flow"),
    ("design_temp_c", "design C"),
    "latest_pressure_milli_bar",
    "flow_utilisation_bp",
    "open_workover",
]
_READING: Columns = [
    "code",
    "well",
    "read_at",
    ("pressure_bar", "bar"),
    ("temp_c", "C"),
    ("flow_kg_s", "flow"),
    "below_min_pressure",
    "status",
    "verified_by",
]
_BRINE: Columns = [
    "code",
    "well",
    "sampled_on",
    "ph",
    ("silica_mg_l", "silica"),
    ("scaling_index", "scaling"),
    "scaling_risk",
    "status",
    "verified_by",
]


_decline_lines = _cf.report_lines(
    "{well_count} wells, {concern_count} decline concerns, {below_min_pressure_count} below "
    "minimum pressure, {insufficient_count} with insufficient readings",
    (
        "wells",
        [
            "well",
            "plant",
            "well_kind",
            "verified_readings",
            "span_days",
            "pressure_change_bp",
            "annualised_pressure_decline_bp",
            "concern",
        ],
    ),
)


_compliance_lines = _cf.report_lines(
    "{compliant_count} of {plant_count} plants compliant; {violation_count} violations",
    (
        "plants",
        [
            "plant",
            "site",
            "compliance_bp",
            "target_bp",
            "waived_records",
            "high_scaling_risk_samples",
            "compliant",
        ],
    ),
)


_performance_lines = _cf.report_lines(
    "{from} to {to}: {judged_count} judged plants, {shortfall_count} shortfalls, "
    "{watch_count} watch, fleet capacity factor {fleet_capacity_factor_bp} bp",
    (
        "plants",
        [
            "plant",
            "site",
            "plant_kind",
            "status",
            "capacity_factor_bp",
            "peer_median_capacity_factor_bp",
            "peer_delta_bp",
            "decline_bp",
            "coverage_bp",
            "classification",
        ],
    ),
)


def _summary_lines(report: Payload) -> list[str]:
    return [
        f"as of {report['as_of']}: {report['plant_count']} plants,"
        f" {report['well_count']} wells",
        f"confirmed output {report['confirmed_electric_kwh']} kWh electric,"
        f" {report['confirmed_heat_kwh']} kWh heat",
        f"heat settled {report['heat_settled_usd']} USD, outstanding"
        f" {report['heat_outstanding_usd']} USD",
        f"{report['open_workover_count']} open workovers,"
        f" {report['overdue_workover_count']} overdue",
    ]


def _plant_group(sub: SubParsers) -> None:
    unit = ("geo_plant", _PLANT)
    command_group(
        sub,
        "geoplant",
        "geothermal plant register",
        (
            _E(
                "add",
                "register a geothermal plant",
                *unit,
                geothermal.add_plant,
                (
                    _cf.CODE_FIELD,
                    _F("--site", kw="site_code", **REQ),
                    _F("--name", **REQ),
                    _F("--kind", kw="plant_kind", choices=geothermal.PLANT_KINDS, **REQ),
                    _F("--rated-kw", kw="rated_power_w", conv=power("rated_kw"), **REQ),
                    _F(
                        "--thermal-capacity-kw",
                        kw="thermal_capacity_w",
                        conv=power("thermal_capacity_kw"),
                        **REQ,
                    ),
                    _F(
                        "--design-flow-kg-s",
                        kw="design_flow_milli_kg_s",
                        conv=milli("design_flow_kg_s"),
                        **REQ,
                    ),
                    _F(
                        "--reinjection-target-percent",
                        kw="reinjection_target_bp",
                        conv=percent("reinjection_target"),
                        **REQ,
                    ),
                    _F(
                        "--min-pressure-bar",
                        kw="min_pressure_milli_bar",
                        conv=milli("min_pressure_bar"),
                        **REQ,
                    ),
                    _F(
                        "--max-silica-mg-l",
                        kw="max_silica_milli_mg_l",
                        conv=milli("max_silica_mg_l"),
                        **REQ,
                    ),
                    _F(
                        "--scaling-limit",
                        kw="scaling_limit_milli",
                        conv=milli("scaling_limit"),
                        **REQ,
                    ),
                    _cf.NOTE_FIELD,
                ),
            ),
            _L(
                "list",
                "list geothermal plants",
                "geo_plants",
                _PLANT,
                geothermal.list_plants,
                (
                    _cf.SITE_FILTER_FIELD,
                    _F("--status", choices=geothermal.PLANT_STATUSES),
                    _F("--kind", kw="plant_kind", choices=geothermal.PLANT_KINDS),
                ),
            ),
            _R("show", "show one geothermal plant", *unit, geothermal.get_plant, (_cf.CODE_FIELD,)),
            _cf.status_leaf(
                "status",
                "draft/active/suspended/retired",
                "geo_plant",
                geothermal.set_plant_status,
                geothermal.PLANT_STATUSES,
            ),
        ),
    )
