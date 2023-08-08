"""Noise and shadow-flicker compliance reporting.

Reports derive everything from the registers: exceedance margins
from the snapshotted limits on readings, flicker minutes from
calendar events and approved curtailments, SLA breaches from the
deadlines stored at complaint intake. Nothing is re-entered, so a
report cannot disagree with the register it summarises.

Each report carries a boolean bad-news flag the CLI turns into exit
status 1: open exceedances, over-budget flicker, overdue complaints.
"""

from __future__ import annotations

from solvara import complaints, entity, flicker, mitigations, noise, noise_readings
from solvara.render import Payload
from solvara.sites import check_site_filter
from solvara.store import Store
from solvara.timeutil import day_window, now_utc, parse_day
from solvara.units import format_tenths, mean_int, ratio_bp
from solvara.validate import require_choice

_OPEN_EXCEEDANCE = ("open", "acknowledged", "mitigated")


def _check_receptor(store: Store, receptor_code: str | None) -> None:
    if receptor_code is not None:
        noise.receptor_row(store, receptor_code)


def _in_window(day: str, start: str | None, end: str | None) -> bool:
    return (start is None or day >= start) and (end is None or day <= end)


def compliance_report(
    store: Store,
    *,
    site_code: str | None = None,
    receptor_code: str | None = None,
    as_of: str | None = None,
    year: int | None = None,
) -> Payload:
    """Per-receptor compliance: exceedances, flicker, complaints.

    A receptor is non-compliant while it has an open exceedance, an
    active flicker calendar over budget or breaching its daily cap,
    an open complaint past its resolve deadline, or an overdue open
    mitigation. ``year`` narrows the flicker calendars considered.
    """
    check_site_filter(store, site_code)
    _check_receptor(store, receptor_code)
    as_of_day = parse_day(as_of, "as_of").isoformat() if as_of else now_utc().date().isoformat()
    receptors = noise.list_receptors(store, site_code=site_code)
    if receptor_code is not None:
        receptors = [r for r in receptors if r["code"] == receptor_code]
    readings = noise_readings.list_readings(store, site_code=site_code)
    calendars = flicker.list_calendars(store, site_code=site_code, status="active")
    complaint_rows = complaints.list_complaints(store, site_code=site_code)
    mitigation_rows = mitigations.list_mitigations(store, site_code=site_code)
    rows: list[Payload] = []
    for receptor in receptors:
        code = str(receptor["code"])
        own_readings = [r for r in readings if r["receptor"] == code and r["status"] == "validated"]
        open_exceedances = [r for r in own_readings if r["exceedance_status"] in _OPEN_EXCEEDANCE]
        own_calendars = [
            c
            for c in calendars
            if c["receptor"] == code and (year is None or int(c["year"]) == year)
        ]
        over_budget = [c for c in own_calendars if c["over_budget"] or c["daily_breach_count"]]
        own_complaints = [c for c in complaint_rows if c["receptor"] == code and c["is_open"]]
        overdue_complaints = [c for c in own_complaints if str(c["resolve_due_on"]) < as_of_day]
        own_mitigations = [m for m in mitigation_rows if m["receptor"] == code and m["is_open"]]
        overdue_mitigations = [m for m in own_mitigations if str(m["due_on"]) < as_of_day]
        margins = [int(r["margin_tenths"]) for r in own_readings]
        noncompliant = bool(
            open_exceedances or over_budget or overdue_complaints or overdue_mitigations
        )
        rows.append(
            {
                "receptor": code,
                "site": receptor["site"],
                "turbine": receptor["turbine"],
                "kind": receptor["kind"],
                "distance_m": receptor["distance_m"],
                "distance_band": receptor["distance_band"],
                "status": receptor["status"],
                "validated_readings": len(own_readings),
                "exceedance_count": sum(1 for r in own_readings if r["is_exceedance"]),
                "open_exceedances": len(open_exceedances),
                "worst_margin_tenths": max(margins, default=None),
                "worst_margin_dba": format_tenths(max(margins)) if margins else None,
                "active_calendars": len(own_calendars),
                "flicker_effective_minutes": sum(
                    int(c["effective_minutes"]) for c in own_calendars
                ),
                "flicker_budget_minutes": sum(
                    int(c["annual_budget_minutes"]) for c in own_calendars
                ),
                "over_budget_calendars": len(over_budget),
                "open_complaints": len(own_complaints),
                "overdue_complaints": len(overdue_complaints),
                "open_mitigations": len(own_mitigations),
                "overdue_mitigations": len(overdue_mitigations),
                "compliant": not noncompliant,
            }
        )
    noncompliant_rows = [r for r in rows if not r["compliant"]]
    return {
        "site": site_code,
        "receptor": receptor_code,
        "as_of": as_of_day,
        "year": year,
        "receptor_count": len(rows),
        "noncompliant_count": len(noncompliant_rows),
        "noncompliant_found": bool(noncompliant_rows),
        "open_exceedances": sum(int(r["open_exceedances"]) for r in rows),
        "overdue_complaints": sum(int(r["overdue_complaints"]) for r in rows),
        "receptors": rows,
    }


def _summary_row(name: str, readings: list[Payload]) -> Payload:
    validated = [r for r in readings if r["status"] == "validated"]
    exceedances = [r for r in validated if r["is_exceedance"]]
    margins = [int(r["margin_tenths"]) for r in validated]
    biases = [int(r["model_bias_tenths"]) for r in validated if r["model_bias_tenths"] is not None]
    mean_bias = mean_int(biases)
    return {
        "group": name,
        "reading_count": len(readings),
        "validated_count": len(validated),
        "recorded_count": sum(1 for r in readings if r["status"] == "recorded"),
        "invalidated_count": sum(1 for r in readings if r["status"] == "invalidated"),
        "measured_count": sum(1 for r in validated if r["basis"] == "measured"),
        "modelled_count": sum(1 for r in validated if r["basis"] == "modelled"),
        "exceedance_count": len(exceedances),
        "exceedance_rate_bp": ratio_bp(len(exceedances), len(validated)),
        "open_exceedances": sum(1 for r in validated if r["exceedance_status"] in _OPEN_EXCEEDANCE),
        "worst_margin_tenths": max(margins, default=None),
        "worst_margin_dba": format_tenths(max(margins)) if margins else None,
        "mean_margin_tenths": mean_int(margins),
        "model_bias_count": len(biases),
        "mean_model_bias_tenths": mean_bias,
        "mean_model_bias_dba": format_tenths(mean_bias) if mean_bias is not None else None,
    }


def noise_summary(
    store: Store,
    *,
    site_code: str | None = None,
    receptor_code: str | None = None,
    period: str | None = None,
    from_on: str | None = None,
    to_on: str | None = None,
) -> Payload:
    """Measured-vs-modelled summary overall, per period and per site.

    Only validated readings count toward exceedance rates and model
    bias; recorded and invalidated readings are counted separately
    so unvalidated data cannot dilute a breach.
    """
    check_site_filter(store, site_code)
    _check_receptor(store, receptor_code)
    if period is not None:
        period = require_choice(period, noise.PERIODS, "period")
    start, end = day_window(from_on, to_on)
    readings = [
        r
        for r in noise_readings.list_readings(store, site_code=site_code, period=period)
        if (receptor_code is None or r["receptor"] == receptor_code)
        and _in_window(str(r["measured_at"])[:10], start, end)
    ]
    overall = _summary_row(site_code or "all", readings)
    by_period = [
        _summary_row(name, [r for r in readings if r["period"] == name])
        for name in noise.PERIODS
        if period is None or name == period
    ]
    by_site = entity.grouped_rows(readings, "site", lambda rows: _summary_row("", rows))
    for row in by_site:
        row["group"] = row.pop("site")
    return {
        "site": site_code,
        "receptor": receptor_code,
        "period": period,
        "from": start,
        "to": end,
        **{k: v for k, v in overall.items() if k != "group"},
        "exceedance_found": overall["open_exceedances"] > 0,
        "by_period": by_period,
        "by_site": by_site,
    }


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
        and _in_window(str(r["measured_at"])[:10], start, end)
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
        "effective_minutes": sum(int(r["effective_minutes"]) for r in rows),
        "budget_minutes": sum(int(r["annual_budget_minutes"]) for r in rows),
        "curtailed_minutes": sum(int(r["curtailed_minutes"]) for r in rows),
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
        "ack_overdue_count": sum(1 for r in rows if r["ack_overdue"]),
        "resolve_overdue_count": sum(1 for r in rows if r["resolve_overdue"]),
        "resolved_count": len(resolved),
        "resolved_late_count": sum(1 for c in resolved if c["resolved_late"]),
        "rejected_count": sum(1 for c in all_rows if c["status"] == "rejected"),
        "complaints": rows,
    }
