"""Hydrogen export terminal report: cargo, boil-off and check state.

One batched scan over terminals with their live tank farm,
verified cargo totals and check state as of the report date.
Verified export and boil-off come from the same loading rows
the terminal register derives from, so the report can never
flatter a terminal the register would not. An operating
terminal is a concern (exit 1 through the CLI) when a loading
or check is unverified, a verified check failed or its next
due date has passed with no newer check of that kind, more
than half the commissioned tank farm is in maintenance, no
verified loading covers the last forty-five days, verified
boil-off share of everything handled exceeds the daily limit
allowance, or the annual export cap is already more than
ninety-five percent used. Draft, approved, suspended and
retired terminals report without concerns; they are not
loading vessels.
"""

from __future__ import annotations

from datetime import timedelta

from solvara import entity, sites
from solvara.render import Payload
from solvara.store import Store
from solvara.timeutil import date_or_today
from solvara.units import ratio_bp

STALE_LOADING_DAYS = 45
CAP_NEAR_FULL_BP = 9500


def terminal_report(
    store: Store, site_code: str | None = None, as_of: str | None = None
) -> Payload:
    sites.require_site_filter(store, site_code)
    day = date_or_today(as_of, "as_of")
    as_of_text = day.isoformat()
    stale_before = (day - timedelta(days=STALE_LOADING_DAYS)).isoformat()
    rows = store.fetch_all(
        "SELECT hxt_terminals.code, hxt_terminals.status,"
        " hxt_terminals.product,"
        " hxt_terminals.design_throughput_g_day,"
        " hxt_terminals.annual_export_cap_g,"
        " hxt_terminals.boiloff_limit_bp, hxt_terminals.starts_on,"
        " sites.code AS site_code,"
        " (SELECT COUNT(*) FROM hxt_tanks"
        "   WHERE terminal_id = hxt_terminals.id"
        "   AND status = 'operating') AS operating_tanks,"
        " (SELECT COUNT(*) FROM hxt_tanks"
        "   WHERE terminal_id = hxt_terminals.id"
        "   AND status = 'maintenance') AS maintenance_tanks,"
        " (SELECT COALESCE(SUM(capacity_g - heel_g), 0) FROM hxt_tanks"
        "   WHERE terminal_id = hxt_terminals.id"
        "   AND status NOT IN ('void','retired')) AS usable_g,"
        " (SELECT COUNT(*) FROM hxt_loadings"
        "   WHERE terminal_id = hxt_terminals.id"
        "   AND status = 'verified') AS verified_loadings,"
        " (SELECT COUNT(*) FROM hxt_loadings"
        "   WHERE terminal_id = hxt_terminals.id"
        "   AND status = 'recorded') AS unverified_loadings,"
        " (SELECT COALESCE(SUM(loaded_g), 0) FROM hxt_loadings"
        "   WHERE terminal_id = hxt_terminals.id"
        "   AND status = 'verified') AS verified_loaded_g,"
        " (SELECT COALESCE(SUM(boiloff_g), 0) FROM hxt_loadings"
        "   WHERE terminal_id = hxt_terminals.id"
        "   AND status = 'verified') AS verified_boiloff_g,"
        " (SELECT MAX(loaded_on) FROM hxt_loadings"
        "   WHERE terminal_id = hxt_terminals.id"
        "   AND status = 'verified') AS latest_verified_on,"
        " (SELECT COUNT(*) FROM hxt_checks"
        "   WHERE terminal_id = hxt_terminals.id"
        "   AND status = 'recorded') AS unverified_checks,"
        " (SELECT COUNT(*) FROM hxt_checks"
        "   WHERE terminal_id = hxt_terminals.id"
        "   AND status = 'verified' AND result = 'fail')"
        "   AS failed_checks,"
        " (SELECT COUNT(*) FROM hxt_checks AS due"
        "   WHERE due.terminal_id = hxt_terminals.id"
        "   AND due.status = 'verified' AND due.next_due_on < ?"
        "   AND NOT EXISTS (SELECT 1 FROM hxt_checks AS newer"
        "     WHERE newer.terminal_id = due.terminal_id"
        "     AND newer.kind = due.kind"
        "     AND newer.status <> 'void'"
        "     AND newer.checked_on > due.checked_on))"
        "   AS overdue_checks"
        " FROM hxt_terminals"
        " JOIN sites ON sites.id = hxt_terminals.site_id"
        " WHERE (? IS NULL OR sites.code = ?)"
        " ORDER BY hxt_terminals.code",
        (as_of_text, site_code, site_code),
    )
    terminal_rows: list[Payload] = []
    for row in rows:
        status = str(row["status"])
        operating = status == "operating"
        loaded = int(row["verified_loaded_g"])
        boiloff = int(row["verified_boiloff_g"])
        cap_bp = ratio_bp(loaded, int(row["annual_export_cap_g"]))
        boiloff_share_bp = ratio_bp(boiloff, loaded + boiloff)
        boiloff_high = bool(
            operating
            and boiloff_share_bp is not None
            and boiloff_share_bp > int(row["boiloff_limit_bp"]) * 7
        )
        cap_near_full = bool(operating and cap_bp is not None and cap_bp > CAP_NEAR_FULL_BP)
        commissioned = int(row["operating_tanks"]) + int(row["maintenance_tanks"])
        maintenance_heavy = bool(
            operating and commissioned and int(row["maintenance_tanks"]) * 2 > commissioned
        )
        latest = row["latest_verified_on"]
        stale_loadings = bool(
            operating
            and str(row["starts_on"]) <= stale_before
            and (latest is None or str(latest) < stale_before)
        )
        concern = bool(
            boiloff_high
            or cap_near_full
            or maintenance_heavy
            or stale_loadings
            or (operating and int(row["unverified_loadings"]) > 0)
            or (operating and int(row["unverified_checks"]) > 0)
            or (operating and int(row["failed_checks"]) > 0)
            or (operating and int(row["overdue_checks"]) > 0)
        )
        terminal_rows.append(
            {
                "terminal": row["code"],
                "site": row["site_code"],
                "status": status,
                "product": row["product"],
                "operating_tanks": int(row["operating_tanks"]),
                "maintenance_tanks": int(row["maintenance_tanks"]),
                "usable_g": int(row["usable_g"]),
                "storage_days_milli": int(row["usable_g"])
                * 1000
                // int(row["design_throughput_g_day"]),
                "verified_loadings": int(row["verified_loadings"]),
                "unverified_loadings": int(row["unverified_loadings"]),
                "verified_loaded_g": loaded,
                "verified_boiloff_g": boiloff,
                "boiloff_share_bp": boiloff_share_bp,
                "boiloff_limit_bp": int(row["boiloff_limit_bp"]),
                "cap_utilisation_bp": cap_bp,
                "latest_verified_on": latest,
                "unverified_checks": int(row["unverified_checks"]),
                "failed_checks": int(row["failed_checks"]),
                "overdue_checks": int(row["overdue_checks"]),
                "boiloff_high": boiloff_high,
                "cap_near_full": cap_near_full,
                "maintenance_heavy": maintenance_heavy,
                "stale_loadings": stale_loadings,
                "concern": concern,
            }
        )
    return {
        "as_of": as_of_text,
        "site": site_code,
        "terminal_count": len(terminal_rows),
        "operating_count": entity.count_where(terminal_rows, "status", "operating"),
        "concern_count": entity.count_flag(terminal_rows, "concern"),
        "usable_g": entity.total_of(terminal_rows, "usable_g"),
        "verified_loaded_g": entity.total_of(terminal_rows, "verified_loaded_g"),
        "verified_boiloff_g": entity.total_of(terminal_rows, "verified_boiloff_g"),
        "has_hxt_concern": any(bool(r["concern"]) for r in terminal_rows),
        "terminals": terminal_rows,
    }
