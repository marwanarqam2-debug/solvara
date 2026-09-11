"""EV reports: charging, V2G, utilisation, depot, faults, ledger.

Split from ``ev_reports`` at the head seam: register constants, spec and read helpers
live here; mutations stay in ``ev_reports``, which
import surface.
"""

from __future__ import annotations

from solvara import entity, ev_charging, ev_fleet, ev_v2g
from solvara.render import Payload
from solvara.report_rows import day_in_window
from solvara.sites import check_site_filter, require_site_filter
from solvara.store import Store
from solvara.timeutil import day_window
from solvara.units import format_cents, format_kwh, half_up_div, mean_int, ratio_bp

COUNTED_SESSIONS = ("completed", "interrupted")


def _check_refs(
    store: Store,
    *,
    site_code: str | None = None,
    charger_code: str | None = None,
    vehicle_code: str | None = None,
) -> None:
    require_site_filter(store, site_code)
    check_site_filter(store, site_code)
    if charger_code is not None:
        ev_fleet.charger_row(store, charger_code)
    if vehicle_code is not None:
        ev_fleet.vehicle_row(store, vehicle_code)


def _report_head(
    site_code: str | None,
    charger_code: str | None,
    vehicle_code: str | None,
    start: str | None,
    end: str | None,
) -> dict[str, object]:
    return {
        "site": site_code,
        "charger": charger_code,
        "vehicle": vehicle_code,
        "from": start,
        "to": end,
    }


def _session_totals(rows: list[Payload]) -> dict[str, object]:
    delivered = entity.total_of(rows, "energy_delivered_wh")
    exported = entity.total_of(rows, "energy_exported_wh")
    cost = entity.total_of(rows, "cost_milli_cents")
    return {
        "sessions": len(rows),
        "energy_delivered_wh": delivered,
        "energy_delivered_kwh": format_kwh(delivered),
        "energy_exported_wh": exported,
        "net_energy_wh": delivered - exported,
        "cost_milli_cents": cost,
        "cost_cents": half_up_div(cost, 1_000),
        "cost_usd": format_cents(half_up_div(cost, 1_000)),
    }


def charging_summary(
    store: Store,
    *,
    site_code: str | None = None,
    charger_code: str | None = None,
    vehicle_code: str | None = None,
    from_on: str | None = None,
    to_on: str | None = None,
) -> Payload:
    """Sessions, energy and cost overall, per vehicle/charger/month."""
    _check_refs(store, site_code=site_code, charger_code=charger_code, vehicle_code=vehicle_code)
    start, end = day_window(from_on, to_on)
    rows = [
        row
        for row in ev_charging.list_sessions(
            store, site_code=site_code, charger_code=charger_code, vehicle_code=vehicle_code
        )
        if day_in_window(str(row["starts_at"])[:10], start, end)
    ]
    counted = [row for row in rows if row["status"] in COUNTED_SESSIONS]
    gross = sum(
        ev_charging.energy_value_milli_cents(
            int(row["energy_delivered_wh"]), int(row["price_micro_cents_per_kwh"])
        )
        for row in counted
    )
    credit = sum(
        ev_charging.energy_value_milli_cents(
            int(row["energy_exported_wh"]),
            int(row["export_price_micro_cents_per_kwh"]),
        )
        for row in counted
    )
    gains = [int(row["soc_gain_bp"]) for row in counted if row["soc_gain_bp"] is not None]
    months = [{**row, "period": str(row["starts_at"])[:7]} for row in counted]
    return {
        **_report_head(site_code, charger_code, vehicle_code, start, end),
        **_session_totals(counted),
        "active_sessions": entity.count_where(rows, "status", "active"),
        "cancelled_sessions": entity.count_where(rows, "status", "cancelled"),
        "completed_sessions": entity.count_where(counted, "status", "completed"),
        "interrupted_sessions": entity.count_where(counted, "status", "interrupted"),
        "gross_cost_milli_cents": gross,
        "export_credit_milli_cents": credit,
        "mean_delivered_wh": (
            half_up_div(entity.total_of(counted, "energy_delivered_wh"), len(counted))
            if counted
            else None
        ),
        "mean_soc_gain_bp": mean_int(gains),
        "vehicles": entity.grouped_rows(counted, "vehicle", _session_totals),
        "chargers": entity.grouped_rows(counted, "charger", _session_totals),
        "periods": entity.grouped_rows(months, "period", _session_totals),
    }


def _dispatch_totals(rows: list[Payload]) -> dict[str, object]:
    committed = entity.total_of(rows, "committed_wh")
    delivered = entity.total_of(rows, "delivered_wh")
    revenue = entity.total_of(rows, "revenue_milli_cents")
    return {
        "dispatches": len(rows),
        "committed_wh": committed,
        "delivered_wh": delivered,
        "delivered_kwh": format_kwh(delivered),
        "shortfall_wh": committed - delivered,
        "fulfilment_bp": ratio_bp(delivered, committed),
        "revenue_milli_cents": revenue,
        "revenue_cents": half_up_div(revenue, 1_000),
        "revenue_usd": format_cents(half_up_div(revenue, 1_000)),
    }


def v2g_report(
    store: Store,
    *,
    vehicle_code: str | None = None,
    charger_code: str | None = None,
    site_code: str | None = None,
    from_on: str | None = None,
    to_on: str | None = None,
) -> Payload:
    """Committed vs delivered V2G energy and revenue; exit 1 on failure."""
    _check_refs(store, site_code=site_code, charger_code=charger_code, vehicle_code=vehicle_code)
    start, end = day_window(from_on, to_on)
    rows = [
        row
        for row in ev_v2g.list_dispatches(
            store, site_code=site_code, charger_code=charger_code, vehicle_code=vehicle_code
        )
        if day_in_window(str(row["starts_at"])[:10], start, end)
    ]
    completed = [row for row in rows if row["status"] == "completed"]
    by_status = {
        f"{status}_dispatches": sum(1 for row in rows if row["status"] == status)
        for status in ev_v2g.DISPATCH_STATUSES
    }
    return {
        **_report_head(site_code, charger_code, vehicle_code, start, end),
        **_dispatch_totals(completed),
        **by_status,
        "committed_live_wh": sum(
            int(row["committed_wh"]) for row in rows if row["status"] in ("scheduled", "dispatched")
        ),
        "attention": by_status["failed_dispatches"] > 0,
        "vehicles": entity.grouped_rows(completed, "vehicle", _dispatch_totals),
        "chargers": entity.grouped_rows(completed, "charger", _dispatch_totals),
    }
