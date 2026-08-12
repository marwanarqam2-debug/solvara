"""Terminal report: one batched ammonia corridor scan.

The report is one scan as of a date over every terminal
(optionally one corridor role): approved storage spheres
allocated, loading calls with verified tonnage loaded and
the latest loading grade, safety checks with the latest
health, and the age of the latest record of each kind. An
active terminal is a concern (exit 1 through the CLI) when
a call or check has failed, any record sits unverified, no
approved sphere is allocated, no call is on record or the
last one is older than the call cadence, check evidence is
missing or stale, or the latest check grades watch or
stop. Draft, suspended and retired terminals report
without concerns: they are not loading, so their state is
information, not an alarm. Child rows are fetched in three
grouped scans keyed by terminal, not a query per terminal.
"""

from __future__ import annotations

from datetime import date

from solvara import errors, validate
from solvara import nh3_terminals as terminals
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import date_or_today, parse_day
from solvara.units import ratio_bp

CALL_CADENCE_DAYS = 90
CHECK_CADENCE_DAYS = 90


def _by_terminal(rows: list[Row]) -> dict[int, list[Row]]:
    grouped: dict[int, list[Row]] = {}
    for row in rows:
        grouped.setdefault(int(row["terminal_id"]), []).append(row)
    return grouped


def _age_days(day: date, latest: object) -> int | None:
    if not latest:
        return None
    return (day - parse_day(str(latest), "checked_on")).days


def terminal_report(
    store: Store,
    *,
    role: str | None = None,
    as_of: str | None = None,
) -> Payload:
    chosen = validate.optional_choice(role, terminals.ROLES, "role")
    day = date_or_today(as_of, "as_of")
    rows = store.fetch_all(
        "SELECT nh3_terminals.*, sites.code AS site_code"
        " FROM nh3_terminals"
        " JOIN sites ON sites.id = nh3_terminals.site_id"
        " WHERE (? IS NULL OR nh3_terminals.role = ?)"
        " ORDER BY nh3_terminals.code",
        (chosen, chosen),
    )
    spheres = _by_terminal(
        store.fetch_all(
            "SELECT * FROM nh3_spheres WHERE status = 'approved' ORDER BY filled_on, code"
        )
    )
    calls = _by_terminal(
        store.fetch_all("SELECT * FROM nh3_calls WHERE status <> 'void' ORDER BY loaded_on, code")
    )
    checks = _by_terminal(
        store.fetch_all(
            "SELECT * FROM nh3_checks WHERE status <> 'void' ORDER BY checked_on, code"
        )
    )
    presented: list[Payload] = []
    for row in rows:
        terminal_id = int(row["id"])
        own_spheres = spheres.get(terminal_id, [])
        own_calls = calls.get(terminal_id, [])
        own_checks = checks.get(terminal_id, [])
        verified = [call for call in own_calls if call["status"] == "verified"]
        loaded = sum(int(call["loaded_tonnes"]) for call in verified)
        unverified = sum(
            1 for child in (*own_calls, *own_checks) if child["status"] == "recorded"
        )
        failed_calls = sum(1 for call in own_calls if call["result"] == "fail")
        failed_checks = sum(1 for check in own_checks if check["result"] == "fail")
        last_call = own_calls[-1] if own_calls else None
        last_check = own_checks[-1] if own_checks else None
        call_age = _age_days(day, last_call["loaded_on"] if last_call else None)
        check_age = _age_days(day, last_check["checked_on"] if last_check else None)
        reasons: list[str] = []
        if row["status"] == "active":
            if failed_calls:
                reasons.append("call_failed")
            if failed_checks:
                reasons.append("check_failed")
            if unverified:
                reasons.append("unverified_record")
            if not own_spheres:
                reasons.append("no_approved_sphere")
            if last_call is None:
                reasons.append("no_call")
            elif call_age is not None and call_age > CALL_CADENCE_DAYS:
                reasons.append("call_stale")
            if last_check is None:
                reasons.append("no_check")
            elif check_age is not None and check_age > CHECK_CADENCE_DAYS:
                reasons.append("check_stale")
            if last_check is not None and last_check["health"] != "sound":
                reasons.append(f"check_{last_check['health']}")
        presented.append(
            {
                "terminal": row["code"],
                "site": row["site_code"],
                "corridor_ref": row["corridor_ref"],
                "terminal_ref": row["terminal_ref"],
                "role": row["role"],
                "transfer_mode": row["transfer_mode"],
                "status": row["status"],
                "approved_spheres": len(own_spheres),
                "calls": len(own_calls),
                "verified_calls": len(verified),
                "failed_calls": failed_calls,
                "verified_loaded_tonnes": loaded,
                "latest_loading_grade": (last_call["loading_grade"] if last_call else None),
                "last_call_on": last_call["loaded_on"] if last_call else None,
                "call_age_days": call_age,
                "checks": len(own_checks),
                "failed_checks": failed_checks,
                "latest_health": last_check["health"] if last_check else None,
                "check_age_days": check_age,
                "unverified_count": unverified,
                "concern": bool(reasons),
                "concerns": reasons,
            }
        )
    active = [row for row in presented if row["status"] == "active"]
    concerns = [row for row in presented if row["concern"]]
    return {
        "as_of": day.isoformat(),
        "role": chosen,
        "terminal_count": len(presented),
        "active_count": len(active),
        "active_bp": ratio_bp(len(active), len(presented)),
        "concern_count": len(concerns),
        "has_nh3_concern": bool(concerns),
        "call_count": sum(int(row["calls"]) for row in presented),
        "verified_loaded_tonnes": sum(int(row["verified_loaded_tonnes"]) for row in presented),
        "failed_call_count": sum(int(row["failed_calls"]) for row in presented),
        "failed_check_count": sum(int(row["failed_checks"]) for row in presented),
        "unverified_count": sum(int(row["unverified_count"]) for row in presented),
        "terminals": presented,
    }


def require_report_role(role: str | None) -> str | None:
    """Validate a report role filter outside a store scan."""
    chosen = validate.optional_choice(role, terminals.ROLES, "role")
    if role is not None and chosen is None:  # pragma: no cover
        raise errors.ValidationError("role is invalid", code="nh3_role_invalid")
    return chosen
