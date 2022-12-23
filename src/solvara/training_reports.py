"""Expiry and completion reporting over training records."""

from __future__ import annotations

from datetime import date, timedelta

from solvara import entity
from solvara.errors import ValidationError
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import parse_day
from solvara.training import _RECORD_SELECT, _RECORD_SPEC
from solvara.units import format_bp, half_up_div, ratio_bp


def latest_passes(store: Store, as_of: date) -> list[Row]:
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
    for row in latest_passes(store, day):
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
