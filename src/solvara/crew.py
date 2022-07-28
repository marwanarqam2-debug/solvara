"""Crew members, certifications and shift scheduling.

Scheduling rules: no overlapping shifts for one person, at least 11
hours rest between shifts, shifts at most 12 hours, and duties that
require a certification (electrical, height work, battery work) need a
certification valid on the shift start date, and at most 60
scheduled hours in any rolling seven days.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from solvara import entity, validate
from solvara.errors import ConflictError, NotFoundError, ValidationError
from solvara.render import Payload
from solvara.sites import get_site_row
from solvara.store import Row, Store
from solvara.timeutil import format_instant, now_utc, overlaps, parse_day, parse_instant
from solvara.units import require_positive

CREW_ROLES = ("operator", "electrician", "technician", "supervisor")
CERT_KINDS = (
    "electrical",
    "working_at_height",
    "lockout_tagout",
    "battery",
    "wind_turbine",
    "solar_array",
)
DUTIES = ("operations", "electrical", "height_work", "battery_work")
DUTY_CERT: dict[str, str | None] = {
    "operations": None,
    "electrical": "electrical",
    "height_work": "working_at_height",
    "battery_work": "battery",
}
MIN_REST = timedelta(hours=11)
MAX_SHIFT = timedelta(hours=12)
MAX_WEEKLY = timedelta(hours=60)
WEEK = timedelta(days=7)


def _must(row: Row | None) -> Row:
    if row is None:  # pragma: no cover - row was just written in this transaction
        raise NotFoundError("record vanished after write", code="not_found")
    return row


_CREW_SPEC: entity.Spec = (
    "code",
    "name",
    "role",
    "status",
    ("home_site", "home_site_code"),
)
_CREW_SELECT = (
    "SELECT crew_members.*, sites.code AS home_site_code FROM crew_members"
    " LEFT JOIN sites ON sites.id = crew_members.home_site_id"
)


_crew_row = entity.row_lookup(_CREW_SELECT, "crew_members", "crew member", "crew_not_found")


def add_crew(
    store: Store,
    actor: str,
    *,
    code: str,
    name: str,
    role: str,
    home_site_code: str | None = None,
) -> Payload:
    code = validate.require_code(code)
    name = validate.require_name(name)
    role = validate.require_choice(role, CREW_ROLES, "role")
    now = format_instant(now_utc())
    with store.transaction():
        home_site_id = None
        if home_site_code is not None:
            home_site_id = int(get_site_row(store, home_site_code)["id"])
        entity.require_unique_code(store, "crew_members", code, "crew")
        store.execute(
            "INSERT INTO crew_members(code, name, role, status, home_site_id,"
            " created_at, updated_at) VALUES (?, ?, ?, 'active', ?, ?, ?)",
            (code, name, role, home_site_id, now, now),
        )
        store.audit(actor, "crew.add", "crew", code, role)
        return entity.present(_crew_row(store, code), _CREW_SPEC)


def set_crew_status(store: Store, actor: str, code: str, status: str) -> Payload:
    status = validate.require_choice(status, ("active", "inactive"), "status")
    with store.transaction():
        row = _crew_row(store, code)
        entity.require_status_change("crew", code, str(row["status"]), status)
        store.execute(
            "UPDATE crew_members SET status = ?, updated_at = ? WHERE id = ?",
            (status, format_instant(now_utc()), row["id"]),
        )
        store.audit(actor, "crew.status", "crew", str(row["code"]), status)
        return entity.present(_crew_row(store, code), _CREW_SPEC)


list_crew = entity.lister(
    "list_crew",
    _CREW_SELECT,
    _CREW_SPEC,
    "crew_members.code",
    (("status", "crew_members.status", validate.choice_filter(("active", "inactive"), "status")),),
)


_CERT_SPEC: entity.Spec = (
    "code",
    ("crew", "crew_code"),
    "kind",
    "issued_on",
    "expires_on",
)


def add_certification(
    store: Store,
    actor: str,
    *,
    code: str,
    crew_code: str,
    kind: str,
    issued_on: str,
    expires_on: str,
) -> Payload:
    code = validate.require_code(code)
    kind = validate.require_choice(kind, CERT_KINDS, "kind")
    issued, expires = parse_day(issued_on, "issued_on"), parse_day(expires_on, "expires_on")
    if expires <= issued:
        raise ValidationError("certification expiry must be after issue", code="bad_period")
    with store.transaction():
        crew = _crew_row(store, crew_code)
        entity.require_unique_code(store, "certifications", code, "certification")
        clash = store.fetch_one(
            "SELECT code FROM certifications WHERE crew_id = ? AND kind = ?"
            " AND issued_on <= ? AND expires_on >= ?",
            (crew["id"], kind, expires.isoformat(), issued.isoformat()),
        )
        if clash is not None:
            raise ConflictError(
                f"{kind} certification overlaps {clash['code']} for {crew_code}",
                code="certification_overlap",
            )
        store.execute(
            "INSERT INTO certifications(code, crew_id, kind, issued_on, expires_on, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (
                code,
                crew["id"],
                kind,
                issued.isoformat(),
                expires.isoformat(),
                format_instant(now_utc()),
            ),
        )
        store.audit(actor, "cert.add", "certification", code, f"{kind} for {crew_code}")
        row = store.fetch_one(
            "SELECT certifications.*, crew_members.code AS crew_code FROM certifications"
            " JOIN crew_members ON crew_members.id = certifications.crew_id"
            " WHERE certifications.code = ?",
            (code,),
        )
        return entity.present(_must(row), _CERT_SPEC)


list_certifications = entity.lister(
    "list_certifications",
    "SELECT certifications.*, crew_members.code AS crew_code FROM certifications"
    " JOIN crew_members ON crew_members.id = certifications.crew_id",
    _CERT_SPEC,
    "certifications.expires_on",
    (("crew_code", "crew_members.code", validate.optional_code),),
)


def expiring_certifications(store: Store, *, within_days: int, as_of: str) -> list[Payload]:
    require_positive(within_days, "within_days")
    start = parse_day(as_of, "as_of")
    end = start + timedelta(days=within_days)
    rows = store.fetch_all(
        "SELECT certifications.*, crew_members.code AS crew_code FROM certifications"
        " JOIN crew_members ON crew_members.id = certifications.crew_id"
        " WHERE certifications.expires_on >= ? AND certifications.expires_on <= ?"
        " ORDER BY certifications.expires_on",
        (start.isoformat(), end.isoformat()),
    )
    return entity.present_all(rows, _CERT_SPEC)


_SHIFT_SPEC: entity.Spec = (
    "code",
    ("crew", "crew_code"),
    ("site", "site_code"),
    "duty",
    "starts_at",
    "ends_at",
    "status",
)
_SHIFT_SELECT = (
    "SELECT shifts.*, crew_members.code AS crew_code, sites.code AS site_code"
    " FROM shifts JOIN crew_members ON crew_members.id = shifts.crew_id"
    " JOIN sites ON sites.id = shifts.site_id"
)


def shift_conflicts(
    store: Store, crew_id: int, crew_code: str, start: datetime, end: datetime
) -> list[tuple[str, str]]:
    """Every scheduling rule a proposed shift would break, in rule order.

    One implementation serves both ``add_shift`` (raise the first) and
    eligibility reporting (show them all), so the two can never drift.
    The weekly cap counts scheduled seconds overlapping the rolling
    seven days before the proposed shift ends.
    """
    found: list[tuple[str, str]] = []
    existing = store.fetch_all(
        "SELECT * FROM shifts WHERE crew_id = ? AND status = 'scheduled' ORDER BY starts_at",
        (crew_id,),
    )
    weekly = end - start
    for row in existing:
        other_start = parse_instant(str(row["starts_at"]))
        other_end = parse_instant(str(row["ends_at"]))
        if overlaps(start, end, other_start, other_end):
            found.append(("shift_overlap", f"shift overlaps {row['code']} for {crew_code}"))
        elif max(start - other_end, other_start - end) < MIN_REST:
            found.append(("rest_violation", f"less than 11 hours rest around shift {row['code']}"))
        window_start = end - WEEK
        clipped = min(other_end, end) - max(other_start, window_start)
        if clipped > timedelta(0):
            weekly += clipped
    if weekly > MAX_WEEKLY:
        found.append(
            ("weekly_hours_exceeded", f"more than 60 scheduled hours in 7 days for {crew_code}")
        )
    return found


def valid_certification(store: Store, crew_id: int, kind: str, on_day: str) -> str | None:
    """Code of a certification of ``kind`` valid on ``on_day``, if any."""
    row = store.fetch_one(
        "SELECT code FROM certifications WHERE crew_id = ? AND kind = ?"
        " AND issued_on <= ? AND expires_on >= ? ORDER BY expires_on",
        (crew_id, kind, on_day, on_day),
    )
    return str(row["code"]) if row is not None else None


def add_shift(
    store: Store,
    actor: str,
    *,
    code: str,
    crew_code: str,
    site_code: str,
    duty: str,
    starts_at: str,
    ends_at: str,
) -> Payload:
    code = validate.require_code(code)
    duty = validate.require_choice(duty, DUTIES, "duty")
    start, end = parse_instant(starts_at, "starts_at"), parse_instant(ends_at, "ends_at")
    if end <= start:
        raise ValidationError("shift end must be after start", code="bad_period")
    if end - start > MAX_SHIFT:
        raise ConflictError("shift exceeds the 12-hour maximum", code="shift_too_long")
    with store.transaction():
        crew = _crew_row(store, crew_code)
        if crew["status"] != "active":
            raise ConflictError(f"crew {crew_code} is inactive", code="crew_inactive")
        site = get_site_row(store, site_code)
        entity.require_unique_code(store, "shifts", code, "shift")
        required_cert = DUTY_CERT[duty]
        if required_cert is not None and (
            valid_certification(store, int(crew["id"]), required_cert, start.date().isoformat())
            is None
        ):
            raise ConflictError(
                f"duty {duty} requires a valid {required_cert} certification",
                code="certification_required",
            )
        conflicts = shift_conflicts(store, int(crew["id"]), crew_code, start, end)
        if conflicts:
            raise ConflictError(conflicts[0][1], code=conflicts[0][0])
        store.execute(
            "INSERT INTO shifts(code, crew_id, site_id, duty, starts_at, ends_at, status,"
            " created_at) VALUES (?, ?, ?, ?, ?, ?, 'scheduled', ?)",
            (
                code,
                crew["id"],
                site["id"],
                duty,
                format_instant(start),
                format_instant(end),
                format_instant(now_utc()),
            ),
        )
        store.audit(actor, "shift.add", "shift", code, f"{crew_code} {duty}")
        created = store.fetch_one(f"{_SHIFT_SELECT} WHERE shifts.code = ?", (code,))
        return entity.present(_must(created), _SHIFT_SPEC)


def cancel_shift(store: Store, actor: str, code: str) -> Payload:
    with store.transaction():
        found = store.fetch_one(
            f"{_SHIFT_SELECT} WHERE shifts.code = ?", (validate.require_code(code),)
        )
        row = entity.require_row(found, "shift", code)
        entity.require_status_change("shift", code, str(row["status"]), "cancelled")
        store.execute("UPDATE shifts SET status = 'cancelled' WHERE id = ?", (row["id"],))
        store.audit(actor, "shift.cancel", "shift", str(row["code"]))
        updated = store.fetch_one(f"{_SHIFT_SELECT} WHERE shifts.code = ?", (code,))
        return entity.present(_must(updated), _SHIFT_SPEC)


list_shifts = entity.lister(
    "list_shifts",
    _SHIFT_SELECT,
    _SHIFT_SPEC,
    "shifts.starts_at",
    (
        ("crew_code", "crew_members.code", validate.optional_code),
        ("site_code", "sites.code", validate.optional_code),
    ),
)
