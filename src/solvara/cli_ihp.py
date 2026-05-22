"""CLI for industrial heat-pump fleet operations."""

from __future__ import annotations

from solvara import cli_fields as _cf
from solvara import ihp_loops, ihp_refrigerant, ihp_reports, ihp_runs, ihp_units
from solvara.cli_common import SubParsers

_F = _cf.field
REQ = _cf.REQ
_NOTE = _cf.NOTE_FIELD
_ON = _cf.ON_FIELD
_UNIT_REQ, _UNIT_FILTER = _cf.ref_fields("unit")

_report_lines = _cf.report_lines(
    "{unit_count} heat-pump units ({active_count} active) "
    "as of {as_of}: {concern_count} with concerns, "
    "{run_count} performance runs, "
    "{verified_heat_kwh_milli} verified milli-kWh heat, "
    "{failed_run_count} failed runs, "
    "{failed_check_count} failed refrigerant checks, "
    "{unverified_count} unverified records",
    (
        "units",
        [
            "unit",
            "site",
            "source_kind",
            "refrigerant",
            "status",
            "runs",
            "seasonal_cop_milli",
            "seasonal_grade",
            "latest_health",
            "concern",
        ],
    ),
)


def register(sub: SubParsers) -> None:
    _cf.register_group(
        sub,
        "ihpunit",
        "heat-pump unit",
        "ihp_unit",
        ["code", "site", "source_kind", "refrigerant", "status", "runs"],
        add=(
            ihp_units.add_unit,
            (
                _F("code"),
                _cf.SITE_FIELD,
                _F("--plant-ref", **REQ),
                _F("--unit-ref", **REQ),
                _F("--source-kind", choices=ihp_units.SOURCE_KINDS, **REQ),
                _F("--refrigerant", choices=ihp_units.REFRIGERANTS, **REQ),
                _F("--compressor-kind", choices=ihp_units.COMPRESSOR_KINDS, **REQ),
                _F("--commissioned-on", **REQ),
                _F("--rated-heat-kw", conv=int, **REQ),
                _F("--rated-power-kw", conv=int, **REQ),
                _F("--source-temp-min-milli-c", conv=int, **REQ),
                _F("--source-temp-max-milli-c", conv=int, **REQ),
                _F("--sink-temp-min-milli-c", conv=int, **REQ),
                _F("--sink-temp-max-milli-c", conv=int, **REQ),
                _F("--min-cop-milli", conv=int, **REQ),
                _F("--design-life-years", conv=int, **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _cf.SITE_FILTER_FIELD,
            _F("--source-kind", choices=ihp_units.SOURCE_KINDS),
            _F("--refrigerant", choices=ihp_units.REFRIGERANTS),
            _F("--status", choices=ihp_units.UNIT_STATUSES),
            _F("--plant-ref"),
        ),
        get_one=ihp_units.get_unit,
        list_fn=ihp_units.list_units,
        status=(
            ihp_units.set_unit_status,
            ihp_units.UNIT_STATUSES,
            (_ON,),
        ),
        extra=(
            _cf.lines_report_command(
                "report",
                "loop run seasonal COP and refrigerant concerns",
                "ihp_unit_report",
                ihp_reports.unit_report,
                (
                    _F("--source-kind", choices=ihp_units.SOURCE_KINDS),
                    _F("--as-of"),
                ),
                _report_lines,
                negative="has_ihp_concern",
            ),
        ),
    )
    _cf.register_group(
        sub,
        "ihploop",
        "heat-pump loop",
        "ihp_loop",
        ["code", "unit", "loop_kind", "medium", "status"],
        add=(
            ihp_loops.add_loop,
            (
                _F("code"),
                _UNIT_REQ,
                _F("--loop-kind", choices=ihp_loops.LOOP_KINDS, **REQ),
                _F("--medium", choices=ihp_loops.MEDIA, **REQ),
                _F("--commissioned-on", **REQ),
                _F("--design-flow-milli-l-s", conv=int, **REQ),
                _F("--supply-temp-milli-c", conv=int, **REQ),
                _F("--return-temp-milli-c", conv=int, **REQ),
                _F("--max-pressure-milli-bar", conv=int, **REQ),
                _F("--pipe-dn-mm", conv=int, **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _UNIT_FILTER,
            _cf.SITE_FILTER_FIELD,
            _F("--loop-kind", choices=ihp_loops.LOOP_KINDS),
            _F("--medium", choices=ihp_loops.MEDIA),
            _F("--status", choices=ihp_loops.LOOP_STATUSES),
        ),
        get_one=ihp_loops.get_loop,
        list_fn=ihp_loops.list_loops,
        status=(
            ihp_loops.set_loop_status,
            ihp_loops.LOOP_STATUSES,
            (_ON,),
        ),
    )
    _cf.register_group(
        sub,
        "ihprun",
        "performance run",
        "ihp_run",
        ["code", "unit", "cop_milli", "grade", "result", "status"],
        add=(
            ihp_runs.add_run,
            (
                _F("code"),
                _UNIT_REQ,
                _F("--run-ref", **REQ),
                _F("--run-on", **REQ),
                _F("--duration-minutes", conv=int, **REQ),
                _F("--source-temp-milli-c", conv=int, **REQ),
                _F("--sink-temp-milli-c", conv=int, **REQ),
                _F("--heat-kwh-milli", conv=int, **REQ),
                _F("--electricity-kwh-milli", conv=int, **REQ),
                _F("--aux-kwh-milli", conv=int, **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _UNIT_FILTER,
            _cf.SITE_FILTER_FIELD,
            _F("--grade", choices=ihp_runs.GRADES),
            _F("--result", choices=ihp_runs.RESULTS),
            _F("--status", choices=ihp_runs.RUN_STATUSES),
        ),
        get_one=ihp_runs.get_run,
        list_fn=ihp_runs.list_runs,
        status=(
            ihp_runs.set_run_status,
            ihp_runs.RUN_STATUSES,
            (_ON,),
        ),
    )
    _cf.register_group(
        sub,
        "ihprefrigerant",
        "refrigerant check",
        "ihp_refrigerant_check",
        ["code", "unit", "leak_bp", "health", "result", "status"],
        add=(
            ihp_refrigerant.add_check,
            (
                _F("code"),
                _UNIT_REQ,
                _F("--checked-on", **REQ),
                _F("--charge-kg-milli", conv=int, **REQ),
                _F("--leaked-kg-milli", conv=int, **REQ),
                _F("--topup-kg-milli", conv=int, **REQ),
                _F("--suction-pressure-milli-bar", conv=int, **REQ),
                _F("--discharge-pressure-milli-bar", conv=int, **REQ),
                _F("--superheat-milli-c", conv=int, **REQ),
                _F("--subcooling-milli-c", conv=int, **REQ),
                _F("--moisture-ppm", conv=int, **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _UNIT_FILTER,
            _cf.SITE_FILTER_FIELD,
            _F("--health", choices=ihp_refrigerant.HEALTHS),
            _F("--result", choices=ihp_refrigerant.RESULTS),
            _F("--status", choices=ihp_refrigerant.CHECK_STATUSES),
        ),
        get_one=ihp_refrigerant.get_check,
        list_fn=ihp_refrigerant.list_checks,
        status=(
            ihp_refrigerant.set_check_status,
            ihp_refrigerant.CHECK_STATUSES,
            (_ON,),
        ),
    )
