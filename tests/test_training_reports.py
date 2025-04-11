"""Training report depth: latest passes, expiry edges, course stats.

Expiry reporting judges only the newest pass per crew and course --
a renewal supersedes, a later fail does not erase a live pass, and
a pass completed after the as-of date is not evidence yet. The
boundary days are pinned exactly: expiring today is not expired,
the horizon day is included, and a pass with no expiry never
flags. Course statistics count every attempt but split valid and
expired passes at the as-of date.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from solvara import training_reports
from solvara.errors import ValidationError
from solvara.store import Store
from tests.conftest import Runner, add_crew_member
from tests.test_competency import course, record


def _crew(run: Runner) -> None:
    add_crew_member(run)
    add_crew_member(run, "CR-02", "technician")


def test_latest_passes_renewal_fail_and_future(seeded: Runner, db_path: Path) -> None:
    _crew(seeded)
    course(seeded, "CRS-SHORT", **{"--validity-months": "6", "--level": "2"})
    record(seeded, "REC-OLD", **{"--course": "CRS-SHORT", "--completed-on": "2025-06-01"})
    record(
        seeded,
        "REC-TECH",
        **{"--crew": "CR-02", "--course": "CRS-SHORT", "--completed-on": "2025-09-01"},
    )
    # A later fail is evidence of an attempt, not an eraser: the old
    # pass stays the latest pass until the renewal below replaces it.
    record(
        seeded,
        "REC-FAIL",
        **{
            "--course": "CRS-SHORT",
            "--completed-on": "2026-01-10",
            "--result": "fail",
            "--score-percent": "30",
        },
    )
    with Store(db_path) as store:
        before_renewal = training_reports.latest_passes(store, date(2026, 2, 1))
    assert [row["code"] for row in before_renewal] == ["REC-OLD", "REC-TECH"]
    record(seeded, "REC-NEW", **{"--course": "CRS-SHORT", "--completed-on": "2026-05-01"})
    record(seeded, "REC-FUTURE", **{"--course": "CRS-SHORT", "--completed-on": "2026-12-01"})
    with Store(db_path) as store:
        at_june = training_reports.latest_passes(store, date(2026, 6, 1))
        at_december = training_reports.latest_passes(store, date(2026, 12, 1))
    # The December pass is invisible in June and supersedes in December.
    # Order is first-seen crew/course, not completion date.
    assert [row["code"] for row in at_june] == ["REC-NEW", "REC-TECH"]
    assert [row["code"] for row in at_december] == ["REC-FUTURE", "REC-TECH"]
    assert at_june[0]["expires_on"] == "2026-11-01"


def test_expiring_training_boundary_days(seeded: Runner, db_path: Path) -> None:
    _crew(seeded)
    # As-of 2026-06-01, a 30-day horizon ends 2026-07-01.
    course(seeded, "CRS-A", **{"--validity-months": "6"})
    record(seeded, "REC-TODAY", **{"--course": "CRS-A", "--completed-on": "2025-12-01"})
    course(seeded, "CRS-B", **{"--validity-months": "7"})
    record(seeded, "REC-YESTERDAY", **{"--course": "CRS-B", "--completed-on": "2025-10-31"})
    record(
        seeded,
        "REC-HORIZON",
        **{"--crew": "CR-02", "--course": "CRS-A", "--completed-on": "2026-01-01"},
    )
    course(seeded, "CRS-C", **{"--validity-months": "6", "--kind": "battery"})
    record(seeded, "REC-BEYOND", **{"--course": "CRS-C", "--completed-on": "2026-01-02"})
    course(seeded, "CRS-INF", **{"--validity-months": "0", "--kind": "operations"})
    record(seeded, "REC-FOREVER", **{"--course": "CRS-INF", "--completed-on": "2020-01-01"})
    with Store(db_path) as store:
        report = training_reports.expiring_training(store, as_of="2026-06-01", within_days=30)
        zero = training_reports.expiring_training(store, as_of="2026-06-01", within_days=0)
        with pytest.raises(ValidationError) as negative:
            training_reports.expiring_training(store, as_of="2026-06-01", within_days=-1)
    assert report["horizon"] == "2026-07-01"
    assert [(row["code"], row["state"], row["days_left"]) for row in report["records"]] == [
        ("REC-YESTERDAY", "expired", -1),
        ("REC-TODAY", "expiring", 0),  # valid through its expiry day
        ("REC-HORIZON", "expiring", 30),
    ]
    assert report["count"] == 3
    assert report["expired_count"] == 1 and report["expiring_count"] == 2
    # A zero horizon still reports the already-expired and due-today.
    assert [row["code"] for row in zero["records"]] == ["REC-YESTERDAY", "REC-TODAY"]
    assert negative.value.code == "negative_value"


def test_course_stats_attempts_scores_and_valid_split(seeded: Runner, db_path: Path) -> None:
    _crew(seeded)
    course(seeded)  # CRS-01: 7.5h, validity 24 months
    record(seeded, "REC-A", **{"--score-percent": "87.5"})
    record(
        seeded,
        "REC-B",
        **{"--crew": "CR-02", "--completed-on": "2025-01-01", "--score-percent": "62.5"},
    )
    record(
        seeded,
        "REC-C",
        **{"--completed-on": "2026-02-01", "--result": "fail", "--score-percent": "30"},
    )
    record(
        seeded,
        "REC-D",
        **{"--completed-on": "2026-03-01", "--result": "fail", "--score-percent": ""},
    )
    course(
        seeded,
        "CRS-OLD",
        **{"--validity-months": "6", "--duration-hours": "2", "--kind": "battery"},
    )
    record(
        seeded,
        "REC-E",
        **{"--course": "CRS-OLD", "--completed-on": "2025-01-01", "--score-percent": "50"},
    )
    record(
        seeded,
        "REC-F",
        **{"--course": "CRS-OLD", "--completed-on": "2026-05-01", "--score-percent": "100"},
    )
    # A future attempt counts in attempts and pass rate (every attempt
    # is evidence) but is neither valid nor expired at the as-of date.
    record(
        seeded,
        "REC-G",
        **{
            "--crew": "CR-02",
            "--course": "CRS-OLD",
            "--completed-on": "2026-12-01",
            "--score-percent": "75",
        },
    )
    course(seeded, "CRS-EMPTY", **{"--kind": "battery", "--duration-hours": "2"})
    with Store(db_path) as store:
        stats = training_reports.course_stats(store, as_of="2026-06-01")
    assert stats["course_count"] == 3
    assert stats["attempts"] == 7 and stats["passes"] == 5 and stats["fails"] == 2
    assert stats["pass_rate_bp"] == 7143  # 5/7, half-up
    assert stats["valid_passes"] == 3 and stats["expired_passes"] == 1
    assert stats["training_hours_milli"] == 4 * 7500 + 3 * 2000
    by_code = {row["course"]: row for row in stats["courses"]}
    main = by_code["CRS-01"]
    assert main["attempts"] == 4 and main["distinct_crew"] == 2
    # Mean over the three scored attempts; the unscored fail is out.
    assert main["average_score_bp"] == 6000
    assert main["passed_hours_milli"] == 15_000 and main["valid_passes"] == 2
    old = by_code["CRS-OLD"]
    assert old["attempts"] == 3 and old["valid_passes"] == 1
    assert old["expired_passes"] == 1 and old["average_score_bp"] == 7500
    empty = by_code["CRS-EMPTY"]
    assert empty["attempts"] == 0 and empty["pass_rate_bp"] is None
    assert empty["average_score_bp"] is None and empty["training_hours_milli"] == 0
    # Courses come back in code order, empty ones included.
    assert [row["course"] for row in stats["courses"]] == [
        "CRS-01",
        "CRS-EMPTY",
        "CRS-OLD",
    ]


def test_course_stats_average_rounds_half_up(seeded: Runner, db_path: Path) -> None:
    _crew(seeded)
    course(seeded, "CRS-HALF", **{"--duration-hours": "1"})
    record(seeded, "REC-H1", **{"--course": "CRS-HALF", "--score-percent": "50"})
    record(
        seeded, "REC-H2", **{"--crew": "CR-02", "--course": "CRS-HALF", "--score-percent": "50.01"}
    )
    with Store(db_path) as store:
        stats = training_reports.course_stats(store, as_of="2026-06-01")
    # (5000 + 5001) / 2 = 5000.5 bp, rounded half-up, never truncated.
    assert stats["courses"][0]["average_score_bp"] == 5001
    assert stats["courses"][0]["pass_rate_bp"] == 10_000
