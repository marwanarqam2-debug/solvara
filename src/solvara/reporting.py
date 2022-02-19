"""Performance reporting: capacity factor, availability, specific yield.

All figures derive from recorded data only. Capacity factor is
generation over (operating rated power x window hours). Availability is
rated-weighted: 1 - sum(asset rated x outage seconds) / (total rated x
window seconds), counting only unplanned outages. Specific yield is
generation per installed kWp. Partial metering propagates as partial.
"""

from __future__ import annotations

from datetime import datetime

from solvara import metering
from solvara.render import Payload
from solvara.sites import get_site_row, list_sites, site_capacity
from solvara.store import Store
from solvara.timeutil import format_instant, overlap_seconds, parse_instant, require_period
from solvara.units import format_bp, format_kwh, ratio_bp


def site_performance(
    store: Store, *, site_code: str, start: datetime, end: datetime
) -> Payload:
    require_period(start, end, "report window")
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
    outage_rows = store.fetch_all(
        "SELECT outages.starts_at, outages.ends_at, assets.rated_power_w"
        " FROM outages JOIN assets ON assets.id = outages.asset_id"
        " WHERE assets.site_id = ? AND outages.planned = 0",
        (site["id"],),
    )
    weighted_outage = 0
    for row in outage_rows:
        outage_start = parse_instant(str(row["starts_at"]))
        outage_end = parse_instant(str(row["ends_at"])) if row["ends_at"] else end
        weighted_outage += int(row["rated_power_w"]) * overlap_seconds(
            outage_start, outage_end, start, end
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
        "from": format_instant(start),
        "to": format_instant(end),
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
    sites = [
        site_performance(store, site_code=str(site["code"]), start=start, end=end)
        for site in list_sites(store)
    ]
    return {
        "from": format_instant(start),
        "to": format_instant(end),
        "sites": sites,
        "generation_wh": sum(int(site["generation_wh"]) for site in sites),
        "export_wh": sum(int(site["export_wh"]) for site in sites),
        "import_wh": sum(int(site["import_wh"]) for site in sites),
        "partial": any(bool(site["partial"]) for site in sites),
    }
