"""Wind blade repair and life-extension reporting.

Each report derives from the same presenters ``show`` uses and
carries the negative flag the CLI exits 1 on: serious or overdue
open damage, an active blade never inspected or past its extended
end, a campaign over budget or past its window still open, and
warranty cover expiring inside the horizon with claims still open.
Dates are judged against ``as_of`` so a report is reproducible.
"""

from __future__ import annotations

from solvara import entity, sites
from solvara.render import Payload
from solvara.store import Store
from solvara.timeutil import add_months, day_or_today, parse_day
from solvara.windrec_blades import list_blades
from solvara.windrec_campaigns import list_campaigns
from solvara.windrec_damage import list_damage
from solvara.windrec_warranty import list_warranties


def blade_report(
    store: Store, *, site_code: str | None = None, as_of: str | None = None
) -> Payload:
    sites.require_site_filter(store, site_code)
    day = day_or_today(as_of, "as_of")
    damage = list_damage(store)
    overdue = [
        d
        for d in damage
        if d["status"] != "closed" and str(d["due_on"]) < day
    ]
    overdue_blades = {str(d["blade"]) for d in overdue}
    rows: list[Payload] = []
    for blade in list_blades(store, site_code=site_code):
        past_end = blade["status"] == "active" and str(blade["extended_end_on"]) < day
        never_inspected = (
            blade["status"] == "active" and blade["latest_inspection_on"] is None
        )
        rows.append(
            {
                "blade": blade["code"],
                "asset": blade["asset"],
                "site": blade["site"],
                "position": blade["position"],
                "status": blade["status"],
                "design_end_on": blade["design_end_on"],
                "extended_end_on": blade["extended_end_on"],
                "latest_inspection_on": blade["latest_inspection_on"],
                "open_damage": blade["open_damage"],
                "serious_damage": blade["serious_damage"],
                "overdue_damage": blade["code"] in overdue_blades,
                "past_extended_end": past_end,
                "never_inspected": never_inspected,
                "lep_product": blade["lep_product"],
                "latest_recommendation": blade["latest_recommendation"],
                "repair_spend_cents": blade["repair_spend_cents"],
            }
        )
    concern = any(
        int(r["serious_damage"]) > 0
        or bool(r["overdue_damage"])
        or bool(r["past_extended_end"])
        or bool(r["never_inspected"])
        for r in rows
    )
    return {
        "as_of": day,
        "blade_count": len(rows),
        "active_count": entity.count_where(rows, "status", "active"),
        "open_damage": entity.total_of(rows, "open_damage"),
        "serious_damage": entity.total_of(rows, "serious_damage"),
        "overdue_damage_count": len(overdue),
        "past_extended_end_count": entity.count_flag(rows, "past_extended_end"),
        "never_inspected_count": entity.count_flag(rows, "never_inspected"),
        "repair_spend_cents": entity.total_of(rows, "repair_spend_cents"),
        "has_blade_concern": concern,
        "blades": rows,
    }


def campaign_report(
    store: Store, *, site_code: str | None = None, as_of: str | None = None
) -> Payload:
    sites.require_site_filter(store, site_code)
    day = day_or_today(as_of, "as_of")
    rows: list[Payload] = []
    for campaign in list_campaigns(store, site_code=site_code):
        late_open = campaign["status"] in ("approved", "in_progress") and str(
            campaign["ends_on"]
        ) < day
        rows.append(
            {
                "campaign": campaign["code"],
                "site": campaign["site"],
                "kind": campaign["kind"],
                "status": campaign["status"],
                "starts_on": campaign["starts_on"],
                "ends_on": campaign["ends_on"],
                "budget_cents": campaign["budget_cents"],
                "spent_cents": campaign["spent_cents"],
                "budget_headroom_cents": campaign["budget_headroom_cents"],
                "over_budget": campaign["over_budget"],
                "jobs": campaign["jobs"],
                "completed_jobs": campaign["completed_jobs"],
                "open_jobs": campaign["open_jobs"],
                "blades_touched": campaign["blades_touched"],
                "downtime_tenths_h": campaign["downtime_tenths_h"],
                "late_open": late_open,
            }
        )
    concern = any(bool(r["over_budget"]) or bool(r["late_open"]) for r in rows)
    return {
        "as_of": day,
        "campaign_count": len(rows),
        "in_progress_count": entity.count_where(rows, "status", "in_progress"),
        "completed_count": entity.count_where(rows, "status", "completed"),
        "budget_cents": entity.total_of(rows, "budget_cents"),
        "spent_cents": entity.total_of(rows, "spent_cents"),
        "over_budget_count": entity.count_flag(rows, "over_budget"),
        "late_open_count": entity.count_flag(rows, "late_open"),
        "open_jobs": entity.total_of(rows, "open_jobs"),
        "downtime_tenths_h": entity.total_of(rows, "downtime_tenths_h"),
        "has_campaign_concern": concern,
        "campaigns": rows,
    }


def life_report(
    store: Store, *, site_code: str | None = None, as_of: str | None = None
) -> Payload:
    """Design-life horizon: blades ending within five years of as_of."""
    sites.require_site_filter(store, site_code)
    day = day_or_today(as_of, "as_of")
    horizon = add_months(parse_day(day, "as_of"), 60).isoformat()
    rows: list[Payload] = []
    for blade in list_blades(store, site_code=site_code):
        if blade["status"] == "retired":
            continue
        rows.append(
            {
                "blade": blade["code"],
                "asset": blade["asset"],
                "site": blade["site"],
                "status": blade["status"],
                "installed_on": blade["installed_on"],
                "design_end_on": blade["design_end_on"],
                "extended_end_on": blade["extended_end_on"],
                "extension_tenths_years": blade["extension_tenths_years"],
                "latest_recommendation": blade["latest_recommendation"],
                "ends_within_horizon": str(blade["extended_end_on"]) <= horizon,
                "past_extended_end": str(blade["extended_end_on"]) < day,
                "unassessed": blade["latest_assessment"] is None,
            }
        )
    concern = any(
        bool(r["past_extended_end"])
        or (bool(r["ends_within_horizon"]) and bool(r["unassessed"]))
        for r in rows
    )
    return {
        "as_of": day,
        "horizon_on": horizon,
        "blade_count": len(rows),
        "ends_within_horizon_count": entity.count_flag(rows, "ends_within_horizon"),
        "past_extended_end_count": entity.count_flag(rows, "past_extended_end"),
        "unassessed_count": entity.count_flag(rows, "unassessed"),
        "extended_count": sum(
            1 for r in rows if int(r["extension_tenths_years"]) > 0
        ),
        "has_life_concern": concern,
        "blades": rows,
    }


def warranty_report(
    store: Store, *, as_of: str | None = None
) -> Payload:
    day = day_or_today(as_of, "as_of")
    horizon = add_months(parse_day(day, "as_of"), 12).isoformat()
    rows: list[Payload] = []
    for warranty in list_warranties(store):
        expiring = warranty["status"] == "active" and str(warranty["ends_on"]) <= horizon
        rows.append(
            {
                "warranty": warranty["code"],
                "blade": warranty["blade"],
                "provider": warranty["provider"],
                "kind": warranty["kind"],
                "status": warranty["status"],
                "ends_on": warranty["ends_on"],
                "limit_cents": warranty["limit_cents"],
                "settled_cents": warranty["settled_cents"],
                "remaining_limit_cents": warranty["remaining_limit_cents"],
                "open_claims": warranty["open_claims"],
                "expiring_within_year": expiring,
            }
        )
    concern = any(
        bool(r["expiring_within_year"]) and int(r["open_claims"]) > 0 for r in rows
    )
    return {
        "as_of": day,
        "warranty_count": len(rows),
        "active_count": entity.count_where(rows, "status", "active"),
        "expiring_within_year_count": entity.count_flag(rows, "expiring_within_year"),
        "open_claims": entity.total_of(rows, "open_claims"),
        "settled_cents": entity.total_of(rows, "settled_cents"),
        "remaining_limit_cents": sum(
            int(r["remaining_limit_cents"])
            for r in rows
            if r["status"] == "active"
        ),
        "has_warranty_concern": concern,
        "warranties": rows,
    }
