"""CLI for geothermal plants, wells and reservoir monitoring."""

from __future__ import annotations  # noqa: I001

from solvara import cli_fields as _cf
from solvara import geo_monitoring, geo_performance, geo_reports, geothermal
from solvara.cli_common import SubParsers, command_group

from solvara.cli_geothermal_fields import (
    _E as _E,
    _L as _L,
    _R as _R,
    _F as _F,
    REQ as REQ,
    milli as milli,
    opt as opt,
    or_empty as or_empty,
    percent as percent,
    power as power,
    lines_report_command as lines_report_command,
    headline_lines as headline_lines,
    _NOTE as _NOTE,
    _CODE as _CODE,
    _ON as _ON,
    _SITE_FILTER as _SITE_FILTER,
    _PLANT_REQ as _PLANT_REQ,
    _PLANT_FILTER as _PLANT_FILTER,
    _WELL_REQ as _WELL_REQ,
    _WELL_FILTER as _WELL_FILTER,
    _PLANT as _PLANT,
    _WELL as _WELL,
    _READING as _READING,
    _BRINE as _BRINE,
    _decline_lines as _decline_lines,
    _compliance_lines as _compliance_lines,
    _summary_lines as _summary_lines,
    _performance_lines as _performance_lines,
    _plant_group as _plant_group,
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
                    _cf.CODE_FIELD,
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
                    _cf.NOTE_FIELD,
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
                    _cf.SITE_FILTER_FIELD,
                    _F("--status", choices=geothermal.WELL_STATUSES),
                    _F("--kind", kw="well_kind", choices=geothermal.WELL_KINDS),
                ),
            ),
            _R("show", "show one well", *unit, geothermal.get_well, (_cf.CODE_FIELD,)),
            _cf.status_leaf(
                "status",
                "planned/drilling/completed (second person)/active/shut_in/abandoned",
                "geo_well",
                geothermal.set_well_status,
                geothermal.WELL_STATUSES,
                (_cf.ON_FIELD,),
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
                    _cf.CODE_FIELD,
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
                    _cf.NOTE_FIELD,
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
            _R("show", "show one reading", *unit, geo_monitoring.get_reading, (_cf.CODE_FIELD,)),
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
                    _cf.CODE_FIELD,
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
                    _cf.NOTE_FIELD,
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
            _R(
                "show", "show one brine sample", *unit, geo_monitoring.get_sample, (_cf.CODE_FIELD,)
            ),
            _cf.status_leaf(
                "status",
                "verified (second person)/void",
                "geo_brine_sample",
                geo_monitoring.set_sample_status,
                geo_monitoring.SAMPLE_STATUSES,
                (_cf.ON_FIELD,),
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
                    _cf.SITE_FILTER_FIELD,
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
                (_cf.SITE_FILTER_FIELD, _PLANT_FILTER),
                _compliance_lines,
                negative="has_violations",
            ),
            lines_report_command(
                "performance",
                "capacity factor, peer comparison and decline; exit 1 on shortfall",
                "geo_performance",
                geo_performance.performance_report,
                (
                    _F("--from", dest="from_on", kw="from_on", **REQ),
                    _F("--to", dest="to_on", kw="to_on", **REQ),
                    _cf.SITE_FILTER_FIELD,
                    _PLANT_FILTER,
                    _F(
                        "--min-capacity-factor-percent",
                        kw="min_capacity_factor_bp",
                        conv=opt(percent("min_capacity_factor"), 7000),
                    ),
                    _F(
                        "--decline-threshold-percent",
                        kw="decline_threshold_bp",
                        conv=opt(percent("decline_threshold"), 1000),
                    ),
                ),
                _performance_lines,
                negative="has_shortfall",
            ),
            lines_report_command(
                "summary",
                "fleet summary; exit 1 on overdue workovers",
                "geo_summary",
                geo_reports.summary_report,
                (_cf.SITE_FILTER_FIELD, _F("--as-of")),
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
