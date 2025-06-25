"""Offshore logistics report: shore readiness per O&M base.

One batched scan over bases with their staged critical stock,
below-minimum lots, approved and completed heavy lifts inside the
trailing ninety days, the heaviest approved gross load against the
crane, and any active mobilisation covering or overrunning the
as-of date. An active base is a concern (exit 1 through the CLI)
when it holds no staged critical component at all, any staged lot
sits below its minimum available stock, an approved lift's gross
load passes ninety percent of crane capacity, or an active
mobilisation has overrun its ends_on date. Draft, suspended and
retired bases report without raising concerns; they stage nothing
that a campaign is counting on.
"""

from __future__ import annotations

from datetime import timedelta

from solvara import entity, sites
from solvara.render import Payload
from solvara.store import Store
from solvara.timeutil import date_or_today
from solvara.units import ratio_bp


def logistics_report(
    store: Store, site_code: str | None = None, as_of: str | None = None
) -> Payload:
    sites.require_site_filter(store, site_code)
    day = date_or_today(as_of, "as_of")
    window_start = (day - timedelta(days=90)).isoformat()
    rows = store.fetch_all(
        "SELECT ofl_bases.code, ofl_bases.status, ofl_bases.port_name,"
        " ofl_bases.distance_milli_nm, ofl_bases.crane_capacity_kg,"
        " sites.code AS site_code,"
        " (SELECT COUNT(*) FROM ofl_staging"
        "   WHERE base_id = ofl_bases.id AND status = 'staged')"
        "   AS staged_lots,"
        " (SELECT COALESCE(SUM(quantity - reserved_quantity), 0)"
        "   FROM ofl_staging WHERE base_id = ofl_bases.id"
        "   AND status = 'staged' AND criticality = 'critical')"
        "   AS critical_available,"
        " (SELECT COALESCE(SUM((quantity - reserved_quantity)"
        "        * unit_mass_kg), 0) FROM ofl_staging"
        "   WHERE base_id = ofl_bases.id AND status = 'staged')"
        "   AS staged_available_mass_kg,"
        " (SELECT COUNT(*) FROM ofl_staging"
        "   WHERE base_id = ofl_bases.id AND status = 'staged'"
        "   AND quantity - reserved_quantity < min_stock)"
        "   AS below_min_lots,"
        " (SELECT COUNT(*) FROM ofl_lifts"
        "   WHERE base_id = ofl_bases.id AND status = 'approved')"
        "   AS approved_lifts,"
        " (SELECT COALESCE(MAX(mass_kg + rigging_kg), 0) FROM ofl_lifts"
        "   WHERE base_id = ofl_bases.id AND status = 'approved')"
        "   AS heaviest_approved_kg,"
        " (SELECT COUNT(*) FROM ofl_lifts"
        "   WHERE base_id = ofl_bases.id AND status = 'completed'"
        "   AND lift_on > ? AND lift_on <= ?) AS completed_lifts,"
        " (SELECT code FROM ofl_mobilisations"
        "   WHERE base_id = ofl_bases.id AND status = 'active'"
        "   AND starts_on <= ? AND ends_on > ?"
        "   ORDER BY starts_on, id LIMIT 1) AS mobilisation_code,"
        " (SELECT COALESCE(SUM(budget_cents), 0) FROM ofl_mobilisations"
        "   WHERE base_id = ofl_bases.id AND status = 'active')"
        "   AS active_budget_cents,"
        " (SELECT COUNT(*) FROM ofl_mobilisations"
        "   WHERE base_id = ofl_bases.id AND status = 'active'"
        "   AND ends_on <= ?) AS overrun_mobilisations"
        " FROM ofl_bases"
        " JOIN sites ON sites.id = ofl_bases.site_id"
        " WHERE (? IS NULL OR sites.code = ?)"
        " ORDER BY ofl_bases.code",
        (
            window_start,
            day.isoformat(),
            day.isoformat(),
            day.isoformat(),
            day.isoformat(),
            site_code,
            site_code,
        ),
    )
    base_rows: list[Payload] = []
    for row in rows:
        capacity = int(row["crane_capacity_kg"])
        heaviest = int(row["heaviest_approved_kg"])
        utilisation = ratio_bp(heaviest, capacity)
        no_critical = int(row["critical_available"]) == 0
        below_min = int(row["below_min_lots"]) > 0
        near_crane_limit = utilisation is not None and utilisation > 9000
        overrun = int(row["overrun_mobilisations"]) > 0
        active = str(row["status"]) == "active"
        concern = bool(active and (no_critical or below_min or near_crane_limit or overrun))
        base_rows.append(
            {
                "base": row["code"],
                "site": row["site_code"],
                "status": row["status"],
                "port_name": row["port_name"],
                "distance_milli_nm": int(row["distance_milli_nm"]),
                "crane_capacity_kg": capacity,
                "staged_lots": int(row["staged_lots"]),
                "critical_available": int(row["critical_available"]),
                "staged_available_mass_kg": int(row["staged_available_mass_kg"]),
                "below_min_lots": int(row["below_min_lots"]),
                "approved_lifts": int(row["approved_lifts"]),
                "heaviest_approved_kg": heaviest,
                "crane_utilisation_bp": utilisation,
                "completed_lifts": int(row["completed_lifts"]),
                "mobilisation": row["mobilisation_code"],
                "active_budget_cents": int(row["active_budget_cents"]),
                "overrun_mobilisations": int(row["overrun_mobilisations"]),
                "no_critical_stock": no_critical,
                "below_min_stock": below_min,
                "near_crane_limit": near_crane_limit,
                "mobilisation_overrun": overrun,
                "concern": concern,
            }
        )
    return {
        "as_of": day.isoformat(),
        "site": site_code,
        "base_count": len(base_rows),
        "active_count": entity.count_where(base_rows, "status", "active"),
        "concern_count": entity.count_flag(base_rows, "concern"),
        "staged_available_mass_kg": entity.total_of(base_rows, "staged_available_mass_kg"),
        "completed_lifts": entity.total_of(base_rows, "completed_lifts"),
        "active_budget_cents": entity.total_of(base_rows, "active_budget_cents"),
        "has_ofl_concern": any(bool(r["concern"]) for r in base_rows),
        "bases": base_rows,
    }
