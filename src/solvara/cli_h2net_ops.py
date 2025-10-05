"""Remaining hydrogen network CLI command groups.

Split from cli_h2net.py at the command-group seam; registered
by cli_h2net.register after its own groups, preserving order.
"""

from __future__ import annotations

from solvara import cli_fields as _cf
from solvara import h2net_capacity as capacity
from solvara import h2net_cavern as cavern
from solvara import h2net_leaks as leaks
from solvara import h2net_ops as ops
from solvara import h2net_reports as reports
from solvara.cli_common import SubParsers
from solvara.cli_h2net_fields import (
    _BOOKING_FILTER,
    _BOOKING_REQ,
    _CAVERN_FILTER,
    _CAVERN_REQ,
    _F,
    _NOTE,
    _ON,
    _PIPELINE_FILTER,
    _PIPELINE_REQ,
    _SEGMENT_FILTER,
    REQ,
    _capacity_lines,
    lines_report_command,
    mass,
    milli,
    money,
    percent,
    tenths,
)


def register_ops(sub: SubParsers) -> None:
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
            leaks.add_leak,
            (
                _F("code"),
                _SEGMENT_FILTER,
                _CAVERN_FILTER,
                _F("--source", choices=leaks.LEAK_SOURCES, **REQ),
                _F("--detected-on", **REQ),
                _F("--estimated-kg", kw="estimated_grams", conv=mass("estimated"), **REQ),
                _F("--severity", choices=leaks.LEAK_SEVERITIES, **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _SEGMENT_FILTER,
            _CAVERN_FILTER,
            _F("--status", choices=leaks.LEAK_STATUSES),
            _F("--severity", choices=leaks.LEAK_SEVERITIES),
        ),
        get_one=leaks.get_leak,
        list_fn=leaks.list_leaks,
        status=(leaks.set_leak_status, leaks.LEAK_STATUSES, (_ON,)),
    )
