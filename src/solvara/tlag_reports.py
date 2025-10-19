"""Lagoon report: consent, exchange and generation state.

One batched scan over lagoons with their turbine fleet, active
sluice discharge and cycle history as of the report date. An
approved lagoon is a concern (exit 1 through the CLI) when its
target operating date has passed; an operating lagoon when it
has no commissioned turbine, its prism cannot exchange inside
half a tidal cycle, a sluice is under maintenance, no cycle
has closed in the last thirty-five days, or closed cycles
realised under seventy percent of prediction. Draft,
decommissioned and cancelled lagoons report without concerns;
they are not being run.
"""

from __future__ import annotations

from datetime import timedelta

from solvara import entity, sites
from solvara.render import Payload
from solvara.store import Store
from solvara.timeutil import date_or_today
from solvara.tlag_lagoons import MAX_EXCHANGE_SECONDS, exchange_seconds, prism_volume_m3
from solvara.units import ratio_bp

STALE_CYCLE_DAYS = 35
MIN_REALISATION_BP = 7000


def lagoon_report(
    store: Store, site_code: str | None = None, as_of: str | None = None
) -> Payload:
    sites.require_site_filter(store, site_code)
    day = date_or_today(as_of, "as_of")
    as_of_text = day.isoformat()
    recent_from = (day - timedelta(days=STALE_CYCLE_DAYS)).isoformat()
    rows = store.fetch_all(
        "SELECT tlag_lagoons.code, tlag_lagoons.status,"
        " tlag_lagoons.basin_area_milli_km2,"
        " tlag_lagoons.mean_range_milli_m,"
        " tlag_lagoons.grid_export_cap_w,"
        " tlag_lagoons.design_annual_wh,"
        " tlag_lagoons.target_operating_on,"
        " sites.code AS site_code,"
        " (SELECT COALESCE(SUM(rated_w), 0) FROM tlag_turbines"
        "   WHERE lagoon_id = tlag_lagoons.id AND status <> 'void')"
        "   AS turbine_capacity_w,"
        " (SELECT COUNT(*) FROM tlag_turbines"
        "   WHERE lagoon_id = tlag_lagoons.id"
        "   AND status = 'commissioned') AS commissioned_turbines,"
        " (SELECT COALESCE(SUM(discharge_milli_m3s), 0)"
        "   FROM tlag_sluices WHERE lagoon_id = tlag_lagoons.id"
        "   AND kind = 'sluice' AND status = 'active')"
        "   AS active_discharge_milli_m3s,"
        " (SELECT COUNT(*) FROM tlag_sluices"
        "   WHERE lagoon_id = tlag_lagoons.id"
        "   AND status = 'maintenance') AS sluices_in_maintenance,"
        " (SELECT COUNT(*) FROM tlag_cycles"
        "   WHERE lagoon_id = tlag_lagoons.id AND status = 'open')"
        "   AS open_cycles,"
        " (SELECT COUNT(*) FROM tlag_cycles"
        "   WHERE lagoon_id = tlag_lagoons.id AND status = 'closed'"
        "   AND closed_on >= ? AND closed_on <= ?) AS recent_cycles,"
        " (SELECT COALESCE(SUM(predicted_wh), 0) FROM tlag_cycles"
        "   WHERE lagoon_id = tlag_lagoons.id AND status = 'closed')"
        "   AS predicted_wh_total,"
        " (SELECT COALESCE(SUM(actual_wh), 0) FROM tlag_cycles"
        "   WHERE lagoon_id = tlag_lagoons.id AND status = 'closed')"
        "   AS actual_wh_total"
        " FROM tlag_lagoons"
        " JOIN sites ON sites.id = tlag_lagoons.site_id"
        " WHERE (? IS NULL OR sites.code = ?)"
        " ORDER BY tlag_lagoons.code",
        (recent_from, as_of_text, site_code, site_code),
    )
    lagoon_rows: list[Payload] = []
    for row in rows:
        status = str(row["status"])
        operating = status == "operating"
        prism = prism_volume_m3(
            int(row["basin_area_milli_km2"]), int(row["mean_range_milli_m"])
        )
        seconds = exchange_seconds(prism, int(row["active_discharge_milli_m3s"]))
        realisation = ratio_bp(int(row["actual_wh_total"]), int(row["predicted_wh_total"]))
        target_passed = status == "approved" and str(row["target_operating_on"]) < as_of_text
        no_commissioned = operating and not int(row["commissioned_turbines"])
        slow_exchange = operating and (seconds is None or seconds > MAX_EXCHANGE_SECONDS)
        sluice_maintenance = operating and int(row["sluices_in_maintenance"]) > 0
        stale_cycles = operating and not int(row["recent_cycles"])
        low_realisation = bool(
            operating
            and int(row["predicted_wh_total"]) > 0
            and realisation is not None
            and realisation < MIN_REALISATION_BP
        )
        concern = bool(
            target_passed
            or no_commissioned
            or slow_exchange
            or sluice_maintenance
            or stale_cycles
            or low_realisation
        )
        lagoon_rows.append(
            {
                "lagoon": row["code"],
                "site": row["site_code"],
                "status": status,
                "target_operating_on": row["target_operating_on"],
                "turbine_capacity_w": int(row["turbine_capacity_w"]),
                "grid_export_cap_w": int(row["grid_export_cap_w"]),
                "grid_headroom_w": int(row["grid_export_cap_w"])
                - int(row["turbine_capacity_w"]),
                "commissioned_turbines": int(row["commissioned_turbines"]),
                "active_discharge_milli_m3s": int(row["active_discharge_milli_m3s"]),
                "prism_volume_m3": prism,
                "exchange_seconds": seconds,
                "sluices_in_maintenance": int(row["sluices_in_maintenance"]),
                "open_cycles": int(row["open_cycles"]),
                "recent_cycles": int(row["recent_cycles"]),
                "predicted_wh_total": int(row["predicted_wh_total"]),
                "actual_wh_total": int(row["actual_wh_total"]),
                "realisation_bp": realisation,
                "target_passed": target_passed,
                "no_commissioned_turbine": no_commissioned,
                "slow_prism_exchange": slow_exchange,
                "sluice_in_maintenance": sluice_maintenance,
                "stale_cycles": stale_cycles,
                "low_realisation": low_realisation,
                "concern": concern,
            }
        )
    return {
        "as_of": as_of_text,
        "site": site_code,
        "lagoon_count": len(lagoon_rows),
        "operating_count": entity.count_where(lagoon_rows, "status", "operating"),
        "concern_count": entity.count_flag(lagoon_rows, "concern"),
        "turbine_capacity_w": entity.total_of(lagoon_rows, "turbine_capacity_w"),
        "actual_wh_total": entity.total_of(lagoon_rows, "actual_wh_total"),
        "has_tlag_concern": any(bool(r["concern"]) for r in lagoon_rows),
        "lagoons": lagoon_rows,
    }
