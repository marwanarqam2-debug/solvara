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


_RECORD_SELECT = (
    "SELECT training_records.*, crew_members.code AS crew_code,"
    " crew_members.name AS crew_name, crew_members.role AS crew_role,"
    " training_courses.code AS course_code, training_courses.title AS course_title,"
    " training_courses.kind AS course_kind, training_courses.level AS course_level"
    " FROM training_records"
    " JOIN crew_members ON crew_members.id = training_records.crew_id"
    " JOIN training_courses ON training_courses.id = training_records.course_id"
)
_RECORD_SPEC: entity.Spec = (
    "code",
    ("crew", "crew_code"),
    ("crew_name", "crew_name"),
    ("crew_role", "crew_role"),
    ("course", "course_code"),
    ("course_title", "course_title"),
    ("kind", "course_kind"),
    ("level", "course_level"),
    "completed_on",
    "expires_on",
    "assessor",
    "result",
    "score_bp",
    ("score", lambda r: format_bp(r["score_bp"]) if r["score_bp"] is not None else None),
    "created_by",
    "note",
)
record_row = entity.row_lookup(_RECORD_SELECT, "training_records", "training record")


def expiry_for(completed: date, validity_months: int) -> date | None:
    """Last valid day of a pass, or None for a non-expiring course."""
    return add_months(completed, validity_months) if validity_months else None


def add_record(
    store: Store,
    actor: str,
    *,
    code: str,
    crew_code: str,
    course_code: str,
    completed_on: str,
    assessor: str,
    result: str,
    score_bp: int | None = None,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    result = validate.require_choice(result, RESULTS, "result")
    assessor = validate.require_name(assessor, "assessor", max_len=80)
    completed = parse_day(completed_on, "completed_on")
    note = validate.optional_text(note, "note")
    if score_bp is not None and not 0 <= score_bp <= 10_000:
        raise ValidationError("score must be between 0 and 100 percent", code="bad_score")
    if result == "pass" and score_bp is not None and score_bp < PASS_MARK_BP:
        raise ValidationError(
            "a scored pass needs at least 50 percent", code="score_below_pass_mark"
        )
    if assessor == actor:
        raise ConflictError(
            "the assessor cannot be the person recording the result",
            code="segregation_of_duties",
        )
    with store.transaction():
        crew = store.fetch_one(
            "SELECT * FROM crew_members WHERE code = ?", (validate.require_code(crew_code),)
        )
        crew = entity.require_row(crew, "crew member", crew_code, "crew_not_found")
        if crew["status"] != "active":
            raise ConflictError(f"crew {crew_code} is inactive", code="crew_inactive")
        course = course_row(store, course_code)
        if course["status"] != "active":
            raise ConflictError(
                f"course {course_code} is retired and takes no new records",
                code="course_retired",
            )
        entity.require_unique_code(store, "training_records", code, "training record")
        same_day = store.fetch_one(
            "SELECT code FROM training_records WHERE crew_id = ? AND course_id = ?"
            " AND completed_on = ?",
            (crew["id"], course["id"], completed.isoformat()),
        )
        if same_day is not None:
            raise ConflictError(
                f"{crew_code} already has record {same_day['code']} for"
                f" {course_code} on {completed.isoformat()}",
                code="duplicate_training_record",
            )
        expires = expiry_for(completed, int(course["validity_months"]))
        entity.insert_coded_row(
            store,
            actor,
            table="training_records",
            values={
                "code": code,
                "crew_id": crew["id"],
                "course_id": course["id"],
                "completed_on": completed.isoformat(),
                "expires_on": expires.isoformat() if expires else None,
                "assessor": assessor,
                "result": result,
                "score_bp": score_bp,
                "created_by": actor,
                "note": note,
            },
            audit_action="training.record_add",
            entity="training_record",
            detail=f"{crew_code} {result} {course_code}",
        )
        return entity.present(record_row(store, code), _RECORD_SPEC)


def get_record(store: Store, code: str) -> Payload:
    return entity.present(record_row(store, code), _RECORD_SPEC)


list_records = entity.lister(
    "list_records",
    _RECORD_SELECT,
    _RECORD_SPEC,
    "training_records.completed_on, training_records.code",
    (
        ("crew_code", "crew_members.code", validate.optional_code),
        ("course_code", "training_courses.code", validate.optional_code),
        ("result", "training_records.result", validate.choice_filter(RESULTS, "result")),
    ),
)


def _latest_passes(store: Store, as_of: date) -> list[Row]:
    """Newest pass per crew/course completed on or before ``as_of``.

    A renewal supersedes the older pass, so expiry reporting judges
    only the latest evidence; a later fail does not erase a pass that
    is still inside its validity window.
    """
    rows = store.fetch_all(
        f"{_RECORD_SELECT} WHERE training_records.result = 'pass'"
        " AND training_records.completed_on <= ?"
        " ORDER BY training_records.completed_on, training_records.code",
        (as_of.isoformat(),),
    )
    newest: dict[tuple[int, int], Row] = {}
    for row in rows:
        newest[(int(row["crew_id"]), int(row["course_id"]))] = row
    return list(newest.values())


def expiring_training(store: Store, *, as_of: str, within_days: int = 90) -> Payload:
    """Latest passes already expired or expiring inside the horizon."""
    day = parse_day(as_of, "as_of")
    if within_days < 0:
        raise ValidationError("within_days must not be negative", code="negative_value")
    horizon = day + timedelta(days=within_days)
    flagged: list[Payload] = []
    for row in _latest_passes(store, day):
        if row["expires_on"] is None:
            continue
        expires = parse_day(str(row["expires_on"]))
        if expires > horizon:
            continue
        item = entity.present(row, _RECORD_SPEC)
        item["days_left"] = (expires - day).days
        item["state"] = "expired" if expires < day else "expiring"
        flagged.append(item)
    flagged.sort(key=lambda item: (str(item["expires_on"]), str(item["code"])))
    expired = sum(1 for item in flagged if item["state"] == "expired")
    return {
        "as_of": day.isoformat(),
        "within_days": within_days,
        "horizon": horizon.isoformat(),
        "count": len(flagged),
        "expired_count": expired,
        "expiring_count": len(flagged) - expired,
        "records": flagged,
    }


def course_stats(store: Store, *, as_of: str) -> Payload:
    """Completion statistics per course, judged at ``as_of``.

    Pass rate and mean score cover every attempt; valid/expired
    counts cover passes only, split by whether the pass window still
    covers ``as_of``. Hours are exact milli-hours from the course
    duration times attempts (or passes).
    """
    day = parse_day(as_of, "as_of")
    rows = store.fetch_all(
        "SELECT training_courses.*, COUNT(training_records.id) AS attempts,"
        " SUM(CASE WHEN training_records.result = 'pass' THEN 1 ELSE 0 END) AS passes,"
        " SUM(CASE WHEN training_records.result = 'fail' THEN 1 ELSE 0 END) AS fails,"
        " COUNT(DISTINCT training_records.crew_id) AS crew_seen,"
        " SUM(training_records.score_bp) AS score_total,"
        " COUNT(training_records.score_bp) AS scored,"
        " SUM(CASE WHEN training_records.result = 'pass'"
        "   AND training_records.completed_on <= ?"
        "   AND (training_records.expires_on IS NULL"
        "        OR training_records.expires_on >= ?) THEN 1 ELSE 0 END) AS valid_passes,"
        " SUM(CASE WHEN training_records.result = 'pass'"
        "   AND training_records.expires_on IS NOT NULL"
        "   AND training_records.expires_on < ? THEN 1 ELSE 0 END) AS expired_passes"
        " FROM training_courses"
        " LEFT JOIN training_records ON training_records.course_id = training_courses.id"
        " GROUP BY training_courses.id ORDER BY training_courses.code",
        (day.isoformat(), day.isoformat(), day.isoformat()),
    )
    courses: list[Payload] = []
    for row in rows:
        attempts = int(row["attempts"])
        passes = int(row["passes"] or 0)
        scored = int(row["scored"])
        duration = int(row["duration_hours_milli"])
        courses.append(
            {
                "course": row["code"],
                "title": row["title"],
                "kind": row["kind"],
                "level": int(row["level"]),
                "status": row["status"],
                "attempts": attempts,
                "passes": passes,
                "fails": int(row["fails"] or 0),
                "pass_rate_bp": ratio_bp(passes, attempts),
                "pass_rate": format_bp(ratio_bp(passes, attempts)),
                "average_score_bp": (
                    half_up_div(int(row["score_total"]), scored) if scored else None
                ),
                "distinct_crew": int(row["crew_seen"]),
                "valid_passes": int(row["valid_passes"] or 0),
                "expired_passes": int(row["expired_passes"] or 0),
                "training_hours_milli": duration * attempts,
                "passed_hours_milli": duration * passes,
            }
        )
    total_attempts = sum(int(item["attempts"]) for item in courses)
    total_passes = sum(int(item["passes"]) for item in courses)
    return {
        "as_of": day.isoformat(),
        "course_count": len(courses),
        "attempts": total_attempts,
        "passes": total_passes,
        "fails": total_attempts - total_passes,
        "pass_rate_bp": ratio_bp(total_passes, total_attempts),
        "valid_passes": sum(int(item["valid_passes"]) for item in courses),
        "expired_passes": sum(int(item["expired_passes"]) for item in courses),
        "training_hours_milli": sum(int(item["training_hours_milli"]) for item in courses),
        "courses": courses,
    }
