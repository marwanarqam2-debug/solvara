"""CLI for CCUS capture, transport, storage, credits and MRV."""

from __future__ import annotations

from solvara import ccus_capture as capture
from solvara import ccus_credits as credits
from solvara import ccus_reports as reports
from solvara import ccus_storage as storage
from solvara import ccus_transport as transport
from solvara import cli_fields as _cf
from solvara.cli_common import Columns, CommandSpec, SubParsers, command_group

_E, _L, _R, _F = _cf.entity_command, _cf.list_command, _cf.read_command, _cf.field
REQ = _cf.REQ
energy, milli, money, opt = _cf.energy, _cf.milli, _cf.money, _cf.opt
or_empty, percent, tenths, tonnes = _cf.or_empty, _cf.percent, _cf.tenths, _cf.tonnes
lines_report_command = _cf.lines_report_command

_NOTE = _F("--note", conv=or_empty)
_ON = _F("--on")
_CODE_ONLY = (_F("code"),)
_SITE_REQ, _SITE_FILTER = _cf.ref_fields("site")
_UNIT_REQ, _UNIT_FILTER = _cf.ref_fields("unit")
_STOCK_REQ, _STOCK_FILTER = _cf.ref_fields("stock")
_STORAGE_REQ, _STORAGE_FILTER = _cf.ref_fields("storage")
_WELL_REQ, _WELL_FILTER = _cf.ref_fields("well")
_ROUTE_REQ, _ROUTE_FILTER = _cf.ref_fields("route")
_CREDIT_REQ, _CREDIT_FILTER = _cf.ref_fields("credit")


def _group(
    sub: SubParsers,
    name: str,
    help_text: str,
    key: str,
    columns: Columns,
    *,
    add: tuple[object, tuple[_cf.FieldSpec, ...]],
    list_filters: tuple[_cf.FieldSpec, ...],
    get_one: object,
    list_fn: object,
    status: tuple[object, tuple[str, ...], tuple[_cf.FieldSpec, ...]],
    extra: tuple[CommandSpec, ...] = (),
) -> None:
    """One register group: add/list/show/status (+ report leaves).

    Every CCUS register shares this shape; declaring it once keeps
    the fifteen groups below to their fields and columns only.
    """
    unit = (key, columns)
    add_fn, add_fields = add
    status_fn, choices, status_extra = status
    command_group(
        sub,
        name,
        help_text,
        (
            _E("add", f"register a {help_text}", *unit, add_fn, add_fields),  # type: ignore[arg-type]
            _L("list", f"list {name} records", f"{key}s", columns, list_fn, list_filters),  # type: ignore[arg-type]
            _R("show", f"show one {help_text}", *unit, get_one, _CODE_ONLY),  # type: ignore[arg-type]
            _cf.status_leaf(
                "status",
                "/".join(choices),
                key,
                status_fn,  # type: ignore[arg-type]
                choices,
                status_extra,
            ),
            *extra,
        ),
    )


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
_transport_lines = _cf.report_lines(
    "{route_count} transport routes as of {as_of}: delivered "
    "{delivered_grams} g, {in_transit_count} in transit, "
    "tariff value {tariff_value_cents} cents",
    ("routes", ["route", "kind", "storage", "loss_bp", "loss_above_target", "rejected_count"]),
)
_credit_lines = _cf.report_lines(
    "{credit_count} credit lots as of {as_of}: available {available_grams} g, "
    "surrendered {surrendered_grams} g, sold {sold_grams} g, "
    "value {value_cents} cents; {mrv_count} MRV reports",
    ("credits", ["credit", "kind", "status", "available_grams", "expires_on", "expired"]),
    ("mrv_reports", ["mrv", "storage", "period", "status", "variance_bp", "within_tolerance"]),
)


def register(sub: SubParsers) -> None:
    planned = capture.PLANNED_STATUSES
    _group(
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
    _group(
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
    _group(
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
    _group(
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
    _group(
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
    _group(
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
    _group(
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
    _group(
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
    _group(
        sub,
        "ccusroute",
        "transport route",
        "ccus_transport_route",
        [
            "code",
            "unit",
            "storage",
            "name",
            "kind",
            "delivered_tonnes",
            "loss_bp",
            "loss_above_target",
            "status",
        ],
        add=(
            transport.add_route,
            (
                _F("code"),
                _UNIT_FILTER,
                _STORAGE_REQ,
                _F("--name", **REQ),
                _F("--kind", choices=transport.ROUTE_KINDS, **REQ),
                _F(
                    "--max-consignment-tonnes",
                    kw="max_consignment_grams",
                    conv=tonnes("max_consignment"),
                    **REQ,
                ),
                _F("--length-km", kw="length_milli_km", conv=milli("length"), **REQ),
                _F(
                    "--tariff-usd-per-tonne",
                    kw="tariff_cents_per_tonne",
                    conv=money("tariff"),
                    **REQ,
                ),
                _F(
                    "--loss-target-percent", kw="loss_target_bp", conv=percent("loss_target"), **REQ
                ),
                _NOTE,
            ),
        ),
        list_filters=(
            _UNIT_FILTER,
            _STORAGE_FILTER,
            _F("--status", choices=planned),
            _F("--kind", choices=transport.ROUTE_KINDS),
        ),
        get_one=transport.get_route,
        list_fn=transport.list_routes,
        status=(transport.set_route_status, planned, ()),
        extra=(
            lines_report_command(
                "report",
                "delivered CO2, transport loss and tariff value by route",
                "ccus_transport_report",
                reports.transport_report,
                (_F("--as-of"),),
                _transport_lines,
                negative="has_transport_concern",
            ),
        ),
    )
    _group(
        sub,
        "ccusshipment",
        "CO2 shipment",
        "ccus_shipment",
        ["code", "route", "storage", "quantity_tonnes", "delivered_tonnes", "loss_bp", "status"],
        add=(
            transport.add_shipment,
            (
                _F("code"),
                _ROUTE_REQ,
                _F("--quantity-tonnes", kw="quantity_grams", conv=tonnes("quantity"), **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _ROUTE_FILTER,
            _STORAGE_FILTER,
            _F("--status", choices=transport.SHIPMENT_STATUSES),
        ),
        get_one=transport.get_shipment,
        list_fn=transport.list_shipments,
        status=(
            transport.set_shipment_status,
            transport.SHIPMENT_STATUSES,
            (
                _ON,
                _F("--delivered-tonnes", kw="delivered_grams", conv=opt(tonnes("delivered"), None)),
            ),
        ),
    )
    _group(
        sub,
        "ccusinjection",
        "injection",
        "ccus_injection",
        ["code", "well", "storage", "injected_on", "quantity_tonnes", "pressure_bar", "status"],
        add=(
            storage.add_injection,
            (
                _F("code"),
                _WELL_REQ,
                _F("--injected-on", **REQ),
                _F("--quantity-tonnes", kw="quantity_grams", conv=tonnes("quantity"), **REQ),
                _F("--pressure-bar", kw="pressure_milli_bar", conv=milli("pressure"), **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _WELL_FILTER,
            _STORAGE_FILTER,
            _F("--status", choices=storage.INJECTION_STATUSES),
        ),
        get_one=storage.get_injection,
        list_fn=storage.list_injections,
        status=(storage.set_injection_status, storage.INJECTION_STATUSES, (_ON,)),
    )
    _group(
        sub,
        "ccusleak",
        "leakage event",
        "ccus_leakage_event",
        ["code", "storage", "source", "detected_on", "estimated_tonnes", "severity", "status"],
        add=(
            storage.add_leak,
            (
                _F("code"),
                _STORAGE_REQ,
                _F("--source", choices=storage.LEAK_SOURCES, **REQ),
                _F("--detected-on", **REQ),
                _F("--estimated-tonnes", kw="estimated_grams", conv=tonnes("estimated"), **REQ),
                _F("--severity", choices=storage.LEAK_SEVERITIES, **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _STORAGE_FILTER,
            _F("--status", choices=storage.LEAK_STATUSES),
            _F("--severity", choices=storage.LEAK_SEVERITIES),
        ),
        get_one=storage.get_leak,
        list_fn=storage.list_leaks,
        status=(storage.set_leak_status, storage.LEAK_STATUSES, (_ON,)),
    )
    _group(
        sub,
        "ccuscredit",
        "carbon credit",
        "ccus_credit",
        ["code", "kind", "vintage_year", "available_tonnes", "value_cents", "expires_on", "status"],
        add=(
            credits.add_credit,
            (
                _F("code"),
                _F("--kind", choices=credits.CREDIT_KINDS, **REQ),
                _F("--vintage-year", type=int, **REQ),
                _F("--quantity-tonnes", kw="quantity_grams", conv=tonnes("quantity"), **REQ),
                _F("--price-usd-per-tonne", kw="price_cents_per_tonne", conv=money("price"), **REQ),
                _F("--issued-on", **REQ),
                _F("--expires-on", **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _F("--status", choices=credits.CREDIT_STATUSES),
            _F("--kind", choices=credits.CREDIT_KINDS),
        ),
        get_one=credits.get_credit,
        list_fn=credits.list_credits,
        status=(credits.set_credit_status, credits.CREDIT_STATUSES, ()),
        extra=(
            lines_report_command(
                "report",
                "credit balances, expiry and MRV variance position",
                "ccus_credit_report",
                reports.credit_report,
                (_F("--as-of"),),
                _credit_lines,
                negative="has_credit_concern",
            ),
        ),
    )
    _group(
        sub,
        "ccuscreditmove",
        "credit move",
        "ccus_credit_move",
        ["code", "credit", "kind", "quantity_tonnes", "occurred_on", "counterparty", "status"],
        add=(
            credits.add_credit_move,
            (
                _F("code"),
                _CREDIT_REQ,
                _F("--kind", choices=credits.CREDIT_MOVE_KINDS, **REQ),
                _F("--quantity-tonnes", kw="quantity_grams", conv=tonnes("quantity"), **REQ),
                _F("--occurred-on", **REQ),
                _F("--counterparty", conv=or_empty),
                _NOTE,
            ),
        ),
        list_filters=(
            _CREDIT_FILTER,
            _F("--status", choices=credits.CREDIT_MOVE_STATUSES),
            _F("--kind", choices=credits.CREDIT_MOVE_KINDS),
        ),
        get_one=credits.get_credit_move,
        list_fn=credits.list_credit_moves,
        status=(credits.set_credit_move_status, credits.CREDIT_MOVE_STATUSES, (_ON,)),
    )
    _group(
        sub,
        "ccusmrv",
        "MRV report",
        "ccus_mrv_report",
        [
            "code",
            "storage",
            "period",
            "reported_injected_tonnes",
            "variance_bp",
            "within_tolerance",
            "status",
        ],
        add=(
            credits.add_mrv,
            (
                _F("code"),
                _STORAGE_REQ,
                _F("--period", **REQ),
                _F(
                    "--reported-injected-tonnes",
                    kw="reported_injected_grams",
                    conv=tonnes("reported_injected"),
                    **REQ,
                ),
                _F(
                    "--reported-leaked-tonnes",
                    kw="reported_leaked_grams",
                    conv=tonnes("reported_leaked"),
                    **REQ,
                ),
                _F("--tolerance-percent", kw="tolerance_bp", conv=percent("tolerance"), **REQ),
                _F("--verifier", conv=or_empty),
                _NOTE,
            ),
        ),
        list_filters=(_STORAGE_FILTER, _F("--status", choices=credits.MRV_STATUSES)),
        get_one=credits.get_mrv,
        list_fn=credits.list_mrv,
        status=(credits.set_mrv_status, credits.MRV_STATUSES, (_ON,)),
    )
