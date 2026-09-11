"""Noise and shadow-flicker compliance reporting.

Split from ``noise_reports`` at the head seam: register constants, spec and read helpers
live here; mutations stay in ``noise_reports``, which
import surface.
"""

from __future__ import annotations

from solvara import complaints, entity, flicker, mitigations, noise, noise_readings
from solvara.render import Payload
from solvara.report_rows import day_in_window
from solvara.sites import check_site_filter
from solvara.store import Store
from solvara.timeutil import day_or_today, day_window
from solvara.units import format_tenths, mean_int, ratio_bp
from solvara.validate import require_choice

_OPEN_EXCEEDANCE = ("open", "acknowledged", "mitigated")


def _check_receptor(store: Store, receptor_code: str | None) -> None:
    if receptor_code is not None:
        noise.receptor_row(store, receptor_code)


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
    as_of_day = day_or_today(as_of, "as_of")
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
                "exceedance_count": entity.count_flag(own_readings, "is_exceedance"),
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
        "open_exceedances": entity.total_of(rows, "open_exceedances"),
        "overdue_complaints": entity.total_of(rows, "overdue_complaints"),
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
        "recorded_count": entity.count_where(readings, "status", "recorded"),
        "invalidated_count": entity.count_where(readings, "status", "invalidated"),
        "measured_count": entity.count_where(validated, "basis", "measured"),
        "modelled_count": entity.count_where(validated, "basis", "modelled"),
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
        and day_in_window(str(r["measured_at"])[:10], start, end)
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
