"""Black-start and islanding readiness reporting.

Split from ``resilience_reports`` at the head seam: register constants, spec and read helpers
live here; mutations stay in ``resilience_reports``, which
import surface.
"""

from __future__ import annotations

from solvara import (
    blackstart,
    entity,
    islanding,
    readiness,
)
from solvara.errors import ValidationError
from solvara.render import Payload
from solvara.sites import check_site_filter
from solvara.store import Store
from solvara.timeutil import parse_day
from solvara.units import format_kw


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
        "ready_count": entity.count_flag(available, "ready"),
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
        "total_tier1_w": entity.total_of(rows, "tier1_demand_w"),
        "total_tier1_kw": format_kw(entity.total_of(rows, "tier1_demand_w")),
        "total_sheddable_w": entity.total_of(rows, "sheddable_w"),
        "uncovered": bool(uncovered),
        "zones": rows,
    }
