"""Crew members, certifications and shift scheduling.

Scheduling rules: no overlapping shifts for one person, at least 11
hours rest between shifts, shifts at most 12 hours, and duties that
require a certification (electrical, height work, battery work) need a
certification valid on the shift start date, and at most 60
scheduled hours in any rolling seven days.
"""

from __future__ import annotations  # noqa: I001

from datetime import datetime, timedelta

from solvara import entity, validate
from solvara.entity_lifecycle import TransitionSpec, transitioner
from solvara.entity_present import present_all
from solvara.errors import ConflictError, ValidationError
from solvara.render import Payload
from solvara.sites import get_site_row
from solvara.store import Store
from solvara.timeutil import format_instant, overlaps, parse_day, parse_instant
from solvara.units import require_positive
from solvara.validity import horizon_day

from solvara.crew_records import (
    CREW_ROLES as CREW_ROLES,
    CERT_KINDS as CERT_KINDS,
    DUTIES as DUTIES,
    DUTY_CERT as DUTY_CERT,
    MIN_REST as MIN_REST,
    MAX_SHIFT as MAX_SHIFT,
    MAX_WEEKLY as MAX_WEEKLY,
    WEEK as WEEK,
    _CREW_SPEC as _CREW_SPEC,
    _CREW_SELECT as _CREW_SELECT,
    _crew_row as _crew_row,
    _move as _move,
    add_crew as add_crew,
    set_crew_status as set_crew_status,
    list_crew as list_crew,
    _CERT_SELECT as _CERT_SELECT,
    cert_row as cert_row,
    _CERT_SPEC as _CERT_SPEC,
    add_certification as add_certification,
)


list_certifications = entity.lister(
    "list_certifications",
    _CERT_SELECT,
    _CERT_SPEC,
    "certifications.expires_on",
    (("crew_code", "crew_members.code", validate.optional_code),),
)


def expiring_certifications(store: Store, *, within_days: int, as_of: str) -> list[Payload]:
    require_positive(within_days, "within_days")
    start = parse_day(as_of, "as_of")
    end = horizon_day(start, within_days)
    rows = store.fetch_all(
        "SELECT certifications.*, crew_members.code AS crew_code FROM certifications"
        " JOIN crew_members ON crew_members.id = certifications.crew_id"
        " WHERE certifications.expires_on >= ? AND certifications.expires_on <= ?"
        " ORDER BY certifications.expires_on",
        (start.isoformat(), end.isoformat()),
    )
    return present_all(rows, _CERT_SPEC)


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
shift_row = entity.row_lookup(_SHIFT_SELECT, "shifts", "shift")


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
        return entity.create_row(
            store,
            actor,
            table="shifts",
            label="shift",
            values={
                "code": code,
                "crew_id": crew["id"],
                "site_id": site["id"],
                "duty": duty,
                "starts_at": format_instant(start),
                "ends_at": format_instant(end),
                "status": "scheduled",
            },
            audit_action="shift.add",
            entity="shift",
            detail=f"{crew_code} {duty}",
            lookup=shift_row,
            spec=_SHIFT_SPEC,
            stamps=("created_at",),
        )


cancel_shift = transitioner(
    "cancel_shift",
    shift_row,
    TransitionSpec(
        spec=_SHIFT_SPEC,
        table="shifts",
        label="shift",
        allowed_from=("scheduled",),
        target="cancelled",
        entity="shift",
        audit_action="shift.cancel",
        audit_detail="",
        touch=False,
    ),
)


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
