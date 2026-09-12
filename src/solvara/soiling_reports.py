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

from __future__ import annotations  # noqa: I001

from solvara import cleaning, entity, sites, trackers, validate
from solvara.render import Payload
from solvara.store import Store
from solvara.timeutil import day_window
from solvara.units import (
    format_cents,
    format_kwh,
    format_milliunits,
    half_up_div,
    mean_int,
    ratio_bp,
)

from solvara.soiling_reports_records import (
    loss_report as loss_report,
    cleaning_due_report as cleaning_due_report,
)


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
