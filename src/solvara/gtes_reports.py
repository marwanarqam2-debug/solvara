"""Thermal storage unit report: cycles, losses and proof state.

One batched scan over units with their verified cycle totals,
latest verified heat-loss audit, latest decided insulation
check and latest verified capacity test as of the report
date, derived from the same child rows the unit register
derives from. An operating unit is a concern (exit 1 through
the CLI) when a cycle, audit or capacity test is unverified,
an insulation check is undecided or its latest decided check
failed, verified round-trip efficiency runs below the unit
target, the latest verified audit loses heat faster than the
unit cap, the latest verified capacity test discharges under
ninety percent of nameplate, no verified cycle covers the
last forty-five days, or no verified heat-loss audit covers
the last one hundred eighty days. Draft, approved, suspended
and retired units report without concerns; they are not
cycling heat for the grid.
"""

from __future__ import annotations

from datetime import timedelta

from solvara import entity, sites
from solvara.gtes_units import heat_loss_bp_per_day
from solvara.render import Payload
from solvara.store import Store
from solvara.timeutil import date_or_today
from solvara.units import ratio_bp

STALE_CYCLE_DAYS = 45
STALE_AUDIT_DAYS = 180
MIN_TESTED_CAPACITY_BP = 9000


def unit_report(store: Store, site_code: str | None = None, as_of: str | None = None) -> Payload:
    sites.require_site_filter(store, site_code)
    day = date_or_today(as_of, "as_of")
    stale_cycle_before = (day - timedelta(days=STALE_CYCLE_DAYS)).isoformat()
    stale_audit_before = (day - timedelta(days=STALE_AUDIT_DAYS)).isoformat()
    rows = store.fetch_all(
        "SELECT gtes_units.*, sites.code AS site_code,"
        " (SELECT COUNT(*) FROM gtes_cycles"
        "   WHERE unit_id = gtes_units.id"
        "   AND status = 'verified') AS verified_cycles,"
        " (SELECT COUNT(*) FROM gtes_cycles"
        "   WHERE unit_id = gtes_units.id"
        "   AND status = 'recorded') AS unverified_cycles,"
        " (SELECT COALESCE(SUM(charged_wh), 0) FROM gtes_cycles"
        "   WHERE unit_id = gtes_units.id"
        "   AND status = 'verified') AS charged_wh,"
        " (SELECT COALESCE(SUM(discharged_wh), 0) FROM gtes_cycles"
        "   WHERE unit_id = gtes_units.id"
        "   AND status = 'verified') AS discharged_wh,"
        " (SELECT MAX(cycle_on) FROM gtes_cycles"
        "   WHERE unit_id = gtes_units.id"
        "   AND status = 'verified') AS latest_cycle_on,"
        " (SELECT COUNT(*) FROM gtes_audits"
        "   WHERE unit_id = gtes_units.id"
        "   AND status = 'recorded') AS unverified_audits,"
        " (SELECT COUNT(*) FROM gtes_checks"
        "   WHERE unit_id = gtes_units.id"
        "   AND status = 'recorded') AS undecided_checks,"
        " (SELECT COUNT(*) FROM gtes_tests"
        "   WHERE unit_id = gtes_units.id"
        "   AND status = 'recorded') AS unverified_tests"
        " FROM gtes_units"
        " JOIN sites ON sites.id = gtes_units.site_id"
        " WHERE (? IS NULL OR sites.code = ?)"
        " ORDER BY gtes_units.code",
        (site_code, site_code),
    )
    unit_rows: list[Payload] = []
    for row in rows:
        status = str(row["status"])
        operating = status == "operating"
        roundtrip_bp = ratio_bp(int(row["discharged_wh"]), int(row["charged_wh"]))
        audit = store.fetch_one(
            "SELECT * FROM gtes_audits WHERE unit_id = ?"
            " AND status = 'verified'"
            " ORDER BY audit_on DESC, code DESC LIMIT 1",
            (row["id"],),
        )
        loss_bp_day = heat_loss_bp_per_day(audit) if audit else None
        check = store.fetch_one(
            "SELECT * FROM gtes_checks WHERE unit_id = ?"
            " AND status IN ('passed','failed')"
            " ORDER BY checked_on DESC, code DESC LIMIT 1",
            (row["id"],),
        )
        test = store.fetch_one(
            "SELECT * FROM gtes_tests WHERE unit_id = ?"
            " AND status = 'verified'"
            " ORDER BY tested_on DESC, code DESC LIMIT 1",
            (row["id"],),
        )
        tested_bp = (
            ratio_bp(int(test["discharged_wh"]), int(row["capacity_wh"])) if test else None
        )
        roundtrip_low = bool(
            operating
            and roundtrip_bp is not None
            and roundtrip_bp < int(row["roundtrip_target_bp"])
        )
        heat_loss_high = bool(
            operating and loss_bp_day is not None and loss_bp_day > int(row["heat_loss_cap_bp"])
        )
        capacity_low = bool(
            operating and tested_bp is not None and tested_bp < MIN_TESTED_CAPACITY_BP
        )
        check_failed = bool(operating and check is not None and check["status"] == "failed")
        latest_cycle = row["latest_cycle_on"]
        stale_cycles = bool(
            operating
            and str(row["starts_on"]) <= stale_cycle_before
            and (latest_cycle is None or str(latest_cycle) < stale_cycle_before)
        )
        latest_audit = audit["audit_on"] if audit else None
        stale_audits = bool(
            operating
            and str(row["starts_on"]) <= stale_audit_before
            and (latest_audit is None or str(latest_audit) < stale_audit_before)
        )
        concern = bool(
            roundtrip_low
            or heat_loss_high
            or capacity_low
            or check_failed
            or stale_cycles
            or stale_audits
            or (operating and int(row["unverified_cycles"]) > 0)
            or (operating and int(row["unverified_audits"]) > 0)
            or (operating and int(row["undecided_checks"]) > 0)
            or (operating and int(row["unverified_tests"]) > 0)
        )
        unit_rows.append(
            {
                "unit": row["code"],
                "site": row["site_code"],
                "medium": row["medium"],
                "status": status,
                "capacity_wh": int(row["capacity_wh"]),
                "verified_cycles": int(row["verified_cycles"]),
                "unverified_cycles": int(row["unverified_cycles"]),
                "charged_wh": int(row["charged_wh"]),
                "discharged_wh": int(row["discharged_wh"]),
                "roundtrip_bp": roundtrip_bp,
                "roundtrip_target_bp": int(row["roundtrip_target_bp"]),
                "latest_cycle_on": latest_cycle,
                "unverified_audits": int(row["unverified_audits"]),
                "latest_audit_on": latest_audit,
                "heat_loss_bp_day": loss_bp_day,
                "heat_loss_cap_bp": int(row["heat_loss_cap_bp"]),
                "latest_check_status": check["status"] if check else None,
                "undecided_checks": int(row["undecided_checks"]),
                "unverified_tests": int(row["unverified_tests"]),
                "tested_capacity_bp": tested_bp,
                "roundtrip_low": roundtrip_low,
                "heat_loss_high": heat_loss_high,
                "capacity_low": capacity_low,
                "check_failed": check_failed,
                "stale_cycles": stale_cycles,
                "stale_audits": stale_audits,
                "concern": concern,
            }
        )
    return {
        "as_of": day.isoformat(),
        "site": site_code,
        "unit_count": len(unit_rows),
        "operating_count": entity.count_where(unit_rows, "status", "operating"),
        "concern_count": entity.count_flag(unit_rows, "concern"),
        "capacity_wh": entity.total_of(unit_rows, "capacity_wh"),
        "charged_wh": entity.total_of(unit_rows, "charged_wh"),
        "discharged_wh": entity.total_of(unit_rows, "discharged_wh"),
        "has_gtes_concern": any(bool(r["concern"]) for r in unit_rows),
        "units": unit_rows,
    }
