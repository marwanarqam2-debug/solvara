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
