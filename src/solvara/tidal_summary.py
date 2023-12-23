"""Wave and tidal fleet summary: capacity and subsea health rollup."""

from __future__ import annotations

from solvara import entity, sites, tidal, tidal_reports
from solvara.render import Payload
from solvara.store import Store
from solvara.timeutil import parse_day
from solvara.units import format_kw


def summary_report(store: Store, *, as_of: str, site_code: str | None = None) -> Payload:
    """Fleet rollup: capacity, subsea health and verified energy."""
    day = parse_day(as_of, "as_of")
    params = sites.site_filter_params(store, site_code)
    devices = store.fetch_all(
        "SELECT tidal_devices.*, sites.code AS site_code,"
        " assets.code AS asset_code FROM tidal_devices"
        " JOIN sites ON sites.id = tidal_devices.site_id"
        " LEFT JOIN assets ON assets.id = tidal_devices.asset_id"
        " WHERE (? IS NULL OR sites.code = ?) ORDER BY tidal_devices.code",
        params,
    )
    presented = [tidal.present_device(store, row) for row in devices]
    active = [d for d in presented if d["status"] == "active"]
    rated_w = entity.total_of(active, "rated_power_w")
    inspections = tidal_reports.inspection_report(store, as_of=day.isoformat(), site_code=site_code)
    cleaning = tidal_reports.cleaning_report(store, as_of=day.isoformat(), site_code=site_code)
    availability = tidal_reports.availability_report(store, site_code=site_code)
    resource = tidal_reports.resource_report(store, site_code=site_code)
    faulted = entity.total_of(presented, "faulted_cables")
    return {
        "as_of": day.isoformat(),
        "device_count": len(presented),
        "active_count": len(active),
        "maintenance_count": entity.count_where(presented, "status", "maintenance"),
        "retired_count": entity.count_where(presented, "status", "retired"),
        "active_rated_power_w": rated_w,
        "active_rated_kw": format_kw(rated_w),
        "faulted_cables": faulted,
        "open_windows": entity.total_of(presented, "open_windows"),
        "scheduled_inspections": entity.total_of(presented, "scheduled_inspections"),
        "overdue_inspections": inspections["overdue_count"],
        "failed_inspections": len(inspections["failed_inspections"]),
        "due_cleanings": cleaning["due_count"],
        "verified_net_wh": availability["net_energy_wh"],
        "verified_net_kwh": availability["net_energy_kwh"],
        "time_availability_bp": availability["time_availability_bp"],
        "forecast_ratio_bp": resource["forecast_ratio_bp"],
        "has_attention": bool(
            faulted
            or inspections["has_attention"]
            or cleaning["has_due"]
            or availability["has_below_target"]
        ),
        "by_kind": entity.grouped_rows(
            presented,
            "kind",
            lambda group: {
                "devices": len(group),
                "active": entity.count_where(group, "status", "active"),
                "rated_power_w": entity.total_of(group, "rated_power_w"),
                "verified_net_wh": entity.total_of(group, "verified_net_wh"),
            },
        ),
        "devices": presented,
    }
