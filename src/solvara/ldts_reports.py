"""Thermal inventory report: held heat, headroom and concerns.

One batched scan over stores with their latest verified inventory,
confirmed dispatch power covering the as-of date and any active
seasonal campaign. A store is a concern (exit 1 through the CLI)
when it is active and its verified inventory is missing or stale
(over forty-five days -- long-duration stores are read monthly, not
hourly), its stored heat has fallen below the reserve floor, or
confirmed discharge energy covering the date exceeds the heat held
above that floor. Draft and retired stores report without raising
concerns; they hold no committed heat.
"""

from __future__ import annotations

from datetime import timedelta

from solvara import entity, sites
from solvara.render import Payload
from solvara.store import Store
from solvara.timeutil import date_or_today
from solvara.units import half_up_div, ratio_bp


def inventory_report(
    store: Store, site_code: str | None = None, as_of: str | None = None
) -> Payload:
    sites.require_site_filter(store, site_code)
    day = date_or_today(as_of, "as_of")
    fresh_after = (day - timedelta(days=45)).isoformat()
    rows = store.fetch_all(
        "SELECT ldts_stores.code, ldts_stores.status, ldts_stores.medium,"
        " ldts_stores.capacity_wh, ldts_stores.reserve_floor_bp,"
        " ldts_stores.discharge_power_w, sites.code AS site_code,"
        " (SELECT stored_wh FROM ldts_readings"
        "   WHERE store_id = ldts_stores.id AND status = 'verified'"
        "   ORDER BY recorded_on DESC, id DESC LIMIT 1) AS stored_wh,"
        " (SELECT recorded_on FROM ldts_readings"
        "   WHERE store_id = ldts_stores.id AND status = 'verified'"
        "   ORDER BY recorded_on DESC, id DESC LIMIT 1) AS recorded_on,"
        " (SELECT COALESCE(SUM(power_w), 0) FROM ldts_dispatches"
        "   WHERE store_id = ldts_stores.id AND status = 'confirmed'"
        "   AND direction = 'charge'"
        "   AND starts_on <= ? AND ends_on > ?) AS charging_w,"
        " (SELECT COALESCE(SUM(power_w), 0) FROM ldts_dispatches"
        "   WHERE store_id = ldts_stores.id AND status = 'confirmed'"
        "   AND direction = 'discharge'"
        "   AND starts_on <= ? AND ends_on > ?) AS discharging_w,"
        " (SELECT COALESCE(SUM(energy_wh), 0) FROM ldts_dispatches"
        "   WHERE store_id = ldts_stores.id AND status = 'confirmed'"
        "   AND direction = 'discharge'"
        "   AND starts_on <= ? AND ends_on > ?) AS discharge_energy_wh,"
        " (SELECT code FROM ldts_campaigns"
        "   WHERE store_id = ldts_stores.id AND status = 'active'"
        "   AND starts_on <= ? AND ends_on > ?"
        "   ORDER BY starts_on, id LIMIT 1) AS campaign_code"
        " FROM ldts_stores"
        " JOIN sites ON sites.id = ldts_stores.site_id"
        " WHERE (? IS NULL OR sites.code = ?)"
        " ORDER BY ldts_stores.code",
        (
            day.isoformat(),
            day.isoformat(),
            day.isoformat(),
            day.isoformat(),
            day.isoformat(),
            day.isoformat(),
            day.isoformat(),
            day.isoformat(),
            site_code,
            site_code,
        ),
    )
    store_rows: list[Payload] = []
    for row in rows:
        capacity = int(row["capacity_wh"])
        floor = half_up_div(capacity * int(row["reserve_floor_bp"]), 10_000)
        stored = row["stored_wh"]
        stored_wh = int(stored) if stored is not None else None
        usable = max(0, stored_wh - floor) if stored_wh is not None else None
        stale = row["recorded_on"] is None or str(row["recorded_on"]) < fresh_after
        below_reserve = stored_wh is not None and stored_wh < floor
        over_committed = (
            usable is not None and int(row["discharge_energy_wh"]) > usable
        )
        active = str(row["status"]) == "active"
        concern = bool(active and (stale or below_reserve or over_committed))
        store_rows.append(
            {
                "store": row["code"],
                "site": row["site_code"],
                "status": row["status"],
                "medium": row["medium"],
                "capacity_wh": capacity,
                "reserve_floor_wh": floor,
                "stored_wh": stored_wh,
                "state_of_charge_bp": (
                    ratio_bp(stored_wh, capacity) if stored_wh is not None else None
                ),
                "usable_above_reserve_wh": usable,
                "headroom_wh": (
                    capacity - stored_wh if stored_wh is not None else None
                ),
                "recorded_on": row["recorded_on"],
                "charging_w": int(row["charging_w"]),
                "discharging_w": int(row["discharging_w"]),
                "discharge_energy_wh": int(row["discharge_energy_wh"]),
                "campaign": row["campaign_code"],
                "stale_reading": stale,
                "below_reserve": below_reserve,
                "over_committed": over_committed,
                "concern": concern,
            }
        )
    return {
        "as_of": day.isoformat(),
        "site": site_code,
        "store_count": len(store_rows),
        "active_count": entity.count_where(store_rows, "status", "active"),
        "concern_count": entity.count_flag(store_rows, "concern"),
        "capacity_wh": entity.total_of(store_rows, "capacity_wh"),
        "stored_wh": sum(
            int(r["stored_wh"]) for r in store_rows if r["stored_wh"] is not None
        ),
        "usable_above_reserve_wh": sum(
            int(r["usable_above_reserve_wh"])
            for r in store_rows
            if r["usable_above_reserve_wh"] is not None
        ),
        "charging_w": entity.total_of(store_rows, "charging_w"),
        "discharging_w": entity.total_of(store_rows, "discharging_w"),
        "has_ldts_concern": any(bool(r["concern"]) for r in store_rows),
        "stores": store_rows,
    }
