"""Bunkering safety checks and the terminal report.

Safety health derives sound/watch/stop from leak, detector
coverage, emergency-shutdown response and hose pressure, with
bands tightened for ammonia; a stop check fails. The terminal
report exits 1 when an active terminal has a failed or stale
call or safety check, unverified records, no approved parcel,
or watch/stop latest safety evidence, and exits 0 when the
evidence is clean and current. Draft terminals report without
concerns.
"""

from __future__ import annotations

import pytest

from tests.conftest import Runner, err_status, ok
from tests.test_gcb_ops import active_terminal, add_call, add_terminal, approved_parcel

SAFETY = (
    "gcbsafety add {code} --terminal {terminal}"
    " --checked-on {checked} --leak-ppm {leak}"
    " --detector-coverage-bp {coverage}"
    " --esd-response-seconds {esd}"
    " --hose-pressure-milli-bar {hose}"
)


def _safety_fields(code: str, **over: str) -> dict[str, str]:
    fields = {
        "code": code,
        "terminal": "GCB-01",
        "checked": "2026-01-09",
        "leak": "10",
        "coverage": "9900",
        "esd": "10",
        "hose": "10000",
    }
    fields.update(over)
    return fields


def add_safety(run: Runner, code: str = "SAFE-01", **over: str) -> dict:  # type: ignore[type-arg]
    return ok(run, SAFETY.format(**_safety_fields(code, **over)))["gcb_safety_check"]


def verified_safety(run: Runner, code: str = "SAFE-01", **over: str) -> dict:  # type: ignore[type-arg]
    add_safety(run, code, **over)
    return ok(run, f"gcbsafety status {code} verified --on 2026-01-11", actor="qa.lead")[
        "gcb_safety_check"
    ]


def clean_terminal(run: Runner) -> None:
    active_terminal(run)
    approved_parcel(run)
    add_call(run)
    ok(run, "gcbcall status CALL-01 verified --on 2026-01-11", actor="qa.lead")
    verified_safety(run)


def report(run: Runner, as_of: str = "2026-01-15") -> tuple[int, dict]:  # type: ignore[type-arg]
    status, payload, _ = run("gcbterminal", "report", "--as-of", as_of)
    return status, payload["gcb_terminal_report"]  # type: ignore[index,return-value]


def test_safety_sound_watch_stop_methanol(seeded: Runner) -> None:
    active_terminal(seeded)
    sound = add_safety(seeded)
    assert sound["health"] == "sound" and sound["result"] == "pass"
    watch = add_safety(seeded, "SAFE-02", checked="2026-01-10", leak="500")
    assert watch["health"] == "watch" and watch["result"] == "pass"
    stop = add_safety(seeded, "SAFE-03", checked="2026-01-11", leak="1001")
    assert stop["health"] == "stop" and stop["result"] == "fail"
    assert stop["passed"] is False
    listed = ok(seeded, "gcbsafety list --health stop")["gcb_safety_checks"]
    assert [row["code"] for row in listed] == ["SAFE-03"]
    # One live check per terminal per day.
    status, code = err_status(seeded, SAFETY.format(**_safety_fields("SAFE-04")))
    assert status == 1 and code == "gcb_safety_duplicate_day"
    # Verification is second-person.
    status, code = err_status(seeded, "gcbsafety status SAFE-01 verified --on 2026-01-11")
    assert status == 1 and code == "segregation_of_duties"
    verified = ok(seeded, "gcbsafety status SAFE-01 verified --on 2026-01-11", actor="qa.lead")[
        "gcb_safety_check"
    ]
    assert verified["verified_by"] == "qa.lead"


@pytest.mark.parametrize(
    "over",
    [
        {"leak": "301"},
        {"coverage": "8999"},
        {"esd": "61"},
        {"hose": "5999"},
    ],
)
def test_safety_ammonia_stop_band_is_tighter(seeded: Runner, over: dict[str, str]) -> None:
    active_terminal(seeded, fuel="ammonia", carbon="10000", purity="9950")
    # Methanol-sound evidence is only watch at an ammonia terminal.
    base = {"leak": "10", "coverage": "9950", "esd": "10", "hose": "15000"}
    base.update(over)
    check = add_safety(seeded, **base)
    assert check["health"] == "stop" and check["result"] == "fail"


def test_safety_gates(seeded: Runner) -> None:
    active_terminal(seeded)
    status, code = err_status(
        seeded, SAFETY.format(**_safety_fields("SAFE-01", checked="2025-12-31"))
    )
    assert status == 2 and code == "gcb_safety_before_terminal"
    status, code = err_status(seeded, SAFETY.format(**_safety_fields("SAFE-01", coverage="10001")))
    assert status == 2 and code == "gcb_detector_coverage_bp_out_of_range"
    status, code = err_status(seeded, "gcbsafety show SAFE-99")
    assert status == 1 and code == "gcb_safety_check_not_found"


def test_report_clean_terminal_exits_zero(seeded: Runner) -> None:
    clean_terminal(seeded)
    status, payload = report(seeded)
    assert status == 0
    assert payload["has_gcb_concern"] is False
    assert payload["terminal_count"] == 1 and payload["active_count"] == 1
    assert payload["verified_energy_mj_milli"] == 9_950_000_000
    row = payload["terminals"][0]
    assert row["concern"] is False and row["concerns"] == []
    assert row["latest_carbon_grade"] == "A"
    assert row["latest_health"] == "sound"
    assert row["call_age_days"] == 5 and row["check_age_days"] == 6


def test_report_unverified_and_missing_evidence(seeded: Runner) -> None:
    active_terminal(seeded)
    status, payload = report(seeded)
    assert status == 1
    assert payload["terminals"][0]["concerns"] == [
        "no_approved_parcel",
        "no_call",
        "no_safety_check",
    ]
    approved_parcel(seeded)
    add_call(seeded)
    add_safety(seeded)
    status, payload = report(seeded)
    assert status == 1
    assert payload["terminals"][0]["concerns"] == ["unverified_record"]
    assert payload["unverified_count"] == 2


def test_report_stale_call_and_safety(seeded: Runner) -> None:
    clean_terminal(seeded)
    status, payload = report(seeded, as_of="2026-02-15")
    assert status == 1
    assert payload["terminals"][0]["concerns"] == ["call_stale"]
    status, payload = report(seeded, as_of="2026-05-01")
    assert status == 1
    assert payload["terminals"][0]["concerns"] == ["call_stale", "safety_stale"]


def test_report_failed_and_watch_evidence(seeded: Runner) -> None:
    active_terminal(seeded, carbon="40000", purity="9500")
    approved_parcel(seeded, purity="9600", water="100", carbon="30000")
    add_call(seeded)
    ok(seeded, "gcbcall status CALL-01 verified --on 2026-01-11", actor="qa.lead")
    verified_safety(seeded, leak="500")
    status, payload = report(seeded)
    assert status == 1
    concerns = payload["terminals"][0]["concerns"]
    assert "call_failed" in concerns and "safety_watch" in concerns
    assert payload["failed_call_count"] == 1


def test_report_stop_safety_fails(seeded: Runner) -> None:
    clean_terminal(seeded)
    add_safety(seeded, "SAFE-02", checked="2026-01-12", leak="5000")
    ok(seeded, "gcbsafety status SAFE-02 verified --on 2026-01-12", actor="qa.lead")
    status, payload = report(seeded)
    assert status == 1
    concerns = payload["terminals"][0]["concerns"]
    assert "safety_failed" in concerns and "safety_stop" in concerns
    assert payload["failed_check_count"] == 1


def test_report_draft_terminal_and_fuel_filter(seeded: Runner) -> None:
    add_terminal(seeded)
    status, payload = report(seeded)
    assert status == 0
    assert payload["terminals"][0]["concern"] is False
    status, payload, _ = run_report_filter(seeded)
    assert status == 0 and payload["terminal_count"] == 0


def run_report_filter(run: Runner) -> tuple[int, dict, str]:  # type: ignore[type-arg]
    status, payload, text = run(
        "gcbterminal", "report", "--fuel-kind", "ammonia", "--as-of", "2026-01-15"
    )
    return status, payload["gcb_terminal_report"], text  # type: ignore[index,return-value]


def test_report_text_rendering(seeded: Runner) -> None:
    clean_terminal(seeded)
    status, _, text = seeded("gcbterminal", "report", "--as-of", "2026-01-15", as_json=False)
    assert status == 0
    assert "bunkering terminals" in text
    assert "GCB-01" in text
