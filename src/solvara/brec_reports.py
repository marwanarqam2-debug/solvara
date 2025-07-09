"""Trace report: every passport's chain, mass and metal recovery.

One batched scan over passports with their custody transfers,
processing lots and verified element assays. A passport is a
concern (exit 1 through the CLI) when it is quarantined, a custody
transfer has been dispatched for over thirty days as of the report
date, it claims collected or processing with no received transfer
proving arrival, it claims processing with no live lot, or it
claims recycled or closed with no verified assay proving recovered
metal. Verified assays alone feed the recovery totals, so an
unverified yield never flatters the fleet rate. Registered and
retired passports report without concerns beyond quarantine; they
have not entered the chain yet.
"""

from __future__ import annotations

from datetime import timedelta

from solvara import entity, sites
from solvara.render import Payload
from solvara.store import Store
from solvara.timeutil import date_or_today
from solvara.units import ratio_bp


def trace_report(
    store: Store, site_code: str | None = None, as_of: str | None = None
) -> Payload:
    sites.require_site_filter(store, site_code)
    day = date_or_today(as_of, "as_of")
    stale_before = (day - timedelta(days=30)).isoformat()
    rows = store.fetch_all(
        "SELECT brec_passports.code, brec_passports.serial,"
        " brec_passports.chemistry, brec_passports.status,"
        " brec_passports.mass_grams, sites.code AS site_code,"
        " (SELECT COUNT(*) FROM brec_transfers"
        "   WHERE passport_id = brec_passports.id"
        "   AND status = 'received') AS received_transfers,"
        " (SELECT COUNT(*) FROM brec_transfers"
        "   WHERE passport_id = brec_passports.id"
        "   AND status = 'dispatched') AS dispatched_transfers,"
        " (SELECT MIN(shipped_on) FROM brec_transfers"
        "   WHERE passport_id = brec_passports.id"
        "   AND status = 'dispatched') AS oldest_dispatched_on,"
        " (SELECT COUNT(*) FROM brec_lots"
        "   WHERE passport_id = brec_passports.id"
        "   AND status <> 'void') AS lots,"
        " (SELECT COUNT(*) FROM brec_lots"
        "   WHERE passport_id = brec_passports.id"
        "   AND status = 'verified') AS verified_lots,"
        " (SELECT COUNT(*) FROM brec_assays"
        "   JOIN brec_lots ON brec_lots.id = brec_assays.lot_id"
        "   WHERE brec_lots.passport_id = brec_passports.id"
        "   AND brec_assays.status = 'recorded') AS unverified_assays,"
        " (SELECT COALESCE(SUM(brec_assays.theoretical_grams), 0)"
        "   FROM brec_assays"
        "   JOIN brec_lots ON brec_lots.id = brec_assays.lot_id"
        "   WHERE brec_lots.passport_id = brec_passports.id"
        "   AND brec_assays.status = 'verified') AS theoretical_grams,"
        " (SELECT COALESCE(SUM(brec_assays.recovered_grams), 0)"
        "   FROM brec_assays"
        "   JOIN brec_lots ON brec_lots.id = brec_assays.lot_id"
        "   WHERE brec_lots.passport_id = brec_passports.id"
        "   AND brec_assays.status = 'verified') AS recovered_grams"
        " FROM brec_passports"
        " JOIN sites ON sites.id = brec_passports.site_id"
        " WHERE (? IS NULL OR sites.code = ?)"
        " ORDER BY brec_passports.code",
        (site_code, site_code),
    )
    passport_rows: list[Payload] = []
    for row in rows:
        status = str(row["status"])
        oldest = row["oldest_dispatched_on"]
        theoretical = int(row["theoretical_grams"])
        recovered = int(row["recovered_grams"])
        quarantined = status == "quarantined"
        stale_dispatch = oldest is not None and str(oldest) < stale_before
        missing_arrival = status in ("collected", "processing") and not int(
            row["received_transfers"]
        )
        missing_lot = status == "processing" and not int(row["lots"])
        unproven_recovery = status in ("recycled", "closed") and theoretical == 0
        concern = bool(
            quarantined
            or stale_dispatch
            or missing_arrival
            or missing_lot
            or unproven_recovery
        )
        passport_rows.append(
            {
                "passport": row["code"],
                "serial": row["serial"],
                "site": row["site_code"],
                "chemistry": row["chemistry"],
                "status": status,
                "mass_grams": int(row["mass_grams"]),
                "received_transfers": int(row["received_transfers"]),
                "dispatched_transfers": int(row["dispatched_transfers"]),
                "oldest_dispatched_on": oldest,
                "lots": int(row["lots"]),
                "verified_lots": int(row["verified_lots"]),
                "unverified_assays": int(row["unverified_assays"]),
                "theoretical_grams": theoretical,
                "recovered_grams": recovered,
                "recovery_bp": ratio_bp(recovered, theoretical),
                "quarantined": quarantined,
                "stale_dispatch": stale_dispatch,
                "missing_arrival": missing_arrival,
                "missing_lot": missing_lot,
                "unproven_recovery": unproven_recovery,
                "concern": concern,
            }
        )
    theoretical_total = entity.total_of(passport_rows, "theoretical_grams")
    recovered_total = entity.total_of(passport_rows, "recovered_grams")
    return {
        "as_of": day.isoformat(),
        "site": site_code,
        "passport_count": len(passport_rows),
        "closed_count": entity.count_where(passport_rows, "status", "closed"),
        "concern_count": entity.count_flag(passport_rows, "concern"),
        "mass_grams": entity.total_of(passport_rows, "mass_grams"),
        "theoretical_grams": theoretical_total,
        "recovered_grams": recovered_total,
        "recovery_bp": ratio_bp(recovered_total, theoretical_total),
        "has_brec_concern": any(bool(r["concern"]) for r in passport_rows),
        "passports": passport_rows,
    }
