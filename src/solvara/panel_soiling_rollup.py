"""Panel-soiling report assembly: batched fetch and rollups.

Per-station rows come from ``panel_soiling``; this module owns the
window, the three batched queries (stations, then every verified
measurement and completed campaign for them in two grouped
fetches, however many stations there are) and the totals/by-site
rollup. Draft and retired stations are excluded; suspended
stations are reported but never overdue, because their operations
are paused. Campaign totals count completed/settled campaigns at
sites with a reported station, once each, however many stations
they apply to.
"""

from __future__ import annotations

from solvara import batchfetch, entity, errors, sites
from solvara.panel_soiling import BASIS, applies, point, recovery, trend
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import parse_day
from solvara.units import format_kwh, mean_int


def _station_row(
    station: Row,
    points: list[Payload],
    campaigns: list[Row],
    start: str,
    end: str,
) -> Payload:
    trigger = int(station["trigger_loss_bp"])
    applicable = [c for c in campaigns if applies(c, station)]
    last_cleaning = applicable[-1] if applicable else None
    cleaned_on = str(last_cleaning["completed_on"]) if last_cleaning else None
    since_cleaning = [p for p in points if cleaned_on is None or str(p["recorded_on"]) > cleaned_on]
    trend_points = [p for p in since_cleaning if str(p["recorded_on"]) >= start]
    window_points = [p for p in points if str(p["recorded_on"]) >= start]
    latest = points[-1] if points else None
    exceedances = [p for p in since_cleaning if int(p["loss_bp"]) >= trigger]
    overdue = bool(
        station["status"] == "active"
        and latest is not None
        and int(latest["loss_bp"]) >= trigger
        and (cleaned_on is None or cleaned_on < str(latest["recorded_on"]))
    )
    episode_start: str | None = None
    if overdue:
        for entry in reversed(since_cleaning):
            if int(entry["loss_bp"]) < trigger:
                break
            episode_start = str(entry["recorded_on"])
    end_day = parse_day(end)
    row: Payload = {
        "station": station["code"],
        "site": station["site_code"],
        "asset": station["asset_code"],
        "status": station["status"],
        "kind": station["kind"],
        "trigger_loss_bp": trigger,
        "last_cleaning_campaign": last_cleaning["code"] if last_cleaning else None,
        "last_cleaning_on": cleaned_on,
        "days_since_cleaning": ((end_day - parse_day(cleaned_on)).days if cleaned_on else None),
        "never_cleaned": last_cleaning is None,
        "cleanings_in_window": sum(1 for c in applicable if str(c["completed_on"]) >= start),
        "latest_measurement": latest["measurement"] if latest else None,
        "latest_recorded_on": latest["recorded_on"] if latest else None,
        "latest_loss_bp": latest["loss_bp"] if latest else None,
        "latest_ratio_bp": latest["ratio_bp"] if latest else None,
        "days_since_measurement": (
            (end_day - parse_day(str(latest["recorded_on"]))).days if latest else None
        ),
        "exceeds_trigger": bool(latest is not None and int(latest["loss_bp"]) >= trigger),
        "unmeasured": latest is None,
        "exceedances_since_cleaning": len(exceedances),
        "first_exceedance_since_cleaning_on": (
            exceedances[0]["recorded_on"] if exceedances else None
        ),
        "overdue": overdue,
        "overdue_since": episode_start,
        "days_overdue": ((end_day - parse_day(episode_start)).days if episode_start else None),
        "window_measurements": len(window_points),
        "window_lost_yield_wh": entity.total_of(window_points, "lost_yield_wh"),
        "window_lost_yield_kwh": format_kwh(entity.total_of(window_points, "lost_yield_wh")),
        "window_mean_loss_bp": mean_int([int(p["loss_bp"]) for p in window_points]),
        "window_max_loss_bp": max((int(p["loss_bp"]) for p in window_points), default=None),
        "window_exceedance_count": sum(1 for p in window_points if int(p["loss_bp"]) >= trigger),
    }
    row.update(trend(trend_points))
    row.update(recovery(points, applicable, start, trigger))
    return row


def solar_soiling_report(
    store: Store,
    *,
    from_on: str,
    to_on: str,
    site_code: str | None = None,
) -> Payload:
    """Trend since last cleaning, overdue cleaning, measured recovery."""
    first, last = parse_day(from_on, "from"), parse_day(to_on, "to")
    if last < first:
        raise errors.ValidationError("to must not precede from", code="bad_period")
    start, end = first.isoformat(), last.isoformat()
    stations = store.fetch_all(
        "SELECT soiling_stations.*, sites.code AS site_code,"
        " assets.code AS asset_code FROM soiling_stations"
        " JOIN sites ON sites.id = soiling_stations.site_id"
        " LEFT JOIN assets ON assets.id = soiling_stations.asset_id"
        " WHERE (? IS NULL OR sites.code = ?)"
        " AND soiling_stations.status IN ('active','suspended')"
        " ORDER BY soiling_stations.code",
        sites.site_filter_params(store, site_code),
    )
    measurements = batchfetch.grouped(
        store,
        "SELECT station_id, code, recorded_on, clean_yield_wh,"
        " soiled_yield_wh, dust_density_milli_g_m2, rainfall_milli_mm"
        " FROM soiling_measurements",
        "soiling_measurements.station_id",
        [row["id"] for row in stations],
        key="station_id",
        tail=" AND status = 'verified' AND recorded_on <= ?"
        " ORDER BY station_id, recorded_on, code",
        params=(end,),
    )
    campaigns = batchfetch.grouped(
        store,
        "SELECT site_id, station_id, asset_id, code, completed_on,"
        " recovered_energy_wh FROM cleaning_campaigns",
        "cleaning_campaigns.site_id",
        [row["site_id"] for row in stations],
        key="site_id",
        tail=" AND status IN ('completed','settled') AND completed_on <= ?"
        " ORDER BY site_id, completed_on, code",
        params=(end,),
    )
    rows = [
        _station_row(
            station,
            [point(m) for m in measurements.get(station["id"], [])],
            campaigns.get(station["site_id"], []),
            start,
            end,
        )
        for station in stations
    ]
    window_campaigns = [
        campaign
        for group in campaigns.values()
        for campaign in group
        if str(campaign["completed_on"]) >= start
    ]
    claimed = sum(int(c["recovered_energy_wh"]) for c in window_campaigns)
    measured_rows = [r for r in rows if r["recovery_status"] == "measured"]
    measured_wh = entity.total_of(measured_rows, "measured_recovered_yield_wh")
    lost_wh = entity.total_of(rows, "window_lost_yield_wh")
    overdue_rows = sorted(
        (r for r in rows if r["overdue"]),
        key=lambda r: (-int(r["days_overdue"]), str(r["station"])),
    )
    by_site = entity.grouped_rows(
        rows,
        "site",
        lambda group: {
            "stations": len(group),
            "active": entity.count_where(group, "status", "active"),
            "overdue": entity.count_flag(group, "overdue"),
            "unmeasured": entity.count_flag(group, "unmeasured"),
            "never_cleaned": entity.count_flag(group, "never_cleaned"),
            "worsening": entity.count_where(group, "trend_direction", "worsening"),
            "mean_latest_loss_bp": mean_int(
                [int(r["latest_loss_bp"]) for r in group if r["latest_loss_bp"] is not None]
            ),
            "max_days_overdue": max(
                (int(r["days_overdue"]) for r in group if r["days_overdue"] is not None),
                default=None,
            ),
            "window_lost_yield_wh": entity.total_of(group, "window_lost_yield_wh"),
            "measured_recoveries": entity.count_where(group, "recovery_status", "measured"),
            "mean_recovered_ratio_bp": mean_int(
                [int(r["recovered_ratio_bp"]) for r in group if r["recovered_ratio_bp"] is not None]
            ),
        },
    )
    return {
        "from": start,
        "to": end,
        "site": site_code,
        "basis": BASIS,
        "station_count": len(rows),
        "active_count": entity.count_where(rows, "status", "active"),
        "suspended_count": entity.count_where(rows, "status", "suspended"),
        "overdue_count": len(overdue_rows),
        "overdue_stations": [r["station"] for r in overdue_rows],
        "has_overdue": bool(overdue_rows),
        "unmeasured_count": entity.count_flag(rows, "unmeasured"),
        "never_cleaned_count": entity.count_flag(rows, "never_cleaned"),
        "worsening_count": entity.count_where(rows, "trend_direction", "worsening"),
        "improving_count": entity.count_where(rows, "trend_direction", "improving"),
        "flat_count": entity.count_where(rows, "trend_direction", "flat"),
        "insufficient_trend_count": entity.count_where(
            rows, "trend_direction", "insufficient_data"
        ),
        "mean_latest_loss_bp": mean_int(
            [int(r["latest_loss_bp"]) for r in rows if r["latest_loss_bp"] is not None]
        ),
        "max_latest_loss_bp": max(
            (int(r["latest_loss_bp"]) for r in rows if r["latest_loss_bp"] is not None),
            default=None,
        ),
        "max_days_overdue": max(
            (int(r["days_overdue"]) for r in rows if r["days_overdue"] is not None),
            default=None,
        ),
        "window_measurements": entity.total_of(rows, "window_measurements"),
        "window_lost_yield_wh": lost_wh,
        "window_lost_yield_kwh": format_kwh(lost_wh),
        "window_exceedance_count": entity.total_of(rows, "window_exceedance_count"),
        "cleanings_in_window": len(window_campaigns),
        "claimed_recovered_energy_wh": claimed,
        "claimed_recovered_energy_kwh": format_kwh(claimed),
        "measured_recovery_count": len(measured_rows),
        "mean_recovered_ratio_bp": mean_int([int(r["recovered_ratio_bp"]) for r in measured_rows]),
        "measured_recovered_yield_wh": measured_wh,
        "measured_recovered_yield_kwh": format_kwh(measured_wh),
        "by_site": by_site,
        "stations": rows,
    }
