"""PV recycling plant report: intake, yields and certificate state.

One batched scan over plants with their line fleet, intake
batches, verified recovery yields and certificate state as of
the report date, derived from the same child rows the plant
register derives from. An operating plant is a concern (exit
1 through the CLI) when a batch sits quarantined, a run is
unverified, a certificate is unconfirmed, verified recovery
runs below the plant target, the verified hazardous share
passes the plant cap, more than half the commissioned line
fleet is in maintenance, or no verified run covers the last
forty-five days. Draft, approved, suspended and retired
plants report without concerns; they are not dismantling.
"""

from __future__ import annotations

from datetime import timedelta

from solvara import entity, sites
from solvara.render import Payload
from solvara.store import Store
from solvara.timeutil import date_or_today
from solvara.units import ratio_bp

STALE_RUN_DAYS = 45


def plant_report(store: Store, site_code: str | None = None, as_of: str | None = None) -> Payload:
    sites.require_site_filter(store, site_code)
    day = date_or_today(as_of, "as_of")
    as_of_text = day.isoformat()
    stale_before = (day - timedelta(days=STALE_RUN_DAYS)).isoformat()
    rows = store.fetch_all(
        "SELECT pvre_plants.code, pvre_plants.status,"
        " pvre_plants.design_intake_g_day,"
        " pvre_plants.recovery_target_bp, pvre_plants.hazardous_cap_bp,"
        " pvre_plants.starts_on, sites.code AS site_code,"
        " (SELECT COUNT(*) FROM pvre_lines"
        "   WHERE plant_id = pvre_plants.id"
        "   AND status = 'operating') AS operating_lines,"
        " (SELECT COUNT(*) FROM pvre_lines"
        "   WHERE plant_id = pvre_plants.id"
        "   AND status = 'maintenance') AS maintenance_lines,"
        " (SELECT COUNT(*) FROM pvre_batches"
        "   WHERE plant_id = pvre_plants.id"
        "   AND status = 'quarantined') AS quarantined_batches,"
        " (SELECT COALESCE(SUM(intake_g), 0) FROM pvre_batches"
        "   WHERE plant_id = pvre_plants.id"
        "   AND status <> 'rejected') AS intake_g,"
        " (SELECT COUNT(*) FROM pvre_runs r JOIN pvre_batches b"
        "   ON b.id = r.batch_id WHERE b.plant_id = pvre_plants.id"
        "   AND r.status = 'verified') AS verified_runs,"
        " (SELECT COUNT(*) FROM pvre_runs r JOIN pvre_batches b"
        "   ON b.id = r.batch_id WHERE b.plant_id = pvre_plants.id"
        "   AND r.status = 'recorded') AS unverified_runs,"
        " (SELECT COALESCE(SUM(r.input_g), 0) FROM pvre_runs r"
        "   JOIN pvre_batches b ON b.id = r.batch_id"
        "   WHERE b.plant_id = pvre_plants.id"
        "   AND r.status = 'verified') AS verified_input_g,"
        " (SELECT COALESCE(SUM(r.glass_g + r.silicon_g + r.silver_g"
        "   + r.copper_g), 0) FROM pvre_runs r"
        "   JOIN pvre_batches b ON b.id = r.batch_id"
        "   WHERE b.plant_id = pvre_plants.id"
        "   AND r.status = 'verified') AS recovered_g,"
        " (SELECT COALESCE(SUM(r.hazardous_g), 0) FROM pvre_runs r"
        "   JOIN pvre_batches b ON b.id = r.batch_id"
        "   WHERE b.plant_id = pvre_plants.id"
        "   AND r.status = 'verified') AS hazardous_g,"
        " (SELECT MAX(r.run_on) FROM pvre_runs r"
        "   JOIN pvre_batches b ON b.id = r.batch_id"
        "   WHERE b.plant_id = pvre_plants.id"
        "   AND r.status = 'verified') AS latest_verified_on,"
        " (SELECT COUNT(*) FROM pvre_certs"
        "   WHERE plant_id = pvre_plants.id"
        "   AND status = 'issued') AS issued_certs,"
        " (SELECT COALESCE(SUM(mass_g), 0) FROM pvre_certs"
        "   WHERE plant_id = pvre_plants.id"
        "   AND status = 'confirmed') AS certified_g"
        " FROM pvre_plants"
        " JOIN sites ON sites.id = pvre_plants.site_id"
        " WHERE (? IS NULL OR sites.code = ?)"
        " ORDER BY pvre_plants.code",
        (site_code, site_code),
    )
    plant_rows: list[Payload] = []
    for row in rows:
        status = str(row["status"])
        operating = status == "operating"
        recovery_bp = ratio_bp(int(row["recovered_g"]), int(row["verified_input_g"]))
        hazardous_bp = ratio_bp(int(row["hazardous_g"]), int(row["verified_input_g"]))
        recovery_low = bool(
            operating and recovery_bp is not None and recovery_bp < int(row["recovery_target_bp"])
        )
        hazardous_high = bool(
            operating and hazardous_bp is not None and hazardous_bp > int(row["hazardous_cap_bp"])
        )
        commissioned = int(row["operating_lines"]) + int(row["maintenance_lines"])
        maintenance_heavy = bool(
            operating and commissioned and int(row["maintenance_lines"]) * 2 > commissioned
        )
        latest = row["latest_verified_on"]
        stale_runs = bool(
            operating
            and str(row["starts_on"]) <= stale_before
            and (latest is None or str(latest) < stale_before)
        )
        concern = bool(
            recovery_low
            or hazardous_high
            or maintenance_heavy
            or stale_runs
            or (operating and int(row["quarantined_batches"]) > 0)
            or (operating and int(row["unverified_runs"]) > 0)
            or (operating and int(row["issued_certs"]) > 0)
        )
        plant_rows.append(
            {
                "plant": row["code"],
                "site": row["site_code"],
                "status": status,
                "operating_lines": int(row["operating_lines"]),
                "maintenance_lines": int(row["maintenance_lines"]),
                "quarantined_batches": int(row["quarantined_batches"]),
                "intake_g": int(row["intake_g"]),
                "verified_runs": int(row["verified_runs"]),
                "unverified_runs": int(row["unverified_runs"]),
                "verified_input_g": int(row["verified_input_g"]),
                "recovered_g": int(row["recovered_g"]),
                "recovery_bp": recovery_bp,
                "recovery_target_bp": int(row["recovery_target_bp"]),
                "hazardous_g": int(row["hazardous_g"]),
                "hazardous_bp": hazardous_bp,
                "hazardous_cap_bp": int(row["hazardous_cap_bp"]),
                "latest_verified_on": latest,
                "issued_certs": int(row["issued_certs"]),
                "certified_g": int(row["certified_g"]),
                "recovery_low": recovery_low,
                "hazardous_high": hazardous_high,
                "maintenance_heavy": maintenance_heavy,
                "stale_runs": stale_runs,
                "concern": concern,
            }
        )
    return {
        "as_of": as_of_text,
        "site": site_code,
        "plant_count": len(plant_rows),
        "operating_count": entity.count_where(plant_rows, "status", "operating"),
        "concern_count": entity.count_flag(plant_rows, "concern"),
        "intake_g": entity.total_of(plant_rows, "intake_g"),
        "recovered_g": entity.total_of(plant_rows, "recovered_g"),
        "certified_g": entity.total_of(plant_rows, "certified_g"),
        "has_pvre_concern": any(bool(r["concern"]) for r in plant_rows),
        "plants": plant_rows,
    }
