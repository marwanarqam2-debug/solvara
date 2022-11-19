"""Training courses and assessed completion records.

A course teaches one competency kind (a certification kind or a shift
duty) at a level from 1 (awareness) to 5 (expert assessor). A record
is one crew member's assessed attempt: the assessor is never the
person recording it, a scored pass needs at least half marks, and a
pass stays valid through ``expires_on`` — the completion date plus
the course validity in calendar months, or forever when the course
validity is zero months. Failed attempts are kept: they are evidence
of a gap, not rows to hide.
"""

from __future__ import annotations

from datetime import date, timedelta

from solvara import entity, validate
from solvara.crew import CERT_KINDS, DUTIES
from solvara.errors import ConflictError, ValidationError
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import add_months, parse_day
from solvara.units import format_bp, format_milliunits, half_up_div, ratio_bp

COMPETENCY_KINDS = CERT_KINDS + tuple(duty for duty in DUTIES if duty not in CERT_KINDS)
COURSE_STATUSES = ("active", "retired")
RESULTS = ("pass", "fail")
PASS_MARK_BP = 5_000
MAX_LEVEL = 5

_COURSE_SPEC: entity.Spec = (
    "code",
    "title",
    "provider",
    "kind",
    "level",
    "duration_hours_milli",
    ("duration_hours", lambda r: format_milliunits(int(r["duration_hours_milli"]))),
    "validity_months",
    "status",
    "created_by",
    "note",
)
course_row = entity.row_lookup(
    "SELECT * FROM training_courses", "training_courses", "training course"
)


def require_level(level: int, field: str = "level") -> int:
    """Competency levels run 1..5 everywhere they appear."""
    if not 1 <= level <= MAX_LEVEL:
        raise ValidationError(f"{field} must be between 1 and {MAX_LEVEL}", code="bad_level")
    return level


def add_course(
    store: Store,
    actor: str,
    *,
    code: str,
    title: str,
    provider: str,
    kind: str,
    level: int = 1,
    duration_hours_milli: int,
    validity_months: int = 0,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    title = validate.require_name(title, "title")
    provider = validate.require_name(provider, "provider", max_len=120)
    kind = validate.require_choice(kind, COMPETENCY_KINDS, "kind")
    require_level(level)
    if not 0 < duration_hours_milli <= 1_000_000:
        raise ValidationError(
            "course duration must be over zero and at most 1000 hours",
            code="bad_duration",
        )
    if not 0 <= validity_months <= 600:
        raise ValidationError(
            "validity must be between 0 and 600 months", code="bad_validity"
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        entity.require_unique_code(store, "training_courses", code, "training course")
        entity.insert_coded_row(
            store,
            actor,
            table="training_courses",
            values={
                "code": code,
                "title": title,
                "provider": provider,
                "kind": kind,
                "level": level,
                "duration_hours_milli": duration_hours_milli,
                "validity_months": validity_months,
                "status": "active",
                "created_by": actor,
                "note": note,
            },
            audit_action="training.course_add",
            entity="training_course",
            detail=f"{kind} level {level} from {provider}",
        )
        return entity.present(course_row(store, code), _COURSE_SPEC)


def get_course(store: Store, code: str) -> Payload:
    """One course plus how many records reference it."""
    row = course_row(store, code)
    payload = entity.present(row, _COURSE_SPEC)
    counts = store.fetch_one(
        "SELECT COUNT(*) AS attempts,"
        " SUM(CASE WHEN result = 'pass' THEN 1 ELSE 0 END) AS passes"
        " FROM training_records WHERE course_id = ?",
        (row["id"],),
    )
    payload["record_count"] = int(counts["attempts"]) if counts else 0
    payload["pass_count"] = int(counts["passes"] or 0) if counts else 0
    return payload


list_courses = entity.lister(
    "list_courses",
    "SELECT * FROM training_courses",
    _COURSE_SPEC,
    "training_courses.code",
    (
        ("kind", "training_courses.kind", validate.choice_filter(COMPETENCY_KINDS, "kind")),
        ("status", "training_courses.status", validate.choice_filter(COURSE_STATUSES, "status")),
    ),
)


def set_course_status(store: Store, actor: str, code: str, status: str) -> Payload:
    """Retire a course (records stay readable) or bring it back."""
    status = validate.require_choice(status, COURSE_STATUSES, "status")
    with store.transaction():
        entity.set_status(
            store,
            actor,
            table="training_courses",
            label="training course",
            current_row=course_row(store, code),
            allowed_from=tuple(s for s in COURSE_STATUSES if s != status),
            target=status,
            entity="training_course",
            audit_action="training.course_status",
        )
        return entity.present(course_row(store, code), _COURSE_SPEC)
