"""EV reports: charging, V2G, utilisation, depot, faults, ledger.

Counted charging energy is completed plus interrupted sessions;
active and cancelled sessions are counted separately and never enter
energy or money totals. V2G fulfilment compares delivered energy
against the committed window energy of completed dispatches. Depot
self-sufficiency counts confirmed and locked days only. Fault aging
exits 1 while a critical fault has been open beyond the allowance.
"""

from __future__ import annotations  # noqa: I001

from solvara import entity, ev_charging, ev_depot, ev_faults, ev_fleet
from solvara.errors import ValidationError
from solvara.render import Payload
from solvara.report_rows import day_in_window
from solvara.store import Store
from solvara.timeutil import day_bounds, day_window, overlap_seconds, parse_day, parse_instant
from solvara.units import format_kwh, ratio_bp

from solvara.ev_reports_records import (
    COUNTED_SESSIONS as COUNTED_SESSIONS,
    _check_refs as _check_refs,
    _report_head as _report_head,
    _session_totals as _session_totals,
    charging_summary as charging_summary,
    _dispatch_totals as _dispatch_totals,
    v2g_report as v2g_report,
)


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
    sessions_by_charger: dict[str, list[Payload]] = {}
    for row in ev_charging.list_sessions(store, site_code=site_code):
        if row["status"] in COUNTED_SESSIONS and row["ends_at"]:
            sessions_by_charger.setdefault(str(row["charger"]), []).append(row)
    faults_by_charger: dict[str, list[Payload]] = {}
    for row in ev_faults.list_faults(store, site_code=site_code):
        faults_by_charger.setdefault(str(row["charger"]), []).append(row)
    rows: list[Payload] = []
    for charger in ev_fleet.list_chargers(store, site_code=site_code):
        sessions = sessions_by_charger.get(str(charger["code"]), [])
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
        for fault in faults_by_charger.get(str(charger["code"]), []):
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
                "energy_delivered_wh": entity.total_of(in_window, "energy_delivered_wh"),
                "energy_exported_wh": entity.total_of(in_window, "energy_exported_wh"),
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
        "busy_seconds": entity.total_of(rows, "busy_seconds"),
        "downtime_seconds": entity.total_of(rows, "downtime_seconds"),
        "sessions": entity.total_of(rows, "sessions"),
        "chargers": rows,
    }


def _depot_totals(rows: list[Payload]) -> dict[str, object]:
    solar = entity.total_of(rows, "solar_self_consumed_wh")
    imported = entity.total_of(rows, "grid_import_wh")
    exported = entity.total_of(rows, "grid_export_wh")
    fleet = entity.total_of(rows, "fleet_consumption_wh")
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
    start, end = day_window(from_on, to_on)
    rows = [
        row
        for row in ev_depot.list_depot_energy(store, site_code=site_code)
        if day_in_window(str(row["period_on"]), start, end)
    ]
    counted = [row for row in rows if row["status"] in ("confirmed", "locked")]
    months = [{**row, "period": str(row["period_on"])[:7]} for row in counted]
    return {
        "site": site_code,
        "from": start,
        "to": end,
        **_depot_totals(counted),
        "draft_days": entity.count_where(rows, "status", "draft"),
        "locked_days": entity.count_where(counted, "status", "locked"),
        "sites": entity.grouped_rows(counted, "site", _depot_totals),
        "periods": entity.grouped_rows(months, "period", _depot_totals),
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
    for fault in ev_faults.list_faults(store, site_code=site_code):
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
        "critical_count": entity.count_where(rows, "severity", "critical"),
        "overdue_count": entity.count_flag(rows, "overdue"),
        "critical_old_count": entity.count_flag(rows, "critical_old"),
        "oldest_age_days": max((int(row["age_days"]) for row in rows), default=None),
        "attention": any(row["critical_old"] for row in rows),
        "faults": rows,
    }


def session_ledger(
    store: Store,
    *,
    charger_code: str | None = None,
    vehicle_code: str | None = None,
    site_code: str | None = None,
    from_on: str | None = None,
    to_on: str | None = None,
) -> Payload:
    """Chronological session ledger export with energy/money totals."""
    _check_refs(store, site_code=site_code, charger_code=charger_code, vehicle_code=vehicle_code)
    start, end = day_window(from_on, to_on)
    entries: list[Payload] = []
    for row in ev_charging.list_sessions(
        store, site_code=site_code, charger_code=charger_code, vehicle_code=vehicle_code
    ):
        if not day_in_window(str(row["starts_at"])[:10], start, end):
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
        **_report_head(site_code, charger_code, vehicle_code, start, end),
        "count": len(entries),
        **_session_totals(counted),
        "active_sessions": entity.count_where(entries, "status", "active"),
        "cancelled_sessions": entity.count_where(entries, "status", "cancelled"),
        "entries": entries,
    }
