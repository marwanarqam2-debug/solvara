"""Offshore substation report: circuits, burial and fault state.

One batched scan over substations with their live circuits,
verified burial surveys, thermal checks and faults as of the
report date. An operating substation is a concern (exit 1
through the CLI) when fewer than the planned circuits are
energised, energised rating cannot carry the substation
rating, a survey or check is unverified, a verified check
failed or fell overdue with no newer check of that kind on
that circuit, a fault is open, a verified survey found cable
exposed or buried below its circuit target, more than half
the commissioned circuits are in maintenance, or no verified
survey covers the last year. Draft, approved, suspended and
retired substations report without concerns; they are not
exporting under load.
"""

from __future__ import annotations

from datetime import timedelta

from solvara import entity, sites
from solvara.render import Payload
from solvara.store import Store
from solvara.timeutil import date_or_today
from solvara.units import ratio_bp


def substation_report(
    store: Store, site_code: str | None = None, as_of: str | None = None
) -> Payload:
    sites.require_site_filter(store, site_code)
    day = date_or_today(as_of, "as_of")
    as_of_text = day.isoformat()
    stale_before = (day - timedelta(days=365)).isoformat()
    rows = store.fetch_all(
        "SELECT oss_substations.code, oss_substations.status,"
        " oss_substations.rated_milli_mva,"
        " oss_substations.planned_circuits, oss_substations.starts_on,"
        " sites.code AS site_code,"
        " (SELECT COUNT(*) FROM oss_circuits"
        "   WHERE substation_id = oss_substations.id"
        "   AND status = 'energised') AS energised_circuits,"
        " (SELECT COUNT(*) FROM oss_circuits"
        "   WHERE substation_id = oss_substations.id"
        "   AND status = 'maintenance') AS maintenance_circuits,"
        " (SELECT COALESCE(SUM(rated_milli_mva), 0) FROM oss_circuits"
        "   WHERE substation_id = oss_substations.id"
        "   AND status = 'energised') AS energised_milli_mva,"
        " (SELECT COALESCE(SUM(route_milli_km), 0) FROM oss_circuits"
        "   WHERE substation_id = oss_substations.id"
        "   AND status NOT IN ('void','retired')) AS route_milli_km,"
        " (SELECT COUNT(*) FROM oss_surveys JOIN oss_circuits"
        "   ON oss_circuits.id = oss_surveys.circuit_id"
        "   WHERE oss_circuits.substation_id = oss_substations.id"
        "   AND oss_surveys.status = 'verified') AS verified_surveys,"
        " (SELECT COUNT(*) FROM oss_surveys JOIN oss_circuits"
        "   ON oss_circuits.id = oss_surveys.circuit_id"
        "   WHERE oss_circuits.substation_id = oss_substations.id"
        "   AND oss_surveys.status = 'recorded') AS unverified_surveys,"
        " (SELECT COUNT(*) FROM oss_surveys JOIN oss_circuits"
        "   ON oss_circuits.id = oss_surveys.circuit_id"
        "   WHERE oss_circuits.substation_id = oss_substations.id"
        "   AND oss_surveys.status = 'verified'"
        "   AND (oss_surveys.exposed_milli_m > 0"
        "     OR oss_surveys.min_burial_milli_m"
        "       < oss_circuits.burial_target_milli_m))"
        "   AS exposed_surveys,"
        " (SELECT MAX(oss_surveys.recorded_on) FROM oss_surveys"
        "   JOIN oss_circuits"
        "   ON oss_circuits.id = oss_surveys.circuit_id"
        "   WHERE oss_circuits.substation_id = oss_substations.id"
        "   AND oss_surveys.status = 'verified')"
        "   AS latest_verified_on,"
        " (SELECT COUNT(*) FROM oss_checks JOIN oss_circuits"
        "   ON oss_circuits.id = oss_checks.circuit_id"
        "   WHERE oss_circuits.substation_id = oss_substations.id"
        "   AND oss_checks.status = 'recorded') AS unverified_checks,"
        " (SELECT COUNT(*) FROM oss_checks JOIN oss_circuits"
        "   ON oss_circuits.id = oss_checks.circuit_id"
        "   WHERE oss_circuits.substation_id = oss_substations.id"
        "   AND oss_checks.status = 'verified'"
        "   AND oss_checks.result = 'fail') AS failed_checks,"
        " (SELECT COUNT(*) FROM oss_checks AS due JOIN oss_circuits"
        "   ON oss_circuits.id = due.circuit_id"
        "   WHERE oss_circuits.substation_id = oss_substations.id"
        "   AND due.status = 'verified' AND due.next_due_on < ?"
        "   AND NOT EXISTS (SELECT 1 FROM oss_checks AS newer"
        "     WHERE newer.circuit_id = due.circuit_id"
        "     AND newer.kind = due.kind AND newer.status <> 'void'"
        "     AND newer.checked_on > due.checked_on))"
        "   AS overdue_checks,"
        " (SELECT COUNT(*) FROM oss_faults JOIN oss_circuits"
        "   ON oss_circuits.id = oss_faults.circuit_id"
        "   WHERE oss_circuits.substation_id = oss_substations.id"
        "   AND oss_faults.status IN ('open','investigating'))"
        "   AS open_faults,"
        " (SELECT COALESCE(SUM(oss_faults.lost_milli_mva), 0)"
        "   FROM oss_faults JOIN oss_circuits"
        "   ON oss_circuits.id = oss_faults.circuit_id"
        "   WHERE oss_circuits.substation_id = oss_substations.id"
        "   AND oss_faults.status IN ('open','investigating'))"
        "   AS lost_milli_mva"
        " FROM oss_substations"
        " JOIN sites ON sites.id = oss_substations.site_id"
        " WHERE (? IS NULL OR sites.code = ?)"
        " ORDER BY oss_substations.code",
        (as_of_text, site_code, site_code),
    )
    substation_rows: list[Payload] = []
    for row in rows:
        operating = str(row["status"]) == "operating"
        capacity_bp = ratio_bp(int(row["energised_milli_mva"]), int(row["rated_milli_mva"]))
        short_circuits = bool(
            operating and int(row["energised_circuits"]) < int(row["planned_circuits"])
        )
        under_capacity = bool(operating and capacity_bp is not None and capacity_bp < 10_000)
        commissioned = int(row["energised_circuits"]) + int(row["maintenance_circuits"])
        maintenance_heavy = bool(
            operating and commissioned and int(row["maintenance_circuits"]) * 2 > commissioned
        )
        latest = row["latest_verified_on"]
        stale_surveys = bool(
            operating
            and str(row["starts_on"]) <= stale_before
            and (latest is None or str(latest) < stale_before)
        )
        concern = bool(
            short_circuits
            or under_capacity
            or maintenance_heavy
            or stale_surveys
            or (operating and int(row["unverified_surveys"]) > 0)
            or (operating and int(row["exposed_surveys"]) > 0)
            or (operating and int(row["unverified_checks"]) > 0)
            or (operating and int(row["failed_checks"]) > 0)
            or (operating and int(row["overdue_checks"]) > 0)
            or (operating and int(row["open_faults"]) > 0)
        )
        substation_rows.append(
            {
                "substation": row["code"],
                "site": row["site_code"],
                "status": row["status"],
                "starts_on": row["starts_on"],
                "planned_circuits": int(row["planned_circuits"]),
                "energised_circuits": int(row["energised_circuits"]),
                "maintenance_circuits": int(row["maintenance_circuits"]),
                "energised_milli_mva": int(row["energised_milli_mva"]),
                "capacity_cover_bp": capacity_bp,
                "route_milli_km": int(row["route_milli_km"]),
                "verified_surveys": int(row["verified_surveys"]),
                "unverified_surveys": int(row["unverified_surveys"]),
                "exposed_surveys": int(row["exposed_surveys"]),
                "latest_verified_on": latest,
                "unverified_checks": int(row["unverified_checks"]),
                "failed_checks": int(row["failed_checks"]),
                "overdue_checks": int(row["overdue_checks"]),
                "open_faults": int(row["open_faults"]),
                "lost_milli_mva": int(row["lost_milli_mva"]),
                "short_circuits": short_circuits,
                "under_capacity": under_capacity,
                "maintenance_heavy": maintenance_heavy,
                "stale_surveys": stale_surveys,
                "concern": concern,
            }
        )
    return {
        "as_of": as_of_text,
        "site": site_code,
        "substation_count": len(substation_rows),
        "operating_count": entity.count_where(substation_rows, "status", "operating"),
        "concern_count": entity.count_flag(substation_rows, "concern"),
        "route_milli_km": entity.total_of(substation_rows, "route_milli_km"),
        "verified_surveys": entity.total_of(substation_rows, "verified_surveys"),
        "has_oss_concern": any(bool(r["concern"]) for r in substation_rows),
        "substations": substation_rows,
    }
