"""Station report: one batched battery-swap network scan.

The report is one scan as of a date over every station
(optionally one vehicle kind): approved pack lots allocated,
swaps with verified energy handed over and the latest
turnaround grade, safety checks with the latest health, and
the age of the latest record of each kind. An active station
is a concern (exit 1 through the CLI) when a swap or check
has failed, any record sits unverified, no approved lot is
allocated, no swap is on record or the last one is older than
the swap cadence, check evidence is missing or stale, or the
latest check grades watch or stop. Draft, suspended and
retired stations report without concerns: they are not
swapping, so their state is information, not an alarm. Child
rows are fetched in three grouped scans keyed by station, not
a query per station.
"""

from __future__ import annotations

from solvara import bswap_stations as stations
from solvara import validate
from solvara.render import Payload
from solvara.report_rows import (
    age_days,
    count_flag,
    count_where,
    grouper,
    share_bp,
    total_of,
)
from solvara.store import Store
from solvara.timeutil import date_or_today

SWAP_CADENCE_DAYS = 30
CHECK_CADENCE_DAYS = 90


_by_station = grouper("station_id")


def station_report(
    store: Store,
    *,
    vehicle_kind: str | None = None,
    as_of: str | None = None,
) -> Payload:
    chosen = validate.optional_choice(vehicle_kind, stations.VEHICLE_KINDS, "vehicle_kind")
    day = date_or_today(as_of, "as_of")
    rows = store.fetch_all(
        "SELECT bswap_stations.*, sites.code AS site_code"
        " FROM bswap_stations"
        " JOIN sites ON sites.id = bswap_stations.site_id"
        " WHERE (? IS NULL OR bswap_stations.vehicle_kind = ?)"
        " ORDER BY bswap_stations.code",
        (chosen, chosen),
    )
    lots = _by_station(
        store.fetch_all(
            "SELECT * FROM bswap_pack_lots WHERE status = 'approved'" " ORDER BY received_on, code"
        )
    )
    swaps = _by_station(
        store.fetch_all(
            "SELECT * FROM bswap_swaps WHERE status <> 'void' ORDER BY swapped_on, code"
        )
    )
    checks = _by_station(
        store.fetch_all(
            "SELECT * FROM bswap_checks WHERE status <> 'void' ORDER BY checked_on, code"
        )
    )
    presented: list[Payload] = []
    for row in rows:
        station_id = int(row["id"])
        own_lots = lots.get(station_id, [])
        own_swaps = swaps.get(station_id, [])
        own_checks = checks.get(station_id, [])
        verified = [swap for swap in own_swaps if swap["status"] == "verified"]
        energy = sum(int(swap["energy_kwh_milli"]) for swap in verified)
        unverified = sum(1 for child in (*own_swaps, *own_checks) if child["status"] == "recorded")
        failed_swaps = sum(1 for swap in own_swaps if swap["result"] == "fail")
        failed_checks = sum(1 for check in own_checks if check["result"] == "fail")
        last_swap = own_swaps[-1] if own_swaps else None
        last_check = own_checks[-1] if own_checks else None
        swap_age = age_days(day, last_swap["swapped_on"] if last_swap else None, "swapped_on")
        check_age = age_days(day, last_check["checked_on"] if last_check else None)
        reasons: list[str] = []
        if row["status"] == "active":
            if failed_swaps:
                reasons.append("swap_failed")
            if failed_checks:
                reasons.append("check_failed")
            if unverified:
                reasons.append("unverified_record")
            if not own_lots:
                reasons.append("no_approved_lot")
            if last_swap is None:
                reasons.append("no_swap")
            elif swap_age is not None and swap_age > SWAP_CADENCE_DAYS:
                reasons.append("swap_stale")
            if last_check is None:
                reasons.append("no_check")
            elif check_age is not None and check_age > CHECK_CADENCE_DAYS:
                reasons.append("check_stale")
            if last_check is not None and last_check["health"] != "sound":
                reasons.append(f"check_{last_check['health']}")
        presented.append(
            {
                "station": row["code"],
                "site": row["site_code"],
                "network_ref": row["network_ref"],
                "station_ref": row["station_ref"],
                "vehicle_kind": row["vehicle_kind"],
                "swap_mode": row["swap_mode"],
                "status": row["status"],
                "approved_lots": len(own_lots),
                "swaps": len(own_swaps),
                "verified_swaps": len(verified),
                "failed_swaps": failed_swaps,
                "verified_energy_kwh_milli": energy,
                "latest_turnaround_grade": (last_swap["turnaround_grade"] if last_swap else None),
                "last_swap_on": last_swap["swapped_on"] if last_swap else None,
                "swap_age_days": swap_age,
                "checks": len(own_checks),
                "failed_checks": failed_checks,
                "latest_health": last_check["health"] if last_check else None,
                "check_age_days": check_age,
                "unverified_count": unverified,
                "concern": bool(reasons),
                "concerns": reasons,
            }
        )
    concerns = count_flag(presented, "concern")
    return {
        "as_of": day.isoformat(),
        "vehicle_kind": chosen,
        "station_count": len(presented),
        "active_count": count_where(presented, "status", "active"),
        "active_bp": share_bp(presented, "status", "active"),
        "concern_count": concerns,
        "has_bswap_concern": bool(concerns),
        "swap_count": total_of(presented, "swaps"),
        "verified_energy_kwh_milli": total_of(presented, "verified_energy_kwh_milli"),
        "failed_swap_count": total_of(presented, "failed_swaps"),
        "failed_check_count": total_of(presented, "failed_checks"),
        "unverified_count": total_of(presented, "unverified_count"),
        "stations": presented,
    }


require_report_vehicle_kind = validate.choice_filter(stations.VEHICLE_KINDS, "vehicle_kind")
