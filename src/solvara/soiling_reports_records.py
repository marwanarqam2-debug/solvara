"""Soiling-loss, cleaning-economics and tracker-stow reporting.

Split from ``soiling_reports`` at the head seam: register constants, spec and read helpers
live here; mutations stay in ``soiling_reports``, which
import surface.
"""

from __future__ import annotations

from solvara import batchfetch, entity, sites, soiling, validate
from solvara.render import Payload
from solvara.store import Store
from solvara.timeutil import day_window, parse_day
from solvara.units import (
    format_kwh,
    mean_int,
)


def loss_report(
    store: Store,
    *,
    site_code: str | None = None,
    station_code: str | None = None,
    from_on: str | None = None,
    to_on: str | None = None,
) -> Payload:
    """Verified soiling loss by station, with trigger exceedances."""
    start, end = day_window(from_on, to_on)
    station = validate.optional_code(station_code, "station")
    rows = store.fetch_all(
        "SELECT soiling_measurements.*, soiling_stations.code AS station_code,"
        " soiling_stations.trigger_loss_bp AS trigger_loss_bp,"
        " sites.code AS site_code FROM soiling_measurements"
        " JOIN soiling_stations"
        " ON soiling_stations.id = soiling_measurements.station_id"
        " JOIN sites ON sites.id = soiling_stations.site_id"
        " WHERE (? IS NULL OR sites.code = ?)"
        " AND (? IS NULL OR soiling_stations.code = ?)"
        " AND soiling_measurements.status = 'verified'"
        " AND (? IS NULL OR soiling_measurements.recorded_on >= ?)"
        " AND (? IS NULL OR soiling_measurements.recorded_on <= ?)"
        " ORDER BY soiling_measurements.recorded_on, soiling_measurements.code",
        [*sites.site_filter_params(store, site_code), station, station, start, start, end, end],
    )
    measurements: list[Payload] = []
    for row in rows:
        loss = soiling.loss_bp(int(row["clean_yield_wh"]), int(row["soiled_yield_wh"]))
        measurements.append(
            {
                "measurement": row["code"],
                "station": row["station_code"],
                "site": row["site_code"],
                "recorded_on": row["recorded_on"],
                "method": row["method"],
                "loss_bp": loss,
                "trigger_loss_bp": int(row["trigger_loss_bp"]),
                "exceeds_trigger": loss >= int(row["trigger_loss_bp"]),
                "lost_yield_wh": int(row["clean_yield_wh"]) - int(row["soiled_yield_wh"]),
                "dust_density_milli_g_m2": int(row["dust_density_milli_g_m2"]),
                "rainfall_milli_mm": int(row["rainfall_milli_mm"]),
            }
        )
    by_station = entity.grouped_rows(
        measurements,
        "station",
        lambda group: {
            "site": group[0]["site"],
            "measurements": len(group),
            "mean_loss_bp": mean_int([int(m["loss_bp"]) for m in group]),
            "max_loss_bp": max(int(m["loss_bp"]) for m in group),
            "exceedance_count": entity.count_flag(group, "exceeds_trigger"),
            "lost_yield_wh": entity.total_of(group, "lost_yield_wh"),
        },
    )
    exceedances = entity.count_flag(measurements, "exceeds_trigger")
    lost_wh = entity.total_of(measurements, "lost_yield_wh")
    return {
        "from": start,
        "to": end,
        "verified_measurements": len(measurements),
        "mean_loss_bp": mean_int([int(m["loss_bp"]) for m in measurements]),
        "max_loss_bp": max((int(m["loss_bp"]) for m in measurements), default=None),
        "exceedance_count": exceedances,
        "has_exceedances": exceedances > 0,
        "lost_yield_wh": lost_wh,
        "lost_yield_kwh": format_kwh(lost_wh),
        "by_station": by_station,
        "measurements": measurements,
    }


def cleaning_due_report(
    store: Store,
    *,
    as_of: str,
    site_code: str | None = None,
    station_code: str | None = None,
) -> Payload:
    """Active stations whose latest verified loss demands cleaning.

    A station is due when its latest verified measurement at or
    before ``as_of`` is at or above its trigger and no campaign at
    the site has completed since that measurement. Stations with no
    verified measurement are reported separately — absence of
    evidence is not evidence of a clean array.
    """
    day = parse_day(as_of, "as_of")
    station = validate.optional_code(station_code, "station")
    rows = store.fetch_all(
        "SELECT soiling_stations.*, sites.code AS site_code"
        " FROM soiling_stations"
        " JOIN sites ON sites.id = soiling_stations.site_id"
        " WHERE (? IS NULL OR sites.code = ?)"
        " AND (? IS NULL OR soiling_stations.code = ?)"
        " AND soiling_stations.status = 'active'"
        " ORDER BY soiling_stations.code",
        [*sites.site_filter_params(store, site_code), station, station],
    )
    # Batched latest measurement per station and completed
    # campaigns per site: two queries total, not two per station.
    measurements = batchfetch.latest(
        store,
        "SELECT station_id, code, recorded_on, clean_yield_wh,"
        " soiled_yield_wh FROM soiling_measurements",
        "soiling_measurements.station_id",
        [row["id"] for row in rows],
        key="station_id",
        tail=" AND status = 'verified' AND recorded_on <= ?"
        " ORDER BY station_id, recorded_on DESC, code DESC",
        params=(day.isoformat(),),
    )
    campaigns = batchfetch.grouped(
        store,
        "SELECT site_id, code, completed_on FROM cleaning_campaigns",
        "cleaning_campaigns.site_id",
        [row["site_id"] for row in rows],
        key="site_id",
        tail=" AND status IN ('completed','settled') AND completed_on <= ?"
        " ORDER BY site_id, completed_on DESC",
        params=(day.isoformat(),),
    )
    stations: list[Payload] = []
    due_count = 0
    unmeasured = 0
    for row in rows:
        latest = measurements.get(row["id"])
        if latest is None:
            unmeasured += 1
            stations.append(
                {
                    "station": row["code"],
                    "site": row["site_code"],
                    "trigger_loss_bp": int(row["trigger_loss_bp"]),
                    "latest_measurement": None,
                    "latest_loss_bp": None,
                    "days_since_measurement": None,
                    "cleaned_since": False,
                    "due": False,
                }
            )
            continue
        loss = soiling.loss_bp(int(latest["clean_yield_wh"]), int(latest["soiled_yield_wh"]))
        cleaned = next(
            (
                campaign
                for campaign in campaigns.get(row["site_id"], [])
                if str(campaign["completed_on"]) >= str(latest["recorded_on"])
            ),
            None,
        )
        due = loss >= int(row["trigger_loss_bp"]) and cleaned is None
        due_count += 1 if due else 0
        stations.append(
            {
                "station": row["code"],
                "site": row["site_code"],
                "trigger_loss_bp": int(row["trigger_loss_bp"]),
                "latest_measurement": latest["code"],
                "latest_recorded_on": latest["recorded_on"],
                "latest_loss_bp": loss,
                "days_since_measurement": (day - parse_day(str(latest["recorded_on"]))).days,
                "cleaned_since": cleaned is not None,
                "last_cleaning_campaign": cleaned["code"] if cleaned else None,
                "due": due,
            }
        )
    return {
        "as_of": day.isoformat(),
        "station_count": len(stations),
        "due_count": due_count,
        "unmeasured_count": unmeasured,
        "has_due": due_count > 0,
        "stations": stations,
    }
