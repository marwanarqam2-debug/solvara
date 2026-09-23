"""Crew compliance report: certification bands, load and rest audit.

Everything goes through the CLI entry point. The one exception is
seeding rest violations: ``shift add`` refuses them, so violating
rows are moved into place with a direct database update, exactly
the import/restore/direct-edit route the report exists to catch.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from solvara.cli_mutating import MUTATING
from tests.conftest import (
    Runner,
    add_certification_cmd,
    add_crew_member,
    add_shift_cmd,
)

AS_OF = "2026-03-28"  # 7-day window from 03-22, 28-day from 03-01


def compliance(run: Runner, as_of: str = AS_OF, *extra: str) -> tuple[int, dict, str]:  # type: ignore[type-arg]
    status, payload, text = run("crew", "compliance", "--as-of", as_of, *extra)
    report = payload["compliance"] if isinstance(payload, dict) and "compliance" in payload else {}
    return status, report, text


def member(report: dict, code: str = "CR-01") -> dict:  # type: ignore[type-arg]
    return next(item for item in report["crew"] if item["crew"] == code)


def cell(report: dict, kind: str, code: str = "CR-01") -> dict:  # type: ignore[type-arg]
    return next(c for c in member(report, code)["certifications"] if c["kind"] == kind)


def cert(run: Runner, code: str, kind: str, issued: str, expires: str, crew: str = "CR-01") -> None:
    status, payload, _ = add_certification_cmd(
        run, code, crew=crew, kind=kind, issued=issued, expires=expires
    )
    assert status == 0, payload


def shift(run: Runner, code: str, starts: str, ends: str, crew: str = "CR-01") -> None:
    status, payload, _ = add_shift_cmd(run, code, starts, ends, crew=crew)
    assert status == 0, payload


def move_shift(db_path: Path, code: str, starts: str, ends: str) -> None:
    """Place a shift where ``shift add`` would refuse to put it."""
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            "UPDATE shifts SET starts_at = ?, ends_at = ? WHERE code = ?",
            (starts, ends, code),
        )


def test_empty_fleet_is_compliant(run: Runner) -> None:
    status, report, _ = compliance(run)
    assert status == 0
    assert report["crew"] == []
    assert report["compliant"] is True
    assert report["as_of"] == AS_OF
    assert report["warn_days"] == 30
    assert report["warn_horizon"] == "2026-04-27"
    assert report["windows"] == {
        "last_7_days": {"from": "2026-03-22", "to": "2026-03-28"},
        "last_28_days": {"from": "2026-03-01", "to": "2026-03-28"},
    }
    rollup = report["rollup"]
    assert rollup["crew_count"] == 0
    assert rollup["active_count"] == 0
    assert rollup["inactive_count"] == 0
    assert rollup["certification_cells"] == {
        "valid": 0,
        "expiring": 0,
        "expired": 0,
        "missing": 0,
    }
    assert rollup["total_hours_7d"] == 0
    assert rollup["total_hours_28d"] == 0
    assert rollup["max_hours_7d"] is None
    assert rollup["violation_count"] == 0
    assert rollup["compliant"] is True


def test_expiry_bands_at_boundary_days(seeded: Runner) -> None:
    add_crew_member(seeded)
    # Expired the day before the as-of day.
    cert(seeded, "CERT-ELEC", "electrical", "2025-03-01", "2026-03-27")
    # Expires on the as-of day: still valid that day, so expiring.
    cert(seeded, "CERT-HGT", "working_at_height", "2025-03-01", "2026-03-28")
    # Expires exactly at the warn horizon (as-of + 30 days).
    cert(seeded, "CERT-LOTO", "lockout_tagout", "2025-03-01", "2026-04-27")
    # One day past the horizon: plain valid.
    cert(seeded, "CERT-BAT", "battery", "2025-03-01", "2026-04-28")
    # Never held: missing with no certificate named.
    # Issued only in the future: missing, but the next cert is named.
    cert(seeded, "CERT-SOL", "solar_array", "2026-04-01", "2027-04-01")

    status, report, _ = compliance(seeded)
    assert status == 1  # the expired electrical certificate fails it
    assert report["compliant"] is False

    expired = cell(report, "electrical")
    assert expired["status"] == "expired"
    assert expired["certification"] == "CERT-ELEC"
    assert expired["days_to_expiry"] == -1

    today = cell(report, "working_at_height")
    assert today["status"] == "expiring"
    assert today["days_to_expiry"] == 0

    horizon = cell(report, "lockout_tagout")
    assert horizon["status"] == "expiring"
    assert horizon["days_to_expiry"] == 30

    valid = cell(report, "battery")
    assert valid["status"] == "valid"
    assert valid["days_to_expiry"] == 31

    missing = cell(report, "wind_turbine")
    assert missing["status"] == "missing"
    assert missing["certification"] is None
    assert missing["issued_on"] is None
    assert missing["expires_on"] is None
    assert missing["days_to_expiry"] is None

    future = cell(report, "solar_array")
    assert future["status"] == "missing"
    assert future["certification"] == "CERT-SOL"
    assert future["issued_on"] == "2026-04-01"
    assert future["days_to_expiry"] is None

    person = member(report)
    assert person["cert_status"] == "expired"
    assert person["expired_kinds"] == ["electrical"]
    assert person["expiring_kinds"] == ["working_at_height", "lockout_tagout"]
    assert person["missing_kinds"] == ["wind_turbine", "solar_array"]
    assert "expired:electrical" in person["flags"]
    assert "missing:wind_turbine" in person["flags"]

    rollup = report["rollup"]
    assert rollup["certification_cells"] == {
        "valid": 1,
        "expiring": 2,
        "expired": 1,
        "missing": 2,
    }
    assert rollup["members_by_cert_status"]["expired"] == 1
    assert rollup["members_with_expired"] == 1
    assert rollup["members_with_expiring"] == 1
    assert rollup["members_with_missing"] == 1
    assert rollup["expired_certifications"] == 1
    assert rollup["expiring_certifications"] == 2


def test_warn_days_zero_and_wider_window(seeded: Runner) -> None:
    add_crew_member(seeded)
    cert(seeded, "CERT-ELEC", "electrical", "2025-01-01", "2026-03-28")
    cert(seeded, "CERT-BAT", "battery", "2025-01-01", "2026-03-29")

    status, report, _ = compliance(seeded, AS_OF, "--warn-days", "0")
    assert status == 0
    assert report["warn_horizon"] == AS_OF
    assert cell(report, "electrical")["status"] == "expiring"  # expires today
    assert cell(report, "battery")["status"] == "valid"  # tomorrow is outside

    status, report, _ = compliance(seeded, AS_OF, "--warn-days", "1")
    assert status == 0
    assert cell(report, "battery")["status"] == "expiring"

    status, report, _ = compliance(seeded, AS_OF, "--warn-days", "365")
    assert status == 0
    assert report["warn_horizon"] == "2027-03-28"
    assert cell(report, "electrical")["status"] == "expiring"


def test_expiring_and_missing_alone_still_compliant(seeded: Runner) -> None:
    add_crew_member(seeded)
    cert(seeded, "CERT-ELEC", "electrical", "2025-01-01", "2026-04-10")
    status, report, _ = compliance(seeded)
    assert status == 0
    assert report["compliant"] is True
    assert member(report)["cert_status"] == "missing"  # five kinds never held
    assert report["rollup"]["members_with_missing"] == 1
    assert report["rollup"]["expired_certifications"] == 0


def test_renewed_certificate_speaks_for_its_kind(seeded: Runner) -> None:
    add_crew_member(seeded)
    cert(seeded, "CERT-OLD", "electrical", "2024-01-01", "2025-06-01")
    cert(seeded, "CERT-NEW", "electrical", "2025-06-02", "2027-06-02")
    # A lapsed kind whose renewal is not issued yet stays expired,
    # judged by the lapsed certificate, not the future one.
    cert(seeded, "CERT-BAT-OLD", "battery", "2024-01-01", "2026-01-01")
    cert(seeded, "CERT-BAT-NEW", "battery", "2026-05-01", "2028-05-01")

    status, report, _ = compliance(seeded)
    assert status == 1
    renewed = cell(report, "electrical")
    assert renewed["status"] == "valid"
    assert renewed["certification"] == "CERT-NEW"
    lapsed = cell(report, "battery")
    assert lapsed["status"] == "expired"
    assert lapsed["certification"] == "CERT-BAT-OLD"
    assert lapsed["days_to_expiry"] == -86


def test_certificate_issued_on_as_of_day_counts(seeded: Runner) -> None:
    add_crew_member(seeded)
    cert(seeded, "CERT-ELEC", "electrical", "2026-03-28", "2027-03-28")
    status, report, _ = compliance(seeded)
    assert status == 0
    assert cell(report, "electrical")["status"] == "valid"


def test_shift_load_clipping_and_windows(seeded: Runner) -> None:
    add_crew_member(seeded)
    # Before the 28-day window: excluded from both loads.
    shift(seeded, "SH-OLD", "2026-02-20T08:00:00Z", "2026-02-20T16:00:00Z")
    # Inside 28 days, outside 7: 8h in the 28-day load only.
    shift(seeded, "SH-MID", "2026-03-05T08:00:00Z", "2026-03-05T16:00:00Z")
    # Crossing the 7-day boundary at 03-22T00:00: 8h total, 4h inside.
    shift(seeded, "SH-CROSS", "2026-03-21T20:00:00Z", "2026-03-22T04:00:00Z")
    # Plain 8h and 4.5h shifts inside both windows.
    shift(seeded, "SH-A", "2026-03-23T08:00:00Z", "2026-03-23T16:00:00Z")
    shift(seeded, "SH-B", "2026-03-28T08:00:00Z", "2026-03-28T12:30:00Z")
    # Cancelled inside the window: never counted.
    shift(seeded, "SH-CXL", "2026-03-25T08:00:00Z", "2026-03-25T16:00:00Z")
    assert seeded("shift", "cancel", "SH-CXL")[0] == 0
    # After the as-of day: future roster is not recent load.
    shift(seeded, "SH-FUT", "2026-03-30T08:00:00Z", "2026-03-30T16:00:00Z")

    status, report, _ = compliance(seeded)
    assert status == 0
    person = member(report)
    assert person["shifts_7d"] == 3
    assert person["seconds_7d"] == (4 + 8) * 3600 + 4 * 3600 + 1800
    assert person["hours_7d"] == 16.5
    assert person["shifts_28d"] == 4
    assert person["seconds_28d"] == (8 + 8 + 8) * 3600 + 4 * 3600 + 1800
    assert person["hours_28d"] == 28.5
    assert person["over_weekly_cap"] is False
    assert person["violations"] == []
    rollup = report["rollup"]
    assert rollup["total_hours_7d"] == 16.5
    assert rollup["total_hours_28d"] == 28.5
    assert rollup["max_hours_7d"] == {"crew": "CR-01", "hours": 16.5}


def test_shift_load_exact_window_edges(seeded: Runner) -> None:
    add_crew_member(seeded)
    # Ends exactly when the 7-day window opens: no overlap, no count.
    shift(seeded, "SH-EDGE", "2026-03-21T16:00:00Z", "2026-03-22T00:00:00Z")
    # Starts the day after the as-of day: outside both windows.
    shift(seeded, "SH-AFTER", "2026-03-29T12:00:00Z", "2026-03-29T20:00:00Z")
    # 90 minutes on the as-of evening: exact seconds, fractional hours.
    shift(seeded, "SH-LATE", "2026-03-28T20:00:00Z", "2026-03-28T21:30:00Z")

    status, report, _ = compliance(seeded)
    assert status == 0
    person = member(report)
    assert person["shifts_7d"] == 1
    assert person["seconds_7d"] == 5400
    assert person["hours_7d"] == 1.5
    # The edge shift is inside the 28-day window in full.
    assert person["shifts_28d"] == 2
    assert person["seconds_28d"] == 8 * 3600 + 5400


def test_rest_violation_detected_and_fails(seeded: Runner, db_path: Path) -> None:
    add_crew_member(seeded)
    shift(seeded, "SH-01", "2026-03-10T08:00:00Z", "2026-03-10T16:00:00Z")
    shift(seeded, "SH-02", "2026-03-20T08:00:00Z", "2026-03-20T16:00:00Z")
    # Six hours rest: shift add would refuse this placement.
    move_shift(db_path, "SH-02", "2026-03-10T22:00:00Z", "2026-03-11T06:00:00Z")

    status, report, _ = compliance(seeded)
    assert status == 1
    assert report["compliant"] is False
    person = member(report)
    assert person["violation_count"] == 1
    violation = person["violations"][0]
    assert violation["kind"] == "rest_violation"
    assert violation["previous_shift"] == "SH-01"
    assert violation["shift"] == "SH-02"
    assert violation["previous_ends_at"] == "2026-03-10T16:00:00Z"
    assert violation["starts_at"] == "2026-03-10T22:00:00Z"
    assert violation["rest_seconds"] == 6 * 3600
    assert violation["rest_hours"] == 6.0
    assert violation["min_rest_hours"] == 11.0
    assert "rest_violation" in person["flags"]
    assert report["rollup"]["violation_count"] == 1
    assert report["rollup"]["members_with_violations"] == 1


def test_overlap_is_a_violation_with_negative_rest(seeded: Runner, db_path: Path) -> None:
    add_crew_member(seeded)
    shift(seeded, "SH-01", "2026-03-10T08:00:00Z", "2026-03-10T20:00:00Z")
    shift(seeded, "SH-02", "2026-03-20T08:00:00Z", "2026-03-20T16:00:00Z")
    move_shift(db_path, "SH-02", "2026-03-10T18:00:00Z", "2026-03-11T02:00:00Z")

    status, report, _ = compliance(seeded)
    assert status == 1
    violation = member(report)["violations"][0]
    assert violation["kind"] == "overlap"
    assert violation["rest_seconds"] == -2 * 3600
    assert violation["rest_hours"] == -2.0


def test_exactly_eleven_hours_rest_is_clean(seeded: Runner) -> None:
    add_crew_member(seeded)
    shift(seeded, "SH-01", "2026-03-10T08:00:00Z", "2026-03-10T16:00:00Z")
    shift(seeded, "SH-02", "2026-03-11T03:00:00Z", "2026-03-11T11:00:00Z")
    status, report, _ = compliance(seeded)
    assert status == 0
    assert member(report)["violations"] == []


def test_ten_hours_fifty_nine_rest_violates(seeded: Runner, db_path: Path) -> None:
    add_crew_member(seeded)
    shift(seeded, "SH-01", "2026-03-10T08:00:00Z", "2026-03-10T16:00:00Z")
    shift(seeded, "SH-02", "2026-03-20T08:00:00Z", "2026-03-20T16:00:00Z")
    move_shift(db_path, "SH-02", "2026-03-11T02:59:00Z", "2026-03-11T10:59:00Z")
    status, report, _ = compliance(seeded)
    assert status == 1
    violation = member(report)["violations"][0]
    assert violation["rest_seconds"] == 10 * 3600 + 59 * 60


def test_violation_before_28_day_window_not_reported(seeded: Runner, db_path: Path) -> None:
    add_crew_member(seeded)
    shift(seeded, "SH-01", "2026-01-10T08:00:00Z", "2026-01-10T16:00:00Z")
    shift(seeded, "SH-02", "2026-01-20T08:00:00Z", "2026-01-20T16:00:00Z")
    move_shift(db_path, "SH-02", "2026-01-10T20:00:00Z", "2026-01-11T04:00:00Z")
    status, report, _ = compliance(seeded)
    assert status == 0
    assert member(report)["violations"] == []
    assert report["rollup"]["violation_count"] == 0


def test_predecessor_before_window_still_binds(seeded: Runner, db_path: Path) -> None:
    add_crew_member(seeded)
    # Predecessor starts before the 28-day window (03-01) but ends
    # inside it, six hours before the next shift starts.
    shift(seeded, "SH-01", "2026-02-28T18:00:00Z", "2026-03-01T02:00:00Z")
    shift(seeded, "SH-02", "2026-03-20T08:00:00Z", "2026-03-20T16:00:00Z")
    move_shift(db_path, "SH-02", "2026-03-01T08:00:00Z", "2026-03-01T16:00:00Z")
    status, report, _ = compliance(seeded)
    assert status == 1
    violation = member(report)["violations"][0]
    assert violation["previous_shift"] == "SH-01"
    assert violation["rest_hours"] == 6.0


def test_multiple_violations_all_reported(seeded: Runner, db_path: Path) -> None:
    add_crew_member(seeded)
    shift(seeded, "SH-01", "2026-03-10T00:00:00Z", "2026-03-10T12:00:00Z")
    shift(seeded, "SH-02", "2026-03-20T08:00:00Z", "2026-03-20T09:00:00Z")
    shift(seeded, "SH-03", "2026-03-24T08:00:00Z", "2026-03-24T09:00:00Z")
    move_shift(db_path, "SH-02", "2026-03-10T13:00:00Z", "2026-03-10T14:00:00Z")
    move_shift(db_path, "SH-03", "2026-03-10T20:00:00Z", "2026-03-10T21:00:00Z")
    status, report, _ = compliance(seeded)
    assert status == 1
    violations = member(report)["violations"]
    assert [v["shift"] for v in violations] == ["SH-02", "SH-03"]
    assert [v["rest_hours"] for v in violations] == [1.0, 6.0]


def test_cancelled_shift_cannot_violate(seeded: Runner, db_path: Path) -> None:
    add_crew_member(seeded)
    shift(seeded, "SH-01", "2026-03-10T08:00:00Z", "2026-03-10T16:00:00Z")
    shift(seeded, "SH-02", "2026-03-20T08:00:00Z", "2026-03-20T16:00:00Z")
    move_shift(db_path, "SH-02", "2026-03-10T18:00:00Z", "2026-03-11T02:00:00Z")
    assert seeded("shift", "cancel", "SH-02")[0] == 0
    status, report, _ = compliance(seeded)
    assert status == 0
    assert member(report)["violations"] == []


def test_over_weekly_cap_flagged_but_not_a_failure(seeded: Runner, db_path: Path) -> None:
    add_crew_member(seeded)
    # Five 11-hour shifts with 13 hours rest: 55h, all legal.
    for index, day in enumerate((22, 23, 24, 25, 26), start=1):
        shift(
            seeded,
            f"SH-0{index}",
            f"2026-03-{day}T08:00:00Z",
            f"2026-03-{day}T19:00:00Z",
        )
    # A sixth, moved in directly: 66h in the 7-day window, rest legal.
    shift(seeded, "SH-06", "2026-02-10T08:00:00Z", "2026-02-10T19:00:00Z")
    move_shift(db_path, "SH-06", "2026-03-27T08:00:00Z", "2026-03-27T19:00:00Z")

    status, report, _ = compliance(seeded)
    assert status == 0  # load alone does not fail the report
    person = member(report)
    assert person["hours_7d"] == 66.0
    assert person["over_weekly_cap"] is True
    assert "over_weekly_cap" in person["flags"]
    assert person["violations"] == []
    assert report["rollup"]["members_over_weekly_cap"] == 1


def test_inactive_excluded_unless_asked(seeded: Runner) -> None:
    add_crew_member(seeded, "CR-01")
    add_crew_member(seeded, "CR-02", role="operator")
    cert(seeded, "CERT-OLD", "electrical", "2024-01-01", "2025-01-01", crew="CR-02")
    assert seeded("crew", "status", "CR-02", "inactive")[0] == 0

    status, report, _ = compliance(seeded)
    assert status == 0  # the inactive member's lapsed cert is out of scope
    assert [m["crew"] for m in report["crew"]] == ["CR-01"]
    assert report["rollup"]["inactive_count"] == 0

    status, report, _ = compliance(seeded, AS_OF, "--include-inactive")
    assert status == 1
    assert [m["crew"] for m in report["crew"]] == ["CR-01", "CR-02"]
    assert report["rollup"]["active_count"] == 1
    assert report["rollup"]["inactive_count"] == 1
    assert member(report, "CR-02")["status"] == "inactive"

    # Naming the person asks about them regardless of status.
    status, report, _ = compliance(seeded, AS_OF, "--crew", "CR-02")
    assert status == 1
    assert [m["crew"] for m in report["crew"]] == ["CR-02"]
    assert report["crew_filter"] == "CR-02"


def test_crew_filter_scopes_rollup(seeded: Runner) -> None:
    add_crew_member(seeded, "CR-01")
    add_crew_member(seeded, "CR-02", role="operator")
    cert(seeded, "CERT-OLD", "electrical", "2024-01-01", "2025-01-01", crew="CR-02")
    shift(seeded, "SH-01", "2026-03-25T08:00:00Z", "2026-03-25T16:00:00Z", crew="CR-01")

    status, report, _ = compliance(seeded, AS_OF, "--crew", "CR-01")
    assert status == 0
    assert report["rollup"]["crew_count"] == 1
    assert report["rollup"]["total_hours_7d"] == 8.0
    assert report["rollup"]["expired_certifications"] == 0


def test_unknown_crew_filter_is_not_found(seeded: Runner) -> None:
    add_crew_member(seeded)
    status, payload, _ = seeded("crew", "compliance", "--as-of", AS_OF, "--crew", "CR-99")
    assert status == 1
    assert payload["error"] == "crew_not_found"  # type: ignore[index]


@pytest.mark.parametrize(
    ("extra", "error"),
    [
        (("--as-of", "2026-13-01"), "bad_date"),
        (("--as-of", "28-03-2026"), "bad_date"),
        (("--as-of", "not-a-date"), "bad_date"),
        (("--as-of", AS_OF, "--warn-days", "-1"), "negative_value"),
        (("--as-of", AS_OF, "--crew", "bad code!"), "bad_code"),
    ],
)
def test_bad_inputs_are_validation_errors(
    seeded: Runner, extra: tuple[str, ...], error: str
) -> None:
    status, payload, _ = seeded("crew", "compliance", *extra)
    assert status == 2
    assert payload["error"] == error  # type: ignore[index]


def test_missing_as_of_is_an_argparse_error(seeded: Runner) -> None:
    with pytest.raises(SystemExit):
        seeded("crew", "compliance")


def test_rollup_across_members(seeded: Runner) -> None:
    add_crew_member(seeded, "CR-02", role="operator")
    add_crew_member(seeded, "CR-01")
    add_crew_member(seeded, "CR-03", role="supervisor")
    # CR-01 fully valid on one kind, missing the rest.
    cert(seeded, "CERT-1", "electrical", "2025-01-01", "2027-01-01", crew="CR-01")
    # CR-02 one expired, CR-03 one expiring.
    cert(seeded, "CERT-2", "battery", "2024-01-01", "2026-03-01", crew="CR-02")
    cert(seeded, "CERT-3", "battery", "2025-01-01", "2026-04-15", crew="CR-03")
    shift(seeded, "SH-1", "2026-03-25T08:00:00Z", "2026-03-25T16:00:00Z", crew="CR-01")
    shift(seeded, "SH-2", "2026-03-25T08:00:00Z", "2026-03-25T12:00:00Z", crew="CR-02")
    shift(seeded, "SH-3", "2026-03-10T08:00:00Z", "2026-03-10T20:00:00Z", crew="CR-03")

    status, report, _ = compliance(seeded)
    assert status == 1
    # Members are ordered by code, not insertion order.
    assert [m["crew"] for m in report["crew"]] == ["CR-01", "CR-02", "CR-03"]
    assert member(report, "CR-01")["name"] == "Crew CR-01"
    assert member(report, "CR-01")["home_site"] == "SITE-01"
    assert member(report, "CR-02")["role"] == "operator"

    rollup = report["rollup"]
    assert rollup["crew_count"] == 3
    assert rollup["certification_cells"] == {
        "valid": 1,
        "expiring": 1,
        "expired": 1,
        "missing": 15,
    }
    assert rollup["members_by_cert_status"] == {
        "valid": 0,
        "expiring": 0,
        "expired": 1,
        "missing": 2,
    }
    assert rollup["members_with_expired"] == 1
    assert rollup["members_with_expiring"] == 1
    assert rollup["members_with_missing"] == 3
    assert rollup["total_hours_7d"] == 12.0
    assert rollup["total_hours_28d"] == 24.0
    assert rollup["max_hours_7d"] == {"crew": "CR-01", "hours": 8.0}
    assert report["rules"]["min_rest_hours"] == 11.0
    assert report["rules"]["weekly_cap_hours"] == 60.0
    assert report["rules"]["cert_kinds"] == [
        "electrical",
        "working_at_height",
        "lockout_tagout",
        "battery",
        "wind_turbine",
        "solar_array",
    ]


def test_windows_cross_leap_february(seeded: Runner) -> None:
    status, report, _ = compliance(seeded, "2024-03-01")
    assert status == 0
    assert report["windows"]["last_7_days"]["from"] == "2024-02-24"
    assert report["windows"]["last_28_days"]["from"] == "2024-02-03"
    assert report["warn_horizon"] == "2024-03-31"


def test_text_output_lines(seeded: Runner, db_path: Path) -> None:
    add_crew_member(seeded)
    cert(seeded, "CERT-OLD", "electrical", "2024-01-01", "2026-03-01")
    cert(seeded, "CERT-SOON", "battery", "2025-01-01", "2026-04-10")
    shift(seeded, "SH-01", "2026-03-10T08:00:00Z", "2026-03-10T16:00:00Z")
    shift(seeded, "SH-02", "2026-03-20T08:00:00Z", "2026-03-20T16:00:00Z")
    move_shift(db_path, "SH-02", "2026-03-10T22:00:00Z", "2026-03-11T06:00:00Z")

    status, _payload, text = seeded("crew", "compliance", "--as-of", AS_OF, as_json=False)
    assert status == 1
    assert f"crew compliance as of {AS_OF}" in text
    assert "NOT compliant" in text
    assert "CR-01 Crew CR-01 (electrician, active): certs expired" in text
    assert "expired: CR-01 electrical CERT-OLD expires 2026-03-01 (-27d)" in text
    assert "expiring: CR-01 battery CERT-SOON expires 2026-04-10 (13d)" in text
    assert "rest_violation: CR-01 SH-01 -> SH-02, 6.0h rest (min 11.0h)" in text


def test_report_is_read_only_and_repeatable(seeded: Runner) -> None:
    add_crew_member(seeded)
    cert(seeded, "CERT-1", "electrical", "2025-01-01", "2027-01-01")
    shift(seeded, "SH-01", "2026-03-25T08:00:00Z", "2026-03-25T16:00:00Z")

    first_status, first, _ = compliance(seeded)
    second_status, second, _ = compliance(seeded)
    assert first_status == second_status == 0
    assert first == second
    # Nothing was created, cancelled or otherwise mutated.
    assert seeded("crew", "list")[1]["count"] == 1  # type: ignore[index]
    assert seeded("cert", "list")[1]["count"] == 1  # type: ignore[index]
    shifts = seeded("shift", "list")[1]
    assert shifts["count"] == 1  # type: ignore[index]
    assert shifts["shifts"][0]["status"] == "scheduled"  # type: ignore[index]
    # And the leaf is classified as a read, so no writer is demanded.
    assert "crew compliance" not in MUTATING


@pytest.mark.parametrize(
    ("expires", "expected", "days"),
    [
        ("2026-02-26", "expired", -30),
        ("2026-03-27", "expired", -1),
        ("2026-03-28", "expiring", 0),
        ("2026-03-29", "expiring", 1),
        ("2026-04-26", "expiring", 29),
        ("2026-04-27", "expiring", 30),
        ("2026-04-28", "valid", 31),
        ("2026-06-26", "valid", 90),
    ],
)
def test_expiry_offset_matrix(seeded: Runner, expires: str, expected: str, days: int) -> None:
    add_crew_member(seeded)
    cert(seeded, "CERT-1", "electrical", "2025-01-01", expires)
    status, report, _ = compliance(seeded)
    assert status == (1 if expected == "expired" else 0)
    found = cell(report, "electrical")
    assert found["status"] == expected
    assert found["days_to_expiry"] == days


@pytest.mark.parametrize(
    ("warn_days", "expected"),
    [("0", "valid"), ("13", "valid"), ("14", "expiring"), ("90", "expiring")],
)
def test_warn_window_flips_band_at_exact_width(
    seeded: Runner, warn_days: str, expected: str
) -> None:
    add_crew_member(seeded)
    # Expires 14 days after the as-of day.
    cert(seeded, "CERT-1", "electrical", "2025-01-01", "2026-04-11")
    status, report, _ = compliance(seeded, AS_OF, "--warn-days", warn_days)
    assert status == 0
    assert cell(report, "electrical")["status"] == expected
    assert report["warn_days"] == int(warn_days)


@pytest.mark.parametrize(
    ("starts", "expected_kind", "rest_hours"),
    [
        ("2026-03-10T16:00:00Z", "rest_violation", 0.0),  # touching shifts
        ("2026-03-10T21:30:00Z", "rest_violation", 5.5),
        ("2026-03-11T03:00:00Z", None, None),  # exactly the minimum
        ("2026-03-11T03:30:00Z", None, None),
        ("2026-03-12T16:00:00Z", None, None),
    ],
)
def test_rest_gap_matrix(
    seeded: Runner,
    db_path: Path,
    starts: str,
    expected_kind: str | None,
    rest_hours: float | None,
) -> None:
    add_crew_member(seeded)
    shift(seeded, "SH-01", "2026-03-10T08:00:00Z", "2026-03-10T16:00:00Z")
    shift(seeded, "SH-02", "2026-03-20T08:00:00Z", "2026-03-20T16:00:00Z")
    ends = starts.replace("T16:", "T23:").replace("T21:30", "T23:30")
    ends = ends.replace("T03:00", "T11:00").replace("T03:30", "T11:30")
    move_shift(db_path, "SH-02", starts, ends)
    status, report, _ = compliance(seeded)
    violations = member(report)["violations"]
    if expected_kind is None:
        assert status == 0
        assert violations == []
    else:
        assert status == 1
        assert violations[0]["kind"] == expected_kind
        assert violations[0]["rest_hours"] == rest_hours


def test_binding_predecessor_is_latest_ending_shift(seeded: Runner, db_path: Path) -> None:
    add_crew_member(seeded)
    # A ends at noon; B sits inside A; C starts 11h after B ends
    # (clean against B) but only 1h after A ends (violation vs A).
    shift(seeded, "SH-A", "2026-03-10T00:00:00Z", "2026-03-10T12:00:00Z")
    shift(seeded, "SH-B", "2026-03-20T08:00:00Z", "2026-03-20T09:00:00Z")
    shift(seeded, "SH-C", "2026-03-24T08:00:00Z", "2026-03-24T09:00:00Z")
    move_shift(db_path, "SH-B", "2026-03-10T01:00:00Z", "2026-03-10T02:00:00Z")
    move_shift(db_path, "SH-C", "2026-03-10T13:00:00Z", "2026-03-10T14:00:00Z")

    status, report, _ = compliance(seeded)
    assert status == 1
    violations = member(report)["violations"]
    assert [(v["previous_shift"], v["shift"], v["kind"]) for v in violations] == [
        ("SH-A", "SH-B", "overlap"),
        ("SH-A", "SH-C", "rest_violation"),
    ]
    assert violations[1]["rest_hours"] == 1.0


def test_members_do_not_leak_into_each_other(seeded: Runner) -> None:
    add_crew_member(seeded, "CR-01")
    add_crew_member(seeded, "CR-02", role="operator")
    cert(seeded, "CERT-1", "electrical", "2024-01-01", "2025-01-01", crew="CR-01")
    shift(seeded, "SH-1", "2026-03-25T08:00:00Z", "2026-03-25T16:00:00Z", crew="CR-02")

    status, report, _ = compliance(seeded)
    assert status == 1
    first, second = member(report, "CR-01"), member(report, "CR-02")
    assert first["expired_kinds"] == ["electrical"]
    assert first["hours_7d"] == 0
    assert second["expired_kinds"] == []
    assert second["missing_kinds"] == [
        "electrical",
        "working_at_height",
        "lockout_tagout",
        "battery",
        "wind_turbine",
        "solar_array",
    ]
    assert second["hours_7d"] == 8.0
    assert second["cert_status"] == "missing"


def test_member_with_nothing_on_file(seeded: Runner) -> None:
    status, _payload, _ = seeded(
        "crew", "add", "CR-09", "--name", "No Site", "--role", "technician"
    )
    assert status == 0
    status, report, _ = compliance(seeded)
    assert status == 0
    person = member(report, "CR-09")
    assert person["home_site"] is None
    assert person["cert_status"] == "missing"
    assert [c["kind"] for c in person["certifications"]] == report["rules"]["cert_kinds"]
    assert person["shifts_7d"] == 0
    assert person["shifts_28d"] == 0
    assert person["flags"] == [f"missing:{kind}" for kind in report["rules"]["cert_kinds"]]


def test_as_of_before_any_records(seeded: Runner) -> None:
    add_crew_member(seeded)
    cert(seeded, "CERT-1", "electrical", "2026-01-01", "2027-01-01")
    shift(seeded, "SH-01", "2026-03-25T08:00:00Z", "2026-03-25T16:00:00Z")
    status, report, _ = compliance(seeded, "2025-12-01")
    assert status == 0
    assert cell(report, "electrical")["status"] == "missing"
    assert cell(report, "electrical")["certification"] == "CERT-1"
    assert member(report)["hours_28d"] == 0
    assert report["windows"]["last_28_days"] == {"from": "2025-11-04", "to": "2025-12-01"}


def test_as_of_far_future_everything_expired(seeded: Runner) -> None:
    add_crew_member(seeded)
    cert(seeded, "CERT-1", "electrical", "2025-01-01", "2027-01-01")
    cert(seeded, "CERT-2", "battery", "2025-01-01", "2028-01-01")
    status, report, _ = compliance(seeded, "2030-01-01")
    assert status == 1
    assert member(report)["expired_kinds"] == ["electrical", "battery"]
    assert report["rollup"]["expired_certifications"] == 2
    assert cell(report, "electrical")["days_to_expiry"] < -1000


def test_latest_of_several_expired_certificates_speaks(seeded: Runner) -> None:
    add_crew_member(seeded)
    cert(seeded, "CERT-1", "electrical", "2022-01-01", "2023-01-01")
    cert(seeded, "CERT-2", "electrical", "2023-01-02", "2024-01-02")
    cert(seeded, "CERT-3", "electrical", "2024-01-03", "2025-01-03")
    status, report, _ = compliance(seeded)
    assert status == 1
    found = cell(report, "electrical")
    assert found["certification"] == "CERT-3"
    assert found["expires_on"] == "2025-01-03"


def test_long_shift_clipped_at_both_window_ends(seeded: Runner, db_path: Path) -> None:
    add_crew_member(seeded)
    shift(seeded, "SH-01", "2026-02-10T08:00:00Z", "2026-02-10T16:00:00Z")
    # Ten days long, spanning the whole 7-day window and beyond.
    move_shift(db_path, "SH-01", "2026-03-20T00:00:00Z", "2026-03-30T00:00:00Z")
    status, report, _ = compliance(seeded)
    assert status == 0
    person = member(report)
    assert person["hours_7d"] == 7 * 24.0
    assert person["hours_28d"] == 9 * 24.0  # 03-20 through the as-of day
    assert person["shifts_7d"] == 1
    assert person["over_weekly_cap"] is True


def test_inactive_members_violations_out_of_scope(seeded: Runner, db_path: Path) -> None:
    add_crew_member(seeded)
    shift(seeded, "SH-01", "2026-03-10T08:00:00Z", "2026-03-10T16:00:00Z")
    shift(seeded, "SH-02", "2026-03-20T08:00:00Z", "2026-03-20T16:00:00Z")
    move_shift(db_path, "SH-02", "2026-03-10T18:00:00Z", "2026-03-11T02:00:00Z")
    assert seeded("crew", "status", "CR-01", "inactive")[0] == 0

    status, report, _ = compliance(seeded)
    assert status == 0
    assert report["crew"] == []

    status, report, _ = compliance(seeded, AS_OF, "--include-inactive")
    assert status == 1
    assert report["rollup"]["violation_count"] == 1


def test_payload_shape_top_level(seeded: Runner) -> None:
    add_crew_member(seeded)
    status, payload, _ = seeded("crew", "compliance", "--as-of", AS_OF)
    assert status == 0
    assert list(payload) == ["compliance"]  # type: ignore[arg-type]
    report = payload["compliance"]  # type: ignore[index]
    assert set(report) == {
        "as_of",
        "warn_days",
        "warn_horizon",
        "include_inactive",
        "crew_filter",
        "windows",
        "rules",
        "crew",
        "rollup",
        "compliant",
    }
    assert report["include_inactive"] is False
    assert report["crew_filter"] is None


def test_text_output_compliant_variant(seeded: Runner) -> None:
    add_crew_member(seeded)
    cert(seeded, "CERT-1", "electrical", "2025-01-01", "2027-01-01")
    shift(seeded, "SH-01", "2026-03-25T08:00:00Z", "2026-03-25T16:00:00Z")
    status, _payload, text = seeded(
        "crew", "compliance", "--as-of", AS_OF, "--warn-days", "7", as_json=False
    )
    assert status == 0
    assert "(warn 7d): 1 crew, 0 expired, 0 expiring, 0 rest violations, compliant" in text
    assert "8.0h/7d, 8.0h/28d" in text
    assert "expired:" not in text
    assert "rest_violation:" not in text


def test_several_expired_members_rollup(seeded: Runner) -> None:
    for code in ("CR-01", "CR-02", "CR-03"):
        add_crew_member(seeded, code, role="operator")
    cert(seeded, "CERT-1", "electrical", "2024-01-01", "2025-01-01", crew="CR-01")
    cert(seeded, "CERT-2", "battery", "2024-01-01", "2025-06-01", crew="CR-01")
    cert(seeded, "CERT-3", "electrical", "2024-01-01", "2025-01-01", crew="CR-02")
    cert(seeded, "CERT-4", "electrical", "2025-01-01", "2027-01-01", crew="CR-03")

    status, report, _ = compliance(seeded)
    assert status == 1
    rollup = report["rollup"]
    assert rollup["expired_certifications"] == 3
    assert rollup["members_with_expired"] == 2
    assert rollup["members_by_cert_status"]["expired"] == 2
    assert member(report, "CR-01")["expired_kinds"] == ["electrical", "battery"]
    assert member(report, "CR-03")["cert_status"] == "missing"
    # Nobody worked: peak load is honestly absent, not a zero member.
    assert rollup["max_hours_7d"] is None
    assert rollup["total_seconds_7d"] == 0
    assert rollup["total_seconds_28d"] == 0


def test_load_only_in_28_day_window(seeded: Runner) -> None:
    add_crew_member(seeded)
    shift(seeded, "SH-01", "2026-03-02T08:00:00Z", "2026-03-02T20:00:00Z")
    status, report, _ = compliance(seeded)
    assert status == 0
    person = member(report)
    assert person["hours_7d"] == 0
    assert person["shifts_7d"] == 0
    assert person["hours_28d"] == 12.0
    assert person["shifts_28d"] == 1
    assert report["rollup"]["max_hours_7d"] is None
    assert report["rollup"]["total_hours_28d"] == 12.0


def test_expiring_member_worst_status_without_missing(seeded: Runner) -> None:
    add_crew_member(seeded)
    # Hold every kind: five valid, one expiring -> worst is expiring.
    kinds = [
        "electrical",
        "working_at_height",
        "lockout_tagout",
        "battery",
        "wind_turbine",
        "solar_array",
    ]
    for index, kind in enumerate(kinds):
        expires = "2026-04-10" if kind == "battery" else "2027-06-01"
        cert(seeded, f"CERT-{index}", kind, "2025-01-01", expires)
    status, report, _ = compliance(seeded)
    assert status == 0
    person = member(report)
    assert person["cert_status"] == "expiring"
    assert person["missing_kinds"] == []
    assert person["flags"] == ["expiring:battery"]
    assert report["rollup"]["members_by_cert_status"]["expiring"] == 1
    assert report["rollup"]["certification_cells"]["valid"] == 5
