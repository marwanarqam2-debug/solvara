"""CLI for geothermal plants, wells and reservoir monitoring."""

from __future__ import annotations

from solvara import cli_fields as _cf
from solvara import geo_monitoring, geo_reports, geothermal
from solvara.cli_common import Columns, SubParsers, command_group
from solvara.render import Payload

_E, _L, _R, _F = _cf.entity_command, _cf.list_command, _cf.read_command, _cf.field
REQ = _cf.REQ
milli, opt, or_empty, percent, power = _cf.milli, _cf.opt, _cf.or_empty, _cf.percent, _cf.power
lines_report_command = _cf.lines_report_command
headline_lines = _cf.headline_lines
_NOTE, _CODE, _ON = _cf.NOTE_FIELD, _cf.CODE_FIELD, _F("--on")
_SITE_FILTER = _F("--site", kw="site_code")
_PLANT_REQ = _F("--plant", kw="plant_code", **REQ)
_PLANT_FILTER = _F("--plant", kw="plant_code")
_WELL_REQ = _F("--well", kw="well_code", **REQ)
_WELL_FILTER = _F("--well", kw="well_code")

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


def _decline_lines(report: Payload) -> list[str]:
    return headline_lines(
        f"{report['well_count']} wells, {report['concern_count']} decline concerns,"
        f" {report['below_min_pressure_count']} below minimum pressure,"
        f" {report['insufficient_count']} with insufficient readings",
        (
            list(report["wells"]),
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


def _compliance_lines(report: Payload) -> list[str]:
    return headline_lines(
        f"{report['compliant_count']} of {report['plant_count']} plants compliant;"
        f" {report['violation_count']} violations",
        (
            list(report["plants"]),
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
                    _CODE,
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
                    _NOTE,
                ),
            ),
            _L(
                "list",
                "list geothermal plants",
                "geo_plants",
                _PLANT,
                geothermal.list_plants,
                (
                    _SITE_FILTER,
                    _F("--status", choices=geothermal.PLANT_STATUSES),
                    _F("--kind", kw="plant_kind", choices=geothermal.PLANT_KINDS),
                ),
            ),
            _R("show", "show one geothermal plant", *unit, geothermal.get_plant, (_CODE,)),
            _cf.status_leaf(
                "status",
                "draft/active/suspended/retired",
                "geo_plant",
                geothermal.set_plant_status,
                geothermal.PLANT_STATUSES,
            ),
        ),
    )


def _well_group(sub: SubParsers) -> None:
    unit = ("geo_well", _WELL)
    command_group(
        sub,
        "geowell",
        "production, injection and monitoring wells",
        (
            _E(
                "add",
                "register a well on a plant",
                *unit,
                geothermal.add_well,
                (
                    _CODE,
                    _PLANT_REQ,
                    _F("--kind", kw="well_kind", choices=geothermal.WELL_KINDS, **REQ),
                    _F("--depth-m", kw="depth_milli_m", conv=milli("depth_m"), **REQ),
                    _F(
                        "--max-flow-kg-s",
                        kw="max_flow_milli_kg_s",
                        conv=milli("max_flow_kg_s"),
                        **REQ,
                    ),
                    _F(
                        "--design-temp-c",
                        kw="design_temp_milli_c",
                        conv=milli("design_temp_c"),
                        **REQ,
                    ),
                    _NOTE,
                ),
            ),
            _L(
                "list",
                "list wells with latest verified readings",
                "geo_wells",
                _WELL,
                geothermal.list_wells,
                (
                    _PLANT_FILTER,
                    _SITE_FILTER,
                    _F("--status", choices=geothermal.WELL_STATUSES),
                    _F("--kind", kw="well_kind", choices=geothermal.WELL_KINDS),
                ),
            ),
            _R("show", "show one well", *unit, geothermal.get_well, (_CODE,)),
            _cf.status_leaf(
                "status",
                "planned/drilling/completed (second person)/active/shut_in/abandoned",
                "geo_well",
                geothermal.set_well_status,
                geothermal.WELL_STATUSES,
                (_ON,),
            ),
        ),
    )


def _reading_group(sub: SubParsers) -> None:
    unit = ("geo_reservoir_reading", _READING)
    command_group(
        sub,
        "georeading",
        "reservoir pressure/temperature readings",
        (
            _E(
                "add",
                "record a reservoir reading",
                *unit,
                geo_monitoring.add_reading,
                (
                    _CODE,
                    _WELL_REQ,
                    _F("--read-at", **REQ),
                    _F(
                        "--pressure-bar", kw="pressure_milli_bar", conv=milli("pressure_bar"), **REQ
                    ),
                    _F("--temp-c", kw="temp_milli_c", conv=milli("temp_c"), **REQ),
                    _F("--flow-kg-s", kw="flow_milli_kg_s", conv=milli("flow_kg_s"), **REQ),
                    _F(
                        "--enthalpy-kj-kg",
                        kw="enthalpy_milli_kj_kg",
                        conv=milli("enthalpy_kj_kg"),
                        **REQ,
                    ),
                    _NOTE,
                ),
            ),
            _L(
                "list",
                "list reservoir readings",
                "geo_reservoir_readings",
                _READING,
                geo_monitoring.list_readings,
                (
                    _WELL_FILTER,
                    _PLANT_FILTER,
                    _F("--status", choices=geo_monitoring.READING_STATUSES),
                ),
            ),
            _R("show", "show one reading", *unit, geo_monitoring.get_reading, (_CODE,)),
            _cf.status_leaf(
                "status",
                "verified (second person)/void",
                "geo_reservoir_reading",
                geo_monitoring.set_reading_status,
                geo_monitoring.READING_STATUSES,
                (_F("--at"),),
            ),
        ),
    )


def _brine_group(sub: SubParsers) -> None:
    unit = ("geo_brine_sample", _BRINE)
    command_group(
        sub,
        "geobrine",
        "brine chemistry and scaling samples",
        (
            _E(
                "add",
                "record a brine sample",
                *unit,
                geo_monitoring.add_sample,
                (
                    _CODE,
                    _WELL_REQ,
                    _F("--sampled-on", **REQ),
                    _F("--ph", kw="ph_milli", conv=milli("ph"), **REQ),
                    _F("--silica-mg-l", kw="silica_milli_mg_l", conv=milli("silica_mg_l"), **REQ),
                    _F(
                        "--chloride-mg-l",
                        kw="chloride_milli_mg_l",
                        conv=milli("chloride_mg_l"),
                        **REQ,
                    ),
                    _F("--tds-mg-l", kw="tds_milli_mg_l", conv=milli("tds_mg_l"), **REQ),
                    _F(
                        "--scaling-index",
                        kw="scaling_index_milli",
                        conv=milli("scaling_index"),
                        **REQ,
                    ),
                    _NOTE,
                ),
            ),
            _L(
                "list",
                "list brine samples with scaling risk",
                "geo_brine_samples",
                _BRINE,
                geo_monitoring.list_samples,
                (
                    _WELL_FILTER,
                    _PLANT_FILTER,
                    _F("--status", choices=geo_monitoring.SAMPLE_STATUSES),
                ),
            ),
            _R("show", "show one brine sample", *unit, geo_monitoring.get_sample, (_CODE,)),
            _cf.status_leaf(
                "status",
                "verified (second person)/void",
                "geo_brine_sample",
                geo_monitoring.set_sample_status,
                geo_monitoring.SAMPLE_STATUSES,
                (_ON,),
            ),
        ),
    )


def _report_group(sub: SubParsers) -> None:
    command_group(
        sub,
        "georeport",
        "geothermal decline, compliance and summary",
        (
            lines_report_command(
                "decline",
                "reservoir decline from verified readings; exit 1 on concern",
                "geo_decline",
                geo_reports.decline_report,
                (
                    _SITE_FILTER,
                    _PLANT_FILTER,
                    _F(
                        "--decline-threshold-percent",
                        kw="decline_threshold_bp",
                        conv=opt(percent("decline_threshold"), 500),
                    ),
                ),
                _decline_lines,
                negative="has_concern",
            ),
            lines_report_command(
                "compliance",
                "reinjection and brine compliance; exit 1 on violation",
                "geo_compliance",
                geo_reports.compliance_report,
                (_SITE_FILTER, _PLANT_FILTER),
                _compliance_lines,
                negative="has_violations",
            ),
            lines_report_command(
                "summary",
                "fleet summary; exit 1 on overdue workovers",
                "geo_summary",
                geo_reports.summary_report,
                (_SITE_FILTER, _F("--as-of")),
                _summary_lines,
                negative="has_overdue_workovers",
            ),
        ),
    )


def register(sub: SubParsers) -> None:
    from solvara import cli_geothermal_ops

    _plant_group(sub)
    _well_group(sub)
    _reading_group(sub)
    _brine_group(sub)
    cli_geothermal_ops.register(sub)
    _report_group(sub)
