"""Roster planning reports: who can work a shift, and who is working.

Eligibility reuses the exact conflict checker ``add_shift`` enforces,
so a person reported eligible can actually be scheduled. The roster
report aggregates scheduled seconds per crew member, duty and site
over a window, and flags certifications that expire inside the window
while their holder is rostered for a duty that needs them.
"""

from __future__ import annotations

from datetime import timedelta

from solvara import crew as crew_module
from solvara.errors import ValidationError
from solvara.render import Payload
from solvara.sites import get_site_row
from solvara.store import Store
from solvara.timeutil import format_instant, overlap_seconds, parse_instant, require_period
from solvara.validate import require_choice


def eligible_crew(
    store: Store, *, site_code: str, duty: str, starts_at: str, ends_at: str
) -> Payload:
    """Every crew member assessed for one proposed shift, eligible first."""
    duty = require_choice(duty, crew_module.DUTIES, "duty")
    start, end = parse_instant(starts_at, "starts_at"), parse_instant(ends_at, "ends_at")
    require_period(start, end, "shift")
    if end - start > crew_module.MAX_SHIFT:
        raise ValidationError("shift exceeds the 12-hour maximum", code="shift_too_long")
    site = get_site_row(store, site_code)
    required_cert = crew_module.DUTY_CERT[duty]
    assessed: list[Payload] = []
    for member in crew_module.list_crew(store):
        code = str(member["code"])
        reasons: list[str] = []
        if member["status"] != "active":
            reasons.append("crew_inactive")
        row = store.fetch_one("SELECT id FROM crew_members WHERE code = ?", (code,))
        crew_id = int(row["id"]) if row else 0
        cert_code = None
        if required_cert is not None:
            cert_code = crew_module.valid_certification(
                store, crew_id, required_cert, start.date().isoformat()
            )
            if cert_code is None:
                reasons.append("certification_required")
        conflicts = crew_module.shift_conflicts(store, crew_id, code, start, end)
        reasons.extend(conflict_code for conflict_code, _ in conflicts)
        assessed.append(
            {
                "crew": code,
                "name": member["name"],
                "role": member["role"],
                "home_site": member["home_site"],
                "at_home_site": member["home_site"] == site["code"],
                "certification": cert_code,
                "eligible": not reasons,
                "reasons": reasons,
            }
        )
    assessed.sort(key=lambda item: (not item["eligible"], not item["at_home_site"], item["crew"]))
    return {
        "site": site["code"],
        "duty": duty,
        "starts_at": format_instant(start),
        "ends_at": format_instant(end),
        "required_certification": required_cert,
        "eligible_count": sum(1 for item in assessed if item["eligible"]),
        "crew": assessed,
    }


def roster_report(store: Store, *, start: str, end: str, site_code: str | None = None) -> Payload:
    """Scheduled hours per crew/duty/site over a window, with cert risks."""
    window_start, window_end = parse_instant(start, "from"), parse_instant(end, "to")
    require_period(window_start, window_end, "roster window")
    site_id = int(get_site_row(store, site_code)["id"]) if site_code else None
    rows = store.fetch_all(
        "SELECT shifts.code, shifts.duty, shifts.starts_at, shifts.ends_at, shifts.crew_id,"
        " crew_members.code AS crew_code, crew_members.name AS crew_name,"
        " sites.code AS site_code FROM shifts"
        " JOIN crew_members ON crew_members.id = shifts.crew_id"
        " JOIN sites ON sites.id = shifts.site_id"
        " WHERE shifts.status = 'scheduled' AND shifts.starts_at < ?"
        " AND ? < shifts.ends_at AND (? IS NULL OR shifts.site_id = ?)"
        " ORDER BY shifts.starts_at, shifts.code",
        (format_instant(window_end), format_instant(window_start), site_id, site_id),
    )
    per_crew: dict[str, Payload] = {}
    per_duty: dict[str, int] = {}
    per_site: dict[str, int] = {}
    cert_risks: list[Payload] = []
    total_seconds = 0
    for row in rows:
        shift_start = parse_instant(str(row["starts_at"]))
        shift_end = parse_instant(str(row["ends_at"]))
        seconds = overlap_seconds(shift_start, shift_end, window_start, window_end)
        total_seconds += seconds
        entry = per_crew.setdefault(
            str(row["crew_code"]),
            {
                "crew": row["crew_code"],
                "name": row["crew_name"],
                "shifts": 0,
                "scheduled_seconds": 0,
                "duties": {},
            },
        )
        entry["shifts"] = int(entry["shifts"]) + 1
        entry["scheduled_seconds"] = int(entry["scheduled_seconds"]) + seconds
        duties: dict[str, int] = entry["duties"]
        duties[str(row["duty"])] = duties.get(str(row["duty"]), 0) + seconds
        per_duty[str(row["duty"])] = per_duty.get(str(row["duty"]), 0) + seconds
        per_site[str(row["site_code"])] = per_site.get(str(row["site_code"]), 0) + seconds
        required = crew_module.DUTY_CERT[str(row["duty"])]
        if required is not None:
            # The last day actually worked: a shift ending at
            # midnight works no part of its end date, and a renewal
            # valid that day covers the remainder, so neither is a
            # risk even though a cert expires inside the shift.
            last_worked = (shift_end - timedelta(seconds=1)).date().isoformat()
            covered = crew_module.valid_certification(
                store, int(row["crew_id"]), required, last_worked
            )
            expiring = (
                None
                if covered is not None
                else store.fetch_one(
                    "SELECT certifications.code, certifications.expires_on"
                    " FROM certifications JOIN crew_members"
                    " ON crew_members.id = certifications.crew_id"
                    " WHERE crew_members.code = ? AND certifications.kind = ?"
                    " AND certifications.issued_on <= ?"
                    " AND certifications.expires_on >= ?"
                    " AND certifications.expires_on < ?",
                    (
                        row["crew_code"],
                        required,
                        shift_start.date().isoformat(),
                        shift_start.date().isoformat(),
                        last_worked,
                    ),
                )
            )
            if expiring is not None:
                cert_risks.append(
                    {
                        "shift": row["code"],
                        "crew": row["crew_code"],
                        "duty": row["duty"],
                        "certification": expiring["code"],
                        "expires_on": expiring["expires_on"],
                    }
                )
    crew_rows = sorted(per_crew.values(), key=lambda item: str(item["crew"]))
    for entry in crew_rows:
        entry["scheduled_hours"] = round(int(entry["scheduled_seconds"]) / 3600, 2)
    return {
        "from": format_instant(window_start),
        "to": format_instant(window_end),
        "site": site_code,
        "shift_count": len(rows),
        "scheduled_seconds": total_seconds,
        "scheduled_hours": round(total_seconds / 3600, 2),
        "crew": crew_rows,
        "by_duty_seconds": per_duty,
        "by_site_seconds": per_site,
        "certification_risks": cert_risks,
    }
