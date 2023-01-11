"""Performance reporting: capacity factor, availability, specific yield.

All figures derive from recorded data only. Capacity factor is
generation over (operating rated power x window hours). Availability is
rated-weighted: 1 - sum(asset rated x outage seconds) / (total rated x
window seconds), counting only unplanned outages. Specific yield is
generation per installed kWp. Partial metering propagates as partial.
Asset availability, MTBF/MTTR and the outage Pareto share one outage
window query, clipped to the report window, so every report agrees.
Lost-energy figures are labelled estimates (rated power x duration).
"""

from __future__ import annotations

from datetime import datetime

from solvara import metering
from solvara.assets import get_asset_row
from solvara.render import Payload
from solvara.sites import get_site_row, list_sites, site_capacity
from solvara.store import Store
from solvara.timeutil import format_instant, overlap_seconds, parse_instant, window_stamps
from solvara.units import format_bp, format_kwh, ratio_bp


def outage_windows(
    store: Store,
    *,
    start: datetime,
    end: datetime,
    site_id: int | None = None,
    asset_id: int | None = None,
) -> list[Payload]:
    """Outages overlapping the window, with clipped overlap seconds."""
    rows = store.fetch_all(
        "SELECT outages.code, outages.starts_at, outages.ends_at, outages.cause,"
        " outages.planned, assets.code AS asset_code, assets.rated_power_w,"
        " sites.code AS site_code FROM outages"
        " JOIN assets ON assets.id = outages.asset_id"
        " JOIN sites ON sites.id = assets.site_id"
        " WHERE outages.starts_at < ? AND (? < outages.ends_at OR outages.ends_at IS NULL)"
        " AND (? IS NULL OR assets.site_id = ?) AND (? IS NULL OR outages.asset_id = ?)"
        " ORDER BY outages.starts_at, outages.code",
        (format_instant(end), format_instant(start), site_id, site_id, asset_id, asset_id),
    )
    windows: list[Payload] = []
    for row in rows:
        outage_start = parse_instant(str(row["starts_at"]))
        outage_end = parse_instant(str(row["ends_at"])) if row["ends_at"] else end
        windows.append(
            {
                "code": row["code"],
                "asset": row["asset_code"],
                "site": row["site_code"],
                "cause": row["cause"],
                "planned": bool(row["planned"]),
                "starts_at": row["starts_at"],
                "ends_at": row["ends_at"],
                "open": row["ends_at"] is None,
                "overlap_seconds": overlap_seconds(outage_start, outage_end, start, end),
                "rated_power_w": int(row["rated_power_w"]),
            }
        )
    return windows


def site_performance(store: Store, *, site_code: str, start: datetime, end: datetime) -> Payload:
    start_stamp, end_stamp = window_stamps(start, end, "report window")
    site = get_site_row(store, site_code)
    capacity = site_capacity(store, site_code)
    operating_w = int(capacity["operating_rated_w"])
    installed_w = int(capacity["installed_rated_w"])
    seconds = int((end - start).total_seconds())
    generation = metering.energy_between(
        store, site_code=site_code, kind="generation", start=start, end=end
    )
    export = metering.energy_between(
        store, site_code=site_code, kind="export", start=start, end=end
    )
    imported = metering.energy_between(
        store, site_code=site_code, kind="import", start=start, end=end
    )
    generation_wh = int(generation["energy_wh"])
    max_wh = operating_w * seconds // 3600
    capacity_factor_bp = ratio_bp(generation_wh, max_wh) if max_wh else None
    specific_yield = (
        generation_wh * 1000 // installed_w if installed_w else None
    )  # Wh per kWp, integer
    weighted_outage = sum(
        int(window["rated_power_w"]) * int(window["overlap_seconds"])
        for window in outage_windows(store, start=start, end=end, site_id=int(site["id"]))
        if not window["planned"]
    )
    availability_bp = (
        ratio_bp(installed_w * seconds - weighted_outage, installed_w * seconds)
        if installed_w
        else None
    )
    open_faults = store.fetch_one(
        "SELECT COUNT(*) AS n FROM faults JOIN assets ON assets.id = faults.asset_id"
        " WHERE assets.site_id = ? AND faults.status != 'resolved'",
        (site["id"],),
    )
    open_work = store.fetch_one(
        "SELECT COUNT(*) AS n FROM work_orders JOIN assets ON assets.id = work_orders.asset_id"
        " WHERE assets.site_id = ? AND work_orders.status IN ('open','in_progress','on_hold')",
        (site["id"],),
    )
    partial = bool(generation["partial"] or export["partial"] or imported["partial"])
    return {
        "site": site["code"],
        "from": start_stamp,
        "to": end_stamp,
        "operating_rated_w": operating_w,
        "installed_rated_w": installed_w,
        "generation_wh": generation_wh,
        "generation_kwh": format_kwh(generation_wh),
        "export_wh": int(export["energy_wh"]),
        "import_wh": int(imported["energy_wh"]),
        "capacity_factor_bp": capacity_factor_bp,
        "capacity_factor": format_bp(capacity_factor_bp),
        "availability_bp": availability_bp,
        "availability": format_bp(availability_bp),
        "specific_yield_wh_per_kwp": specific_yield,
        "open_faults": int(open_faults["n"]) if open_faults else 0,
        "open_work_orders": int(open_work["n"]) if open_work else 0,
        "partial": partial,
    }


def fleet_performance(store: Store, *, start: datetime, end: datetime) -> Payload:
    start_stamp, end_stamp = window_stamps(start, end, "report window")
    sites = [
        site_performance(store, site_code=str(site["code"]), start=start, end=end)
        for site in list_sites(store)
    ]
    return {
        "from": start_stamp,
        "to": end_stamp,
        "sites": sites,
        "generation_wh": sum(int(site["generation_wh"]) for site in sites),
        "export_wh": sum(int(site["export_wh"]) for site in sites),
        "import_wh": sum(int(site["import_wh"]) for site in sites),
        "partial": any(bool(site["partial"]) for site in sites),
    }


def asset_performance(store: Store, *, asset_code: str, start: datetime, end: datetime) -> Payload:
    """One asset: availability, MTBF/MTTR, faults and open work."""
    start_stamp, end_stamp = window_stamps(start, end, "report window")
    asset = get_asset_row(store, asset_code)
    seconds = int((end - start).total_seconds())
    windows = outage_windows(store, start=start, end=end, asset_id=int(asset["id"]))
    unplanned = [window for window in windows if not window["planned"]]
    planned = [window for window in windows if window["planned"]]
    downtime = sum(int(window["overlap_seconds"]) for window in unplanned)
    closed = [window for window in unplanned if not window["open"]]
    availability_bp = ratio_bp(seconds - downtime, seconds)
    faults = store.fetch_one(
        "SELECT COUNT(*) AS total,"
        " SUM(CASE WHEN status != 'resolved' THEN 1 ELSE 0 END) AS open_count"
        " FROM faults WHERE asset_id = ?",
        (asset["id"],),
    )
    open_work = store.fetch_one(
        "SELECT COUNT(*) AS n FROM work_orders WHERE asset_id = ?"
        " AND status IN ('open','in_progress','on_hold')",
        (asset["id"],),
    )
    return {
        "asset": asset["code"],
        "site": asset["site_code"],
        "kind": asset["kind"],
        "status": asset["status"],
        "rated_power_w": int(asset["rated_power_w"]),
        "from": start_stamp,
        "to": end_stamp,
        "window_seconds": seconds,
        "unplanned_outages": len(unplanned),
        "planned_outages": len(planned),
        "open_outages": sum(1 for window in windows if window["open"]),
        "downtime_seconds": downtime,
        "planned_downtime_seconds": sum(int(window["overlap_seconds"]) for window in planned),
        "availability_bp": availability_bp,
        "availability": format_bp(availability_bp),
        "mtbf_seconds": (seconds - downtime) // len(unplanned) if unplanned else None,
        "mttr_seconds": (
            sum(int(window["overlap_seconds"]) for window in closed) // len(closed)
            if closed
            else None
        ),
        "estimated_lost_wh": int(asset["rated_power_w"]) * downtime // 3600,
        "faults": int(faults["total"]) if faults else 0,
        "open_faults": int(faults["open_count"] or 0) if faults else 0,
        "open_work_orders": int(open_work["n"]) if open_work else 0,
    }


def outage_report(
    store: Store, *, start: datetime, end: datetime, site_code: str | None = None
) -> Payload:
    """Outage Pareto by cause and asset over the window."""
    start_stamp, end_stamp = window_stamps(start, end, "report window")
    site_id = int(get_site_row(store, site_code)["id"]) if site_code else None
    windows = outage_windows(store, start=start, end=end, site_id=site_id)
    by_cause: dict[str, dict[str, int]] = {}
    by_asset: dict[str, dict[str, int]] = {}
    for window in windows:
        for bucket, key in ((by_cause, str(window["cause"])), (by_asset, str(window["asset"]))):
            entry = bucket.setdefault(
                key, {"outages": 0, "overlap_seconds": 0, "estimated_lost_wh": 0}
            )
            entry["outages"] += 1
            entry["overlap_seconds"] += int(window["overlap_seconds"])
            if not window["planned"]:
                entry["estimated_lost_wh"] += (
                    int(window["rated_power_w"]) * int(window["overlap_seconds"]) // 3600
                )
    unplanned = [window for window in windows if not window["planned"]]
    return {
        "from": start_stamp,
        "to": end_stamp,
        "site": site_code,
        "outages": len(windows),
        "unplanned_outages": len(unplanned),
        "planned_outages": len(windows) - len(unplanned),
        "open_outages": sum(1 for window in windows if window["open"]),
        "downtime_seconds": sum(int(window["overlap_seconds"]) for window in unplanned),
        "estimated_lost_wh": sum(entry["estimated_lost_wh"] for entry in by_cause.values()),
        "estimate": True,
        "by_cause": [
            {"cause": cause, **values}
            for cause, values in sorted(
                by_cause.items(), key=lambda item: -item[1]["overlap_seconds"]
            )
        ],
        "by_asset": [
            {"asset": asset, **values}
            for asset, values in sorted(
                by_asset.items(), key=lambda item: -item[1]["overlap_seconds"]
            )
        ],
    }
