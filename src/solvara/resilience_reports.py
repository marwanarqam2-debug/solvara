"""Black-start and islanding readiness reporting.

The reports answer the operator's questions in exit-code form.
Readiness: which available units have a fresh verified check that
actually passes, and which are stale, failing or never checked.
Zone balance: which islandable zones can carry their tier-1 load
with the cranking power available on site. Drill summary: pass
rate, failed drills without remediation, and overdue remediation
actions. Event ledger: islanding history with served/unserved
energy and shed totals. Sequence plan: one sequence's ordered steps
with its critical path. Coverage: per site, whether an available
unit, an approved sequence and a recent passed drill all exist —
the three legs a black-start claim stands on.
"""

from __future__ import annotations

from solvara import (
    blackstart,
    cranking_paths,
    drill_remediations,
    drills,
    entity,
    island_events,
    islanding,
    readiness,
    restoration,
    restoration_steps,
)
from solvara.errors import ValidationError
from solvara.render import Payload
from solvara.sites import check_site_filter, list_sites
from solvara.store import Store
from solvara.timeutil import parse_day
from solvara.units import format_kw, format_kwh, ratio_bp


def readiness_report(
    store: Store,
    *,
    as_of: str,
    site_code: str | None = None,
    within_days: int = 30,
) -> Payload:
    """Latest verified check per unit; stale/failing units exit 1."""
    day = parse_day(as_of, "as_of")
    if within_days <= 0:
        raise ValidationError("within_days must be positive", code="non_positive_value")
    check_site_filter(store, site_code)
    rows: list[Payload] = []
    for unit in blackstart.list_units(store, site_code=site_code):
        if unit["status"] == "retired":
            continue
        check = readiness.latest_verified_check(store, str(unit["code"]))
        age_days: int | None = None
        fresh = False
        ready = False
        if check is not None:
            age_days = (day - parse_day(str(check["checked_on"]))).days
            fresh = 0 <= age_days <= within_days
            ready = bool(check["ready"]) and fresh
        rows.append(
            {
                "unit": unit["code"],
                "site": unit["site"],
                "asset": unit["asset"],
                "source_kind": unit["source_kind"],
                "status": unit["status"],
                "cranking_kw": unit["cranking_kw"],
                "latest_check": check["code"] if check else None,
                "checked_on": check["checked_on"] if check else None,
                "age_days": age_days,
                "fresh": fresh,
                "check_ready": bool(check["ready"]) if check else False,
                "level_bp": check["level_bp"] if check else None,
                "min_reserve_bp": unit["min_reserve_bp"],
                "ready": ready,
            }
        )
    available = [row for row in rows if row["status"] == "available"]
    not_ready = [row for row in available if not row["ready"]]
    return {
        "as_of": day.isoformat(),
        "site": site_code,
        "within_days": within_days,
        "unit_count": len(rows),
        "available_count": len(available),
        "ready_count": sum(1 for row in available if row["ready"]),
        "not_ready_count": len(not_ready),
        "stale_count": sum(1 for row in rows if row["latest_check"] and not row["fresh"]),
        "unchecked_count": sum(1 for row in rows if not row["latest_check"]),
        "not_ready": bool(not_ready),
        "units": rows,
    }


def zone_balance(
    store: Store, *, site_code: str | None = None, status: str | None = None
) -> Payload:
    """Tier demand against available cranking power, per zone."""
    check_site_filter(store, site_code)
    if status is not None and status not in islanding.ZONE_STATUSES:
        raise ValidationError(
            f"status must be one of {', '.join(islanding.ZONE_STATUSES)}",
            code="bad_choice",
        )
    rows: list[Payload] = []
    for zone in islanding.list_zones(store, site_code=site_code, status=status):
        if zone["status"] == "retired":
            continue
        can_island = bool(zone["covers_tier1"]) and bool(zone["meets_min_generation"])
        rows.append(
            {
                "zone": zone["code"],
                "site": zone["site"],
                "status": zone["status"],
                "tier1_demand_w": zone["tier1_demand_w"],
                "tier2_demand_w": zone["tier2_demand_w"],
                "tier3_demand_w": zone["tier3_demand_w"],
                "active_demand_w": zone["active_demand_w"],
                "max_island_load_w": zone["max_island_load_w"],
                "headroom_w": zone["headroom_w"],
                "loading_bp": zone["loading_bp"],
                "sheddable_w": zone["sheddable_w"],
                "available_cranking_w": zone["available_cranking_w"],
                "available_unit_count": zone["available_unit_count"],
                "covers_tier1": zone["covers_tier1"],
                "meets_min_generation": zone["meets_min_generation"],
                "can_island": can_island,
            }
        )
    islandable = [row for row in rows if row["status"] in ("islandable", "grid_connected")]
    uncovered = [row for row in islandable if not row["can_island"]]
    return {
        "site": site_code,
        "status": status,
        "zone_count": len(rows),
        "islandable_count": len(islandable),
        "uncovered_count": len(uncovered),
        "total_tier1_w": sum(int(row["tier1_demand_w"]) for row in rows),
        "total_tier1_kw": format_kw(sum(int(row["tier1_demand_w"]) for row in rows)),
        "total_sheddable_w": sum(int(row["sheddable_w"]) for row in rows),
        "uncovered": bool(uncovered),
        "zones": rows,
    }


def drill_summary(
    store: Store,
    *,
    as_of: str,
    site_code: str | None = None,
    from_on: str | None = None,
    to_on: str | None = None,
) -> Payload:
    """Pass rate, unremediated failures and overdue remediations."""
    day = parse_day(as_of, "as_of")
    check_site_filter(store, site_code)
    start = parse_day(from_on, "from").isoformat() if from_on else None
    end = parse_day(to_on, "to").isoformat() if to_on else None
    if start and end and end < start:
        raise ValidationError(f"to {end} precedes from {start}", code="bad_period")
    counted = [
        drill
        for drill in drills.list_drills(store, site_code=site_code)
        if (start is None or str(drill["scheduled_on"]) >= start)
        and (end is None or str(drill["scheduled_on"]) <= end)
    ]
    conducted = [d for d in counted if d["status"] in ("conducted", "signed_off")]
    passed = [d for d in conducted if d["result"] == "pass"]
    failed = [d for d in conducted if d["result"] in ("fail", "partial")]
    unremediated = [d for d in failed if int(d["remediation_count"]) == 0]
    remediations = drill_remediations.list_remediations(store, site_code=site_code)
    overdue = [
        item for item in remediations if item["open"] and str(item["due_on"]) < day.isoformat()
    ]
    by_kind = entity.grouped_rows(
        conducted,
        "drill_kind",
        lambda group: {
            "conducted_count": len(group),
            "passed_count": sum(1 for d in group if d["result"] == "pass"),
            "failed_count": sum(1 for d in group if d["result"] in ("fail", "partial")),
            "pass_rate_bp": ratio_bp(sum(1 for d in group if d["result"] == "pass"), len(group)),
        },
    )
    return {
        "as_of": day.isoformat(),
        "site": site_code,
        "from_on": start,
        "to_on": end,
        "drill_count": len(counted),
        "scheduled_count": sum(1 for d in counted if d["status"] == "scheduled"),
        "conducted_count": len(conducted),
        "signed_off_count": sum(1 for d in counted if d["status"] == "signed_off"),
        "passed_count": len(passed),
        "failed_count": len(failed),
        "pass_rate_bp": ratio_bp(len(passed), len(conducted)),
        "unremediated_count": len(unremediated),
        "overdue_remediation_count": len(overdue),
        "critical_overdue_count": sum(1 for item in overdue if item["severity"] == "critical"),
        "attention": bool(overdue or unremediated),
        "by_kind": by_kind,
        "drills": [
            {
                "drill": d["code"],
                "site": d["site"],
                "drill_kind": d["drill_kind"],
                "scheduled_on": d["scheduled_on"],
                "conducted_on": d["conducted_on"],
                "result": d["result"],
                "status": d["status"],
                "open_remediation_count": d["open_remediation_count"],
            }
            for d in counted
        ],
        "overdue_remediations": [
            {
                "remediation": item["code"],
                "drill": item["drill"],
                "site": item["site"],
                "severity": item["severity"],
                "owner": item["owner"],
                "due_on": item["due_on"],
                "days_overdue": (day - parse_day(str(item["due_on"]))).days,
            }
            for item in overdue
        ],
    }


def event_ledger(
    store: Store,
    *,
    site_code: str | None = None,
    zone_code: str | None = None,
    from_on: str | None = None,
    to_on: str | None = None,
) -> Payload:
    """Islanding history with served/unserved and shed totals."""
    check_site_filter(store, site_code)
    if zone_code is not None:
        islanding.zone_row(store, zone_code)
    start = parse_day(from_on, "from").isoformat() if from_on else None
    end = parse_day(to_on, "to").isoformat() if to_on else None
    if start and end and end < start:
        raise ValidationError(f"to {end} precedes from {start}", code="bad_period")
    events = [
        event
        for event in island_events.list_events(store, site_code=site_code, zone_code=zone_code)
        if (start is None or str(event["started_at"])[:10] >= start)
        and (end is None or str(event["started_at"])[:10] <= end)
    ]
    closed = [e for e in events if e["status"] in ("resynchronised", "failed")]
    served = sum(int(e["served_energy_wh"]) for e in closed)
    unserved = sum(int(e["unserved_energy_wh"]) for e in closed)
    return {
        "site": site_code,
        "zone": zone_code,
        "from_on": start,
        "to_on": end,
        "event_count": len(events),
        "open_count": sum(1 for e in events if e["open"]),
        "resynchronised_count": sum(1 for e in events if e["status"] == "resynchronised"),
        "failed_count": sum(1 for e in events if e["status"] == "failed"),
        "served_energy_wh": served,
        "served_kwh": format_kwh(served),
        "unserved_energy_wh": unserved,
        "unserved_kwh": format_kwh(unserved),
        "served_share_bp": ratio_bp(served, served + unserved),
        "total_shed_w": sum(int(e["load_shed_w"]) for e in events),
        "total_duration_seconds": sum(int(e["duration_seconds"] or 0) for e in closed),
        "attention": any(e["open"] or e["status"] == "failed" for e in events),
        "by_cause": entity.grouped_rows(
            events,
            "cause",
            lambda group: {
                "event_count": len(group),
                "failed_count": sum(1 for e in group if e["status"] == "failed"),
                "unserved_energy_wh": sum(int(e["unserved_energy_wh"]) for e in group),
            },
        ),
        "events": [
            {
                "event": e["code"],
                "zone": e["zone"],
                "site": e["site"],
                "cause": e["cause"],
                "started_at": e["started_at"],
                "ended_at": e["ended_at"],
                "duration_seconds": e["duration_seconds"],
                "peak_load_kw": e["peak_load_kw"],
                "load_shed_kw": e["load_shed_kw"],
                "tiers_shed": e["tiers_shed"],
                "served_kwh": e["served_kwh"],
                "unserved_kwh": e["unserved_kwh"],
                "served_share_bp": e["served_share_bp"],
                "status": e["status"],
            }
            for e in events
        ],
    }


def sequence_plan(store: Store, *, code: str) -> Payload:
    """One sequence with ordered steps and referenced-plant state."""
    sequence = restoration.get_sequence(store, code)
    steps = restoration_steps.list_steps(store, sequence_code=code)
    units: list[Payload] = []
    for step in steps:
        if step["unit"] and all(u["unit"] != step["unit"] for u in units):
            unit = blackstart.get_unit(store, str(step["unit"]))
            units.append(
                {
                    "unit": unit["code"],
                    "status": unit["status"],
                    "cranking_kw": unit["cranking_kw"],
                    "has_approved_path": unit["has_approved_path"],
                    "available": unit["status"] == "available",
                }
            )
    paths = [
        path
        for unit in units
        for path in cranking_paths.list_paths(store, unit_code=str(unit["unit"]))
        if path["status"] == "approved"
    ]
    return {
        "sequence": sequence["code"],
        "site": sequence["site"],
        "zone": sequence["zone"],
        "trigger_kind": sequence["trigger_kind"],
        "status": sequence["status"],
        "target_duration_minutes": sequence["target_duration_minutes"],
        "estimated_minutes": sequence["estimated_minutes"],
        "critical_path_minutes": sequence["critical_path_minutes"],
        "within_target": sequence["within_target"],
        "orders_contiguous": sequence["orders_contiguous"],
        "step_count": sequence["step_count"],
        "units": units,
        "approved_path_count": len(paths),
        "all_units_available": bool(units) and all(u["available"] for u in units),
        "attention": not sequence["within_target"] or not sequence["orders_contiguous"],
        "steps": [
            {
                "step": s["code"],
                "step_order": s["step_order"],
                "action_kind": s["action_kind"],
                "unit": s["unit"],
                "zone": s["zone"],
                "load_tier": s["load_tier"],
                "estimated_minutes": s["estimated_minutes"],
                "depends_on_order": s["depends_on_order"],
                "status": s["status"],
            }
            for s in steps
        ],
    }


def coverage_report(store: Store, *, as_of: str, within_days: int = 365) -> Payload:
    """Per site: available unit, approved sequence, recent passed drill."""
    day = parse_day(as_of, "as_of")
    if within_days <= 0:
        raise ValidationError("within_days must be positive", code="non_positive_value")
    rows: list[Payload] = []
    for site in list_sites(store):
        if site["status"] == "decommissioned":
            continue
        code = str(site["code"])
        units = blackstart.list_units(store, site_code=code, status="available")
        sequences = [
            s
            for s in restoration.list_sequences(store, site_code=code)
            if s["status"] in ("approved", "active", "completed")
        ]
        passed = [
            d
            for d in drills.list_drills(store, site_code=code, result="pass")
            if d["conducted_on"]
            and 0 <= (day - parse_day(str(d["conducted_on"]))).days <= within_days
        ]
        zones = [z for z in islanding.list_zones(store, site_code=code) if z["status"] != "retired"]
        legs = {
            "has_available_unit": bool(units),
            "has_approved_sequence": bool(sequences),
            "has_recent_passed_drill": bool(passed),
        }
        rows.append(
            {
                "site": code,
                "site_status": site["status"],
                "available_unit_count": len(units),
                "approved_sequence_count": len(sequences),
                "recent_passed_drill_count": len(passed),
                "zone_count": len(zones),
                **legs,
                "covered": all(legs.values()),
            }
        )
    uncovered = [row for row in rows if not row["covered"]]
    return {
        "as_of": day.isoformat(),
        "within_days": within_days,
        "site_count": len(rows),
        "covered_count": len(rows) - len(uncovered),
        "uncovered_count": len(uncovered),
        "uncovered": bool(uncovered),
        "sites": rows,
    }
