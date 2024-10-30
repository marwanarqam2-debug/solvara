"""CLI for solar desalination and water-energy operations.

Field specs live in cli_desal_fields; the remaining command
groups register from cli_desal_ops, in the original order.
"""

from __future__ import annotations

from solvara import cli_fields as _cf
from solvara import desal_plants as plants
from solvara import desal_reports as reports
from solvara import desal_trains as trains
from solvara import desal_water as water
from solvara.cli_common import SubParsers
from solvara.cli_desal_fields import (
    _F,
    _MEMBRANE_FILTER,
    _MEMBRANE_REQ,
    _NOTE,
    _ON,
    _OUTFALL_FILTER,
    _OUTFALL_REQ,
    _PLANT_FILTER,
    _PLANT_REQ,
    _TRAIN_FILTER,
    _TRAIN_REQ,
    GEAR,
    REQ,
    _c,
    _f,
    _m,
    _plant_lines,
    _r,
)
from solvara.cli_desal_ops import register_ops


def register(sub: SubParsers) -> None:
    _cf.register_group(
        sub,
        "desplant",
        "desalination plant",
        "des_plant",
        [
            "code",
            "site",
            "name",
            "kind",
            "design_capacity_m3_day",
            "train_cover_bp",
            "quality_failures",
            "status",
        ],
        add=(
            plants.add_plant,
            (
                _F("code"),
                _cf.SITE_FIELD,
                _r("--name"),
                _c("--kind", plants.PLANT_KINDS),
                _c("--feed-source", plants.FEED_SOURCES),
                _r("--design-capacity-m3-day", type=int),
                _F(
                    "--recovery-target-percent",
                    kw="recovery_target_bp",
                    conv=_cf.percent("recovery_target"),
                    **REQ,
                ),
                _m("--sec-target-kwh-m3", "sec_target_milli_kwh_m3", "sec_target"),
                _r("--max-brine-salinity-mg-l", type=int),
                _NOTE,
            ),
        ),
        list_filters=(
            _cf.SITE_FILTER_FIELD,
            _f("--status", plants.PLANT_STATUSES),
            _f("--kind", plants.PLANT_KINDS),
        ),
        get_one=plants.get_plant,
        list_fn=plants.list_plants,
        status=(plants.set_plant_status, plants.PLANT_STATUSES, (_ON,)),
        extra=(
            _cf.lines_report_command(
                "report",
                "train cover, storage, contracted share and quality",
                "des_plant_report",
                reports.plant_report,
                (_cf.SITE_FILTER_FIELD, _F("--as-of")),
                _plant_lines,
                negative="has_plant_concern",
            ),
        ),
    )
    _cf.register_group(
        sub,
        "destrain",
        "desalination train",
        "des_train",
        [
            "code",
            "plant",
            "name",
            "kind",
            "capacity_m3_day",
            "active_membranes",
            "open_cleanings",
            "status",
        ],
        add=(
            trains.add_train,
            (
                _F("code"),
                _PLANT_REQ,
                _r("--name"),
                _c("--kind", trains.TRAIN_KINDS),
                _r("--capacity-m3-day", type=int),
                _r("--vessel-count", type=int),
                _m("--max-pressure-bar", "max_pressure_milli_bar", "max_pressure"),
                _NOTE,
            ),
        ),
        list_filters=(_PLANT_FILTER, _f("--status", GEAR), _f("--kind", trains.TRAIN_KINDS)),
        get_one=trains.get_train,
        list_fn=trains.list_trains,
        status=(trains.set_train_status, GEAR, ()),
    )
    _cf.register_group(
        sub,
        "desmembrane",
        "membrane set",
        "des_membrane",
        ["code", "train", "kind", "element_count", "area_m2", "replace_by", "status"],
        add=(
            trains.add_membrane,
            (
                _F("code"),
                _TRAIN_REQ,
                _c("--kind", trains.MEMBRANE_KINDS),
                _r("--element-count", type=int),
                _m("--area-m2", "area_milli_m2", "area"),
                _r("--installed-on"),
                _r("--design-life-months", type=int),
                _m("--max-pressure-bar", "max_pressure_milli_bar", "max_pressure"),
                _NOTE,
            ),
        ),
        list_filters=(
            _TRAIN_FILTER,
            _PLANT_FILTER,
            _f("--status", GEAR),
            _f("--kind", trains.MEMBRANE_KINDS),
        ),
        get_one=trains.get_membrane,
        list_fn=trains.list_membranes,
        status=(trains.set_membrane_status, GEAR, ()),
    )
    _cf.register_group(
        sub,
        "desclean",
        "membrane cleaning",
        "des_cleaning",
        ["code", "membrane", "kind", "planned_on", "flux_recovery_percent", "status"],
        add=(
            trains.add_cleaning,
            (
                _F("code"),
                _MEMBRANE_REQ,
                _c("--kind", trains.CLEANING_KINDS),
                _r("--planned-on"),
                _F("--chemical", conv=_cf.or_empty),
                _NOTE,
            ),
        ),
        list_filters=(
            _MEMBRANE_FILTER,
            _TRAIN_FILTER,
            _f("--status", trains.CLEANING_STATUSES),
            _f("--kind", trains.CLEANING_KINDS),
        ),
        get_one=trains.get_cleaning,
        list_fn=trains.list_cleanings,
        status=(
            trains.set_cleaning_status,
            trains.CLEANING_STATUSES,
            (
                _ON,
                _F(
                    "--flux-recovery-percent",
                    kw="flux_recovery_bp",
                    conv=_cf.opt(_cf.percent("flux_recovery"), None),
                ),
            ),
        ),
    )
    _cf.register_group(
        sub,
        "desintake",
        "intake",
        "des_intake",
        ["code", "plant", "name", "kind", "max_flow_m3_day", "status"],
        add=(
            plants.add_intake,
            (
                _F("code"),
                _PLANT_REQ,
                _r("--name"),
                _c("--kind", plants.INTAKE_KINDS),
                _r("--max-flow-m3-day", type=int),
                _F("--screen-mm", kw="screen_tenths_mm", conv=_cf.tenths("screen"), **REQ),
                _m("--depth-m", "depth_milli_m", "depth"),
                _NOTE,
            ),
        ),
        list_filters=(_PLANT_FILTER, _f("--status", GEAR), _f("--kind", plants.INTAKE_KINDS)),
        get_one=plants.get_intake,
        list_fn=plants.list_intakes,
        status=(plants.set_intake_status, GEAR, ()),
    )
    _cf.register_group(
        sub,
        "desoutfall",
        "outfall",
        "des_outfall",
        ["code", "plant", "name", "kind", "max_brine_m3_day", "diffuser_ports", "status"],
        add=(
            plants.add_outfall,
            (
                _F("code"),
                _PLANT_REQ,
                _r("--name"),
                _c("--kind", plants.OUTFALL_KINDS),
                _r("--max-brine-m3-day", type=int),
                _r("--diffuser-ports", type=int),
                _F(
                    "--min-dilution",
                    kw="min_dilution_tenths",
                    conv=_cf.tenths("min_dilution"),
                    **REQ,
                ),
                _NOTE,
            ),
        ),
        list_filters=(_PLANT_FILTER, _f("--status", GEAR), _f("--kind", plants.OUTFALL_KINDS)),
        get_one=plants.get_outfall,
        list_fn=plants.list_outfalls,
        status=(plants.set_outfall_status, GEAR, ()),
    )
    _cf.register_group(
        sub,
        "desbrine",
        "brine disposal",
        "des_brine",
        [
            "code",
            "plant",
            "outfall",
            "disposed_on",
            "volume_m3",
            "salinity_mg_l",
            "over_salinity_cap",
            "status",
        ],
        add=(
            water.add_brine,
            (
                _F("code"),
                _PLANT_REQ,
                _OUTFALL_REQ,
                _r("--disposed-on"),
                _m("--volume-m3", "volume_milli_m3", "volume"),
                _r("--salinity-mg-l", type=int),
                _F(
                    "--temperature-c",
                    kw="temperature_tenths_c",
                    conv=_cf.tenths("temperature"),
                    **REQ,
                ),
                _NOTE,
            ),
        ),
        list_filters=(_PLANT_FILTER, _OUTFALL_FILTER, _f("--status", water.RECORD_STATUSES)),
        get_one=water.get_brine,
        list_fn=water.list_brine,
        status=(water.set_brine_status, water.RECORD_STATUSES, (_ON,)),
    )
    register_ops(sub)
