"""Floating wind mooring report: spread, tension and check state.

One batched scan over units with their live mooring spread,
verified survey peaks and check state as of the report date.
Peak tension and offset come from the same verified survey rows
the unit register derives from, so the report can never flatter
a platform the register would not. An operating unit is a
concern (exit 1 through the CLI) when fewer than the planned
lines are operating, a survey or check is unverified, a verified
check failed or its next due date has passed with no newer check
of that kind, more than half the commissioned spread is in
maintenance, no verified survey covers the last thirty days, or
a verified survey peaked above eighty percent of design tension
or outside the watch circle. Draft, approved, suspended and
retired units report without concerns; they are not holding
station under load.
"""

from __future__ import annotations

from datetime import timedelta

from solvara import entity, sites
from solvara.render import Payload
from solvara.store import Store
from solvara.timeutil import date_or_today
from solvara.units import ratio_bp

TENSION_CONCERN_BP = 8000


def unit_report(store: Store, site_code: str | None = None, as_of: str | None = None) -> Payload:
    sites.require_site_filter(store, site_code)
    day = date_or_today(as_of, "as_of")
    as_of_text = day.isoformat()
    stale_before = (day - timedelta(days=30)).isoformat()
    rows = store.fetch_all(
        "SELECT fwm_units.code, fwm_units.status,"
        " fwm_units.design_tension_milli_kn,"
        " fwm_units.watch_circle_milli_m, fwm_units.planned_lines,"
        " fwm_units.starts_on, sites.code AS site_code,"
        " (SELECT COUNT(*) FROM fwm_lines"
        "   WHERE unit_id = fwm_units.id AND status = 'operating')"
        "   AS operating_lines,"
        " (SELECT COUNT(*) FROM fwm_lines"
        "   WHERE unit_id = fwm_units.id AND status = 'maintenance')"
        "   AS maintenance_lines,"
        " (SELECT COALESCE(SUM(length_milli_m), 0) FROM fwm_lines"
        "   WHERE unit_id = fwm_units.id"
        "   AND status NOT IN ('void','retired')) AS line_length_milli_m,"
        " (SELECT COALESCE(MIN(min_breaking_milli_kn), 0) FROM fwm_lines"
        "   WHERE unit_id = fwm_units.id"
        "   AND status NOT IN ('void','retired'))"
        "   AS weakest_breaking_milli_kn,"
        " (SELECT COUNT(*) FROM fwm_surveys WHERE unit_id = fwm_units.id"
        "   AND status = 'verified') AS verified_surveys,"
        " (SELECT COUNT(*) FROM fwm_surveys WHERE unit_id = fwm_units.id"
        "   AND status = 'recorded') AS unverified_surveys,"
        " (SELECT COALESCE(MAX(max_tension_milli_kn), 0)"
        "   FROM fwm_surveys WHERE unit_id = fwm_units.id"
        "   AND status = 'verified') AS peak_tension_milli_kn,"
        " (SELECT COALESCE(MAX(offset_milli_m), 0)"
        "   FROM fwm_surveys WHERE unit_id = fwm_units.id"
        "   AND status = 'verified') AS peak_offset_milli_m,"
        " (SELECT MAX(recorded_on) FROM fwm_surveys"
        "   WHERE unit_id = fwm_units.id AND status = 'verified')"
        "   AS latest_verified_on,"
        " (SELECT COUNT(*) FROM fwm_checks WHERE unit_id = fwm_units.id"
        "   AND status = 'recorded') AS unverified_checks,"
        " (SELECT COUNT(*) FROM fwm_checks WHERE unit_id = fwm_units.id"
        "   AND status = 'verified' AND result = 'fail') AS failed_checks,"
        " (SELECT COUNT(*) FROM fwm_checks AS due"
        "   WHERE due.unit_id = fwm_units.id AND due.status = 'verified'"
        "   AND due.next_due_on < ?"
        "   AND NOT EXISTS (SELECT 1 FROM fwm_checks AS newer"
        "     WHERE newer.unit_id = due.unit_id AND newer.kind = due.kind"
        "     AND newer.status <> 'void'"
        "     AND newer.checked_on > due.checked_on)) AS overdue_checks"
        " FROM fwm_units"
        " JOIN sites ON sites.id = fwm_units.site_id"
        " WHERE (? IS NULL OR sites.code = ?)"
        " ORDER BY fwm_units.code",
        (as_of_text, site_code, site_code),
    )
    unit_rows: list[Payload] = []
    for row in rows:
        status = str(row["status"])
        operating = status == "operating"
        tension_bp = (
            None
            if not int(row["verified_surveys"])
            else ratio_bp(
                int(row["peak_tension_milli_kn"]),
                int(row["design_tension_milli_kn"]),
            )
        )
        offset_bp = (
            None
            if not int(row["verified_surveys"])
            else ratio_bp(int(row["peak_offset_milli_m"]), int(row["watch_circle_milli_m"]))
        )
        high_tension = bool(
            operating and tension_bp is not None and tension_bp > TENSION_CONCERN_BP
        )
        outside_watch = bool(operating and offset_bp is not None and offset_bp > 10_000)
        short_spread = bool(operating and int(row["operating_lines"]) < int(row["planned_lines"]))
        commissioned = int(row["operating_lines"]) + int(row["maintenance_lines"])
        maintenance_heavy = bool(
            operating and commissioned and int(row["maintenance_lines"]) * 2 > commissioned
        )
        latest = row["latest_verified_on"]
        stale_surveys = bool(
            operating
            and str(row["starts_on"]) <= stale_before
            and (latest is None or str(latest) < stale_before)
        )
        concern = bool(
            high_tension
            or outside_watch
            or short_spread
            or (operating and int(row["unverified_surveys"]) > 0)
            or (operating and int(row["unverified_checks"]) > 0)
            or (operating and int(row["failed_checks"]) > 0)
            or (operating and int(row["overdue_checks"]) > 0)
            or maintenance_heavy
            or stale_surveys
        )
        unit_rows.append(
            {
                "unit": row["code"],
                "site": row["site_code"],
                "status": status,
                "starts_on": row["starts_on"],
                "planned_lines": int(row["planned_lines"]),
                "operating_lines": int(row["operating_lines"]),
                "maintenance_lines": int(row["maintenance_lines"]),
                "line_length_milli_m": int(row["line_length_milli_m"]),
                "weakest_breaking_milli_kn": int(row["weakest_breaking_milli_kn"]),
                "weakest_safety_factor_bp": ratio_bp(
                    int(row["weakest_breaking_milli_kn"]),
                    int(row["design_tension_milli_kn"]),
                ),
                "verified_surveys": int(row["verified_surveys"]),
                "unverified_surveys": int(row["unverified_surveys"]),
                "peak_tension_milli_kn": int(row["peak_tension_milli_kn"]),
                "peak_tension_bp_of_design": tension_bp,
                "peak_offset_milli_m": int(row["peak_offset_milli_m"]),
                "peak_offset_bp_of_watch": offset_bp,
                "latest_verified_on": latest,
                "unverified_checks": int(row["unverified_checks"]),
                "failed_checks": int(row["failed_checks"]),
                "overdue_checks": int(row["overdue_checks"]),
                "high_tension": high_tension,
                "outside_watch_circle": outside_watch,
                "short_spread": short_spread,
                "maintenance_heavy": maintenance_heavy,
                "stale_surveys": stale_surveys,
                "concern": concern,
            }
        )
    return {
        "as_of": as_of_text,
        "site": site_code,
        "unit_count": len(unit_rows),
        "operating_count": entity.count_where(unit_rows, "status", "operating"),
        "concern_count": entity.count_flag(unit_rows, "concern"),
        "line_length_milli_m": entity.total_of(unit_rows, "line_length_milli_m"),
        "verified_surveys": entity.total_of(unit_rows, "verified_surveys"),
        "has_fwm_concern": any(bool(r["concern"]) for r in unit_rows),
        "units": unit_rows,
    }
