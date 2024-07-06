"""CLI for CCUS transport, injections, leakage, credits and MRV.

Split from cli_ccus at the transport seam; cli_ccus.register
calls register() here after the capture/storage groups, so the
command surface is unchanged.
"""

from __future__ import annotations

from solvara import ccus_capture as capture
from solvara import ccus_credits as credits
from solvara import ccus_injections as injections
from solvara import ccus_reports as reports
from solvara import ccus_transport as transport
from solvara import cli_fields as _cf
from solvara.cli_common import SubParsers

_F = _cf.field
REQ = _cf.REQ
milli, money, opt = _cf.milli, _cf.money, _cf.opt
or_empty, percent, tonnes = _cf.or_empty, _cf.percent, _cf.tonnes
lines_report_command = _cf.lines_report_command

_NOTE = _F("--note", conv=or_empty)
_ON = _F("--on")
_UNIT_REQ, _UNIT_FILTER = _cf.ref_fields("unit")
_STORAGE_REQ, _STORAGE_FILTER = _cf.ref_fields("storage")
_WELL_REQ, _WELL_FILTER = _cf.ref_fields("well")
_ROUTE_REQ, _ROUTE_FILTER = _cf.ref_fields("route")
_CREDIT_REQ, _CREDIT_FILTER = _cf.ref_fields("credit")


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
    _cf.register_group(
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
    _cf.register_group(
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
    _cf.register_group(
        sub,
        "ccusinjection",
        "injection",
        "ccus_injection",
        ["code", "well", "storage", "injected_on", "quantity_tonnes", "pressure_bar", "status"],
        add=(
            injections.add_injection,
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
            _F("--status", choices=injections.INJECTION_STATUSES),
        ),
        get_one=injections.get_injection,
        list_fn=injections.list_injections,
        status=(injections.set_injection_status, injections.INJECTION_STATUSES, (_ON,)),
    )
    _cf.register_group(
        sub,
        "ccusleak",
        "leakage event",
        "ccus_leakage_event",
        ["code", "storage", "source", "detected_on", "estimated_tonnes", "severity", "status"],
        add=(
            injections.add_leak,
            (
                _F("code"),
                _STORAGE_REQ,
                _F("--source", choices=injections.LEAK_SOURCES, **REQ),
                _F("--detected-on", **REQ),
                _F("--estimated-tonnes", kw="estimated_grams", conv=tonnes("estimated"), **REQ),
                _F("--severity", choices=injections.LEAK_SEVERITIES, **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _STORAGE_FILTER,
            _F("--status", choices=injections.LEAK_STATUSES),
            _F("--severity", choices=injections.LEAK_SEVERITIES),
        ),
        get_one=injections.get_leak,
        list_fn=injections.list_leaks,
        status=(injections.set_leak_status, injections.LEAK_STATUSES, (_ON,)),
    )
    _cf.register_group(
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
    _cf.register_group(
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
    _cf.register_group(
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
