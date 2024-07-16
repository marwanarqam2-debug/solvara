"""CLI for CCUS capture and storage.

Transport, injection, leakage, credit and MRV groups live in
cli_ccus_ops, registered from here so the surface is unchanged.
"""

from __future__ import annotations

from solvara import ccus_capture as capture
from solvara import ccus_reports as reports
from solvara import ccus_storage as storage
from solvara import cli_ccus_ops
from solvara import cli_fields as _cf
from solvara.cli_common import SubParsers

_F = _cf.field
REQ = _cf.REQ
energy, milli, money, opt = _cf.energy, _cf.milli, _cf.money, _cf.opt
or_empty, percent, tenths, tonnes = _cf.or_empty, _cf.percent, _cf.tenths, _cf.tonnes
lines_report_command = _cf.lines_report_command
_group = _cf.register_group

_NOTE = _F("--note", conv=or_empty)
_ON = _F("--on")
_SITE_REQ, _SITE_FILTER = _cf.ref_fields("site")
_UNIT_REQ, _UNIT_FILTER = _cf.ref_fields("unit")
_STOCK_REQ, _STOCK_FILTER = _cf.ref_fields("stock")
_STORAGE_REQ, _STORAGE_FILTER = _cf.ref_fields("storage")
_WELL_REQ, _WELL_FILTER = _cf.ref_fields("well")
_ROUTE_REQ, _ROUTE_FILTER = _cf.ref_fields("route")
_CREDIT_REQ, _CREDIT_FILTER = _cf.ref_fields("credit")


_capture_lines = _cf.report_lines(
    "{unit_count} capture units as of {as_of}: captured {captured_grams} g, "
    "{below_reorder_count} stocks at/below reorder, "
    "{draft_record_count} draft records",
    (
        "units",
        ["unit", "site", "status", "capture_rate_bp", "capture_target_bp", "meets_target"],
    ),
)
_storage_lines = _cf.report_lines(
    "{storage_count} storage sites as of {as_of}: stored {stored_grams} g, "
    "{open_leakage_events} open leakage events",
    (
        "storage_sites",
        ["storage", "site", "status", "fill_bp", "open_serious_leaks", "overdue_monitors"],
    ),
)


def register(sub: SubParsers) -> None:
    planned = capture.PLANNED_STATUSES
    _cf.register_group(
        sub,
        "ccusunit",
        "capture unit",
        "ccus_capture_unit",
        [
            "code",
            "site",
            "name",
            "technology",
            "capacity_tonnes_per_day",
            "capture_rate_bp",
            "status",
        ],
        add=(
            capture.add_unit,
            (
                _F("code"),
                _SITE_REQ,
                _F("--name", **REQ),
                _F("--technology", choices=capture.TECHNOLOGIES, **REQ),
                _F(
                    "--capacity-tonnes-per-day",
                    kw="capacity_grams_per_day",
                    conv=tonnes("capacity"),
                    **REQ,
                ),
                _F(
                    "--capture-target-percent",
                    kw="capture_target_bp",
                    conv=percent("capture_target"),
                    **REQ,
                ),
                _F("--min-load-percent", kw="min_load_bp", conv=percent("min_load"), **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _SITE_FILTER,
            _F("--status", choices=capture.UNIT_STATUSES),
            _F("--technology", choices=capture.TECHNOLOGIES),
        ),
        get_one=capture.get_unit,
        list_fn=capture.list_units,
        status=(capture.set_unit_status, capture.UNIT_STATUSES, (_ON,)),
        extra=(
            lines_report_command(
                "report",
                "capture rate against target and solvent reorder position",
                "ccus_capture_report",
                reports.capture_report,
                (_SITE_FILTER, _F("--as-of")),
                _capture_lines,
                negative="has_capture_concern",
            ),
        ),
    )
    _cf.register_group(
        sub,
        "ccussolvent",
        "solvent stock",
        "ccus_solvent_stock",
        ["code", "unit", "name", "kind", "on_hand_tonnes", "fill_bp", "below_reorder", "status"],
        add=(
            capture.add_stock,
            (
                _F("code"),
                _UNIT_REQ,
                _F("--name", **REQ),
                _F("--kind", choices=capture.SOLVENT_KINDS, **REQ),
                _F("--capacity-tonnes", kw="capacity_grams", conv=tonnes("capacity"), **REQ),
                _F("--reorder-tonnes", kw="reorder_grams", conv=tonnes("reorder"), **REQ),
                _F("--cost-usd-per-tonne", kw="cost_cents_per_tonne", conv=money("cost"), **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _UNIT_FILTER,
            _F("--status", choices=planned),
            _F("--kind", choices=capture.SOLVENT_KINDS),
        ),
        get_one=capture.get_stock,
        list_fn=capture.list_stocks,
        status=(capture.set_stock_status, planned, ()),
    )
    _cf.register_group(
        sub,
        "ccussolventmove",
        "solvent move",
        "ccus_solvent_move",
        ["code", "stock", "unit", "kind", "quantity_tonnes", "occurred_on", "status"],
        add=(
            capture.add_move,
            (
                _F("code"),
                _STOCK_REQ,
                _F("--kind", choices=capture.MOVE_KINDS, **REQ),
                _F("--quantity-tonnes", kw="quantity_grams", conv=tonnes("quantity"), **REQ),
                _F("--occurred-on", **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _STOCK_FILTER,
            _UNIT_FILTER,
            _F("--status", choices=capture.MOVE_STATUSES),
            _F("--kind", choices=capture.MOVE_KINDS),
        ),
        get_one=capture.get_move,
        list_fn=capture.list_moves,
        status=(capture.set_move_status, capture.MOVE_STATUSES, (_ON,)),
    )
    _cf.register_group(
        sub,
        "ccuscapture",
        "capture record",
        "ccus_capture_record",
        [
            "code",
            "unit",
            "period_on",
            "captured_tonnes",
            "capture_rate_bp",
            "meets_target",
            "status",
        ],
        add=(
            capture.add_record,
            (
                _F("code"),
                _UNIT_REQ,
                _F("--period-on", **REQ),
                _F("--flue-tonnes", kw="flue_grams", conv=tonnes("flue"), **REQ),
                _F("--captured-tonnes", kw="captured_grams", conv=tonnes("captured"), **REQ),
                _F("--energy-kwh", kw="energy_wh", conv=energy("energy"), **REQ),
                _F("--solvent-tonnes", kw="solvent_grams", conv=tonnes("solvent"), **REQ),
                _NOTE,
            ),
        ),
        list_filters=(_UNIT_FILTER, _F("--status", choices=capture.RECORD_STATUSES)),
        get_one=capture.get_record,
        list_fn=capture.list_records,
        status=(capture.set_record_status, capture.RECORD_STATUSES, (_ON,)),
    )
    _cf.register_group(
        sub,
        "ccusstorage",
        "storage site",
        "ccus_storage_site",
        [
            "code",
            "site",
            "name",
            "geology",
            "stored_tonnes",
            "fill_bp",
            "open_serious_leaks",
            "status",
        ],
        add=(
            storage.add_storage,
            (
                _F("code"),
                _SITE_REQ,
                _F("--name", **REQ),
                _F("--geology", choices=storage.GEOLOGIES, **REQ),
                _F("--capacity-tonnes", kw="capacity_grams", conv=tonnes("capacity"), **REQ),
                _F(
                    "--max-injection-tonnes-per-day",
                    kw="max_injection_grams_per_day",
                    conv=tonnes("max_injection"),
                    **REQ,
                ),
                _F(
                    "--max-pressure-bar",
                    kw="max_pressure_milli_bar",
                    conv=milli("max_pressure"),
                    **REQ,
                ),
                _F("--permit-expires-on", **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _SITE_FILTER,
            _F("--status", choices=storage.STORAGE_STATUSES),
            _F("--geology", choices=storage.GEOLOGIES),
        ),
        get_one=storage.get_storage,
        list_fn=storage.list_storage,
        status=(storage.set_storage_status, storage.STORAGE_STATUSES, (_ON,)),
        extra=(
            lines_report_command(
                "report",
                "stored CO2, fill, leakage and monitoring position",
                "ccus_storage_report",
                reports.storage_report,
                (_SITE_FILTER, _F("--as-of")),
                _storage_lines,
                negative="has_storage_concern",
            ),
        ),
    )
    _cf.register_group(
        sub,
        "ccuswell",
        "injection well",
        "ccus_injection_well",
        ["code", "storage", "name", "max_rate_tonnes_per_day", "injected_tonnes", "status"],
        add=(
            storage.add_well,
            (
                _F("code"),
                _STORAGE_REQ,
                _F("--name", **REQ),
                _F(
                    "--max-rate-tonnes-per-day",
                    kw="max_rate_grams_per_day",
                    conv=tonnes("max_rate"),
                    **REQ,
                ),
                _F(
                    "--max-pressure-bar",
                    kw="max_pressure_milli_bar",
                    conv=milli("max_pressure"),
                    **REQ,
                ),
                _F("--depth-m", kw="depth_milli_m", conv=milli("depth"), **REQ),
                _NOTE,
            ),
        ),
        list_filters=(_STORAGE_FILTER, _F("--status", choices=planned)),
        get_one=storage.get_well,
        list_fn=storage.list_wells,
        status=(storage.set_well_status, planned, ()),
    )
    _cf.register_group(
        sub,
        "ccusmonwell",
        "monitoring well",
        "ccus_monitoring_well",
        [
            "code",
            "storage",
            "name",
            "kind",
            "last_reading_on",
            "overdue",
            "pressure_exceedance",
            "status",
        ],
        add=(
            storage.add_monitor,
            (
                _F("code"),
                _STORAGE_REQ,
                _F("--name", **REQ),
                _F("--kind", choices=storage.MONITORING_KINDS, **REQ),
                _F("--depth-m", kw="depth_milli_m", conv=milli("depth"), **REQ),
                _F("--sampling-interval-days", type=int, **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _STORAGE_FILTER,
            _F("--status", choices=planned),
            _F("--kind", choices=storage.MONITORING_KINDS),
        ),
        get_one=storage.get_monitor,
        list_fn=storage.list_monitors,
        status=(storage.set_monitor_status, planned, ()),
    )
    _cf.register_group(
        sub,
        "ccusmonreading",
        "monitoring reading",
        "ccus_monitoring_reading",
        ["code", "well", "storage", "read_on", "pressure_bar", "exceeds_pressure_limit", "status"],
        add=(
            storage.add_reading,
            (
                _F("code"),
                _WELL_REQ,
                _F("--read-on", **REQ),
                _F("--pressure-bar", kw="pressure_milli_bar", conv=milli("pressure"), **REQ),
                _F("--co2-percent", kw="co2_bp", conv=percent("co2"), **REQ),
                _F("--temperature-c", kw="temperature_tenths_c", conv=tenths("temperature"), **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _WELL_FILTER,
            _STORAGE_FILTER,
            _F("--status", choices=storage.READING_STATUSES),
        ),
        get_one=storage.get_reading,
        list_fn=storage.list_readings,
        status=(storage.set_reading_status, storage.READING_STATUSES, (_ON,)),
    )
    cli_ccus_ops.register(sub)
