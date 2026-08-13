"""Ammonia safety checks and the terminal report.

Health bands tighten for marine-arm terminals; a stop check
fails and watch is a report concern. The report exits 1
when an active terminal has failed or stale calls or check
evidence, unverified records, or no approved sphere, and
draft terminals report without concerns.
"""

from __future__ import annotations

from tests.conftest import Runner, err_status, ok
from tests.test_nh3_ops import active_terminal, add_call, add_terminal, approved_sphere

CHECK = (
    "nh3check add {code} --terminal {terminal} --checked-on {checked}"
    " --detector-coverage-bp {detector} --max-nh3-ppm {ppm}"
    " --relief-coverage-bp {relief} --exclusion-breaches {breaches}"
)


def _check_fields(code: str, **over: str) -> dict[str, str]:
    fields = {
        "code": code,
        "terminal": "TM-01",
        "checked": "2027-01-05",
        "detector": "9950",
        "ppm": "10",
        "relief": "9950",
        "breaches": "0",
    }
    fields.update(over)
    return fields


def add_check(run: Runner, code: str = "CK-01", **over: str) -> dict:  # type: ignore[type-arg]
    return ok(run, CHECK.format(**_check_fields(code, **over)))["nh3_check"]


def test_check_health_bands_and_second_person(seeded: Runner) -> None:
    active_terminal(seeded)
    check = add_check(seeded)
    assert check["health"] == "sound" and check["result"] == "pass"
    watch = add_check(seeded, "CK-02", checked="2027-01-06", ppm="100")
    assert watch["health"] == "watch" and watch["result"] == "pass"
    stop = add_check(seeded, "CK-03", checked="2027-01-07", ppm="301")
    assert stop["health"] == "stop" and stop["result"] == "fail"
    # One live check per terminal per day.
    status, error = err_status(seeded, CHECK.format(**_check_fields("CK-04")))
    assert status == 1 and error == "nh3_check_duplicate_day"
    # Verification is second-person.
    status, _ = err_status(seeded, "nh3check status CK-01 verified --on 2027-01-08")
    assert status == 1
    verified = ok(seeded, "nh3check status CK-01 verified --on 2027-01-08", actor="qa.lead")[
        "nh3_check"
    ]
    assert verified["verified_by"] == "qa.lead"


def test_report_clean_terminal_exits_zero(seeded: Runner) -> None:
    active_terminal(seeded)
    approved_sphere(seeded)
    add_call(seeded)
    ok(seeded, "nh3call status CA-01 verified --on 2027-01-11", actor="qa.lead")
    add_check(seeded)
    ok(seeded, "nh3check status CK-01 verified --on 2027-01-11", actor="qa.lead")
    status, payload, _ = seeded("nh3terminal", "report", "--as-of", "2027-01-20")
    assert status == 0
    report = payload["nh3_terminal_report"]  # type: ignore[index]
    assert report["concern_count"] == 0 and report["verified_loaded_tonnes"] == 10000
    assert report["terminals"][0]["latest_loading_grade"] == "A"
    assert report["terminals"][0]["latest_health"] == "sound"


def test_report_concerns_exit_one(seeded: Runner) -> None:
    active_terminal(seeded)
    # No sphere, no call, no check: three concerns at once.
    status, payload, _ = seeded("nh3terminal", "report", "--as-of", "2027-01-20")
    assert status == 1
    report = payload["nh3_terminal_report"]  # type: ignore[index]
    assert report["has_nh3_concern"] is True
    assert set(report["terminals"][0]["concerns"]) == {
        "no_approved_sphere",
        "no_call",
        "no_check",
    }
    # A watch check and an unverified failed call add theirs.
    approved_sphere(seeded)
    add_call(seeded, tonnes="1000", duration="40000", water="400")
    add_check(seeded, ppm="100")
    status, payload, _ = seeded("nh3terminal", "report", "--as-of", "2027-01-20")
    assert status == 1
    concerns = payload["nh3_terminal_report"]["terminals"][0]["concerns"]  # type: ignore[index]
    assert "call_failed" in concerns
    assert "unverified_record" in concerns
    assert "check_watch" in concerns


def test_report_draft_terminal_and_role_filter(seeded: Runner) -> None:
    add_terminal(seeded)
    add_terminal(seeded, "TM-02", role="import", purity="9900", water="400")
    status, payload, _ = seeded("nh3terminal", "report", "--as-of", "2027-01-20")
    assert status == 0
    assert payload["nh3_terminal_report"]["terminal_count"] == 2  # type: ignore[index]
    status, payload, _ = seeded(
        "nh3terminal", "report", "--role", "import", "--as-of", "2027-01-20"
    )
    assert status == 0
    report = payload["nh3_terminal_report"]  # type: ignore[index]
    assert report["terminal_count"] == 1 and report["role"] == "import"
    # Stale evidence concerns an active terminal.
    ok(seeded, "nh3terminal status TM-01 active --on 2027-01-02", actor="qa.lead")
    approved_sphere(seeded)
    add_call(seeded)
    ok(seeded, "nh3call status CA-01 verified --on 2027-01-11", actor="qa.lead")
    add_check(seeded)
    ok(seeded, "nh3check status CK-01 verified --on 2027-01-11", actor="qa.lead")
    status, payload, _ = seeded("nh3terminal", "report", "--as-of", "2027-06-01")
    assert status == 1
    concerns = payload["nh3_terminal_report"]["terminals"][0]["concerns"]  # type: ignore[index]
    assert "call_stale" in concerns and "check_stale" in concerns
