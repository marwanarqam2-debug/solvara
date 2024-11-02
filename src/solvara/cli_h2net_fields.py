"""Shared CLI field specs and report lines for hydrogen network.

Split from cli_h2net.py so the register halves in cli_h2net and
cli_h2net_ops share one definition of every flag and report line.
"""

from __future__ import annotations

from solvara import cli_fields as _cf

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
