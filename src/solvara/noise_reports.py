"""Noise and shadow-flicker compliance reporting.

Reports derive everything from the registers: exceedance margins
from the snapshotted limits on readings, flicker minutes from
calendar events and approved curtailments, SLA breaches from the
deadlines stored at complaint intake. Nothing is re-entered, so a
report cannot disagree with the register it summarises.

Each report carries a boolean bad-news flag the CLI turns into exit
status 1: open exceedances, over-budget flicker, overdue complaints.
"""

from __future__ import annotations  # noqa: I001

from solvara import complaints, entity, flicker, noise_readings
from solvara.render import Payload
from solvara.report_rows import day_in_window
from solvara.sites import check_site_filter
from solvara.store import Store
from solvara.timeutil import day_window, parse_day
from solvara.units import format_tenths
from solvara.validate import require_choice

from solvara.noise_reports_records import (
    _OPEN_EXCEEDANCE as _OPEN_EXCEEDANCE,
    _check_receptor as _check_receptor,
    compliance_report as compliance_report,
    _summary_row as _summary_row,
    noise_summary as noise_summary,
)


def exceedance_register(
    store: Store,
    *,
    site_code: str | None = None,
    receptor_code: str | None = None,
    exceedance_status: str | None = None,
    from_on: str | None = None,
    to_on: str | None = None,
) -> Payload:
    """Chronological register of validated exceedance readings."""
    check_site_filter(store, site_code)
    _check_receptor(store, receptor_code)
    if exceedance_status is not None:
        exceedance_status = require_choice(
            exceedance_status, noise_readings.EXCEEDANCE_STATUSES, "exceedance_status"
        )
    start, end = day_window(from_on, to_on)
    entries = [
        {
            "date": str(r["measured_at"])[:10],
            "code": r["code"],
            "receptor": r["receptor"],
            "site": r["site"],
            "period": r["period"],
            "basis": r["basis"],
            "assessed_dba": r["assessed_dba"],
            "limit_dba": r["limit_dba"],
            "margin_tenths": r["margin_tenths"],
            "margin_dba": r["margin_dba"],
            "exceedance_status": r["exceedance_status"],
            "exceedance_by": r["exceedance_by"],
            "exceedance_on": r["exceedance_on"],
        }
        for r in noise_readings.list_readings(store, site_code=site_code)
        if r["status"] == "validated"
        and r["is_exceedance"]
        and (receptor_code is None or r["receptor"] == receptor_code)
        and (exceedance_status is None or r["exceedance_status"] == exceedance_status)
        and day_in_window(str(r["measured_at"])[:10], start, end)
    ]
    by_status = {
        status: sum(1 for e in entries if e["exceedance_status"] == status)
        for status in noise_readings.EXCEEDANCE_STATUSES
        if status != "compliant"
    }
    margins = [int(e["margin_tenths"]) for e in entries]
    return {
        "site": site_code,
        "receptor": receptor_code,
        "exceedance_status": exceedance_status,
        "from": start,
        "to": end,
        "count": len(entries),
        "by_status": by_status,
        "open_count": sum(by_status[s] for s in _OPEN_EXCEEDANCE),
        "open_found": any(e["exceedance_status"] in _OPEN_EXCEEDANCE for e in entries),
        "worst_margin_tenths": max(margins, default=None),
        "worst_margin_dba": format_tenths(max(margins)) if margins else None,
        "entries": entries,
    }


def flicker_budget(
    store: Store,
    *,
    site_code: str | None = None,
    receptor_code: str | None = None,
    year: int | None = None,
    status: str | None = None,
) -> Payload:
    """Budget consumption per flicker calendar, worst utilisation first."""
    check_site_filter(store, site_code)
    _check_receptor(store, receptor_code)
    if status is not None:
        status = require_choice(status, flicker.CALENDAR_STATUSES, "status")
    calendars = [
        c
        for c in flicker.list_calendars(store, site_code=site_code, status=status)
        if (receptor_code is None or c["receptor"] == receptor_code)
        and (year is None or int(c["year"]) == year)
    ]
    rows = [
        {
            "calendar": c["code"],
            "receptor": c["receptor"],
            "site": c["site"],
            "year": c["year"],
            "status": c["status"],
            "annual_budget_minutes": c["annual_budget_minutes"],
            "daily_cap_minutes": c["daily_cap_minutes"],
            "effective_minutes": c["effective_minutes"],
            "occurred_minutes": c["occurred_minutes"],
            "forecast_minutes": c["forecast_minutes"],
            "curtailed_minutes": c["curtailed_minutes"],
            "remaining_minutes": c["remaining_minutes"],
            "utilisation_bp": c["utilisation_bp"],
            "over_budget": c["over_budget"],
            "max_day_minutes": c["max_day_minutes"],
            "daily_breach_count": c["daily_breach_count"],
        }
        for c in calendars
    ]
    rows.sort(key=lambda r: (-(int(r["utilisation_bp"] or 0)), str(r["calendar"])))
    over = [r for r in rows if r["over_budget"] or r["daily_breach_count"]]
    return {
        "site": site_code,
        "receptor": receptor_code,
        "year": year,
        "status": status,
        "calendar_count": len(rows),
        "over_budget_count": len(over),
        "over_budget_found": bool(over),
        "effective_minutes": entity.total_of(rows, "effective_minutes"),
        "budget_minutes": entity.total_of(rows, "annual_budget_minutes"),
        "curtailed_minutes": entity.total_of(rows, "curtailed_minutes"),
        "calendars": rows,
    }


def complaint_sla(
    store: Store,
    *,
    as_of: str,
    site_code: str | None = None,
    receptor_code: str | None = None,
) -> Payload:
    """Open complaints against their SLA deadlines as of a date."""
    check_site_filter(store, site_code)
    _check_receptor(store, receptor_code)
    as_of_day = parse_day(as_of, "as_of")
    all_rows = [
        c
        for c in complaints.list_complaints(store, site_code=site_code)
        if receptor_code is None or c["receptor"] == receptor_code
    ]
    rows: list[Payload] = []
    for complaint in all_rows:
        if not complaint["is_open"]:
            continue
        received = parse_day(str(complaint["received_on"]))
        age_days = (as_of_day - received).days
        ack_overdue = (
            complaint["acknowledged_on"] is None
            and str(complaint["ack_due_on"]) < as_of_day.isoformat()
        )
        resolve_overdue = str(complaint["resolve_due_on"]) < as_of_day.isoformat()
        rows.append(
            {
                "complaint": complaint["code"],
                "receptor": complaint["receptor"],
                "site": complaint["site"],
                "category": complaint["category"],
                "severity": complaint["severity"],
                "status": complaint["status"],
                "received_on": complaint["received_on"],
                "age_days": age_days,
                "ack_due_on": complaint["ack_due_on"],
                "resolve_due_on": complaint["resolve_due_on"],
                "ack_overdue": ack_overdue,
                "resolve_overdue": resolve_overdue,
                "days_overdue": max(
                    (as_of_day - parse_day(str(complaint["resolve_due_on"]))).days, 0
                ),
            }
        )
    rows.sort(key=lambda r: (-int(r["days_overdue"]), str(r["complaint"])))
    overdue = [r for r in rows if r["ack_overdue"] or r["resolve_overdue"]]
    resolved = [c for c in all_rows if c["status"] in ("resolved", "closed")]
    return {
        "site": site_code,
        "receptor": receptor_code,
        "as_of": as_of_day.isoformat(),
        "open_count": len(rows),
        "overdue_count": len(overdue),
        "overdue_found": bool(overdue),
        "ack_overdue_count": entity.count_flag(rows, "ack_overdue"),
        "resolve_overdue_count": entity.count_flag(rows, "resolve_overdue"),
        "resolved_count": len(resolved),
        "resolved_late_count": entity.count_flag(resolved, "resolved_late"),
        "rejected_count": entity.count_where(all_rows, "status", "rejected"),
        "complaints": rows,
    }
