"""Remaining desalination CLI command groups.

Split from cli_desal.py at the command-group seam; registered
by cli_desal.register after its own groups, preserving order.
"""

from __future__ import annotations

from solvara import cli_fields as _cf
from solvara import desal_energy as energy
from solvara import desal_offtake as offtake
from solvara import desal_quality as quality
from solvara import desal_reports as reports
from solvara import desal_storage as storage
from solvara import desal_water as water
from solvara.cli_common import SubParsers
from solvara.cli_desal_fields import (
    _F,
    _LINK_FILTER,
    _NOTE,
    _OFFTAKE_FILTER,
    _OFFTAKE_REQ,
    _ON,
    _PLANT_FILTER,
    _PLANT_REQ,
    _TANK_FILTER,
    _TANK_REQ,
    _TRAIN_FILTER,
    GEAR,
    REQ,
    _c,
    _f,
    _m,
    _offtake_lines,
    _prod_lines,
    _r,
)


def register_ops(sub: SubParsers) -> None:
    _cf.register_group(
        sub,
        "destank",
        "storage tank",
        "des_tank",
        ["code", "plant", "name", "kind", "capacity_m3", "level_m3", "fill_bp", "status"],
        add=(
            storage.add_tank,
            (
                _F("code"),
                _PLANT_REQ,
                _r("--name"),
                _c("--kind", storage.TANK_KINDS),
                _m("--capacity-m3", "capacity_milli_m3", "capacity"),
                _NOTE,
            ),
        ),
        list_filters=(_PLANT_FILTER, _f("--status", GEAR), _f("--kind", storage.TANK_KINDS)),
        get_one=storage.get_tank,
        list_fn=storage.list_tanks,
        status=(storage.set_tank_status, GEAR, ()),
    )
    _cf.register_group(
        sub,
        "destankmove",
        "tank move",
        "des_tank_move",
        ["code", "tank", "kind", "quantity_m3", "occurred_on", "status"],
        add=(
            storage.add_move,
            (
                _F("code"),
                _TANK_REQ,
                _c("--kind", storage.MOVE_KINDS),
                _m("--quantity-m3", "quantity_milli_m3", "quantity"),
                _r("--occurred-on"),
                _NOTE,
            ),
        ),
        list_filters=(
            _TANK_FILTER,
            _PLANT_FILTER,
            _f("--status", storage.MOVE_STATUSES),
            _f("--kind", storage.MOVE_KINDS),
        ),
        get_one=storage.get_move,
        list_fn=storage.list_moves,
        status=(storage.set_move_status, storage.MOVE_STATUSES, (_ON,)),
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
