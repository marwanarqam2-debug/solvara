"""EV reports: charging, V2G, utilisation, depot, faults, ledger.

Counted charging energy is completed plus interrupted sessions;
active and cancelled sessions are counted separately and never enter
energy or money totals. V2G fulfilment compares delivered energy
against the committed window energy of completed dispatches. Depot
self-sufficiency counts confirmed and locked days only. Fault aging
exits 1 while a critical fault has been open beyond the allowance.
"""

from __future__ import annotations

from collections.abc import Callable

from solvara import ev_charging, ev_fleet
from solvara.errors import ValidationError
from solvara.render import Payload
from solvara.sites import get_site_row
from solvara.store import Store
from solvara.timeutil import parse_day
from solvara.units import format_cents, format_kwh, half_up_div, mean_int, ratio_bp

COUNTED_SESSIONS = ("completed", "interrupted")


def _window(from_on: str | None, to_on: str | None) -> tuple[str | None, str | None]:
    start = parse_day(from_on, "from").isoformat() if from_on else None
    end = parse_day(to_on, "to").isoformat() if to_on else None
    if start and end and end < start:
        raise ValidationError("to must not precede from", code="bad_period")
    return start, end


def _between(day: str, start: str | None, end: str | None) -> bool:
    return (start is None or day >= start) and (end is None or day <= end)


def _check_refs(
    store: Store,
    *,
    site_code: str | None = None,
    charger_code: str | None = None,
    vehicle_code: str | None = None,
) -> None:
    if site_code is not None:
        get_site_row(store, site_code)
    if charger_code is not None:
        ev_fleet.charger_row(store, charger_code)
    if vehicle_code is not None:
        ev_fleet.vehicle_row(store, vehicle_code)


def _grouped(
    rows: list[Payload],
    key: str,
    totals: Callable[[list[Payload]], dict[str, object]],
) -> list[Payload]:
    buckets: dict[str, list[Payload]] = {}
    for row in rows:
        buckets.setdefault(str(row[key]), []).append(row)
    return [{key: name, **totals(buckets[name])} for name in sorted(buckets)]


def _session_totals(rows: list[Payload]) -> dict[str, object]:
    delivered = sum(int(row["energy_delivered_wh"]) for row in rows)
    exported = sum(int(row["energy_exported_wh"]) for row in rows)
    cost = sum(int(row["cost_milli_cents"]) for row in rows)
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
    start, end = _window(from_on, to_on)
    rows = [
        row
        for row in ev_charging.list_sessions(
            store, site_code=site_code, charger_code=charger_code, vehicle_code=vehicle_code
        )
        if _between(str(row["starts_at"])[:10], start, end)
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
        "site": site_code,
        "charger": charger_code,
        "vehicle": vehicle_code,
        "from": start,
        "to": end,
        **_session_totals(counted),
        "active_sessions": sum(1 for row in rows if row["status"] == "active"),
        "cancelled_sessions": sum(1 for row in rows if row["status"] == "cancelled"),
        "completed_sessions": sum(1 for row in counted if row["status"] == "completed"),
        "interrupted_sessions": sum(1 for row in counted if row["status"] == "interrupted"),
        "gross_cost_milli_cents": gross,
        "export_credit_milli_cents": credit,
        "mean_delivered_wh": (
            half_up_div(sum(int(r["energy_delivered_wh"]) for r in counted), len(counted))
            if counted
            else None
        ),
        "mean_soc_gain_bp": mean_int(gains),
        "vehicles": _grouped(counted, "vehicle", _session_totals),
        "chargers": _grouped(counted, "charger", _session_totals),
        "periods": _grouped(months, "period", _session_totals),
    }


def _dispatch_totals(rows: list[Payload]) -> dict[str, object]:
    committed = sum(int(row["committed_wh"]) for row in rows)
    delivered = sum(int(row["delivered_wh"]) for row in rows)
    revenue = sum(int(row["revenue_milli_cents"]) for row in rows)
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
    site_code: str | None = None,
    charger_code: str | None = None,
    vehicle_code: str | None = None,
    from_on: str | None = None,
    to_on: str | None = None,
) -> Payload:
    """Committed vs delivered V2G energy and revenue; exit 1 on failure."""
    _check_refs(store, site_code=site_code, charger_code=charger_code, vehicle_code=vehicle_code)
    start, end = _window(from_on, to_on)
    rows = [
        row
        for row in ev_charging.list_dispatches(
            store, site_code=site_code, charger_code=charger_code, vehicle_code=vehicle_code
        )
        if _between(str(row["starts_at"])[:10], start, end)
    ]
    completed = [row for row in rows if row["status"] == "completed"]
    by_status = {
        f"{status}_dispatches": sum(1 for row in rows if row["status"] == status)
        for status in ev_charging.DISPATCH_STATUSES
    }
    return {
        "site": site_code,
        "charger": charger_code,
        "vehicle": vehicle_code,
        "from": start,
        "to": end,
        **_dispatch_totals(completed),
        **by_status,
        "committed_live_wh": sum(
            int(row["committed_wh"]) for row in rows if row["status"] in ("scheduled", "dispatched")
        ),
        "attention": by_status["failed_dispatches"] > 0,
        "vehicles": _grouped(completed, "vehicle", _dispatch_totals),
        "chargers": _grouped(completed, "charger", _dispatch_totals),
    }
