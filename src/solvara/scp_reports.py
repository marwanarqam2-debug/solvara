"""Canopy report: bays, occupancy, solar share and inspections.

One batched scan over canopies with their bays, confirmed
sessions and latest verified inspection as of the report date.
Occupancy is confirmed parked hours over the hours the available
bays could have sold in the thirty days to the report date, and
solar share is solar over charged energy across confirmed
sessions -- recorded sessions never flatter either. An active
canopy is a concern (exit 1 through the CLI) when it shelters no
available bay, its latest verified inspection is missing,
overdue or failed, a recorded session has sat unconfirmed for
over a week, or its chargers together outrate the canopy that
feeds them by more than the grid-assist allowance. Draft and
retired canopies report without concerns; they are not being
operated.
"""

from __future__ import annotations

from datetime import timedelta

from solvara import entity, sites
from solvara.render import Payload
from solvara.store import Store
from solvara.timeutil import date_or_today
from solvara.units import ratio_bp

STALE_RECORDED_DAYS = 7
OCCUPANCY_WINDOW_DAYS = 30
# Chargers may outrate the canopy by this share, basis points,
# on grid assist before the pairing is a concern.
CHARGER_ALLOWANCE_BP = 15_000


def canopy_report(store: Store, site_code: str | None = None, as_of: str | None = None) -> Payload:
    sites.require_site_filter(store, site_code)
    day = date_or_today(as_of, "as_of")
    as_of_text = day.isoformat()
    stale_before = (day - timedelta(days=STALE_RECORDED_DAYS)).isoformat()
    window_start = (day - timedelta(days=OCCUPANCY_WINDOW_DAYS)).isoformat()
    rows = store.fetch_all(
        "SELECT scp_canopies.code, scp_canopies.structure,"
        " scp_canopies.status, scp_canopies.bay_capacity,"
        " scp_canopies.capacity_w, sites.code AS site_code,"
        " (SELECT COUNT(*) FROM scp_bays"
        "   WHERE canopy_id = scp_canopies.id"
        "   AND status <> 'retired') AS bays,"
        " (SELECT COUNT(*) FROM scp_bays"
        "   WHERE canopy_id = scp_canopies.id"
        "   AND status = 'available') AS available_bays,"
        " (SELECT COUNT(*) FROM scp_bays"
        "   WHERE canopy_id = scp_canopies.id AND kind = 'ev'"
        "   AND status <> 'retired') AS ev_bays,"
        " (SELECT COALESCE(SUM(charger_power_w), 0) FROM scp_bays"
        "   WHERE canopy_id = scp_canopies.id"
        "   AND status = 'available') AS charger_power_w,"
        " (SELECT COUNT(*) FROM scp_sessions"
        "   JOIN scp_bays ON scp_bays.id = scp_sessions.bay_id"
        "   WHERE scp_bays.canopy_id = scp_canopies.id"
        "   AND scp_sessions.status = 'confirmed'"
        "   AND scp_sessions.occurred_on <= ?) AS sessions,"
        " (SELECT COALESCE(SUM(scp_sessions.duration_milli_hours), 0)"
        "   FROM scp_sessions"
        "   JOIN scp_bays ON scp_bays.id = scp_sessions.bay_id"
        "   WHERE scp_bays.canopy_id = scp_canopies.id"
        "   AND scp_sessions.status = 'confirmed'"
        "   AND scp_sessions.occurred_on > ?"
        "   AND scp_sessions.occurred_on <= ?) AS parked_milli_hours,"
        " (SELECT COALESCE(SUM(scp_sessions.energy_wh), 0)"
        "   FROM scp_sessions"
        "   JOIN scp_bays ON scp_bays.id = scp_sessions.bay_id"
        "   WHERE scp_bays.canopy_id = scp_canopies.id"
        "   AND scp_sessions.status = 'confirmed'"
        "   AND scp_sessions.occurred_on <= ?) AS energy_wh,"
        " (SELECT COALESCE(SUM(scp_sessions.solar_wh), 0)"
        "   FROM scp_sessions"
        "   JOIN scp_bays ON scp_bays.id = scp_sessions.bay_id"
        "   WHERE scp_bays.canopy_id = scp_canopies.id"
        "   AND scp_sessions.status = 'confirmed'"
        "   AND scp_sessions.occurred_on <= ?) AS solar_wh,"
        " (SELECT COALESCE(SUM(scp_sessions.fee_cents), 0)"
        "   FROM scp_sessions"
        "   JOIN scp_bays ON scp_bays.id = scp_sessions.bay_id"
        "   WHERE scp_bays.canopy_id = scp_canopies.id"
        "   AND scp_sessions.status = 'confirmed'"
        "   AND scp_sessions.occurred_on <= ?) AS fee_cents,"
        " (SELECT COUNT(*) FROM scp_sessions"
        "   JOIN scp_bays ON scp_bays.id = scp_sessions.bay_id"
        "   WHERE scp_bays.canopy_id = scp_canopies.id"
        "   AND scp_sessions.status = 'recorded') AS recorded_sessions,"
        " (SELECT COUNT(*) FROM scp_sessions"
        "   JOIN scp_bays ON scp_bays.id = scp_sessions.bay_id"
        "   WHERE scp_bays.canopy_id = scp_canopies.id"
        "   AND scp_sessions.status = 'recorded'"
        "   AND scp_sessions.occurred_on < ?) AS stale_recorded,"
        " (SELECT COUNT(*) FROM scp_inspections"
        "   WHERE canopy_id = scp_canopies.id"
        "   AND status = 'recorded') AS unverified_inspections,"
        " (SELECT result FROM scp_inspections"
        "   WHERE canopy_id = scp_canopies.id AND status = 'verified'"
        "   AND inspected_on <= ?"
        "   ORDER BY inspected_on DESC, id DESC LIMIT 1) AS latest_result,"
        " (SELECT next_due_on FROM scp_inspections"
        "   WHERE canopy_id = scp_canopies.id AND status = 'verified'"
        "   AND inspected_on <= ?"
        "   ORDER BY inspected_on DESC, id DESC LIMIT 1)"
        "   AS latest_next_due_on"
        " FROM scp_canopies"
        " JOIN sites ON sites.id = scp_canopies.site_id"
        " WHERE (? IS NULL OR sites.code = ?)"
        " ORDER BY scp_canopies.code",
        (
            as_of_text,
            window_start,
            as_of_text,
            as_of_text,
            as_of_text,
            as_of_text,
            stale_before,
            as_of_text,
            as_of_text,
            site_code,
            site_code,
        ),
    )
    canopy_rows: list[Payload] = []
    for row in rows:
        status = str(row["status"])
        available = int(row["available_bays"])
        energy = int(row["energy_wh"])
        solar = int(row["solar_wh"])
        parked = int(row["parked_milli_hours"])
        sellable = available * OCCUPANCY_WINDOW_DAYS * 24_000
        latest_due = row["latest_next_due_on"]
        operating = status in ("active", "suspended")
        no_available_bay = status == "active" and not available
        inspection_overdue = operating and (latest_due is None or str(latest_due) < as_of_text)
        latest_failed = operating and row["latest_result"] == "fail"
        stale_recorded = operating and int(row["stale_recorded"]) > 0
        chargers_over = (
            operating
            and int(row["charger_power_w"]) * 10_000 > int(row["capacity_w"]) * CHARGER_ALLOWANCE_BP
        )
        concern = bool(
            no_available_bay
            or inspection_overdue
            or latest_failed
            or stale_recorded
            or chargers_over
        )
        canopy_rows.append(
            {
                "canopy": row["code"],
                "site": row["site_code"],
                "structure": row["structure"],
                "status": status,
                "bay_capacity": int(row["bay_capacity"]),
                "bays": int(row["bays"]),
                "available_bays": available,
                "ev_bays": int(row["ev_bays"]),
                "capacity_w": int(row["capacity_w"]),
                "charger_power_w": int(row["charger_power_w"]),
                "sessions": int(row["sessions"]),
                "parked_milli_hours": parked,
                "occupancy_bp": ratio_bp(parked, sellable),
                "energy_wh": energy,
                "solar_wh": solar,
                "grid_wh": energy - solar,
                "solar_share_bp": ratio_bp(solar, energy),
                "fee_cents": int(row["fee_cents"]),
                "recorded_sessions": int(row["recorded_sessions"]),
                "stale_recorded": int(row["stale_recorded"]),
                "unverified_inspections": int(row["unverified_inspections"]),
                "latest_result": row["latest_result"],
                "latest_next_due_on": latest_due,
                "no_available_bay": no_available_bay,
                "inspection_overdue": inspection_overdue,
                "latest_failed": latest_failed,
                "stale_recorded_session": stale_recorded,
                "chargers_over_canopy": chargers_over,
                "concern": concern,
            }
        )
    energy_total = entity.total_of(canopy_rows, "energy_wh")
    solar_total = entity.total_of(canopy_rows, "solar_wh")
    return {
        "as_of": as_of_text,
        "site": site_code,
        "canopy_count": len(canopy_rows),
        "active_count": entity.count_where(canopy_rows, "status", "active"),
        "concern_count": entity.count_flag(canopy_rows, "concern"),
        "available_bays": entity.total_of(canopy_rows, "available_bays"),
        "capacity_w": entity.total_of(canopy_rows, "capacity_w"),
        "sessions": entity.total_of(canopy_rows, "sessions"),
        "energy_wh": energy_total,
        "solar_wh": solar_total,
        "solar_share_bp": ratio_bp(solar_total, energy_total),
        "fee_cents": entity.total_of(canopy_rows, "fee_cents"),
        "has_scp_concern": any(bool(r["concern"]) for r in canopy_rows),
        "canopies": canopy_rows,
    }
