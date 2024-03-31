"""EV network reports: hubs, roaming, drivers, battery health.

Hub reporting counts completed and interrupted sessions only for
energy and money, matching the charging summary, and judges live
load against the grid connection. Roaming reporting separates
recorded (unverified) usage from verified and settled money, so
unverified partner records never inflate settlement totals. Driver
reporting exits 1 while an active driver's licence is expired or
expires inside the allowance. Battery-health reporting takes the
latest verified reading per vehicle and exits 1 below the state-of-
health threshold the operator sets.
"""

from __future__ import annotations

from typing import cast

from solvara import entity, ev_charging, ev_drivers, ev_hubs, ev_roaming, ev_vehicles
from solvara.ev_roaming_settlements import list_settlements
from solvara.render import Payload
from solvara.sites import require_site_filter
from solvara.store import Store
from solvara.timeutil import day_window, parse_day
from solvara.units import format_cents, format_kwh, half_up_div
from solvara.validate import optional_code

COUNTED_SESSIONS = ("completed", "interrupted")


def _between(day: str, start: str | None, end: str | None) -> bool:
    return (start is None or day >= start) and (end is None or day <= end)


def hub_report(
    store: Store,
    *,
    site_code: str | None = None,
    hub_code: str | None = None,
    from_on: str | None = None,
    to_on: str | None = None,
) -> Payload:
    """Per-hub chargers, connectors, counted energy, cost, live load."""
    require_site_filter(store, site_code)
    if hub_code is not None:
        ev_hubs.hub_row(store, hub_code)
    start, end = day_window(from_on, to_on)
    rows: list[Payload] = []
    for hub in ev_hubs.list_hubs(store, site_code=site_code):
        if hub_code is not None and hub["code"] != hub_code:
            continue
        sessions = [
            row
            for row in ev_charging.list_sessions(store, hub_code=str(hub["code"]))
            if _between(str(row["starts_at"])[:10], start, end)
        ]
        counted = [row for row in sessions if row["status"] in COUNTED_SESSIONS]
        delivered = entity.total_of(counted, "energy_delivered_wh")
        exported = entity.total_of(counted, "energy_exported_wh")
        cost = entity.total_of(counted, "cost_milli_cents")
        rows.append(
            {
                "hub": hub["code"],
                "site": hub["site"],
                "status": hub["status"],
                "chargers": hub["charger_count"],
                "available_chargers": hub["available_chargers"],
                "available_connectors": hub["available_connectors"],
                "faulted_connectors": hub["faulted_connectors"],
                "sessions": len(counted),
                "active_sessions": entity.count_where(sessions, "status", "active"),
                "energy_delivered_wh": delivered,
                "energy_delivered_kwh": format_kwh(delivered),
                "energy_exported_wh": exported,
                "net_energy_wh": delivered - exported,
                "cost_milli_cents": cost,
                "cost_usd": format_cents(half_up_div(cost, 1_000)),
                "grid_connection_w": hub["grid_connection_w"],
                "assigned_rating_w": hub["assigned_rating_w"],
                "live_load_w": hub["live_load_w"],
                "load_utilisation_bp": hub["load_utilisation_bp"],
                "active_load_caps": hub["active_load_caps"],
            }
        )
    rows.sort(key=lambda row: str(row["hub"]))
    return {
        "site": site_code,
        "hub": hub_code,
        "from": start,
        "to": end,
        "hub_count": len(rows),
        "sessions": entity.total_of(rows, "sessions"),
        "energy_delivered_wh": entity.total_of(rows, "energy_delivered_wh"),
        "energy_exported_wh": entity.total_of(rows, "energy_exported_wh"),
        "cost_milli_cents": entity.total_of(rows, "cost_milli_cents"),
        "faulted_connectors": entity.total_of(rows, "faulted_connectors"),
        "attention": entity.total_of(rows, "faulted_connectors") > 0,
        "hubs": rows,
    }


def _usage_totals(rows: list[Payload]) -> dict[str, object]:
    counted = [row for row in rows if row["status"] in ("verified", "settled")]
    gross = entity.total_of(counted, "amount_cents")
    commission = entity.total_of(counted, "commission_cents")
    return {
        "records": len(rows),
        "recorded": entity.count_where(rows, "status", "recorded"),
        "verified": entity.count_where(rows, "status", "verified"),
        "settled": entity.count_where(rows, "status", "settled"),
        "energy_wh": entity.total_of(counted, "energy_wh"),
        "gross_cents": gross,
        "commission_cents": commission,
        "net_cents": gross - commission,
    }


def roaming_report(
    store: Store,
    *,
    partner_code: str | None = None,
    from_on: str | None = None,
    to_on: str | None = None,
) -> Payload:
    """Roaming usage and settlement money per partner; exit 1 unverified."""
    if partner_code is not None:
        ev_roaming.partner_row(store, partner_code)
    start, end = day_window(from_on, to_on)
    usage = [
        row
        for row in ev_roaming.list_usage(store, partner_code=partner_code)
        if _between(str(row["starts_at"])[:10], start, end)
    ]
    settlements = [
        row
        for row in list_settlements(store, partner_code=partner_code)
        if _between(str(row["period_start"]), start, end)
    ]
    paid = [row for row in settlements if row["status"] == "paid"]
    outstanding = [row for row in settlements if row["status"] in ("draft", "confirmed")]
    totals = _usage_totals(usage)
    energy_wh = cast(int, totals["energy_wh"])
    net_cents = cast(int, totals["net_cents"])
    recorded = cast(int, totals["recorded"])
    return {
        "partner": partner_code,
        "from": start,
        "to": end,
        **totals,
        "energy_kwh": format_kwh(energy_wh),
        "net_usd": format_cents(net_cents),
        "settlements": len(settlements),
        "paid_cents": entity.total_of(paid, "net_cents"),
        "outstanding_cents": entity.total_of(outstanding, "net_cents"),
        "attention": recorded > 0,
        "partners": entity.grouped_rows(usage, "partner", _usage_totals),
        "settlement_rows": settlements,
    }


def driver_report(
    store: Store,
    *,
    fleet_name: str | None = None,
    as_of: str,
    within_days: int = 30,
) -> Payload:
    """Driver licence expiry, live assignments and cards; exit 1 at risk."""
    day = parse_day(as_of, "as_of")
    if within_days < 0:
        from solvara.errors import ValidationError

        raise ValidationError("within_days must not be negative", code="negative_value")
    rows: list[Payload] = []
    for driver in ev_drivers.list_drivers(store, fleet_name=fleet_name):
        expires = parse_day(str(driver["licence_expires_on"]), "licence_expires_on")
        days_left = (expires - day).days
        rows.append(
            {
                "driver": driver["code"],
                "name": driver["name"],
                "fleet": driver["fleet_name"],
                "status": driver["status"],
                "licence_expires_on": driver["licence_expires_on"],
                "licence_days_left": days_left,
                "licence_expired": days_left < 0,
                "expiring_soon": 0 <= days_left <= within_days,
                "live_assignments": driver["live_assignments"],
                "active_cards": driver["active_cards"],
            }
        )
    rows.sort(key=lambda row: (int(row["licence_days_left"]), str(row["driver"])))
    at_risk = [
        row
        for row in rows
        if row["status"] == "active" and (row["licence_expired"] or row["expiring_soon"])
    ]
    return {
        "fleet": fleet_name,
        "as_of": day.isoformat(),
        "within_days": within_days,
        "driver_count": len(rows),
        "active_count": entity.count_where(rows, "status", "active"),
        "expired_count": entity.count_flag(rows, "licence_expired"),
        "expiring_soon_count": entity.count_flag(rows, "expiring_soon"),
        "live_assignments": entity.total_of(rows, "live_assignments"),
        "attention": bool(at_risk),
        "drivers": rows,
    }


def battery_health_report(
    store: Store,
    *,
    fleet_name: str | None = None,
    vehicle_code: str | None = None,
    min_soh_bp: int = 8_000,
) -> Payload:
    """Latest verified state of health per vehicle; exit 1 below floor."""
    from solvara.units import require_bp

    require_bp(min_soh_bp, "min_soh")
    if vehicle_code is not None:
        ev_vehicles.vehicle_row(store, vehicle_code)
    optional_code(fleet_name, "fleet_name")
    rows: list[Payload] = []
    for vehicle in ev_vehicles.list_vehicles(store, fleet_name=fleet_name):
        if vehicle_code is not None and vehicle["code"] != vehicle_code:
            continue
        readings = [
            row
            for row in ev_vehicles.list_health(
                store, vehicle_code=str(vehicle["code"]), status="verified"
            )
        ]
        latest = readings[-1] if readings else None
        soh = int(latest["soh_bp"]) if latest and latest["soh_bp"] is not None else None
        rows.append(
            {
                "vehicle": vehicle["code"],
                "fleet": vehicle["fleet_name"],
                "status": vehicle["status"],
                "nameplate_wh": vehicle["battery_capacity_wh"],
                "measured_on": latest["measured_on"] if latest else None,
                "capacity_wh": latest["capacity_wh"] if latest else None,
                "soh_bp": soh,
                "cycle_count": latest["cycle_count"] if latest else None,
                "below_floor": soh is not None and soh < min_soh_bp,
                "unmeasured": latest is None,
                "degradation_bp": (10_000 - soh) if soh is not None else None,
            }
        )
    rows.sort(key=lambda row: (row["soh_bp"] is None, row["soh_bp"] or 0, str(row["vehicle"])))
    measured = [row for row in rows if row["soh_bp"] is not None]
    return {
        "fleet": fleet_name,
        "vehicle": vehicle_code,
        "min_soh_bp": min_soh_bp,
        "vehicle_count": len(rows),
        "measured_count": len(measured),
        "below_floor_count": entity.count_flag(rows, "below_floor"),
        "unmeasured_count": entity.count_flag(rows, "unmeasured"),
        "mean_soh_bp": (
            half_up_div(entity.total_of(measured, "soh_bp"), len(measured)) if measured else None
        ),
        "attention": entity.count_flag(rows, "below_floor") > 0,
        "vehicles": rows,
    }
