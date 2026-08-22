"""Offshore foundation scour report: concerns and aggregates.

An active foundation alarms on action/critical scour, patchy
or failed coverage, missing or stale verified surveys,
unverified surveys or cable guards, a placement under way
too long, or no verified cable protection. Draft, suspended
and retired foundations report the same figures without
alarming. Text mode, the kind filter and the empty report
are pinned alongside the JSON shape.
"""

from __future__ import annotations

from solvara.schema import SCHEMA_VERSION
from tests.conftest import Runner, ok
from tests.test_ofs_ops import (
    active_foundation,
    add_cable,
    add_foundation,
    add_rock,
    add_survey,
    verified_cable,
    verified_survey,
)


def _report(run: Runner, *extra: str) -> tuple[int, dict]:  # type: ignore[type-arg]
    status, payload, _ = run("ofsfdn", "report", *extra)
    return status, payload  # type: ignore[return-value]


def _healthy(run: Runner, code: str = "FDN-01", **over: str) -> None:
    active_foundation(run, code, **over)
    verified_survey(run, f"SUR-{code}", foundation=code)
    verified_cable(run, f"CAB-{code}", foundation=code)


def test_healthy_foundation_reports_without_concern(seeded: Runner) -> None:
    _healthy(seeded)
    add_rock(seeded)
    ok(seeded, "ofsrock status ROCK-01 placing --on 2026-07-01")
    ok(
        seeded,
        "ofsrock status ROCK-01 completed --on 2026-07-05",
        actor="chief.engineer",
    )
    status, payload = _report(seeded, "--as-of", "2026-07-10")
    assert status == 0
    report = payload["ofs_foundation_report"]
    assert report["as_of"] == "2026-07-10"
    assert report["kind"] is None
    assert report["foundation_count"] == 1
    assert report["active_count"] == 1
    assert report["active_bp"] == 10000
    assert report["concern_count"] == 0
    assert report["has_ofs_concern"] is False
    assert report["verified_survey_count"] == 1
    assert report["unverified_survey_count"] == 0
    assert report["rock_kg_total"] == 1400000
    assert report["placing_count"] == 0
    row = report["foundations"][0]
    assert row["foundation"] == "FDN-01"
    assert row["site"] == "SITE-01"
    assert row["severity"] == "watch"
    assert row["scour_ratio_bp"] == 6000
    assert row["coverage_grade"] == "sound"
    assert row["survey_age_days"] == 39
    assert row["survey_age_grade"] == "current"
    assert row["concern"] is False
    assert row["concerns"] == []


def test_action_scour_and_low_coverage_alarm(seeded: Runner) -> None:
    active_foundation(seeded)
    verified_survey(seeded, scour="2600", extent="14000", exposed="900", coverage="6000")
    verified_cable(seeded)
    status, payload = _report(seeded, "--as-of", "2026-07-10")
    assert status == 1
    report = payload["ofs_foundation_report"]
    assert report["has_ofs_concern"] is True
    assert report["concern_count"] == 1
    row = report["foundations"][0]
    assert row["severity"] == "action"
    assert row["coverage_grade"] == "patchy"
    assert row["concerns"] == ["scour_action", "protection_coverage_low"]


def test_critical_scour_alarms(seeded: Runner) -> None:
    active_foundation(seeded)
    verified_survey(seeded, scour="4500", extent="18000", exposed="1500")
    verified_cable(seeded)
    status, payload = _report(seeded, "--as-of", "2026-07-10")
    assert status == 1
    row = payload["ofs_foundation_report"]["foundations"][0]
    assert row["severity"] == "critical"
    assert row["scour_ratio_bp"] == 22500
    assert row["concerns"] == ["scour_critical"]


def test_missing_survey_and_cable_alarm(seeded: Runner) -> None:
    active_foundation(seeded)
    status, payload = _report(seeded, "--as-of", "2026-07-10")
    assert status == 1
    row = payload["ofs_foundation_report"]["foundations"][0]
    assert row["latest_scour_milli_m"] is None
    assert row["severity"] is None
    assert row["survey_age_days"] is None
    assert row["concerns"] == [
        "no_verified_survey",
        "no_verified_cable_protection",
    ]


def test_stale_survey_alarms(seeded: Runner) -> None:
    _healthy(seeded)
    status, payload = _report(seeded, "--as-of", "2027-07-10")
    assert status == 1
    row = payload["ofs_foundation_report"]["foundations"][0]
    assert row["survey_age_grade"] == "stale"
    assert row["concerns"] == ["survey_stale"]


def test_unverified_records_alarm(seeded: Runner) -> None:
    _healthy(seeded)
    add_survey(seeded, "SUR-02", kind="rov", surveyed="2026-06-15")
    add_cable(seeded, "CAB-02", cable="ARR-2")
    ok(seeded, "ofscable status CAB-02 installed --on 2026-06-20")
    status, payload = _report(seeded, "--as-of", "2026-07-10")
    assert status == 1
    report = payload["ofs_foundation_report"]
    assert report["unverified_survey_count"] == 1
    row = report["foundations"][0]
    assert row["unverified_surveys"] == 1
    assert row["unverified_cables"] == 1
    assert row["concerns"] == [
        "unverified_survey",
        "unverified_cable_protection",
    ]


def test_stale_placement_alarms(seeded: Runner) -> None:
    _healthy(seeded)
    add_rock(seeded)
    ok(seeded, "ofsrock status ROCK-01 placing --on 2026-07-01")
    status, payload = _report(seeded, "--as-of", "2026-07-22")
    assert status == 0
    row = payload["ofs_foundation_report"]["foundations"][0]
    assert row["placing_days"] == 21
    assert row["concern"] is False
    status, payload = _report(seeded, "--as-of", "2026-07-23")
    assert status == 1
    report = payload["ofs_foundation_report"]
    assert report["placing_count"] == 1
    row = report["foundations"][0]
    assert row["placing_days"] == 22
    assert row["concerns"] == ["placement_placing_stale"]


def test_inactive_foundations_do_not_alarm(seeded: Runner) -> None:
    add_foundation(seeded, "FDN-D")
    _healthy(seeded, "FDN-02")
    ok(seeded, "ofsfdn status FDN-02 suspended --on 2026-07-01")
    status, payload = _report(seeded, "--as-of", "2028-01-01")
    assert status == 0
    report = payload["ofs_foundation_report"]
    assert report["foundation_count"] == 2
    assert report["active_count"] == 0
    assert report["active_bp"] == 0
    assert report["concern_count"] == 0
    for row in report["foundations"]:
        assert row["concern"] is False
        assert row["concerns"] == []


def test_kind_filter(seeded: Runner) -> None:
    _healthy(seeded)
    active_foundation(seeded, "FDN-G", kind="gravity", diameter="0", embedment="0")
    status, payload = _report(seeded, "--kind", "monopile", "--as-of", "2026-07-10")
    assert status == 0
    report = payload["ofs_foundation_report"]
    assert report["kind"] == "monopile"
    assert report["foundation_count"] == 1
    status, payload = _report(seeded, "--kind", "gravity", "--as-of", "2026-07-10")
    assert status == 1
    report = payload["ofs_foundation_report"]
    assert report["foundation_count"] == 1
    assert report["foundations"][0]["kind"] == "gravity"


def test_latest_verified_survey_wins(seeded: Runner) -> None:
    active_foundation(seeded)
    verified_survey(seeded, "SUR-OLD", surveyed="2026-03-01", scour="2800", exposed="900")
    # Verification date in the helper is fixed; add the newer
    # survey verified by hand so surveyed_on ordering decides.
    add_survey(seeded, "SUR-NEW", surveyed="2026-06-01", scour="800", exposed="0")
    ok(
        seeded,
        "ofssurvey status SUR-NEW verified --on 2026-06-02",
        actor="chief.engineer",
    )
    verified_cable(seeded)
    status, payload = _report(seeded, "--as-of", "2026-07-10")
    assert status == 0
    row = payload["ofs_foundation_report"]["foundations"][0]
    assert row["latest_scour_milli_m"] == 800
    assert row["deepest_scour_milli_m"] == 2800
    assert row["severity"] == "stable"
    assert row["verified_surveys"] == 2


def test_report_text_mode(seeded: Runner) -> None:
    _healthy(seeded)
    status, _payload, text = seeded("ofsfdn", "report", "--as-of", "2026-07-10", as_json=False)
    assert status == 0
    assert "1 offshore foundations (1 active)" in text
    assert "FDN-01" in text


def test_empty_report(run: Runner) -> None:
    status, payload, _ = run("ofsfdn", "report", "--as-of", "2026-07-10")
    assert status == 0
    report = payload["ofs_foundation_report"]  # type: ignore[index]
    assert report["foundation_count"] == 0
    assert report["active_bp"] is None
    assert report["foundations"] == []
    assert report["has_ofs_concern"] is False


def test_schema_and_mutating_surface(run: Runner) -> None:
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
