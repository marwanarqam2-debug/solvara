"""Solar thermal district report: fraction, field and check state.

One batched scan over plants with their live collector field,
verified heat totals and check state as of the report date.
The achieved solar fraction comes from the same verified day
rows the plant register derives from, so the report can never
flatter a scheme the register would not. An operating plant is
a concern (exit 1 through the CLI) when its verified solar
fraction sits below target, a day or check is unverified, a
verified check failed or its next due date has passed with no
newer check of that kind, more than half the commissioned
field is in maintenance, or no verified day record covers the
last thirty days. Draft, approved, suspended and retired
plants report without concerns; they are not delivering heat.
"""

from __future__ import annotations

from datetime import timedelta

from solvara import entity, sites
from solvara.render import Payload
from solvara.store import Store
from solvara.timeutil import date_or_today
from solvara.units import ratio_bp


def plant_report(store: Store, site_code: str | None = None, as_of: str | None = None) -> Payload:
    sites.require_site_filter(store, site_code)
    day = date_or_today(as_of, "as_of")
    as_of_text = day.isoformat()
    stale_before = (day - timedelta(days=30)).isoformat()
    rows = store.fetch_all(
        "SELECT sdt_plants.code, sdt_plants.status,"
        " sdt_plants.peak_demand_w, sdt_plants.target_solar_fraction_bp,"
        " sdt_plants.starts_on, sites.code AS site_code,"
        " (SELECT COUNT(*) FROM sdt_collectors"
        "   WHERE plant_id = sdt_plants.id AND status = 'operating')"
        "   AS operating_collectors,"
        " (SELECT COUNT(*) FROM sdt_collectors"
        "   WHERE plant_id = sdt_plants.id AND status = 'maintenance')"
        "   AS maintenance_collectors,"
        " (SELECT COALESCE(SUM(aperture_milli_m2), 0) FROM sdt_collectors"
        "   WHERE plant_id = sdt_plants.id"
        "   AND status NOT IN ('void','retired')) AS aperture_milli_m2,"
        " (SELECT COALESCE(SUM(rated_w), 0) FROM sdt_collectors"
        "   WHERE plant_id = sdt_plants.id"
        "   AND status NOT IN ('void','retired')) AS collector_rated_w,"
        " (SELECT COUNT(*) FROM sdt_days WHERE plant_id = sdt_plants.id"
        "   AND status = 'verified') AS verified_days,"
        " (SELECT COUNT(*) FROM sdt_days WHERE plant_id = sdt_plants.id"
        "   AND status = 'recorded') AS unverified_days,"
        " (SELECT COALESCE(SUM(solar_heat_wh), 0) FROM sdt_days"
        "   WHERE plant_id = sdt_plants.id AND status = 'verified')"
        "   AS verified_solar_wh,"
        " (SELECT COALESCE(SUM(backup_heat_wh), 0) FROM sdt_days"
        "   WHERE plant_id = sdt_plants.id AND status = 'verified')"
        "   AS verified_backup_wh,"
        " (SELECT COALESCE(SUM(delivered_wh), 0) FROM sdt_days"
        "   WHERE plant_id = sdt_plants.id AND status = 'verified')"
        "   AS verified_delivered_wh,"
        " (SELECT MAX(recorded_on) FROM sdt_days"
        "   WHERE plant_id = sdt_plants.id AND status = 'verified')"
        "   AS latest_verified_on,"
        " (SELECT COUNT(*) FROM sdt_checks WHERE plant_id = sdt_plants.id"
        "   AND status = 'recorded') AS unverified_checks,"
        " (SELECT COUNT(*) FROM sdt_checks WHERE plant_id = sdt_plants.id"
        "   AND status = 'verified' AND result = 'fail') AS failed_checks,"
        " (SELECT COUNT(*) FROM sdt_checks AS due"
        "   WHERE due.plant_id = sdt_plants.id AND due.status = 'verified'"
        "   AND due.next_due_on < ?"
        "   AND NOT EXISTS (SELECT 1 FROM sdt_checks AS newer"
        "     WHERE newer.plant_id = due.plant_id AND newer.kind = due.kind"
        "     AND newer.status <> 'void'"
        "     AND newer.checked_on > due.checked_on)) AS overdue_checks"
        " FROM sdt_plants"
        " JOIN sites ON sites.id = sdt_plants.site_id"
        " WHERE (? IS NULL OR sites.code = ?)"
        " ORDER BY sdt_plants.code",
        (as_of_text, site_code, site_code),
    )
    plant_rows: list[Payload] = []
    for row in rows:
        status = str(row["status"])
        operating = status == "operating"
        solar_wh = int(row["verified_solar_wh"])
        backup_wh = int(row["verified_backup_wh"])
        fraction_bp = ratio_bp(solar_wh, solar_wh + backup_wh)
        below_target = bool(
            operating
            and fraction_bp is not None
            and fraction_bp < int(row["target_solar_fraction_bp"])
        )
        commissioned = int(row["operating_collectors"]) + int(row["maintenance_collectors"])
        maintenance_heavy = bool(
            operating
            and commissioned
            and int(row["maintenance_collectors"]) * 2 > commissioned
        )
        latest = row["latest_verified_on"]
        stale_days = bool(
            operating
            and str(row["starts_on"]) <= stale_before
            and (latest is None or str(latest) < stale_before)
        )
        concern = bool(
            below_target
            or (operating and int(row["unverified_days"]) > 0)
            or (operating and int(row["unverified_checks"]) > 0)
            or (operating and int(row["failed_checks"]) > 0)
            or (operating and int(row["overdue_checks"]) > 0)
            or maintenance_heavy
            or stale_days
        )
        plant_rows.append(
            {
                "plant": row["code"],
                "site": row["site_code"],
                "status": status,
                "starts_on": row["starts_on"],
                "operating_collectors": int(row["operating_collectors"]),
                "maintenance_collectors": int(row["maintenance_collectors"]),
                "aperture_milli_m2": int(row["aperture_milli_m2"]),
                "collector_rated_w": int(row["collector_rated_w"]),
                "collector_cover_bp": ratio_bp(
                    int(row["collector_rated_w"]), int(row["peak_demand_w"])
                ),
                "verified_days": int(row["verified_days"]),
                "unverified_days": int(row["unverified_days"]),
                "verified_solar_wh": solar_wh,
                "verified_backup_wh": backup_wh,
                "verified_delivered_wh": int(row["verified_delivered_wh"]),
                "achieved_solar_fraction_bp": fraction_bp,
                "target_solar_fraction_bp": int(row["target_solar_fraction_bp"]),
                "latest_verified_on": latest,
                "unverified_checks": int(row["unverified_checks"]),
                "failed_checks": int(row["failed_checks"]),
                "overdue_checks": int(row["overdue_checks"]),
                "below_target_fraction": below_target,
                "maintenance_heavy": maintenance_heavy,
                "stale_day_records": stale_days,
                "concern": concern,
            }
        )
    return {
        "as_of": as_of_text,
        "site": site_code,
        "plant_count": len(plant_rows),
        "operating_count": entity.count_where(plant_rows, "status", "operating"),
        "concern_count": entity.count_flag(plant_rows, "concern"),
        "aperture_milli_m2": entity.total_of(plant_rows, "aperture_milli_m2"),
        "collector_rated_w": entity.total_of(plant_rows, "collector_rated_w"),
        "verified_solar_wh": entity.total_of(plant_rows, "verified_solar_wh"),
        "verified_delivered_wh": entity.total_of(plant_rows, "verified_delivered_wh"),
        "has_sdt_concern": any(bool(r["concern"]) for r in plant_rows),
        "plants": plant_rows,
    }
