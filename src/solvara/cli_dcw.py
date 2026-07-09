"""CLI for data-centre waste-heat recovery operations."""

from __future__ import annotations

from solvara import cli_fields as _cf
from solvara import dcw_exchangers, dcw_plants, dcw_reports, dcw_runs, dcw_water
from solvara.cli_common import SubParsers

_F = _cf.field
REQ = _cf.REQ
_NOTE = _cf.NOTE_FIELD
_ON = _cf.ON_FIELD
_PLANT_REQ, _PLANT_FILTER = _cf.ref_fields("plant")
_EXCHANGER_REQ, _EXCHANGER_FILTER = _cf.ref_fields("exchanger")

_report_lines = _cf.report_lines(
    "{plant_count} recovery plants ({active_count} active) "
    "as of {as_of}: {concern_count} with concerns, "
    "{run_count} delivery runs, "
    "{verified_recovered_kwh_milli} verified milli-kWh recovered, "
    "{failed_run_count} failed runs, "
    "{failed_check_count} failed water checks, "
    "{unverified_count} unverified records",
    (
        "plants",
        [
            "plant",
            "site",
            "source_kind",
            "sink_kind",
            "status",
            "runs",
            "latest_efficiency_grade",
            "latest_health",
            "concern",
        ],
    ),
)


def register(sub: SubParsers) -> None:
    _cf.register_group(
        sub,
        "dcwplant",
        "recovery plant",
        "dcw_plant",
        ["code", "site", "source_kind", "sink_kind", "status", "runs"],
        add=(
            dcw_plants.add_plant,
            (
                _F("code"),
                _cf.SITE_FIELD,
                _F("--hall-ref", **REQ),
                _F("--plant-ref", **REQ),
                _F("--source-kind", choices=dcw_plants.SOURCE_KINDS, **REQ),
                _F("--sink-kind", choices=dcw_plants.SINK_KINDS, **REQ),
                _F("--commissioned-on", **REQ),
                _F("--rated-recovery-kw-milli", conv=int, **REQ),
                _F("--max-flow-l-s-milli", conv=int, **REQ),
                _F("--min-supply-temp-milli-c", conv=int, **REQ),
                _F("--max-return-temp-milli-c", conv=int, **REQ),
                _F("--min-efficiency-bp", conv=int, **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _cf.SITE_FILTER_FIELD,
            _F("--source-kind", choices=dcw_plants.SOURCE_KINDS),
            _F("--sink-kind", choices=dcw_plants.SINK_KINDS),
            _F("--status", choices=dcw_plants.PLANT_STATUSES),
            _F("--hall-ref"),
        ),
        get_one=dcw_plants.get_plant,
        list_fn=dcw_plants.list_plants,
        status=(
            dcw_plants.set_plant_status,
            dcw_plants.PLANT_STATUSES,
            (_ON,),
        ),
        extra=(
            _cf.lines_report_command(
                "report",
                "exchanger run efficiency-grade and water concerns",
                "dcw_plant_report",
                dcw_reports.plant_report,
                (
                    _F("--source-kind", choices=dcw_plants.SOURCE_KINDS),
                    _F("--as-of"),
                ),
                _report_lines,
                negative="has_dcw_concern",
            ),
        ),
    )
    _cf.register_group(
        sub,
        "dcwexchanger",
        "heat exchanger",
        "dcw_exchanger",
        ["code", "plant", "exchanger_kind", "grade", "result", "status"],
        add=(
            dcw_exchangers.add_exchanger,
            (
                _F("code"),
                _PLANT_REQ,
                _F("--exchanger-ref", **REQ),
                _F("--exchanger-kind", choices=dcw_exchangers.EXCHANGER_KINDS, **REQ),
                _F("--installed-on", **REQ),
                _F("--rated-kw-milli", conv=int, **REQ),
                _F("--effectiveness-bp", conv=int, **REQ),
                _F("--approach-temp-milli-c", conv=int, **REQ),
                _F("--pressure-drop-milli-bar", conv=int, **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _PLANT_FILTER,
            _cf.SITE_FILTER_FIELD,
            _F("--exchanger-kind", choices=dcw_exchangers.EXCHANGER_KINDS),
            _F("--grade", choices=dcw_exchangers.GRADES),
            _F("--result", choices=dcw_exchangers.RESULTS),
            _F("--status", choices=dcw_exchangers.EXCHANGER_STATUSES),
        ),
        get_one=dcw_exchangers.get_exchanger,
        list_fn=dcw_exchangers.list_exchangers,
        status=(
            dcw_exchangers.set_exchanger_status,
            dcw_exchangers.EXCHANGER_STATUSES,
            (_ON,),
        ),
    )
    _cf.register_group(
        sub,
        "dcwrun",
        "delivery run",
        "dcw_run",
        ["code", "plant", "sink_ref", "efficiency_grade", "result", "status"],
        add=(
            dcw_runs.add_run,
            (
                _F("code"),
                _PLANT_REQ,
                _EXCHANGER_REQ,
                _F("--sink-ref", **REQ),
                _F("--run-ref", **REQ),
                _F("--ran-on", **REQ),
                _F("--duration-minutes", conv=int, **REQ),
                _F("--flow-l-s-milli", conv=int, **REQ),
                _F("--supply-temp-milli-c", conv=int, **REQ),
                _F("--return-temp-milli-c", conv=int, **REQ),
                _F("--it-load-kw-milli", conv=int, **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _PLANT_FILTER,
            _EXCHANGER_FILTER,
            _cf.SITE_FILTER_FIELD,
            _F("--efficiency-grade", choices=dcw_runs.EFFICIENCY_GRADES),
            _F("--result", choices=dcw_runs.RESULTS),
            _F("--status", choices=dcw_runs.RUN_STATUSES),
        ),
        get_one=dcw_runs.get_run,
        list_fn=dcw_runs.list_runs,
        status=(
            dcw_runs.set_run_status,
            dcw_runs.RUN_STATUSES,
            (_ON,),
        ),
    )
    _cf.register_group(
        sub,
        "dcwwater",
        "water check",
        "dcw_water_check",
        ["code", "plant", "health", "result", "status"],
        add=(
            dcw_water.add_check,
            (
                _F("code"),
                _PLANT_REQ,
                _F("--checked-on", **REQ),
                _F("--ph-milli", conv=int, **REQ),
                _F("--conductivity-us-cm", conv=int, **REQ),
                _F("--hardness-mg-l-milli", conv=int, **REQ),
                _F("--legionella-cfu-l", conv=int, **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _PLANT_FILTER,
            _cf.SITE_FILTER_FIELD,
            _F("--health", choices=dcw_water.HEALTHS),
            _F("--result", choices=dcw_water.RESULTS),
            _F("--status", choices=dcw_water.CHECK_STATUSES),
        ),
        get_one=dcw_water.get_check,
        list_fn=dcw_water.list_checks,
        status=(
            dcw_water.set_check_status,
            dcw_water.CHECK_STATUSES,
            (_ON,),
        ),
    )
