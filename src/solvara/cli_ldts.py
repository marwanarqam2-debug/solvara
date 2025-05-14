"""CLI for long-duration thermal storage dispatch operations."""

from __future__ import annotations

from solvara import cli_fields as _cf
from solvara import (
    ldts_campaigns,
    ldts_dispatches,
    ldts_readings,
    ldts_reports,
    ldts_stores,
)
from solvara.cli_common import SubParsers

_F = _cf.field
REQ = _cf.REQ
_NOTE = _cf.NOTE_FIELD
_ON = _cf.ON_FIELD
_STORE_REQ, _STORE_FILTER = _cf.ref_fields("store")

_report_lines = _cf.report_lines(
    "{store_count} thermal stores ({active_count} active) as of "
    "{as_of}: {concern_count} with concerns, stored {stored_wh}Wh "
    "of {capacity_wh}Wh",
    (
        "stores",
        [
            "store",
            "site",
            "status",
            "medium",
            "capacity_wh",
            "stored_wh",
            "state_of_charge_bp",
            "usable_above_reserve_wh",
            "campaign",
            "concern",
        ],
    ),
)


def register(sub: SubParsers) -> None:
    _cf.register_group(
        sub,
        "ldtsstore",
        "thermal store",
        "ldts_store",
        ["code", "site", "medium", "status", "capacity_kwh", "discharge_power_kw"],
        add=(
            ldts_stores.add_store,
            (
                _F("code"),
                _cf.SITE_FIELD,
                _F("--name", **REQ),
                _F("--medium", choices=ldts_stores.MEDIA, **REQ),
                _F("--capacity-kwh", kw="capacity_wh", conv=_cf.energy("capacity"), **REQ),
                _F(
                    "--charge-power-kw",
                    kw="charge_power_w",
                    conv=_cf.power("charge_power"),
                    **REQ,
                ),
                _F(
                    "--discharge-power-kw",
                    kw="discharge_power_w",
                    conv=_cf.power("discharge_power"),
                    **REQ,
                ),
                _F(
                    "--min-temp-c",
                    kw="min_temp_tenths",
                    conv=_cf.tenths("min_temp"),
                    **REQ,
                ),
                _F(
                    "--max-temp-c",
                    kw="max_temp_tenths",
                    conv=_cf.tenths("max_temp"),
                    **REQ,
                ),
                _F(
                    "--standing-loss-percent-per-day",
                    kw="standing_loss_bp_per_day",
                    conv=_cf.percent("standing_loss"),
                    **REQ,
                ),
                _F(
                    "--reserve-floor-percent",
                    kw="reserve_floor_bp",
                    conv=_cf.percent("reserve_floor"),
                    **REQ,
                ),
                _F("--commissioned-on"),
                _NOTE,
            ),
        ),
        list_filters=(
            _cf.SITE_FILTER_FIELD,
            _F("--status", choices=ldts_stores.STORE_STATUSES),
            _F("--medium", choices=ldts_stores.MEDIA),
        ),
        get_one=ldts_stores.get_store,
        list_fn=ldts_stores.list_stores,
        status=(ldts_stores.set_store_status, ldts_stores.STORE_STATUSES, ()),
        extra=(
            _cf.lines_report_command(
                "report",
                "held heat, headroom and inventory concerns",
                "ldts_inventory_report",
                ldts_reports.inventory_report,
                (_cf.SITE_FILTER_FIELD, _F("--as-of")),
                _report_lines,
                negative="has_ldts_concern",
            ),
        ),
    )
    _cf.register_group(
        sub,
        "ldtsdispatch",
        "thermal dispatch",
        "ldts_dispatch",
        ["code", "store", "direction", "status", "starts_on", "ends_on", "energy_kwh"],
        add=(
            ldts_dispatches.add_dispatch,
            (
                _F("code"),
                _STORE_REQ,
                _F("--direction", choices=ldts_dispatches.DIRECTIONS, **REQ),
                _F("--source-sink", choices=ldts_dispatches.SOURCES_SINKS, **REQ),
                _F("--starts-on", **REQ),
                _F("--ends-on", **REQ),
                _F("--power-kw", kw="power_w", conv=_cf.power("power"), **REQ),
                _F("--energy-kwh", kw="energy_wh", conv=_cf.energy("energy"), **REQ),
                _F(
                    "--start-temp-c",
                    kw="start_temp_tenths",
                    conv=_cf.tenths("start_temp"),
                    **REQ,
                ),
                _F(
                    "--end-temp-c",
                    kw="end_temp_tenths",
                    conv=_cf.tenths("end_temp"),
                    **REQ,
                ),
                _NOTE,
            ),
        ),
        list_filters=(
            _STORE_FILTER,
            _F("--status", choices=ldts_dispatches.DISPATCH_STATUSES),
            _F("--direction", choices=ldts_dispatches.DIRECTIONS),
        ),
        get_one=ldts_dispatches.get_dispatch,
        list_fn=ldts_dispatches.list_dispatches,
        list_key="ldts_dispatches",
        status=(
            ldts_dispatches.set_dispatch_status,
            ldts_dispatches.DISPATCH_STATUSES,
            (_ON,),
        ),
    )
    _cf.register_group(
        sub,
        "ldtsreading",
        "inventory reading",
        "ldts_reading",
        ["code", "store", "recorded_on", "status", "stored_kwh", "state_of_charge_bp"],
        add=(
            ldts_readings.add_reading,
            (
                _F("code"),
                _STORE_REQ,
                _F("--recorded-on", **REQ),
                _F("--stored-kwh", kw="stored_wh", conv=_cf.energy("stored"), **REQ),
                _F(
                    "--mean-temp-c",
                    kw="mean_temp_tenths",
                    conv=_cf.tenths("mean_temp"),
                    **REQ,
                ),
                _F(
                    "--stratification-percent",
                    kw="stratification_bp",
                    conv=_cf.percent("stratification"),
                    **REQ,
                ),
                _F(
                    "--standing-loss-kwh",
                    kw="standing_loss_wh",
                    conv=_cf.energy("standing_loss"),
                    **REQ,
                ),
                _NOTE,
            ),
        ),
        list_filters=(
            _STORE_FILTER,
            _F("--status", choices=ldts_readings.READING_STATUSES),
        ),
        get_one=ldts_readings.get_reading,
        list_fn=ldts_readings.list_readings,
        status=(
            ldts_readings.set_reading_status,
            ldts_readings.READING_STATUSES,
            (_ON,),
        ),
    )
    _cf.register_group(
        sub,
        "ldtscampaign",
        "seasonal campaign",
        "ldts_campaign",
        ["code", "store", "kind", "status", "starts_on", "ends_on", "target_stored_kwh"],
        add=(
            ldts_campaigns.add_campaign,
            (
                _F("code"),
                _STORE_REQ,
                _F("--kind", choices=ldts_campaigns.CAMPAIGN_KINDS, **REQ),
                _F("--starts-on", **REQ),
                _F("--ends-on", **REQ),
                _F(
                    "--target-stored-kwh",
                    kw="target_stored_wh",
                    conv=_cf.energy("target_stored"),
                    **REQ,
                ),
                _F(
                    "--reserve-floor-kwh",
                    kw="reserve_floor_wh",
                    conv=_cf.energy("reserve_floor"),
                    **REQ,
                ),
                _F(
                    "--max-dispatch-power-kw",
                    kw="max_dispatch_power_w",
                    conv=_cf.power("max_dispatch_power"),
                    **REQ,
                ),
                _NOTE,
            ),
        ),
        list_filters=(
            _STORE_FILTER,
            _F("--status", choices=ldts_campaigns.CAMPAIGN_STATUSES),
            _F("--kind", choices=ldts_campaigns.CAMPAIGN_KINDS),
        ),
        get_one=ldts_campaigns.get_campaign,
        list_fn=ldts_campaigns.list_campaigns,
        status=(
            ldts_campaigns.set_campaign_status,
            ldts_campaigns.CAMPAIGN_STATUSES,
            (_ON,),
        ),
    )
