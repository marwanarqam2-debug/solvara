"""BESS fire-safety reporting.

Reports derive from the same presenters ``show`` uses and carry
the negative flag the CLI exits 1 on: an active enclosure with no
active suppression, an overdue suppression proof test, an open
incident, a verified gas exceedance, insurance never verified or
past due, no completed drill inside a year, or an incident open
past ninety days. Dates judge against ``as_of`` so a report is
reproducible.
"""

from __future__ import annotations

from solvara import entity, sites
from solvara.bessfire_enclosures import list_enclosures, list_suppression
from solvara.bessfire_response import list_incidents
from solvara.render import Payload
from solvara.store import Store
from solvara.timeutil import day_or_today, parse_day
from solvara.validity import horizon_months

DRILL_INTERVAL_MONTHS = 12
INCIDENT_OPEN_DAYS = 90


def enclosure_report(
    store: Store, *, site_code: str | None = None, as_of: str | None = None
) -> Payload:
    sites.require_site_filter(store, site_code)
    day = day_or_today(as_of, "as_of")
    suppression = list_suppression(store)
    overdue_tests = {
        str(s["enclosure"])
        for s in suppression
        if s["status"] == "active" and str(s["next_test_on"]) < day
    }
    drill_horizon = horizon_months(parse_day(day, "as_of"), -DRILL_INTERVAL_MONTHS).isoformat()
    rows: list[Payload] = []
    for enclosure in list_enclosures(store, site_code=site_code):
        active = enclosure["status"] == "active"
        unprotected = active and int(enclosure["active_suppression"]) == 0
        insurance_due = enclosure["insurance_due_on"]
        insurance_overdue = active and (insurance_due is None or str(insurance_due) < day)
        latest_drill = enclosure["latest_drill_on"]
        drill_overdue = active and (latest_drill is None or str(latest_drill) < drill_horizon)
        rows.append(
            {
                "enclosure": enclosure["code"],
                "asset": enclosure["asset"],
                "site": enclosure["site"],
                "chemistry": enclosure["chemistry"],
                "status": enclosure["status"],
                "capacity_wh": enclosure["capacity_wh"],
                "active_suppression": enclosure["active_suppression"],
                "unprotected": unprotected,
                "suppression_test_overdue": enclosure["code"] in overdue_tests,
                "unverified_thermal": enclosure["unverified_thermal"],
                "critical_thermal": enclosure["critical_thermal"],
                "gas_exceedances": enclosure["gas_exceedances"],
                "open_incidents": enclosure["open_incidents"],
                "damage_cents": enclosure["damage_cents"],
                "insurance_due_on": insurance_due,
                "insurance_overdue": insurance_overdue,
                "latest_drill_on": latest_drill,
                "drill_overdue": drill_overdue,
            }
        )
    concern = any(
        bool(r["unprotected"])
        or bool(r["suppression_test_overdue"])
        or int(r["open_incidents"]) > 0
        or int(r["gas_exceedances"]) > 0
        or bool(r["insurance_overdue"])
        or bool(r["drill_overdue"])
        for r in rows
    )
    return {
        "as_of": day,
        "enclosure_count": len(rows),
        "active_count": entity.count_where(rows, "status", "active"),
        "capacity_wh": entity.total_of(rows, "capacity_wh"),
        "unprotected_count": entity.count_flag(rows, "unprotected"),
        "suppression_test_overdue_count": entity.count_flag(rows, "suppression_test_overdue"),
        "open_incidents": entity.total_of(rows, "open_incidents"),
        "gas_exceedances": entity.total_of(rows, "gas_exceedances"),
        "damage_cents": entity.total_of(rows, "damage_cents"),
        "insurance_overdue_count": entity.count_flag(rows, "insurance_overdue"),
        "drill_overdue_count": entity.count_flag(rows, "drill_overdue"),
        "has_enclosure_concern": concern,
        "enclosures": rows,
    }


def incident_report(store: Store, *, as_of: str | None = None) -> Payload:
    day = day_or_today(as_of, "as_of")
    as_of_day = parse_day(day, "as_of")
    rows: list[Payload] = []
    for incident in list_incidents(store):
        open_days = (as_of_day - parse_day(str(incident["occurred_on"]))).days
        stale = incident["status"] != "closed" and open_days > INCIDENT_OPEN_DAYS
        rows.append(
            {
                "incident": incident["code"],
                "enclosure": incident["enclosure"],
                "occurred_on": incident["occurred_on"],
                "cause": incident["cause"],
                "severity": incident["severity"],
                "status": incident["status"],
                "damage_cents": incident["damage_cents"],
                "downtime_tenths_h": incident["downtime_tenths_h"],
                "open_days": open_days if incident["status"] != "closed" else None,
                "stale_open": stale,
            }
        )
    open_rows = [r for r in rows if r["status"] != "closed"]
    return {
        "as_of": day,
        "incident_count": len(rows),
        "open_count": len(open_rows),
        "closed_count": entity.count_where(rows, "status", "closed"),
        "critical_open_count": sum(1 for r in open_rows if r["severity"] == "critical"),
        "stale_open_count": entity.count_flag(rows, "stale_open"),
        "damage_cents": entity.total_of(rows, "damage_cents"),
        "downtime_tenths_h": entity.total_of(rows, "downtime_tenths_h"),
        "by_cause": entity.grouped_rows(
            rows,
            "cause",
            lambda group: {
                "incidents": len(group),
                "open": sum(1 for r in group if r["status"] != "closed"),
                "damage_cents": entity.total_of(group, "damage_cents"),
            },
        ),
        "has_incident_concern": bool(open_rows),
        "incidents": rows,
    }
