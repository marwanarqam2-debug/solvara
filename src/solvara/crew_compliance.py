"""Read-only crew compliance report: certifications, load and rest.

Certification status is judged for every kind in ``CERT_KINDS`` --
the schema has no required-kind-per-role mapping, so a kind never
held (or not yet issued) is honestly ``missing``; ``missing`` and
``expiring`` warn, only ``expired`` fails. Load clips scheduled
shifts to the trailing 7/28 calendar days ending on the as-of day.
Rest violations are shifts whose gap after the binding predecessor
(the earlier shift ending latest) is under the 11-hour minimum
``shift add`` enforces, overlaps included, reported when the later
shift starts inside the 28-day window; ``shift add`` refuses such
pairs, so one here arrived by import/restore/direct edit -- exactly
what an audit catches. Three batched queries; nothing is written.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

from solvara import validate
from solvara.crew_records import CERT_KINDS, MAX_WEEKLY, MIN_REST
from solvara.errors import NotFoundError
from solvara.render import Payload
from solvara.store import Store
from solvara.timeutil import day_start, format_instant, overlap_seconds, parse_day, parse_instant
from solvara.units import require_non_negative
from solvara.validity import horizon_day

DEFAULT_WARN_DAYS = 30
_SEVERITY = {"expired": 3, "missing": 2, "expiring": 1, "valid": 0}  # worst-first
_STATUSES = ("valid", "expiring", "expired", "missing")


def _hours(seconds: int) -> float:
    return round(seconds / 3600, 2)


def _cert_cell(kind: str, rows: list[Payload], as_of: date, warn_horizon: date) -> Payload:
    """One member-by-kind cell: the covering certificate speaks, else
    the most recently expired, else the next future issue (``missing``
    until it starts). Expiry on the as-of day is ``expiring``, not
    ``expired`` -- valid through expiry day, as ``valid_certification``.
    """
    issued = [row for row in rows if str(row["issued_on"]) <= as_of.isoformat()]
    covering = [row for row in issued if str(row["expires_on"]) >= as_of.isoformat()]
    chosen: Payload | None = None
    if covering or issued:
        chosen = max(covering or issued, key=lambda row: str(row["expires_on"]))
    elif rows:
        chosen = min(rows, key=lambda row: str(row["issued_on"]))
    expires = date.fromisoformat(str(chosen["expires_on"])) if chosen else None
    if covering and expires is not None:
        status = "expiring" if expires <= warn_horizon else "valid"
    elif issued:
        status = "expired"
    else:
        status = "missing"
    return {
        "kind": kind,
        "status": status,
        "certification": chosen["code"] if chosen else None,
        "issued_on": chosen["issued_on"] if chosen else None,
        "expires_on": chosen["expires_on"] if chosen else None,
        "days_to_expiry": (expires - as_of).days if status != "missing" and expires else None,
    }


def _load_and_violations(
    shifts: list[tuple[datetime, datetime, str]],
    window_7: tuple[datetime, datetime],
    window_28: tuple[datetime, datetime],
) -> Payload:
    """Clipped load in both windows plus rest/overlap violations."""
    seconds = {7: 0, 28: 0}
    counts = {7: 0, 28: 0}
    for start, end, _code in shifts:
        for days, window in ((7, window_7), (28, window_28)):
            clipped = overlap_seconds(start, end, window[0], window[1])
            if clipped:
                seconds[days] += clipped
                counts[days] += 1
    violations: list[Payload] = []
    binding: tuple[datetime, datetime, str] | None = None
    for start, end, code in shifts:
        if binding is not None and window_28[0] <= start < window_28[1]:
            gap = start - binding[1]
            if gap < MIN_REST:
                violations.append(
                    {
                        "kind": "overlap" if gap < timedelta(0) else "rest_violation",
                        "previous_shift": binding[2],
                        "shift": code,
                        "previous_ends_at": format_instant(binding[1]),
                        "starts_at": format_instant(start),
                        "rest_seconds": int(gap.total_seconds()),
                        "rest_hours": _hours(int(gap.total_seconds())),
                        "min_rest_hours": MIN_REST.total_seconds() / 3600,
                    }
                )
        if binding is None or end > binding[1]:
            binding = (start, end, code)
    return {
        **{
            f"{k}_{d}d": v
            for d in (7, 28)
            for k, v in (
                ("shifts", counts[d]),
                ("seconds", seconds[d]),
                ("hours", _hours(seconds[d])),
            )
        },
        "over_weekly_cap": seconds[7] > MAX_WEEKLY.total_seconds(),
        "violations": violations,
        "violation_count": len(violations),
    }


def compliance_report(
    store: Store,
    *,
    as_of: str,
    warn_days: int = DEFAULT_WARN_DAYS,
    crew_code: str | None = None,
    include_inactive: bool = False,
) -> Payload:
    """Fleet snapshot (module docstring has the rules). Active crew
    only by default -- an inactive member's lapsed certificate should
    not fail the fleet forever; ``crew_code`` asks about that person
    regardless of status.
    """
    day = parse_day(as_of, "as_of")
    warn_days = require_non_negative(warn_days, "warn_days")
    crew_code = validate.optional_code(crew_code, "crew")
    warn_horizon = horizon_day(day, warn_days)
    start_7, start_28 = horizon_day(day, -6), horizon_day(day, -27)
    end_day = horizon_day(day, 1)
    window_end = day_start(end_day) if end_day > day else datetime.max.replace(tzinfo=timezone.utc)
    window_7 = (day_start(start_7), window_end)
    window_28 = (day_start(start_28), window_end)
    # A predecessor breaks rest only if it ends within MIN_REST before a window shift.
    floor = datetime.min.replace(tzinfo=timezone.utc)
    fetch_from = window_28[0] - MIN_REST if window_28[0] > floor + MIN_REST else floor
    crew_rows = store.fetch_all(
        "SELECT crew_members.*, sites.code AS home_site_code FROM crew_members"
        " LEFT JOIN sites ON sites.id = crew_members.home_site_id"
        " WHERE (? IS NULL OR crew_members.code = ?)"
        " AND (? OR ? IS NOT NULL OR crew_members.status = 'active')"
        " ORDER BY crew_members.code",
        (crew_code, crew_code, int(include_inactive), crew_code),
    )
    if crew_code is not None and not crew_rows:
        raise NotFoundError(f"crew member not found: {crew_code}", code="crew_not_found")
    cert_rows = store.fetch_all(
        "SELECT certifications.*, crew_members.code AS crew_code FROM certifications"
        " JOIN crew_members ON crew_members.id = certifications.crew_id"
        " WHERE (? IS NULL OR crew_members.code = ?)"
        " AND (? OR ? IS NOT NULL OR crew_members.status = 'active')"
        " ORDER BY crew_members.code, certifications.kind, certifications.expires_on",
        (crew_code, crew_code, int(include_inactive), crew_code),
    )
    shift_rows = store.fetch_all(
        "SELECT shifts.code, shifts.starts_at, shifts.ends_at,"
        " crew_members.code AS crew_code FROM shifts"
        " JOIN crew_members ON crew_members.id = shifts.crew_id"
        " WHERE shifts.status = 'scheduled' AND (? IS NULL OR crew_members.code = ?)"
        " AND (? OR ? IS NOT NULL OR crew_members.status = 'active')"
        " AND shifts.starts_at < ? AND shifts.ends_at > ?"
        " ORDER BY crew_members.code, shifts.starts_at, shifts.code",
        (
            crew_code,
            crew_code,
            int(include_inactive),
            crew_code,
            format_instant(window_end),
            format_instant(fetch_from),
        ),
    )
    certs_by_crew: dict[str, dict[str, list[Payload]]] = {}
    for row in cert_rows:
        kinds = certs_by_crew.setdefault(str(row["crew_code"]), {})
        kinds.setdefault(str(row["kind"]), []).append(row)
    shifts_by_crew: dict[str, list[tuple[datetime, datetime, str]]] = {}
    for row in shift_rows:
        entry = (parse_instant(str(row["starts_at"])), parse_instant(str(row["ends_at"])))
        shifts_by_crew.setdefault(str(row["crew_code"]), []).append((*entry, str(row["code"])))

    members: list[Payload] = []
    for member in crew_rows:
        code = str(member["code"])
        kinds = certs_by_crew.get(code, {})
        cells = [_cert_cell(kind, kinds.get(kind, []), day, warn_horizon) for kind in CERT_KINDS]
        load = _load_and_violations(shifts_by_crew.get(code, []), window_7, window_28)
        flags = [f"{c['status']}:{c['kind']}" for c in cells if c["status"] != "valid"]
        flags += ["over_weekly_cap"] if load["over_weekly_cap"] else []
        flags += [str(item["kind"]) for item in load["violations"]]
        members.append(
            {
                "crew": code,
                "name": member["name"],
                "role": member["role"],
                "status": member["status"],
                "home_site": member["home_site_code"],
                "cert_status": max(
                    (str(cell["status"]) for cell in cells), key=_SEVERITY.__getitem__
                ),
                "certifications": cells,
                **{
                    f"{band}_kinds": [c["kind"] for c in cells if c["status"] == band]
                    for band in ("expired", "expiring", "missing")
                },
                **load,
                "flags": flags,
            }
        )
    cells_by_status = {
        status: sum(1 for m in members for c in m["certifications"] if c["status"] == status)
        for status in _STATUSES
    }
    busiest = max(members, key=lambda m: int(m["seconds_7d"]), default=None)
    rollup: Payload = {
        "crew_count": len(members),
        "active_count": sum(1 for m in members if m["status"] == "active"),
        "inactive_count": sum(1 for m in members if m["status"] != "active"),
        "certification_cells": cells_by_status,
        "members_by_cert_status": {
            st: sum(1 for m in members if m["cert_status"] == st) for st in _STATUSES
        },
        **{
            f"members_with_{band}": sum(1 for m in members if m[f"{band}_kinds"])
            for band in ("expired", "expiring", "missing")
        },
        "expired_certifications": cells_by_status["expired"],
        "expiring_certifications": cells_by_status["expiring"],
        "total_seconds_7d": sum(int(m["seconds_7d"]) for m in members),
        "total_seconds_28d": sum(int(m["seconds_28d"]) for m in members),
        "max_hours_7d": (
            {"crew": busiest["crew"], "hours": busiest["hours_7d"]}
            if busiest is not None and int(busiest["seconds_7d"])
            else None
        ),
        "violation_count": sum(int(m["violation_count"]) for m in members),
        "members_with_violations": sum(1 for m in members if m["violation_count"]),
        "members_over_weekly_cap": sum(1 for m in members if m["over_weekly_cap"]),
    }
    rollup["total_hours_7d"] = _hours(int(rollup["total_seconds_7d"]))
    rollup["total_hours_28d"] = _hours(int(rollup["total_seconds_28d"]))
    compliant = not rollup["expired_certifications"] and not rollup["violation_count"]
    rollup["compliant"] = compliant
    return {
        "as_of": day.isoformat(),
        "warn_days": warn_days,
        "warn_horizon": warn_horizon.isoformat(),
        "include_inactive": include_inactive,
        "crew_filter": crew_code,
        "windows": {
            f"last_{d}_days": {"from": start.isoformat(), "to": day.isoformat()}
            for d, start in ((7, start_7), (28, start_28))
        },
        "rules": {"cert_kinds": list(CERT_KINDS), "min_rest_hours": 11.0, "weekly_cap_hours": 60.0},
        "crew": members,
        "rollup": rollup,
        "compliant": compliant,
    }
