"""CLI for floating solar (FPV) operations."""

from __future__ import annotations

from solvara import cli_fields as _cf
from solvara import fpv_arrays as arrays
from solvara import fpv_boats as boats
from solvara import fpv_generation as generation
from solvara import fpv_ops as ops
from solvara import fpv_reports as reports
from solvara import fpv_reservoirs as reservoirs
from solvara.cli_common import SubParsers

_F = _cf.field
REQ = _cf.REQ
energy, milli, percent = _cf.energy, _cf.milli, _cf.percent
power, tenths = _cf.power, _cf.tenths
lines_report_command = _cf.lines_report_command

_NOTE = _cf.NOTE_FIELD
_ON = _cf.ON_FIELD
_SITE_REQ, _SITE_FILTER = _cf.SITE_FIELD, _cf.SITE_FILTER_FIELD
_RESERVOIR_REQ, _RESERVOIR_FILTER = _cf.ref_fields("reservoir")
_ARRAY_REQ, _ARRAY_FILTER = _cf.ref_fields("array")
_MOORING_REQ, _MOORING_FILTER = _cf.ref_fields("mooring")
_BOAT_REQ, _BOAT_FILTER = _cf.ref_fields("boat")
_FOULING_FILTER = _cf.ref_fields("biofouling")[1]

_reservoir_lines = _cf.report_lines(
    "{reservoir_count} reservoirs as of {as_of}: {active_count} active, "
    "{rated_power_w} W rated, {level_out_of_band_count} levels out of band, "
    "{serious_fouling} serious biofouling",
    (
        "reservoirs",
        [
            "reservoir",
            "site",
            "status",
            "coverage_bp",
            "rated_power_w",
            "level_within_band",
            "serious_fouling",
        ],
    ),
)
_array_lines = _cf.report_lines(
    "{array_count} arrays as of {as_of}: {active_count} active, "
    "{rated_power_w} W rated, {unmoored_count} unmoored, "
    "{serious_fouling} serious biofouling",
    (
        "arrays",
        [
            "array",
            "reservoir",
            "status",
            "rated_power_w",
            "inverter_cover_bp",
            "active_moorings",
            "serious_fouling",
        ],
    ),
)
_generation_lines = _cf.report_lines(
    "{confirmed_count} confirmed records: generated {generated_wh} Wh, "
    "exported {exported_wh} Wh, capacity factor {capacity_factor_bp} bp, "
    "{draft_count} drafts",
    (
        "arrays",
        ["array", "days", "generated_wh", "exported_wh", "capacity_factor_bp"],
    ),
)


def register(sub: SubParsers) -> None:
    planned = arrays.ARRAY_STATUSES
    _cf.register_group(
        sub,
        "fpvreservoir",
        "floating reservoir",
        "fpv_reservoir",
        [
            "code",
            "site",
            "name",
            "kind",
            "coverage_bp",
            "rated_power_w",
            "level_within_band",
            "status",
        ],
        add=(
            reservoirs.add_reservoir,
            (
                _F("code"),
                _SITE_REQ,
                _F("--name", **REQ),
                _F("--kind", choices=reservoirs.RESERVOIR_KINDS, **REQ),
                _F("--surface-area-m2", type=int, **REQ),
                _F(
                    "--max-coverage-percent",
                    kw="max_coverage_bp",
                    conv=percent("max_coverage"),
                    **REQ,
                ),
                _F("--min-level-m", kw="min_level_milli_m", conv=milli("min_level"), **REQ),
                _F("--max-level-m", kw="max_level_milli_m", conv=milli("max_level"), **REQ),
                _F("--max-depth-m", kw="max_depth_milli_m", conv=milli("max_depth"), **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _SITE_FILTER,
            _F("--status", choices=reservoirs.RESERVOIR_STATUSES),
            _F("--kind", choices=reservoirs.RESERVOIR_KINDS),
        ),
        get_one=reservoirs.get_reservoir,
        list_fn=reservoirs.list_reservoirs,
        status=(reservoirs.set_reservoir_status, reservoirs.RESERVOIR_STATUSES, (_ON,)),
        extra=(
            lines_report_command(
                "report",
                "coverage, rated power, water-level band and biofouling position",
                "fpv_reservoir_report",
                reports.reservoir_report,
                (_SITE_FILTER, _F("--as-of")),
                _reservoir_lines,
                negative="has_reservoir_concern",
            ),
        ),
    )
    _cf.register_group(
        sub,
        "fpvarray",
        "floating array",
        "fpv_array",
        [
            "code",
            "reservoir",
            "name",
            "rated_power_kw",
            "footprint_m2",
            "inverter_cover_bp",
            "active_moorings",
            "status",
        ],
        add=(
            arrays.add_array,
            (
                _F("code"),
                _RESERVOIR_REQ,
                _F("--name", **REQ),
                _F("--module-count", type=int, **REQ),
                _F("--module-rated-w", type=int, **REQ),
                _F("--float-count", type=int, **REQ),
                _F("--footprint-m2", type=int, **REQ),
                _F("--tilt-deg", kw="tilt_tenths_deg", conv=tenths("tilt"), **REQ),
                _F("--azimuth-deg", type=int, **REQ),
                _NOTE,
            ),
        ),
        list_filters=(_RESERVOIR_FILTER, _F("--status", choices=planned)),
        get_one=arrays.get_array,
        list_fn=arrays.list_arrays,
        status=(arrays.set_array_status, planned, ()),
        extra=(
            lines_report_command(
                "report",
                "mooring, inverter cover and biofouling position",
                "fpv_array_report",
                reports.array_report,
                (_RESERVOIR_FILTER, _F("--as-of")),
                _array_lines,
                negative="has_array_concern",
            ),
        ),
    )
    _cf.register_group(
        sub,
        "fpvmooring",
        "mooring",
        "fpv_mooring",
        [
            "code",
            "array",
            "kind",
            "anchor_type",
            "rated_load_kn",
            "line_length_m",
            "latest_result",
            "status",
        ],
        add=(
            arrays.add_mooring,
            (
                _F("code"),
                _ARRAY_REQ,
                _F("--kind", choices=arrays.MOORING_KINDS, **REQ),
                _F("--anchor-type", choices=arrays.ANCHOR_TYPES, **REQ),
                _F(
                    "--rated-load-kn",
                    kw="rated_load_milli_kn",
                    conv=milli("rated_load"),
                    **REQ,
                ),
                _F(
                    "--line-length-m",
                    kw="line_length_milli_m",
                    conv=milli("line_length"),
                    **REQ,
                ),
                _NOTE,
            ),
        ),
        list_filters=(
            _ARRAY_FILTER,
            _F("--status", choices=planned),
            _F("--kind", choices=arrays.MOORING_KINDS),
        ),
        get_one=arrays.get_mooring,
        list_fn=arrays.list_moorings,
        status=(arrays.set_mooring_status, planned, ()),
    )
    _cf.register_group(
        sub,
        "fpvinverter",
        "floating inverter",
        "fpv_inverter",
        [
            "code",
            "array",
            "name",
            "rated_power_kw",
            "platform",
            "efficiency_percent",
            "share_bp",
            "status",
        ],
        add=(
            arrays.add_inverter,
            (
                _F("code"),
                _ARRAY_REQ,
                _F("--name", **REQ),
                _F("--rated-power-kw", kw="rated_power_w", conv=power("rated_power"), **REQ),
                _F("--max-dc-voltage-v", type=int, **REQ),
                _F(
                    "--efficiency-percent",
                    kw="efficiency_bp",
                    conv=percent("efficiency"),
                    **REQ,
                ),
                _F("--platform", choices=arrays.INVERTER_PLATFORMS, **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _ARRAY_FILTER,
            _F("--status", choices=planned),
            _F("--platform", choices=arrays.INVERTER_PLATFORMS),
        ),
        get_one=arrays.get_inverter,
        list_fn=arrays.list_inverters,
        status=(arrays.set_inverter_status, planned, ()),
    )
    _cf.register_group(
        sub,
        "fpvlevel",
        "water level record",
        "fpv_water_level",
        ["code", "reservoir", "recorded_on", "level_m", "within_band", "status"],
        add=(
            reservoirs.add_level,
            (
                _F("code"),
                _RESERVOIR_REQ,
                _F("--recorded-on", **REQ),
                _F("--level-m", kw="level_milli_m", conv=milli("level"), **REQ),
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
            _RESERVOIR_FILTER,
            _F("--status", choices=reservoirs.LEVEL_STATUSES),
        ),
        get_one=reservoirs.get_level,
        list_fn=reservoirs.list_levels,
        status=(reservoirs.set_level_status, reservoirs.LEVEL_STATUSES, (_ON,)),
    )
    _cf.register_group(
        sub,
        "fpvfouling",
        "biofouling case",
        "fpv_biofouling",
        [
            "code",
            "array",
            "observed_on",
            "kind",
            "coverage_percent",
            "severity",
            "status",
        ],
        add=(
            ops.add_fouling,
            (
                _F("code"),
                _ARRAY_REQ,
                _F("--observed-on", **REQ),
                _F("--kind", choices=ops.FOULING_KINDS, **REQ),
                _F(
                    "--coverage-percent",
                    kw="coverage_bp",
                    conv=percent("coverage"),
                    **REQ,
                ),
                _F("--severity", choices=ops.FOULING_SEVERITIES, **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _ARRAY_FILTER,
            _RESERVOIR_FILTER,
            _F("--status", choices=ops.FOULING_STATUSES),
            _F("--severity", choices=ops.FOULING_SEVERITIES),
        ),
        get_one=ops.get_fouling,
        list_fn=ops.list_fouling,
        status=(ops.set_fouling_status, ops.FOULING_STATUSES, (_ON,)),
    )
    _cf.register_group(
        sub,
        "fpvinspect",
        "mooring inspection",
        "fpv_mooring_inspection",
        [
            "code",
            "mooring",
            "inspected_on",
            "tension_kn",
            "wear_percent",
            "result",
            "over_tension",
            "status",
        ],
        add=(
            ops.add_inspection,
            (
                _F("code"),
                _MOORING_REQ,
                _F("--inspected-on", **REQ),
                _F("--tension-kn", kw="tension_milli_kn", conv=milli("tension"), **REQ),
                _F("--wear-percent", kw="wear_bp", conv=percent("wear"), **REQ),
                _F("--result", choices=ops.INSPECTION_RESULTS, **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _MOORING_FILTER,
            _ARRAY_FILTER,
            _F("--status", choices=ops.INSPECTION_STATUSES),
            _F("--result", choices=ops.INSPECTION_RESULTS),
        ),
        get_one=ops.get_inspection,
        list_fn=ops.list_inspections,
        status=(ops.set_inspection_status, ops.INSPECTION_STATUSES, (_ON,)),
    )
    _cf.register_group(
        sub,
        "fpvboat",
        "maintenance boat",
        "fpv_boat",
        ["code", "reservoir", "name", "kind", "crew_capacity", "max_wave_m", "status"],
        add=(
            boats.add_boat,
            (
                _F("code"),
                _RESERVOIR_REQ,
                _F("--name", **REQ),
                _F("--kind", choices=boats.BOAT_KINDS, **REQ),
                _F("--crew-capacity", type=int, **REQ),
                _F("--max-wave-m", kw="max_wave_tenths_m", conv=tenths("max_wave"), **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _RESERVOIR_FILTER,
            _F("--status", choices=planned),
            _F("--kind", choices=boats.BOAT_KINDS),
        ),
        get_one=boats.get_boat,
        list_fn=boats.list_boats,
        status=(boats.set_boat_status, planned, ()),
    )
    _cf.register_group(
        sub,
        "fpvtrip",
        "boat trip",
        "fpv_boat_trip",
        ["code", "boat", "array", "purpose", "trip_on", "crew_count", "status"],
        add=(
            boats.add_trip,
            (
                _F("code"),
                _BOAT_REQ,
                _ARRAY_FILTER,
                _FOULING_FILTER,
                _F("--purpose", choices=boats.TRIP_PURPOSES, **REQ),
                _F("--trip-on", **REQ),
                _F("--crew-count", type=int, **REQ),
                _F("--wave-m", kw="wave_tenths_m", conv=tenths("wave"), **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _BOAT_FILTER,
            _ARRAY_FILTER,
            _F("--status", choices=boats.TRIP_STATUSES),
            _F("--purpose", choices=boats.TRIP_PURPOSES),
        ),
        get_one=boats.get_trip,
        list_fn=boats.list_trips,
        status=(boats.set_trip_status, boats.TRIP_STATUSES, (_ON,)),
    )
    _cf.register_group(
        sub,
        "fpvgen",
        "generation record",
        "fpv_generation",
        [
            "code",
            "array",
            "period_on",
            "generated_kwh",
            "exported_kwh",
            "capacity_factor_bp",
            "status",
        ],
        add=(
            generation.add_generation,
            (
                _F("code"),
                _ARRAY_REQ,
                _F("--period-on", **REQ),
                _F("--generated-kwh", kw="generated_wh", conv=energy("generated"), **REQ),
                _F("--exported-kwh", kw="exported_wh", conv=energy("exported"), **REQ),
                _F("--irradiation-wh-m2", type=int, **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _ARRAY_FILTER,
            _RESERVOIR_FILTER,
            _F("--status", choices=generation.GENERATION_STATUSES),
        ),
        get_one=generation.get_generation,
        list_fn=generation.list_generation,
        status=(generation.set_generation_status, generation.GENERATION_STATUSES, (_ON,)),
        extra=(
            lines_report_command(
                "report",
                "confirmed generation, export share and capacity factor",
                "fpv_generation_report",
                reports.generation_report,
                (_ARRAY_FILTER, *_cf.FROM_TO_FIELDS),
                _generation_lines,
                negative="has_generation_concern",
            ),
        ),
    )
