"""Training courses/records and the competency matrix, via the CLI."""

from __future__ import annotations

from tests.conftest import Runner, add_certification_cmd, add_crew_member, command_factory

course = command_factory(
    ("training", "course-add"),
    {
        "--title": "HighVoltageSafety",
        "--provider": "AcmeTraining",
        "--kind": "electrical",
        "--level": "4",
        "--duration-hours": "7.5",
        "--validity-months": "24",
    },
    "CRS-01",
)
record = command_factory(
    ("training", "record-add"),
    {
        "--crew": "CR-01",
        "--course": "CRS-01",
        "--completed-on": "2026-01-15",
        "--assessor": "assessor.a",
        "--result": "pass",
        "--score-percent": "87.5",
    },
    "REC-01",
)
requirement = command_factory(
    ("competency", "requirement-add"),
    {"--role": "electrician", "--kind": "electrical", "--level": "3"},
    "REQ-01",
)


def err(run: Runner, argv: str, actor: str = "ops.lead") -> tuple[int, str]:
    status, payload, _ = run(*argv.split(), actor=actor)
    assert status in (1, 2), payload
    return status, payload["error"]  # type: ignore[index,return-value]


def test_course_register_lifecycle_and_validation(seeded: Runner) -> None:
    status, payload, _ = course(seeded)
    created = payload["course"]  # type: ignore[index]
    assert status == 0 and created["duration_hours_milli"] == 7500
    assert created["duration_hours"] == "7.500" and created["validity_months"] == 24
    assert created["level"] == 4 and created["status"] == "active"
    assert course(seeded)[0] == 1  # duplicate code
    for over, code in (
        ({"--level": "0"}, "bad_level"),
        ({"--level": "6"}, "bad_level"),
        ({"--duration-hours": "0"}, "bad_duration"),
        ({"--duration-hours": "1000.001"}, "bad_duration"),
        ({"--duration-hours": "1.2345"}, "fractional_unit"),
        ({"--validity-months": "-1"}, "bad_validity"),
        ({"--validity-months": "601"}, "bad_validity"),
        ({"--title": " "}, "blank_value"),
        ({"--provider": " "}, "blank_value"),
    ):
        status, payload, _ = course(seeded, "CRS-99", **over)
        assert (status, payload["error"]) == (2, code), over  # type: ignore[index]
    course(seeded, "CRS-02", **{"--kind": "battery", "--level": "2", "--validity-months": "0"})
    _, listed, _ = seeded("training", "course-list", "--kind", "battery")
    assert [item["code"] for item in listed["courses"]] == ["CRS-02"]  # type: ignore[index]
    _, shown, _ = seeded("training", "course-show", "CRS-01")
    assert shown["course"]["record_count"] == 0  # type: ignore[index]
    assert err(seeded, "training course-show CRS-99") == (1, "training_course_not_found")
    _, retired, _ = seeded("training", "course-status", "CRS-02", "retired")
    assert retired["course"]["status"] == "retired"  # type: ignore[index]
    assert err(seeded, "training course-status CRS-02 retired") == (1, "already_in_status")
    _, back, _ = seeded("training", "course-status", "CRS-02", "active")
    assert back["course"]["status"] == "active"  # type: ignore[index]
    text_status, _, text = seeded("training", "course-list", as_json=False)
    assert text_status == 0 and "CRS-01" in text


def test_record_expiry_scoring_and_guards(seeded: Runner) -> None:
    add_crew_member(seeded)
    course(seeded)
    status, payload, _ = record(seeded)
    created = payload["record"]  # type: ignore[index]
    assert status == 0 and created["expires_on"] == "2028-01-15"
    assert created["score_bp"] == 8750 and created["score"] == "87.50%"
    assert created["kind"] == "electrical" and created["level"] == 4
    # Month-end clamping: Jan 31 plus one month lands on Feb 28.
    course(seeded, "CRS-MO", **{"--validity-months": "1", "--level": "1"})
    _, clamped, _ = record(
        seeded, "REC-MO", **{"--course": "CRS-MO", "--completed-on": "2026-01-31"}
    )
    assert clamped["record"]["expires_on"] == "2026-02-28"  # type: ignore[index]
    # Zero validity never expires; an unscored fail is kept as evidence.
    course(seeded, "CRS-INF", **{"--validity-months": "0", "--kind": "operations"})
    _, forever, _ = record(
        seeded,
        "REC-INF",
        **{"--course": "CRS-INF", "--result": "fail", "--score-percent": ""},
    )
    assert forever["record"]["expires_on"] is None  # type: ignore[index]
    assert forever["record"]["score_bp"] is None  # type: ignore[index]
    for over, expected in (
        ({"--score-percent": "49.99"}, (2, "score_below_pass_mark")),
        ({"--score-percent": "100.01"}, (2, "bad_score")),
        ({"--assessor": "ops.lead"}, (1, "segregation_of_duties")),
        ({"--crew": "CR-99"}, (1, "crew_not_found")),
        ({"--course": "CRS-99"}, (1, "training_course_not_found")),
        ({"--completed-on": "2026-13-01"}, (2, "bad_date")),
        ({}, (1, "duplicate_training_record")),
    ):
        status, payload, _ = record(seeded, "REC-99", **over)
        assert (status, payload["error"]) == expected, over  # type: ignore[index]
    assert record(seeded, "REC-01", **{"--completed-on": "2026-02-01"})[0] == 1
    seeded("training", "course-status", "CRS-INF", "retired")
    status, payload, _ = record(seeded, "REC-RET", **{"--course": "CRS-INF"})
    assert (status, payload["error"]) == (1, "course_retired")  # type: ignore[index]
    seeded("crew", "status", "CR-01", "inactive")
    status, payload, _ = record(seeded, "REC-INA", **{"--completed-on": "2026-03-01"})
    assert (status, payload["error"]) == (1, "crew_inactive")  # type: ignore[index]
    _, listed, _ = seeded("training", "record-list", "--result", "fail")
    assert [item["code"] for item in listed["records"]] == ["REC-INF"]  # type: ignore[index]
    _, by_crew, _ = seeded("training", "record-list", "--crew", "CR-01", "--course", "CRS-01")
    assert by_crew["count"] == 1  # type: ignore[index]
    assert err(seeded, "training record-show REC-99") == (1, "training_record_not_found")



def test_expiring_training_uses_latest_pass(seeded: Runner) -> None:
    add_crew_member(seeded)
    add_crew_member(seeded, "CR-02", "technician")
    course(seeded, "CRS-SHORT", **{"--validity-months": "6", "--level": "2"})
    record(seeded, "REC-OLD", **{"--course": "CRS-SHORT", "--completed-on": "2025-06-01"})
    record(seeded, "REC-NEW", **{"--course": "CRS-SHORT", "--completed-on": "2026-05-01"})
    record(
        seeded,
        "REC-TECH",
        **{"--crew": "CR-02", "--course": "CRS-SHORT", "--completed-on": "2025-09-01"},
    )
    status, payload, _ = seeded(
        "training", "expiring", "--as-of", "2026-06-01", "--within-days", "90"
    )
    report = payload["expiring"]  # type: ignore[index]
    # CR-01 renewed, so only CR-02's lapsed pass (expired 2026-03-01) flags.
    assert status == 1 and report["count"] == 1 and report["expired_count"] == 1
    flagged = report["records"][0]
    assert flagged["code"] == "REC-TECH" and flagged["state"] == "expired"
    assert flagged["days_left"] == -92
    status, payload, _ = seeded(
        "training", "expiring", "--as-of", "2026-10-01", "--within-days", "60"
    )
    soon = payload["expiring"]  # type: ignore[index]
    assert status == 1 and soon["expiring_count"] == 1 and soon["expired_count"] == 1
    renewal = [item for item in soon["records"] if item["code"] == "REC-NEW"][0]
    assert renewal["expires_on"] == "2026-11-01" and renewal["days_left"] == 31
    clean_status, clean, _ = seeded(
        "training", "expiring", "--as-of", "2026-06-01", "--within-days", "0"
    )
    assert clean_status == 1 and clean["expiring"]["count"] == 1  # type: ignore[index]
    assert err(seeded, "training expiring --as-of 2026-06-01 --within-days=-3") == (
        2,
        "negative_value",
    )
    text_status, _, text = seeded(
        "training", "expiring", "--as-of", "2026-06-01", as_json=False
    )
    assert text_status == 1 and "REC-TECH" not in text and "CR-02" in text


def test_course_completion_stats_exact(seeded: Runner) -> None:
    add_crew_member(seeded)
    add_crew_member(seeded, "CR-02", "technician")
    course(seeded)  # 7.5h, validity 24, level 4
    course(seeded, "CRS-EMPTY", **{"--kind": "battery", "--duration-hours": "2"})
    record(seeded, "REC-A", **{"--score-percent": "80"})
    record(
        seeded,
        "REC-B",
        **{"--crew": "CR-02", "--completed-on": "2024-01-01", "--score-percent": "60"},
    )
    record(
        seeded,
        "REC-C",
        **{"--crew": "CR-02", "--completed-on": "2026-02-01", "--result": "fail",
           "--score-percent": "40"},
    )
    status, payload, _ = seeded("training", "stats", "--as-of", "2026-06-01")
    stats = payload["stats"]  # type: ignore[index]
    assert status == 1  # one expired pass
    assert stats["attempts"] == 3 and stats["passes"] == 2 and stats["fails"] == 1
    assert stats["pass_rate_bp"] == 6667 and stats["valid_passes"] == 1
    assert stats["expired_passes"] == 1 and stats["training_hours_milli"] == 22500
    by_code = {item["course"]: item for item in stats["courses"]}
    main = by_code["CRS-01"]
    assert main["average_score_bp"] == 6000 and main["distinct_crew"] == 2
    assert main["passed_hours_milli"] == 15000 and main["pass_rate"] == "66.67%"
    empty = by_code["CRS-EMPTY"]
    assert empty["attempts"] == 0 and empty["pass_rate_bp"] is None
    assert empty["average_score_bp"] is None and empty["pass_rate"] == "n/a"
    early_status, _, _ = seeded("training", "stats", "--as-of", "2025-06-01")
    assert early_status == 0
