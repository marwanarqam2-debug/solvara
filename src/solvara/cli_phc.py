"""CLI for pumped-hydro cavern operations."""

from __future__ import annotations

from solvara import cli_fields as _cf
from solvara import phc_caverns, phc_inspections, phc_movements, phc_reports, phc_units
from solvara.cli_common import SubParsers

_F = _cf.field
REQ = _cf.REQ
_NOTE = _cf.NOTE_FIELD
_ON = _cf.ON_FIELD
_CAVERN_REQ, _CAVERN_FILTER = _cf.ref_fields("cavern")
_UNIT_REQ, _UNIT_FILTER = _cf.ref_fields("unit")

_report_lines = _cf.report_lines(
    "{cavern_count} pumped hydro caverns ({active_count} active) as of "
    "{as_of}: {concern_count} with concerns, inventory "
    "{current_volume_m3} m3, generated {generated_wh} Wh of "
    "{pumped_wh} Wh pumped",
    (
        "caverns",
        [
            "cavern",
            "site",
            "status",
            "current_volume_m3",
            "fill_bp",
            "active_units",
            "realised_round_trip_bp",
            "concern",
        ],
    ),
)


def register(sub: SubParsers) -> None:
    _cf.register_group(
        sub,
        "phccavern",
        "pumped hydro cavern",
        "phc_cavern",
        ["code", "site", "geology", "status", "current_volume_m3", "fill_bp"],
        add=(
            phc_caverns.add_cavern,
            (
                _F("code"),
                _cf.SITE_FIELD,
                _F("--name", **REQ),
                _F("--geology", choices=phc_caverns.GEOLOGIES, **REQ),
                _F("--head-m", kw="head_milli_m", conv=_cf.milli("head"), **REQ),
                _F("--usable-volume-m3", type=int, **REQ),
                _F("--dead-volume-m3", type=int, default=0),
                _F("--initial-volume-m3", type=int, **REQ),
                _F(
                    "--min-level-percent",
                    kw="min_level_bp",
                    conv=_cf.percent("min_level"),
                    **REQ,
                ),
                _F(
                    "--max-level-percent",
                    kw="max_level_bp",
                    conv=_cf.percent("max_level"),
                    **REQ,
                ),
                _F(
                    "--max-flow-m3s",
                    kw="max_flow_milli_m3s",
                    conv=_cf.milli("max_flow"),
                    **REQ,
                ),
                _F("--depth-m", kw="depth_milli_m", conv=_cf.milli("depth"), **REQ),
                _F(
                    "--seepage-limit-m3-day",
                    kw="seepage_limit_milli_m3_day",
                    conv=_cf.milli("seepage_limit"),
                    **REQ,
                ),
                _F("--commissioned-on"),
                _NOTE,
            ),
        ),
        list_filters=(
            _cf.SITE_FILTER_FIELD,
            _F("--status", choices=phc_caverns.CAVERN_STATUSES),
            _F("--geology", choices=phc_caverns.GEOLOGIES),
        ),
        get_one=phc_caverns.get_cavern,
        list_fn=phc_caverns.list_caverns,
        status=(phc_caverns.set_cavern_status, phc_caverns.CAVERN_STATUSES, ()),
        extra=(
            _cf.lines_report_command(
                "report",
                "inventory, realised efficiency and inspection concerns",
                "phc_cavern_report",
                phc_reports.cavern_report,
                (_cf.SITE_FILTER_FIELD, _F("--as-of")),
                _report_lines,
                negative="has_phc_concern",
            ),
        ),
    )
    _cf.register_group(
        sub,
        "phcunit",
        "pump turbine unit",
        "phc_unit",
        ["code", "cavern", "kind", "status", "rated_power_kw", "round_trip_bp"],
        add=(
            phc_units.add_unit,
            (
                _F("code"),
                _CAVERN_REQ,
                _F("--name", **REQ),
                _F("--kind", choices=phc_units.UNIT_KINDS, **REQ),
                _F(
                    "--rated-power-kw",
                    kw="rated_power_w",
                    conv=_cf.power("rated_power"),
                    **REQ,
                ),
                _F(
                    "--pump-power-kw",
                    kw="pump_power_w",
                    conv=_cf.power("pump_power"),
                    **REQ,
                ),
                _F(
                    "--max-flow-m3s",
                    kw="max_flow_milli_m3s",
                    conv=_cf.milli("max_flow"),
                    **REQ,
                ),
                _F(
                    "--pump-efficiency-percent",
                    kw="pump_efficiency_bp",
                    conv=_cf.percent("pump_efficiency"),
                    **REQ,
                ),
                _F(
                    "--turbine-efficiency-percent",
                    kw="turbine_efficiency_bp",
                    conv=_cf.percent("turbine_efficiency"),
                    **REQ,
                ),
                _F("--commissioned-on"),
                _NOTE,
            ),
        ),
        list_filters=(
            _CAVERN_FILTER,
            _F("--status", choices=phc_units.UNIT_STATUSES),
            _F("--kind", choices=phc_units.UNIT_KINDS),
        ),
        get_one=phc_units.get_unit,
        list_fn=phc_units.list_units,
        status=(phc_units.set_unit_status, phc_units.UNIT_STATUSES, ()),
    )
    _cf.register_group(
        sub,
        "phcmove",
        "water movement",
        "phc_movement",
        ["code", "unit", "cavern", "kind", "status", "volume_m3", "energy_kwh"],
        add=(
            phc_movements.add_movement,
            (
                _F("code"),
                _UNIT_REQ,
                _F("--kind", choices=phc_movements.MOVEMENT_KINDS, **REQ),
                _F("--occurred-on", **REQ),
                _F(
                    "--duration-hours",
                    kw="duration_milli_hours",
                    conv=_cf.milli("duration"),
                    **REQ,
                ),
                _F("--volume-m3", type=int, **REQ),
                _F(
                    "--energy-kwh",
                    kw="energy_wh",
                    conv=_cf.opt(_cf.energy("energy"), 0),
                ),
                _NOTE,
            ),
        ),
        list_filters=(
            _UNIT_FILTER,
            _CAVERN_FILTER,
            _F("--status", choices=phc_movements.MOVEMENT_STATUSES),
            _F("--kind", choices=phc_movements.MOVEMENT_KINDS),
        ),
        get_one=phc_movements.get_movement,
        list_fn=phc_movements.list_movements,
        status=(phc_movements.set_movement_status, phc_movements.MOVEMENT_STATUSES, (_ON,)),
    )
    _cf.register_group(
        sub,
        "phcinsp",
        "cavern inspection",
        "phc_inspection",
        ["code", "cavern", "kind", "result", "status", "next_due_on"],
        add=(
            phc_inspections.add_inspection,
            (
                _F("code"),
                _CAVERN_REQ,
                _F("--kind", choices=phc_inspections.INSPECTION_KINDS, **REQ),
                _F("--method", choices=phc_inspections.INSPECTION_METHODS, **REQ),
                _F("--result", choices=phc_inspections.INSPECTION_RESULTS, **REQ),
                _F("--inspected-on", **REQ),
                _F("--next-due-on", **REQ),
                _F(
                    "--seepage-m3-day",
                    kw="seepage_milli_m3_day",
                    conv=_cf.milli("seepage"),
                    **REQ,
                ),
                _F("--pressure-kpa", type=int, **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _CAVERN_FILTER,
            _F("--status", choices=phc_inspections.INSPECTION_STATUSES),
            _F("--kind", choices=phc_inspections.INSPECTION_KINDS),
            _F("--result", choices=phc_inspections.INSPECTION_RESULTS),
        ),
        get_one=phc_inspections.get_inspection,
        list_fn=phc_inspections.list_inspections,
        status=(
            phc_inspections.set_inspection_status,
            phc_inspections.INSPECTION_STATUSES,
            (_ON,),
        ),
    )
