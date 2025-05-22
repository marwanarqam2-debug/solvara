"""Nexus portfolio report: water, energy and solar share per system.

One batched scan over systems with their latest verified balance,
verified irrigation and energy inside the trailing thirty days,
confirmed pumping covering the as-of date and any active
seasonal allocation covering the date. An active
system is a concern (exit 1 through the CLI) when its verified
balance is missing or stale (over fourteen days), the latest
balance irrigated over the daily budget or missed the solar
target, storage has fallen under a day of budget, or trailing
thirty-day verified usage alone has passed the active
allocation's water or energy budget. Draft, suspended and retired systems report
without raising concerns; they commit no water.
"""

from __future__ import annotations

from datetime import timedelta

from solvara import entity, sites
from solvara.render import Payload
from solvara.store import Store
from solvara.timeutil import date_or_today
from solvara.units import ratio_bp


def nexus_report(
    store: Store, site_code: str | None = None, as_of: str | None = None
) -> Payload:
    sites.require_site_filter(store, site_code)
    day = date_or_today(as_of, "as_of")
    fresh_after = (day - timedelta(days=14)).isoformat()
    window_start = (day - timedelta(days=30)).isoformat()
    rows = store.fetch_all(
        "SELECT avnx_systems.code, avnx_systems.status,"
        " avnx_systems.water_source, avnx_systems.daily_budget_litres,"
        " avnx_systems.storage_capacity_litres,"
        " avnx_systems.target_solar_share_bp, sites.code AS site_code,"
        " (SELECT recorded_on FROM avnx_balances"
        "   WHERE system_id = avnx_systems.id AND status = 'verified'"
        "   ORDER BY recorded_on DESC, id DESC LIMIT 1) AS recorded_on,"
        " (SELECT storage_litres FROM avnx_balances"
        "   WHERE system_id = avnx_systems.id AND status = 'verified'"
        "   ORDER BY recorded_on DESC, id DESC LIMIT 1) AS storage_litres,"
        " (SELECT irrigation_litres FROM avnx_balances"
        "   WHERE system_id = avnx_systems.id AND status = 'verified'"
        "   ORDER BY recorded_on DESC, id DESC LIMIT 1) AS irrigation_litres,"
        " (SELECT energy_wh FROM avnx_balances"
        "   WHERE system_id = avnx_systems.id AND status = 'verified'"
        "   ORDER BY recorded_on DESC, id DESC LIMIT 1) AS latest_energy_wh,"
        " (SELECT solar_wh FROM avnx_balances"
        "   WHERE system_id = avnx_systems.id AND status = 'verified'"
        "   ORDER BY recorded_on DESC, id DESC LIMIT 1) AS latest_solar_wh,"
        " (SELECT COALESCE(SUM(irrigation_litres), 0) FROM avnx_balances"
        "   WHERE system_id = avnx_systems.id AND status = 'verified'"
        "   AND recorded_on > ? AND recorded_on <= ?) AS window_water_litres,"
        " (SELECT COALESCE(SUM(energy_wh), 0) FROM avnx_balances"
        "   WHERE system_id = avnx_systems.id AND status = 'verified'"
        "   AND recorded_on > ? AND recorded_on <= ?) AS window_energy_wh,"
        " (SELECT COALESCE(SUM(solar_wh), 0) FROM avnx_balances"
        "   WHERE system_id = avnx_systems.id AND status = 'verified'"
        "   AND recorded_on > ? AND recorded_on <= ?) AS window_solar_wh,"
        " (SELECT COALESCE(SUM(water_litres), 0) FROM avnx_pumping_runs"
        "   WHERE system_id = avnx_systems.id"
        "   AND status IN ('confirmed','completed') AND run_on = ?)"
        "   AS pumping_litres,"
        " (SELECT code FROM avnx_allocations"
        "   WHERE system_id = avnx_systems.id AND status = 'active'"
        "   AND starts_on <= ? AND ends_on > ?"
        "   ORDER BY starts_on, id LIMIT 1) AS allocation_code,"
        " (SELECT water_budget_litres FROM avnx_allocations"
        "   WHERE system_id = avnx_systems.id AND status = 'active'"
        "   AND starts_on <= ? AND ends_on > ?"
        "   ORDER BY starts_on, id LIMIT 1) AS alloc_water_litres,"
        " (SELECT energy_budget_wh FROM avnx_allocations"
        "   WHERE system_id = avnx_systems.id AND status = 'active'"
        "   AND starts_on <= ? AND ends_on > ?"
        "   ORDER BY starts_on, id LIMIT 1) AS alloc_energy_wh,"
        " FROM avnx_systems"
        " JOIN sites ON sites.id = avnx_systems.site_id"
        " WHERE (? IS NULL OR sites.code = ?)"
        " ORDER BY avnx_systems.code",
        (
            window_start,
            day.isoformat(),
            window_start,
            day.isoformat(),
            window_start,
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
    system_rows: list[Payload] = []
    for row in rows:
        budget = int(row["daily_budget_litres"])
        storage = row["storage_litres"]
        storage_litres = int(storage) if storage is not None else None
        irrigation = row["irrigation_litres"]
        latest_energy = int(row["latest_energy_wh"] or 0)
        latest_solar = int(row["latest_solar_wh"] or 0)
        window_energy = int(row["window_energy_wh"])
        window_solar = int(row["window_solar_wh"])
        alloc_water = row["alloc_water_litres"]
        alloc_energy = row["alloc_energy_wh"]
        stale = row["recorded_on"] is None or str(row["recorded_on"]) < fresh_after
        over_budget = irrigation is not None and int(irrigation) > budget
        solar_missed = latest_energy > 0 and (ratio_bp(latest_solar, latest_energy) or 0) < int(
            row["target_solar_share_bp"]
        )
        low_storage = storage_litres is not None and storage_litres < budget
        alloc_exceeded = bool(
            alloc_water is not None
            and (
                int(row["window_water_litres"]) > int(alloc_water)
                or window_energy > int(alloc_energy or 0)
            )
        )
        active = str(row["status"]) == "active"
        concern = bool(
            active and (stale or over_budget or solar_missed or low_storage or alloc_exceeded)
        )
        system_rows.append(
            {
                "system": row["code"],
                "site": row["site_code"],
                "status": row["status"],
                "water_source": row["water_source"],
                "daily_budget_litres": budget,
                "recorded_on": row["recorded_on"],
                "storage_litres": storage_litres,
                "storage_fill_bp": ratio_bp(
                    storage_litres or 0, int(row["storage_capacity_litres"])
                )
                if storage_litres is not None
                else None,
                "window_water_litres": int(row["window_water_litres"]),
                "window_energy_wh": window_energy,
                "window_solar_wh": window_solar,
                "window_solar_share_bp": ratio_bp(window_solar, window_energy),
                "pumping_litres": int(row["pumping_litres"]),
                "allocation": row["allocation_code"],
                "allocation_water_litres": alloc_water,
                "allocation_energy_wh": alloc_energy,
                "stale_balance": stale,
                "over_budget": over_budget,
                "solar_target_missed": solar_missed,
                "low_storage": low_storage,
                "allocation_exceeded": alloc_exceeded,
                "concern": concern,
            }
        )
    return {
        "as_of": day.isoformat(),
        "site": site_code,
        "system_count": len(system_rows),
        "active_count": entity.count_where(system_rows, "status", "active"),
        "concern_count": entity.count_flag(system_rows, "concern"),
        "window_water_litres": entity.total_of(system_rows, "window_water_litres"),
        "window_energy_wh": entity.total_of(system_rows, "window_energy_wh"),
        "window_solar_wh": entity.total_of(system_rows, "window_solar_wh"),
        "has_avnx_concern": any(bool(r["concern"]) for r in system_rows),
        "systems": system_rows,
    }
