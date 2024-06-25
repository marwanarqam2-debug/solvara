"""CLI for hydrogen pipeline and salt-cavern network operations."""

from __future__ import annotations

from solvara import cli_fields as _cf
from solvara import h2net_capacity as capacity
from solvara import h2net_cavern as cavern
from solvara import h2net_ops as ops
from solvara import h2net_pipeline as pipeline
from solvara import h2net_reports as reports
from solvara.cli_common import SubParsers

_F = _cf.field
REQ = _cf.REQ
mass, milli, money = _cf.mass, _cf.milli, _cf.money
percent, power, tenths = _cf.percent, _cf.power, _cf.tenths
lines_report_command = _cf.lines_report_command

_NOTE = _cf.NOTE_FIELD
_ON = _cf.ON_FIELD
_SITE_REQ, _SITE_FILTER = _cf.SITE_FIELD, _cf.SITE_FILTER_FIELD
_PIPELINE_REQ, _PIPELINE_FILTER = _cf.ref_fields("pipeline")
_SEGMENT_REQ, _SEGMENT_FILTER = _cf.ref_fields("segment")
_CAVERN_REQ, _CAVERN_FILTER = _cf.ref_fields("cavern")
_BOOKING_REQ, _BOOKING_FILTER = _cf.ref_fields("booking")

_pipeline_lines = _cf.report_lines(
    "{pipeline_count} pipelines as of {as_of}: {active_count} active, "
    "{open_leaks} open leaks, {off_spec_count} off-spec, "
    "{linepack_out_of_band_count} linepack out of band",
    (
        "pipelines",
        [
            "pipeline",
            "site",
            "status",
            "firm_booked_bp",
            "linepack_within_band",
            "purity_meets_spec",
            "serious_leaks",
        ],
    ),
)
_cavern_lines = _cf.report_lines(
    "{cavern_count} caverns as of {as_of}: inventory {inventory_grams} g, "
    "working {working_inventory_grams} g, {below_cushion_count} below cushion, "
    "{open_leaks} open leaks",
    (
        "caverns",
        ["cavern", "site", "status", "fill_bp", "below_cushion", "serious_leaks"],
    ),
)
_capacity_lines = _cf.report_lines(
    "{booking_count} bookings as of {as_of}: {active_count} active, "
    "firm {firm_active_grams_per_day} g/day, value {value_cents} cents, "
    "{open_nominations} open nominations",
    (
        "bookings",
        [
            "booking",
            "pipeline",
            "shipper",
            "kind",
            "status",
            "ends_on",
            "confirmed_bp_of_contract",
        ],
    ),
)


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
    _cf.register_group(
        sub,
        "h2cavernmove",
        "cavern move",
        "h2n_cavern_move",
        ["code", "cavern", "kind", "quantity_kg", "occurred_on", "pressure_bar", "status"],
        add=(
            cavern.add_move,
            (
                _F("code"),
                _CAVERN_REQ,
                _F("--kind", choices=cavern.MOVE_KINDS, **REQ),
                _F("--quantity-kg", kw="quantity_grams", conv=mass("quantity"), **REQ),
                _F("--occurred-on", **REQ),
                _F("--pressure-bar", kw="pressure_milli_bar", conv=milli("pressure"), **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _CAVERN_FILTER,
            _F("--status", choices=cavern.MOVE_STATUSES),
            _F("--kind", choices=cavern.MOVE_KINDS),
        ),
        get_one=cavern.get_move,
        list_fn=cavern.list_moves,
        status=(cavern.set_move_status, cavern.MOVE_STATUSES, (_ON,)),
    )
    _cf.register_group(
        sub,
        "h2linepack",
        "linepack record",
        "h2n_linepack_record",
        [
            "code",
            "pipeline",
            "recorded_on",
            "quantity_kg",
            "capacity_bp",
            "within_band",
            "status",
        ],
        add=(
            ops.add_linepack,
            (
                _F("code"),
                _PIPELINE_REQ,
                _F("--recorded-on", **REQ),
                _F("--quantity-kg", kw="quantity_grams", conv=mass("quantity"), **REQ),
                _F(
                    "--avg-pressure-bar",
                    kw="avg_pressure_milli_bar",
                    conv=milli("avg_pressure"),
                    **REQ,
                ),
                _F(
                    "--temperature-c",
                    kw="temperature_tenths_c",
                    conv=tenths("temperature"),
                    **REQ,
                ),
                _NOTE,
            ),
        ),
        list_filters=(
            _PIPELINE_FILTER,
            _F("--status", choices=ops.READING_STATUSES),
        ),
        get_one=ops.get_linepack,
        list_fn=ops.list_linepack,
        status=(ops.set_linepack_status, ops.READING_STATUSES, (_ON,)),
    )
    _cf.register_group(
        sub,
        "h2purity",
        "purity sample",
        "h2n_purity_sample",
        [
            "code",
            "pipeline",
            "segment",
            "sampled_on",
            "purity_percent",
            "oxygen_ppm",
            "meets_spec",
            "status",
        ],
        add=(
            ops.add_purity,
            (
                _F("code"),
                _PIPELINE_REQ,
                _SEGMENT_FILTER,
                _F("--sampled-on", **REQ),
                _F("--purity-percent", kw="purity_bp", conv=percent("purity"), **REQ),
                _F("--oxygen-ppm", type=int, **REQ),
                _F("--water-ppm", type=int, **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _PIPELINE_FILTER,
            _SEGMENT_FILTER,
            _F("--status", choices=ops.READING_STATUSES),
        ),
        get_one=ops.get_purity,
        list_fn=ops.list_purity,
        status=(ops.set_purity_status, ops.READING_STATUSES, (_ON,)),
    )
    _cf.register_group(
        sub,
        "h2booking",
        "capacity booking",
        "h2n_booking",
        [
            "code",
            "pipeline",
            "shipper",
            "kind",
            "capacity_kg_per_day",
            "starts_on",
            "ends_on",
            "value_cents",
            "status",
        ],
        add=(
            capacity.add_booking,
            (
                _F("code"),
                _PIPELINE_REQ,
                _F("--shipper", **REQ),
                _F("--kind", choices=capacity.BOOKING_KINDS, **REQ),
                _F(
                    "--capacity-kg-per-day",
                    kw="capacity_grams_per_day",
                    conv=mass("capacity"),
                    **REQ,
                ),
                _F("--starts-on", **REQ),
                _F("--ends-on", **REQ),
                _F(
                    "--tariff-usd-per-tonne",
                    kw="tariff_cents_per_tonne",
                    conv=money("tariff"),
                    **REQ,
                ),
                _NOTE,
            ),
        ),
        list_filters=(
            _PIPELINE_FILTER,
            _F("--shipper"),
            _F("--status", choices=capacity.BOOKING_STATUSES),
            _F("--kind", choices=capacity.BOOKING_KINDS),
        ),
        get_one=capacity.get_booking,
        list_fn=capacity.list_bookings,
        status=(capacity.set_booking_status, capacity.BOOKING_STATUSES, ()),
        extra=(
            lines_report_command(
                "report",
                "booking value, nomination cover and expiry position",
                "h2n_capacity_report",
                reports.capacity_report,
                (_F("--as-of"),),
                _capacity_lines,
                negative="has_capacity_concern",
            ),
        ),
    )
    _cf.register_group(
        sub,
        "h2nomination",
        "nomination",
        "h2n_nomination",
        [
            "code",
            "booking",
            "pipeline",
            "shipper",
            "gas_day",
            "quantity_kg",
            "booking_capacity_bp",
            "status",
        ],
        add=(
            capacity.add_nomination,
            (
                _F("code"),
                _BOOKING_REQ,
                _F("--gas-day", **REQ),
                _F("--quantity-kg", kw="quantity_grams", conv=mass("quantity"), **REQ),
                _F("--entry-point", **REQ),
                _F("--exit-point", **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _BOOKING_FILTER,
            _PIPELINE_FILTER,
            _F("--status", choices=capacity.NOMINATION_STATUSES),
        ),
        get_one=capacity.get_nomination,
        list_fn=capacity.list_nominations,
        status=(capacity.set_nomination_status, capacity.NOMINATION_STATUSES, (_ON,)),
    )
    _cf.register_group(
        sub,
        "h2leak",
        "hydrogen leak",
        "h2n_leak",
        [
            "code",
            "segment",
            "cavern",
            "source",
            "detected_on",
            "estimated_kg",
            "severity",
            "status",
        ],
        add=(
            ops.add_leak,
            (
                _F("code"),
                _SEGMENT_FILTER,
                _CAVERN_FILTER,
                _F("--source", choices=ops.LEAK_SOURCES, **REQ),
                _F("--detected-on", **REQ),
                _F("--estimated-kg", kw="estimated_grams", conv=mass("estimated"), **REQ),
                _F("--severity", choices=ops.LEAK_SEVERITIES, **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _SEGMENT_FILTER,
            _CAVERN_FILTER,
            _F("--status", choices=ops.LEAK_STATUSES),
            _F("--severity", choices=ops.LEAK_SEVERITIES),
        ),
        get_one=ops.get_leak,
        list_fn=ops.list_leaks,
        status=(ops.set_leak_status, ops.LEAK_STATUSES, (_ON,)),
    )
