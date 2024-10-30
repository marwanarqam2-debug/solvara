"""CLI for hydrogen pipeline and salt-cavern network operations.

Field specs live in cli_h2net_fields; the remaining command
groups register from cli_h2net_ops, in the original order.
"""

from __future__ import annotations

from solvara import cli_fields as _cf
from solvara import h2net_cavern as cavern
from solvara import h2net_pipeline as pipeline
from solvara import h2net_reports as reports
from solvara.cli_common import SubParsers
from solvara.cli_h2net_fields import (
    _F,
    _NOTE,
    _ON,
    _PIPELINE_FILTER,
    _PIPELINE_REQ,
    _SEGMENT_FILTER,
    _SITE_FILTER,
    _SITE_REQ,
    REQ,
    _cavern_lines,
    _pipeline_lines,
    lines_report_command,
    mass,
    milli,
    percent,
    power,
)
from solvara.cli_h2net_ops import register_ops


def register(sub: SubParsers) -> None:
    planned = pipeline.PLANNED_STATUSES
    _cf.register_group(
        sub,
        "h2pipeline",
        "hydrogen pipeline",
        "h2n_pipeline",
        [
            "code",
            "site",
            "name",
            "design_pressure_bar",
            "max_flow_kg_per_day",
            "firm_booked_bp",
            "linepack_within_band",
            "purity_meets_spec",
            "status",
        ],
        add=(
            pipeline.add_pipeline,
            (
                _F("code"),
                _SITE_REQ,
                _F("--name", **REQ),
                _F(
                    "--design-pressure-bar",
                    kw="design_pressure_milli_bar",
                    conv=milli("design_pressure"),
                    **REQ,
                ),
                _F(
                    "--max-flow-kg-per-day",
                    kw="max_flow_grams_per_day",
                    conv=mass("max_flow"),
                    **REQ,
                ),
                _F("--length-km", kw="length_milli_km", conv=milli("length"), **REQ),
                _F(
                    "--linepack-capacity-kg",
                    kw="linepack_capacity_grams",
                    conv=mass("linepack_capacity"),
                    **REQ,
                ),
                _F(
                    "--linepack-min-kg",
                    kw="linepack_min_grams",
                    conv=mass("linepack_min"),
                    **REQ,
                ),
                _F(
                    "--linepack-max-kg",
                    kw="linepack_max_grams",
                    conv=mass("linepack_max"),
                    **REQ,
                ),
                _F(
                    "--min-purity-percent",
                    kw="min_purity_bp",
                    conv=percent("min_purity"),
                    **REQ,
                ),
                _F("--max-oxygen-ppm", type=int, **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _SITE_FILTER,
            _F("--status", choices=pipeline.PIPELINE_STATUSES),
        ),
        get_one=pipeline.get_pipeline,
        list_fn=pipeline.list_pipelines,
        status=(pipeline.set_pipeline_status, pipeline.PIPELINE_STATUSES, (_ON,)),
        extra=(
            lines_report_command(
                "report",
                "linepack band, purity spec, firm booking and leak position",
                "h2n_pipeline_report",
                reports.pipeline_report,
                (_SITE_FILTER, _F("--as-of")),
                _pipeline_lines,
                negative="has_pipeline_concern",
            ),
        ),
    )
    _cf.register_group(
        sub,
        "h2segment",
        "pipeline segment",
        "h2n_segment",
        [
            "code",
            "pipeline",
            "name",
            "from_node",
            "to_node",
            "length_km",
            "material",
            "open_leaks",
            "status",
        ],
        add=(
            pipeline.add_segment,
            (
                _F("code"),
                _PIPELINE_REQ,
                _F("--name", **REQ),
                _F("--from-node", **REQ),
                _F("--to-node", **REQ),
                _F("--length-km", kw="length_milli_km", conv=milli("length"), **REQ),
                _F("--diameter-mm", kw="diameter_milli_mm", conv=milli("diameter"), **REQ),
                _F(
                    "--max-pressure-bar",
                    kw="max_pressure_milli_bar",
                    conv=milli("max_pressure"),
                    **REQ,
                ),
                _F(
                    "--max-flow-kg-per-day",
                    kw="max_flow_grams_per_day",
                    conv=mass("max_flow"),
                    **REQ,
                ),
                _F("--material", choices=pipeline.SEGMENT_MATERIALS, **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _PIPELINE_FILTER,
            _F("--status", choices=planned),
            _F("--material", choices=pipeline.SEGMENT_MATERIALS),
        ),
        get_one=pipeline.get_segment,
        list_fn=pipeline.list_segments,
        status=(pipeline.set_segment_status, planned, ()),
    )
    _cf.register_group(
        sub,
        "h2compressor",
        "compressor station",
        "h2n_compressor",
        [
            "code",
            "pipeline",
            "segment",
            "name",
            "rated_power_kw",
            "max_discharge_bar",
            "efficiency_percent",
            "status",
        ],
        add=(
            pipeline.add_compressor,
            (
                _F("code"),
                _PIPELINE_REQ,
                _SEGMENT_FILTER,
                _F("--name", **REQ),
                _F("--rated-power-kw", kw="rated_power_w", conv=power("rated_power"), **REQ),
                _F(
                    "--max-discharge-bar",
                    kw="max_discharge_milli_bar",
                    conv=milli("max_discharge"),
                    **REQ,
                ),
                _F(
                    "--max-flow-kg-per-day",
                    kw="max_flow_grams_per_day",
                    conv=mass("max_flow"),
                    **REQ,
                ),
                _F(
                    "--efficiency-percent",
                    kw="efficiency_bp",
                    conv=percent("efficiency"),
                    **REQ,
                ),
                _NOTE,
            ),
        ),
        list_filters=(_PIPELINE_FILTER, _SEGMENT_FILTER, _F("--status", choices=planned)),
        get_one=pipeline.get_compressor,
        list_fn=pipeline.list_compressors,
        status=(pipeline.set_compressor_status, planned, ()),
    )
    _cf.register_group(
        sub,
        "h2cavern",
        "salt cavern",
        "h2n_cavern",
        [
            "code",
            "site",
            "pipeline",
            "name",
            "inventory_kg",
            "working_inventory_kg",
            "fill_bp",
            "below_cushion",
            "status",
        ],
        add=(
            cavern.add_cavern,
            (
                _F("code"),
                _SITE_REQ,
                _PIPELINE_FILTER,
                _F("--name", **REQ),
                _F(
                    "--working-capacity-kg",
                    kw="working_capacity_grams",
                    conv=mass("working_capacity"),
                    **REQ,
                ),
                _F("--cushion-kg", kw="cushion_grams", conv=mass("cushion"), **REQ),
                _F(
                    "--max-injection-kg-per-day",
                    kw="max_injection_grams_per_day",
                    conv=mass("max_injection"),
                    **REQ,
                ),
                _F(
                    "--max-withdrawal-kg-per-day",
                    kw="max_withdrawal_grams_per_day",
                    conv=mass("max_withdrawal"),
                    **REQ,
                ),
                _F(
                    "--min-pressure-bar",
                    kw="min_pressure_milli_bar",
                    conv=milli("min_pressure"),
                    **REQ,
                ),
                _F(
                    "--max-pressure-bar",
                    kw="max_pressure_milli_bar",
                    conv=milli("max_pressure"),
                    **REQ,
                ),
                _F("--depth-m", kw="depth_milli_m", conv=milli("depth"), **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _SITE_FILTER,
            _PIPELINE_FILTER,
            _F("--status", choices=cavern.CAVERN_STATUSES),
        ),
        get_one=cavern.get_cavern,
        list_fn=cavern.list_caverns,
        status=(cavern.set_cavern_status, cavern.CAVERN_STATUSES, (_ON,)),
        extra=(
            lines_report_command(
                "report",
                "cavern inventory, cushion and leakage position",
                "h2n_cavern_report",
                reports.cavern_report,
                (_SITE_FILTER, _F("--as-of")),
                _cavern_lines,
                negative="has_cavern_concern",
            ),
        ),
    )
    register_ops(sub)
