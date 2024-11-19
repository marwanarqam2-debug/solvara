"""Soiling-loss, cleaning-economics and tracker-stow reporting.

Loss reporting aggregates only verified measurements, so a recorded
but unchecked figure never flatters or damns a site. The
cleaning-due report judges every active station against its own
trigger: the latest verified loss at or above the trigger, with no
completed cleaning campaign at the site since that measurement, is
due — the station's stored promise read back, not a restated
threshold. Cleaning economics totals completed and settled
campaigns (cost against recovered value at the snapshotted price,
water per hectare, uneconomic campaigns named), and the stow report
totals completed stow duration and lost energy by fleet and reason
with still-open stows flagged. Reports exit 1 while bad news
stands: trigger exceedances, due stations, uneconomic campaigns or
open stows.
"""

from __future__ import annotations

from solvara import batchfetch, cleaning, entity, sites, soiling, trackers, validate
from solvara.render import Payload
from solvara.store import Store
from solvara.timeutil import day_window, parse_day
from solvara.units import (
    format_cents,
    format_kwh,
    format_milliunits,
    half_up_div,
    mean_int,
    ratio_bp,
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


def cleaning_economics_report(
    store: Store,
    *,
    site_code: str | None = None,
    method: str | None = None,
    from_on: str | None = None,
    to_on: str | None = None,
) -> Payload:
    """Cost versus recovered value for completed/settled campaigns."""
    start, end = day_window(from_on, to_on)
    checked = validate.optional_choice(method, cleaning.CAMPAIGN_METHODS, "method")
    rows = store.fetch_all(
        "SELECT cleaning_campaigns.*, sites.code AS site_code,"
        " cleaning_robots.code AS robot_code FROM cleaning_campaigns"
        " JOIN sites ON sites.id = cleaning_campaigns.site_id"
        " LEFT JOIN cleaning_robots"
        " ON cleaning_robots.id = cleaning_campaigns.robot_id"
        " WHERE (? IS NULL OR sites.code = ?)"
        " AND (? IS NULL OR cleaning_campaigns.method = ?)"
        " AND cleaning_campaigns.status IN ('completed','settled')"
        " AND (? IS NULL OR cleaning_campaigns.completed_on >= ?)"
        " AND (? IS NULL OR cleaning_campaigns.completed_on <= ?)"
        " ORDER BY cleaning_campaigns.completed_on, cleaning_campaigns.code",
        [*sites.site_filter_params(store, site_code), checked, checked, start, start, end, end],
    )
    campaigns: list[Payload] = []
    for row in rows:
        economics = cleaning.campaign_economics(row)
        campaigns.append(
            {
                "campaign": row["code"],
                "site": row["site_code"],
                "robot": row["robot_code"],
                "method": row["method"],
                "status": row["status"],
                "completed_on": row["completed_on"],
                "cleaned_area_milli_ha": int(row["cleaned_area_milli_ha"]),
                "water_used_milli_l": int(row["water_used_milli_l"]),
                "cost_cents": int(row["cost_cents"]),
                "recovered_energy_wh": int(row["recovered_energy_wh"]),
                **economics,
            }
        )
    by_method = entity.grouped_rows(
        campaigns,
        "method",
        lambda group: {
            "campaigns": len(group),
            "cleaned_area_milli_ha": entity.total_of(group, "cleaned_area_milli_ha"),
            "water_used_milli_l": entity.total_of(group, "water_used_milli_l"),
            "cost_cents": entity.total_of(group, "cost_cents"),
            "recovered_value_cents": entity.total_of(group, "recovered_value_cents"),
            "net_benefit_cents": entity.total_of(group, "net_benefit_cents"),
        },
    )
    cost = entity.total_of(campaigns, "cost_cents")
    value = entity.total_of(campaigns, "recovered_value_cents")
    water = entity.total_of(campaigns, "water_used_milli_l")
    cleaned_area = entity.total_of(campaigns, "cleaned_area_milli_ha")
    recovered_wh = entity.total_of(campaigns, "recovered_energy_wh")
    uneconomic = [str(c["campaign"]) for c in campaigns if not c["worthwhile"]]
    return {
        "from": start,
        "to": end,
        "campaign_count": len(campaigns),
        "settled_count": entity.count_where(campaigns, "status", "settled"),
        "cleaned_area_milli_ha": cleaned_area,
        "cleaned_area_ha": format_milliunits(cleaned_area),
        "water_used_milli_l": water,
        "water_used_l": format_milliunits(water),
        "water_per_ha_milli_l": (half_up_div(water * 1000, cleaned_area) if cleaned_area else None),
        "cost_cents": cost,
        "cost_usd": format_cents(cost),
        "recovered_energy_wh": recovered_wh,
        "recovered_energy_kwh": format_kwh(recovered_wh),
        "recovered_value_cents": value,
        "recovered_value_usd": format_cents(value),
        "net_benefit_cents": value - cost,
        "net_benefit_usd": format_cents(value - cost),
        "payback_bp": ratio_bp(value, cost),
        "uneconomic_campaigns": uneconomic,
        "has_uneconomic": bool(uneconomic),
        "by_method": by_method,
        "campaigns": campaigns,
    }


def tracker_stow_report(
    store: Store,
    *,
    site_code: str | None = None,
    fleet_code: str | None = None,
    reason: str | None = None,
) -> Payload:
    """Completed stow duration/loss by fleet and reason; open flagged."""
    fleet = validate.optional_code(fleet_code, "fleet")
    checked = validate.optional_choice(reason, trackers.STOW_REASONS, "reason")
    rows = store.fetch_all(
        "SELECT tracker_stow_events.*, tracker_fleets.code AS fleet_code,"
        " tracker_fleets.rated_power_w AS fleet_rated_power_w,"
        " tracker_fleets.stow_wind_tenths_ms AS fleet_stow_wind_tenths_ms,"
        " sites.code AS site_code FROM tracker_stow_events"
        " JOIN tracker_fleets ON tracker_fleets.id = tracker_stow_events.fleet_id"
        " JOIN sites ON sites.id = tracker_fleets.site_id"
        " WHERE (? IS NULL OR sites.code = ?)"
        " AND (? IS NULL OR tracker_fleets.code = ?)"
        " AND (? IS NULL OR tracker_stow_events.reason = ?)"
        " AND tracker_stow_events.status != 'cancelled'"
        " ORDER BY tracker_stow_events.starts_at, tracker_stow_events.code",
        [*sites.site_filter_params(store, site_code), fleet, fleet, checked, checked],
    )
    events: list[Payload] = []
    for row in rows:
        presented = trackers.present_stow(store, row)
        events.append(
            {
                "event": row["code"],
                "fleet": row["fleet_code"],
                "site": row["site_code"],
                "reason": row["reason"],
                "status": row["status"],
                "starts_at": row["starts_at"],
                "ends_at": row["ends_at"],
                "duration_minutes": presented["duration_minutes"],
                "peak_wind_tenths_ms": int(row["peak_wind_tenths_ms"]),
                "lost_energy_wh": row["lost_energy_wh"],
                "loss_share_bp": presented["loss_share_bp"],
            }
        )
    completed = [e for e in events if e["status"] == "completed"]
    open_events = [str(e["event"]) for e in events if e["status"] == "active"]
    by_reason = entity.grouped_rows(
        completed,
        "reason",
        lambda group: {
            "events": len(group),
            "duration_minutes": entity.total_of(group, "duration_minutes"),
            "lost_energy_wh": entity.total_of(group, "lost_energy_wh"),
        },
    )
    by_fleet = entity.grouped_rows(
        completed,
        "fleet",
        lambda group: {
            "site": group[0]["site"],
            "events": len(group),
            "duration_minutes": entity.total_of(group, "duration_minutes"),
            "lost_energy_wh": entity.total_of(group, "lost_energy_wh"),
            "mean_loss_share_bp": mean_int(
                [int(e["loss_share_bp"]) for e in group if e["loss_share_bp"] is not None]
            ),
        },
    )
    lost_wh = entity.total_of(completed, "lost_energy_wh")
    if not events and fleet is not None:
        # A named fleet with no events is a valid empty answer only
        # when the fleet exists; otherwise it is a typo.
        trackers.fleet_row(store, fleet)
    return {
        "event_count": len(events),
        "completed_count": len(completed),
        "open_count": len(open_events),
        "open_events": open_events,
        "has_open": bool(open_events),
        "duration_minutes": entity.total_of(completed, "duration_minutes"),
        "lost_energy_wh": lost_wh,
        "lost_energy_kwh": format_kwh(lost_wh),
        "by_reason": by_reason,
        "by_fleet": by_fleet,
        "events": events,
    }
