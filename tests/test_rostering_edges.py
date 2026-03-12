"""Roster report edges: certification-risk coverage and windows.

The cert-risk scan flagged any certification expiring inside a
shift, even when a renewal (issued the day after the old cert
expires, the only renewal shape the overlap guard allows) already
covers the rest of the shift -- a false concern on exactly the
well-managed roster. It also judged expiry against the shift's
end *date*, so a cert expiring on the last worked day of a shift
ending at midnight was flagged though it covers every worked
hour. Risk now means: a cert valid at shift start expires before
the last worked day and no cert of that kind is valid that day.
Window/duty/site error paths pin the rest of the thin module.
"""

from __future__ import annotations

from tests.conftest import (
    Runner,
    add_certification_cmd,
    add_crew_member,
    add_shift_cmd,
    err_status,
)


def _roster(run: Runner, start: str, end: str):  # type: ignore[no-untyped-def]
    status, payload, _ = run("shift", "roster", "--from", start, "--to", end)
    return status, payload["roster"]  # type: ignore[index]


def test_renewed_cert_covering_shift_end_is_not_a_risk(seeded: Runner) -> None:
    add_crew_member(seeded, "CR-01")
    # Old cert expires on the shift's first day; the renewal starts
    # the next day and covers the overnight remainder.
    assert add_certification_cmd(seeded, "CERT-01", expires="2026-02-01")[0] == 0
    assert (
        add_certification_cmd(seeded, "CERT-02", issued="2026-02-02", expires="2027-02-02")[0] == 0
    )
    assert (
        add_shift_cmd(
            seeded,
            "SH-01",
            "2026-02-01T20:00:00Z",
            "2026-02-02T04:00:00Z",
            duty="electrical",
        )[0]
        == 0
    )
    status, report = _roster(seeded, "2026-02-01T00:00:00Z", "2026-02-03T00:00:00Z")
    assert report["certification_risks"] == []
    assert status == 0


def test_unrenewed_expiry_inside_shift_still_risks(seeded: Runner) -> None:
    add_crew_member(seeded, "CR-01")
    assert add_certification_cmd(seeded, "CERT-01", expires="2026-02-01")[0] == 0
    assert (
        add_shift_cmd(
            seeded,
            "SH-01",
            "2026-02-01T20:00:00Z",
            "2026-02-02T04:00:00Z",
            duty="electrical",
        )[0]
        == 0
    )
    status, report = _roster(seeded, "2026-02-01T00:00:00Z", "2026-02-03T00:00:00Z")
    assert status == 1
    assert [risk["certification"] for risk in report["certification_risks"]] == ["CERT-01"]


def test_cert_expiring_on_last_worked_day_covers_midnight_end(
    seeded: Runner,
) -> None:
    add_crew_member(seeded, "CR-01")
    assert add_certification_cmd(seeded, "CERT-01", expires="2026-02-01")[0] == 0
    # Every worked hour is on 2026-02-01; the end instant is the
    # first moment of the next day, which nobody works.
    assert (
        add_shift_cmd(
            seeded,
            "SH-01",
            "2026-02-01T16:00:00Z",
            "2026-02-02T00:00:00Z",
            duty="electrical",
        )[0]
        == 0
    )
    status, report = _roster(seeded, "2026-02-01T00:00:00Z", "2026-02-03T00:00:00Z")
    assert report["certification_risks"] == []
    assert status == 0


def test_roster_window_clips_partial_shifts(seeded: Runner) -> None:
    add_crew_member(seeded, "CR-01")
    assert add_shift_cmd(seeded, "SH-01", "2026-02-01T08:00:00Z", "2026-02-01T16:00:00Z")[0] == 0
    # Only the middle two hours fall inside the report window.
    status, report = _roster(seeded, "2026-02-01T10:00:00Z", "2026-02-01T12:00:00Z")
    assert status == 0
    assert report["shift_count"] == 1
    assert report["scheduled_seconds"] == 7200
    assert report["crew"][0]["scheduled_hours"] == 2.0
    # A window touching the shift end is half-open: no overlap.
    status, report = _roster(seeded, "2026-02-01T16:00:00Z", "2026-02-01T18:00:00Z")
    assert status == 0 and report["shift_count"] == 0


def test_rostering_error_paths(seeded: Runner) -> None:
    add_crew_member(seeded, "CR-01")
    # Roster window must be a real period; site filter is checked.
    assert err_status(
        seeded, "shift roster --from 2026-02-02T00:00:00Z --to 2026-02-01T00:00:00Z"
    ) == (2, "bad_period")
    assert (
        err_status(
            seeded,
            "shift roster --from 2026-02-01T00:00:00Z --to 2026-02-02T00:00:00Z" " --site NOPE-01",
        )[1]
        == "site_not_found"
    )
    # Eligibility: a reversed window and an unknown site are
    # validation / not-found answers, never a crash or empty crew.
    assert err_status(
        seeded,
        "shift eligible --site SITE-01 --duty operations"
        " --starts-at 2026-02-01T16:00:00Z --ends-at 2026-02-01T08:00:00Z",
    ) == (2, "bad_period")
    assert (
        err_status(
            seeded,
            "shift eligible --site NOPE-01 --duty operations"
            " --starts-at 2026-02-01T08:00:00Z --ends-at 2026-02-01T16:00:00Z",
        )[1]
        == "site_not_found"
    )
    # Exactly twelve hours is allowed; operations needs no cert.
    status, payload, _ = seeded(
        "shift",
        "eligible",
        "--site",
        "SITE-01",
        "--duty",
        "operations",
        "--starts-at",
        "2026-02-01T08:00:00Z",
        "--ends-at",
        "2026-02-01T20:00:00Z",
    )
    assert status == 0
    eligibility = payload["eligibility"]  # type: ignore[index]
    assert eligibility["required_certification"] is None
    assert eligibility["eligible_count"] == 1
