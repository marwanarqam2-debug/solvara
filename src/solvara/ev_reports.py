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

from solvara import ev_charging, ev_depot, ev_fleet
from solvara.errors import ValidationError
from solvara.render import Payload
from solvara.sites import get_site_row
from solvara.store import Store
from solvara.timeutil import day_bounds, overlap_seconds, parse_day, parse_instant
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


def charger_utilisation(
    store: Store,
    *,
    from_on: str,
    to_on: str,
    site_code: str | None = None,
) -> Payload:
    """Busy time, fault downtime and availability per charger."""
    _check_refs(store, site_code=site_code)
    start_day = parse_day(from_on, "from")
    end_day = parse_day(to_on, "to")
    if end_day < start_day:
        raise ValidationError("to must not precede from", code="bad_period")
    window_start, _ = day_bounds(start_day)
    _, window_end = day_bounds(end_day)
    window_seconds = int((window_end - window_start).total_seconds())
    rows: list[Payload] = []
    for charger in ev_fleet.list_chargers(store, site_code=site_code):
        sessions = [
            row
            for row in ev_charging.list_sessions(store, charger_code=str(charger["code"]))
            if row["status"] in COUNTED_SESSIONS and row["ends_at"]
        ]
        busy = sum(
            overlap_seconds(
                parse_instant(str(row["starts_at"]), "starts_at"),
                parse_instant(str(row["ends_at"]), "ends_at"),
                window_start,
                window_end,
            )
            for row in sessions
        )
        in_window = [
            row
            for row in sessions
            if overlap_seconds(
                parse_instant(str(row["starts_at"]), "starts_at"),
                parse_instant(str(row["ends_at"]), "ends_at"),
                window_start,
                window_end,
            )
            > 0
        ]
        downtime_days = 0
        for fault in ev_fleet.list_faults(store, charger_code=str(charger["code"])):
            reported = parse_day(str(fault["reported_on"]), "reported_on")
            resolved = (
                parse_day(str(fault["resolved_on"]), "resolved_on")
                if fault["resolved_on"]
                else end_day
            )
            clipped_start = max(reported, start_day)
            clipped_end = min(resolved, end_day)
            if clipped_end >= clipped_start:
                downtime_days += (clipped_end - clipped_start).days + (
                    1 if fault["resolved_on"] is None or resolved > end_day else 0
                )
        downtime_seconds = min(downtime_days * 86_400, window_seconds)
        rows.append(
            {
                "charger": charger["code"],
                "site": charger["site"],
                "status": charger["status"],
                "connector_type": charger["connector_type"],
                "sessions": len(in_window),
                "busy_seconds": busy,
                "utilisation_bp": ratio_bp(busy, window_seconds),
                "energy_delivered_wh": sum(int(row["energy_delivered_wh"]) for row in in_window),
                "energy_exported_wh": sum(int(row["energy_exported_wh"]) for row in in_window),
                "downtime_seconds": downtime_seconds,
                "downtime_milli_hours": downtime_seconds * 1_000 // 3_600,
                "availability_bp": ratio_bp(window_seconds - downtime_seconds, window_seconds),
                "open_faults": charger["open_faults"],
            }
        )
    rows.sort(key=lambda row: (-int(row["utilisation_bp"] or 0), str(row["charger"])))
    return {
        "site": site_code,
        "from": start_day.isoformat(),
        "to": end_day.isoformat(),
        "window_seconds": window_seconds,
        "charger_count": len(rows),
        "busy_seconds": sum(int(row["busy_seconds"]) for row in rows),
        "downtime_seconds": sum(int(row["downtime_seconds"]) for row in rows),
        "sessions": sum(int(row["sessions"]) for row in rows),
        "chargers": rows,
    }


def _depot_totals(rows: list[Payload]) -> dict[str, object]:
    solar = sum(int(row["solar_self_consumed_wh"]) for row in rows)
    imported = sum(int(row["grid_import_wh"]) for row in rows)
    exported = sum(int(row["grid_export_wh"]) for row in rows)
    fleet = sum(int(row["fleet_consumption_wh"]) for row in rows)
    return {
        "days": len(rows),
        "solar_self_consumed_wh": solar,
        "grid_import_wh": imported,
        "grid_export_wh": exported,
        "fleet_consumption_wh": fleet,
        "fleet_consumption_kwh": format_kwh(fleet),
        "residual_wh": solar + imported - fleet,
        "net_grid_wh": imported - exported,
        "self_sufficiency_bp": ratio_bp(solar, solar + imported),
        "solar_share_of_fleet_bp": ratio_bp(solar, fleet),
    }


def depot_report(
    store: Store,
    *,
    site_code: str | None = None,
    from_on: str | None = None,
    to_on: str | None = None,
) -> Payload:
    """Self-sufficiency over confirmed/locked depot days."""
    _check_refs(store, site_code=site_code)
    start, end = _window(from_on, to_on)
    rows = [
        row
        for row in ev_depot.list_depot_energy(store, site_code=site_code)
        if _between(str(row["period_on"]), start, end)
    ]
    counted = [row for row in rows if row["status"] in ("confirmed", "locked")]
    months = [{**row, "period": str(row["period_on"])[:7]} for row in counted]
    return {
        "site": site_code,
        "from": start,
        "to": end,
        **_depot_totals(counted),
        "draft_days": sum(1 for row in rows if row["status"] == "draft"),
        "locked_days": sum(1 for row in counted if row["status"] == "locked"),
        "sites": _grouped(counted, "site", _depot_totals),
        "periods": _grouped(months, "period", _depot_totals),
    }


def fault_aging(
    store: Store,
    *,
    as_of: str,
    site_code: str | None = None,
    max_age_days: int = 30,
) -> Payload:
    """Open fault age; exit 1 while a critical fault is too old."""
    _check_refs(store, site_code=site_code)
    day = parse_day(as_of, "as_of")
    if max_age_days < 0:
        raise ValidationError("max_age_days must not be negative", code="negative_value")
    rows: list[Payload] = []
    for fault in ev_fleet.list_faults(store, site_code=site_code):
        if fault["status"] == "resolved":
            continue
        age = (day - parse_day(str(fault["reported_on"]), "reported_on")).days
        rows.append(
            {
                "fault": fault["code"],
                "charger": fault["charger"],
                "site": fault["site"],
                "severity": fault["severity"],
                "status": fault["status"],
                "reported_on": fault["reported_on"],
                "age_days": age,
                "description": fault["description"],
                "critical_old": fault["severity"] == "critical" and age > max_age_days,
                "overdue": age > max_age_days,
            }
        )
    rows.sort(key=lambda row: (-int(row["age_days"]), str(row["fault"])))
    return {
        "as_of": day.isoformat(),
        "site": site_code,
        "max_age_days": max_age_days,
        "open_count": len(rows),
        "critical_count": sum(1 for row in rows if row["severity"] == "critical"),
        "overdue_count": sum(1 for row in rows if row["overdue"]),
        "critical_old_count": sum(1 for row in rows if row["critical_old"]),
        "oldest_age_days": max((int(row["age_days"]) for row in rows), default=None),
        "attention": any(row["critical_old"] for row in rows),
        "faults": rows,
    }


def session_ledger(
    store: Store,
    *,
    site_code: str | None = None,
    charger_code: str | None = None,
    vehicle_code: str | None = None,
    from_on: str | None = None,
    to_on: str | None = None,
) -> Payload:
    """Chronological session ledger export with energy/money totals."""
    _check_refs(store, site_code=site_code, charger_code=charger_code, vehicle_code=vehicle_code)
    start, end = _window(from_on, to_on)
    entries: list[Payload] = []
    for row in ev_charging.list_sessions(
        store, site_code=site_code, charger_code=charger_code, vehicle_code=vehicle_code
    ):
        if not _between(str(row["starts_at"])[:10], start, end):
            continue
        entries.append(
            {
                "date": str(row["starts_at"])[:10],
                "code": row["code"],
                "charger": row["charger"],
                "vehicle": row["vehicle"],
                "site": row["site"],
                "starts_at": row["starts_at"],
                "ends_at": row["ends_at"],
                "energy_delivered_wh": row["energy_delivered_wh"],
                "energy_exported_wh": row["energy_exported_wh"],
                "cost_milli_cents": row["cost_milli_cents"],
                "cost_cents": row["cost_cents"],
                "tariff_reference": row["tariff_reference"],
                "soc_start_bp": row["soc_start_bp"],
                "soc_end_bp": row["soc_end_bp"],
                "status": row["status"],
            }
        )
    entries.sort(key=lambda entry: (str(entry["starts_at"]), str(entry["code"])))
    counted = [entry for entry in entries if entry["status"] in COUNTED_SESSIONS]
    return {
        "site": site_code,
        "charger": charger_code,
        "vehicle": vehicle_code,
        "from": start,
        "to": end,
        "count": len(entries),
        **_session_totals(counted),
        "active_sessions": sum(1 for e in entries if e["status"] == "active"),
        "cancelled_sessions": sum(1 for e in entries if e["status"] == "cancelled"),
        "entries": entries,
    }
