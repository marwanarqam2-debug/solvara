"""Roster eligibility, weekly cap, certification overlap and hours."""

from tests.conftest import Runner


def _add_crew(run: Runner, code: str, role: str = "electrician") -> None:
    argv = ("crew", "add", code, "--name", f"Crew {code}", "--role", role)
    assert run(*argv, "--home-site", "SITE-01")[0] == 0


def _cert(run: Runner, code: str, crew: str, expires: str = "2027-01-01"):
    return run(
        "cert",
        "add",
        code,
        "--crew",
        crew,
        "--kind",
        "electrical",
        "--issued-on",
        "2025-01-01",
        "--expires-on",
        expires,
    )


def _shift(run: Runner, code: str, crew: str, starts: str, ends: str, duty: str = "operations"):
    return run(
        "shift",
        "add",
        code,
        "--crew",
        crew,
        "--site",
        "SITE-01",
        "--duty",
        duty,
        "--starts-at",
        starts,
        "--ends-at",
        ends,
    )


def test_eligibility_ranks_and_explains(seeded: Runner) -> None:
    _add_crew(seeded, "CR-01")
    _add_crew(seeded, "CR-02", role="technician")
    _add_crew(seeded, "CR-03", role="operator")
    assert _cert(seeded, "CERT-01", "CR-01")[0] == 0
    assert _cert(seeded, "CERT-02", "CR-02")[0] == 0
    # CR-02 already works that window; CR-03 has no electrical cert.
    window = ("2026-02-01T08:00:00Z", "2026-02-01T16:00:00Z")
    assert _shift(seeded, "SH-01", "CR-02", *window, duty="electrical")[0] == 0
    status, payload, _ = seeded(
        "shift",
        "eligible",
        "--site",
        "SITE-01",
        "--duty",
        "electrical",
        "--starts-at",
        window[0],
        "--ends-at",
        window[1],
    )
    report = payload["eligibility"]  # type: ignore[index]
    assert status == 0
    assert report["eligible_count"] == 1
    assert report["crew"][0]["crew"] == "CR-01"
    assert report["crew"][0]["certification"] == "CERT-01"
    reasons = {item["crew"]: item["reasons"] for item in report["crew"]}
    assert "shift_overlap" in reasons["CR-02"]
    assert reasons["CR-03"] == ["certification_required"]
    # The eligible person really can be scheduled (same checker).
    assert _shift(seeded, "SH-02", "CR-01", *window, duty="electrical")[0] == 0
    # Nobody eligible for a second electrical shift in the same window
    # once CR-01 is booked too: exit 1, not an error.
    status, payload, _ = seeded(
        "shift",
        "eligible",
        "--site",
        "SITE-01",
        "--duty",
        "electrical",
        "--starts-at",
        window[0],
        "--ends-at",
        window[1],
    )
    assert status == 1
    assert payload["eligibility"]["eligible_count"] == 0  # type: ignore[index]


def test_weekly_hours_cap(seeded: Runner) -> None:
    _add_crew(seeded, "CR-01")
    # Five 12-hour days with 12 hours rest = 60 hours in seven days.
    for day in range(1, 6):
        starts, ends = f"2026-02-0{day}T08:00:00Z", f"2026-02-0{day}T20:00:00Z"
        assert _shift(seeded, f"SH-0{day}", "CR-01", starts, ends)[0] == 0
    status, payload, _ = _shift(
        seeded, "SH-06", "CR-01", "2026-02-06T08:00:00Z", "2026-02-06T16:00:00Z"
    )
    assert status == 1
    assert payload["error"] == "weekly_hours_exceeded"  # type: ignore[index]
    # After the window slides past the first day it fits again.
    assert _shift(seeded, "SH-06", "CR-01", "2026-02-09T08:00:00Z", "2026-02-09T16:00:00Z")[0] == 0


def test_certification_overlap_refused(seeded: Runner) -> None:
    _add_crew(seeded, "CR-01")
    assert _cert(seeded, "CERT-01", "CR-01", expires="2026-06-01")[0] == 0
    status, payload, _ = seeded(
        "cert",
        "add",
        "CERT-02",
        "--crew",
        "CR-01",
        "--kind",
        "electrical",
        "--issued-on",
        "2026-05-01",
        "--expires-on",
        "2027-05-01",
    )
    assert status == 1
    assert payload["error"] == "certification_overlap"  # type: ignore[index]
    # A renewal starting after expiry is fine.
    status, _, _ = seeded(
        "cert",
        "add",
        "CERT-02",
        "--crew",
        "CR-01",
        "--kind",
        "electrical",
        "--issued-on",
        "2026-06-02",
        "--expires-on",
        "2027-06-02",
    )
    assert status == 0


def test_roster_report_hours_and_risks(seeded: Runner) -> None:
    _add_crew(seeded, "CR-01")
    _add_crew(seeded, "CR-02", role="technician")
    # Cert valid on the shift start date, expiring before it ends.
    assert _cert(seeded, "CERT-01", "CR-01", expires="2026-02-01")[0] == 0
    assert (
        _shift(
            seeded,
            "SH-01",
            "CR-01",
            "2026-02-01T20:00:00Z",
            "2026-02-02T04:00:00Z",
            duty="electrical",
        )[0]
        == 0
    )
    assert _shift(seeded, "SH-02", "CR-02", "2026-02-01T08:00:00Z", "2026-02-01T16:00:00Z")[0] == 0
    status, payload, text = seeded(
        "shift",
        "roster",
        "--from",
        "2026-02-01T00:00:00Z",
        "--to",
        "2026-02-03T00:00:00Z",
    )
    report = payload["roster"]  # type: ignore[index]
    assert status == 1  # certification risk is a negative answer
    assert report["shift_count"] == 2
    assert report["scheduled_hours"] == 16.0
    assert report["by_duty_seconds"] == {"electrical": 28800, "operations": 28800}
    assert report["by_site_seconds"] == {"SITE-01": 57600}
    assert report["certification_risks"][0]["certification"] == "CERT-01"
    hours = {entry["crew"]: entry["scheduled_hours"] for entry in report["crew"]}
    assert hours == {"CR-01": 8.0, "CR-02": 8.0}
    # A window with no shifts is a clean zero, in text mode too.
    status, _, text = seeded(
        "shift",
        "roster",
        "--from",
        "2026-03-01T00:00:00Z",
        "--to",
        "2026-03-02T00:00:00Z",
        as_json=False,
    )
    assert status == 0 and "0 shifts" in text
