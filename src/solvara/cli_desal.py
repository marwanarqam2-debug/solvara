"""CLI for solar desalination and water-energy operations."""

from __future__ import annotations

from typing import Any

from solvara import cli_fields as _cf
from solvara import desal_energy as energy
from solvara import desal_offtake as offtake
from solvara import desal_plants as plants
from solvara import desal_quality as quality
from solvara import desal_reports as reports
from solvara import desal_trains as trains
from solvara import desal_water as water
from solvara.cli_common import SubParsers

_F = _cf.field
REQ = _cf.REQ
_NOTE, _ON = _cf.NOTE_FIELD, _cf.ON_FIELD
_PLANT_REQ, _PLANT_FILTER = _cf.ref_fields("plant")
_TRAIN_REQ, _TRAIN_FILTER = _cf.ref_fields("train")
_MEMBRANE_REQ, _MEMBRANE_FILTER = _cf.ref_fields("membrane")
_OUTFALL_REQ, _OUTFALL_FILTER = _cf.ref_fields("outfall")
_TANK_REQ, _TANK_FILTER = _cf.ref_fields("tank")
_OFFTAKE_REQ, _OFFTAKE_FILTER = _cf.ref_fields("offtake")
_LINK_FILTER = _cf.ref_fields("energy-link")[1]
GEAR = plants.GEAR_STATUSES


def _r(flag: str, **kwargs: Any) -> _cf.FieldSpec:
    return _F(flag, **{**REQ, **kwargs})


def _c(flag: str, choices: tuple[str, ...]) -> _cf.FieldSpec:
    return _F(flag, choices=choices, **REQ)


def _f(flag: str, choices: tuple[str, ...]) -> _cf.FieldSpec:
    return _F(flag, choices=choices)


def _m(flag: str, kw: str, label: str) -> _cf.FieldSpec:
    return _F(flag, kw=kw, conv=_cf.milli(label), **REQ)


_plant_lines = _cf.report_lines(
    "{plant_count} plants as of {as_of}: {active_count} active, "
    "{design_capacity_m3_day} m3/day design, {quality_failures} "
    "quality failures",
    ("plants", ["plant", "site", "status", "train_cover_bp", "quality_failures"]),
)
_prod_lines = _cf.report_lines(
    "{confirmed_count} confirmed days: permeate {permeate_milli_m3} "
    "milli-m3, recovery {recovery_bp} bp, SEC {sec_milli_kwh_m3} "
    "milli-kWh/m3, renewable {renewable_share_bp} bp, "
    "{draft_count} drafts",
    (
        "plants",
        [
            "plant",
            "days",
            "permeate_milli_m3",
            "recovery_bp",
            "sec_milli_kwh_m3",
            "renewable_share_bp",
        ],
    ),
)
_offtake_lines = _cf.report_lines(
    "{offtake_count} offtakes as of {as_of}: {active_count} active, "
    "delivered {delivered_milli_m3} milli-m3 worth "
    "{delivered_value_cents} cents",
    ("offtakes", ["offtake", "plant", "buyer", "status", "delivered_bp"]),
)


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
    _cf.register_group(
        sub,
        "destank",
        "storage tank",
        "des_tank",
        ["code", "plant", "name", "kind", "capacity_m3", "level_m3", "fill_bp", "status"],
        add=(
            water.add_tank,
            (
                _F("code"),
                _PLANT_REQ,
                _r("--name"),
                _c("--kind", water.TANK_KINDS),
                _m("--capacity-m3", "capacity_milli_m3", "capacity"),
                _NOTE,
            ),
        ),
        list_filters=(_PLANT_FILTER, _f("--status", GEAR), _f("--kind", water.TANK_KINDS)),
        get_one=water.get_tank,
        list_fn=water.list_tanks,
        status=(water.set_tank_status, GEAR, ()),
    )
    _cf.register_group(
        sub,
        "destankmove",
        "tank move",
        "des_tank_move",
        ["code", "tank", "kind", "quantity_m3", "occurred_on", "status"],
        add=(
            water.add_move,
            (
                _F("code"),
                _TANK_REQ,
                _c("--kind", water.MOVE_KINDS),
                _m("--quantity-m3", "quantity_milli_m3", "quantity"),
                _r("--occurred-on"),
                _NOTE,
            ),
        ),
        list_filters=(
            _TANK_FILTER,
            _PLANT_FILTER,
            _f("--status", water.MOVE_STATUSES),
            _f("--kind", water.MOVE_KINDS),
        ),
        get_one=water.get_move,
        list_fn=water.list_moves,
        status=(water.set_move_status, water.MOVE_STATUSES, (_ON,)),
    )
    _cf.register_group(
        sub,
        "deslink",
        "energy link",
        "des_energy_link",
        ["code", "plant", "name", "source", "contracted_power_kw", "renewable_share_bp", "status"],
        add=(
            energy.add_link,
            (
                _F("code"),
                _PLANT_REQ,
                _r("--name"),
                _c("--source", energy.LINK_SOURCES),
                _F(
                    "--contracted-power-kw",
                    kw="contracted_power_w",
                    conv=_cf.power("contracted_power"),
                    **REQ,
                ),
                _F(
                    "--max-daily-energy-kwh",
                    kw="max_daily_energy_wh",
                    conv=_cf.energy("max_daily_energy"),
                    **REQ,
                ),
                _NOTE,
            ),
        ),
        list_filters=(_PLANT_FILTER, _f("--status", GEAR), _f("--source", energy.LINK_SOURCES)),
        get_one=energy.get_link,
        list_fn=energy.list_links,
        status=(energy.set_link_status, GEAR, ()),
    )
    _cf.register_group(
        sub,
        "desprod",
        "production record",
        "des_production",
        [
            "code",
            "plant",
            "train",
            "period_on",
            "permeate_m3",
            "recovery_bp",
            "sec_milli_kwh_m3",
            "renewable_share_bp",
            "status",
        ],
        add=(
            energy.add_production,
            (
                _F("code"),
                _PLANT_REQ,
                _TRAIN_FILTER,
                _LINK_FILTER,
                _r("--period-on"),
                _m("--feed-m3", "feed_milli_m3", "feed"),
                _m("--permeate-m3", "permeate_milli_m3", "permeate"),
                _m("--brine-m3", "brine_milli_m3", "brine"),
                _F("--energy-kwh", kw="energy_wh", conv=_cf.energy("energy"), **REQ),
                _F("--renewable-kwh", kw="renewable_wh", conv=_cf.energy("renewable"), **REQ),
                _NOTE,
            ),
        ),
        list_filters=(_PLANT_FILTER, _TRAIN_FILTER, _f("--status", energy.PRODUCTION_STATUSES)),
        get_one=energy.get_production,
        list_fn=energy.list_production,
        status=(energy.set_production_status, energy.PRODUCTION_STATUSES, (_ON,)),
        extra=(
            _cf.lines_report_command(
                "report",
                "recovery, specific energy and renewable share",
                "des_production_report",
                reports.production_report,
                (_PLANT_FILTER, *_cf.FROM_TO_FIELDS),
                _prod_lines,
                negative="has_production_concern",
            ),
        ),
        list_key="des_production_records",
    )
    _cf.register_group(
        sub,
        "desquality",
        "quality sample",
        "des_quality",
        ["code", "plant", "point", "sampled_on", "tds_mg_l", "ph", "within_limits", "status"],
        add=(
            quality.add_quality,
            (
                _F("code"),
                _PLANT_REQ,
                _c("--point", quality.QUALITY_POINTS),
                _r("--sampled-on"),
                _r("--tds-mg-l", type=int),
                _F("--ph", kw="ph_tenths", conv=_cf.tenths("ph"), **REQ),
                _m("--turbidity-ntu", "turbidity_milli_ntu", "turbidity"),
                _m("--chlorine-mg-l", "chlorine_milli_mg_l", "chlorine"),
                _NOTE,
            ),
        ),
        list_filters=(
            _PLANT_FILTER,
            _f("--status", water.RECORD_STATUSES),
            _f("--point", quality.QUALITY_POINTS),
        ),
        get_one=quality.get_quality,
        list_fn=quality.list_quality,
        status=(quality.set_quality_status, water.RECORD_STATUSES, (_ON,)),
        list_key="des_quality_samples",
    )
    _cf.register_group(
        sub,
        "desofftake",
        "water offtake",
        "des_offtake",
        ["code", "plant", "buyer", "kind", "contracted_m3_day", "delivered_bp", "status"],
        add=(
            offtake.add_offtake,
            (
                _F("code"),
                _PLANT_REQ,
                _r("--buyer"),
                _c("--kind", offtake.OFFTAKE_KINDS),
                _r("--contracted-m3-day", type=int),
                _F("--price-usd-per-m3", kw="price_cents_per_m3", conv=_cf.money("price"), **REQ),
                _r("--starts-on"),
                _r("--ends-on"),
                _NOTE,
            ),
        ),
        list_filters=(
            _PLANT_FILTER,
            _f("--status", offtake.OFFTAKE_STATUSES),
            _f("--kind", offtake.OFFTAKE_KINDS),
        ),
        get_one=offtake.get_offtake,
        list_fn=offtake.list_offtakes,
        status=(offtake.set_offtake_status, offtake.OFFTAKE_STATUSES, ()),
        extra=(
            _cf.lines_report_command(
                "report",
                "contracted, delivered and value position",
                "des_offtake_report",
                reports.offtake_report,
                (_PLANT_FILTER, _F("--as-of")),
                _offtake_lines,
                negative="has_offtake_concern",
            ),
        ),
    )
    _cf.register_group(
        sub,
        "desdelivery",
        "water delivery",
        "des_delivery",
        ["code", "offtake", "buyer", "delivered_on", "volume_m3", "amount_cents", "status"],
        add=(
            offtake.add_delivery,
            (
                _F("code"),
                _OFFTAKE_REQ,
                _r("--delivered-on"),
                _m("--volume-m3", "volume_milli_m3", "volume"),
                _NOTE,
            ),
        ),
        list_filters=(_OFFTAKE_FILTER, _PLANT_FILTER, _f("--status", offtake.DELIVERY_STATUSES)),
        get_one=offtake.get_delivery,
        list_fn=offtake.list_deliveries,
        status=(offtake.set_delivery_status, offtake.DELIVERY_STATUSES, (_ON,)),
        list_key="des_deliveries",
    )
