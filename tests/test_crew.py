"""Crew, certifications, shifts and spare parts.

Repeated CLI shapes go through the ``_shift``/``_cert`` builders so each
test states only what varies: duty, window, expiry, expected error.
"""

from tests.conftest import Runner


def _crew(run: Runner) -> None:
    argv = ("crew", "add", "CR-01", "--name", "Alex Tech", "--role", "electrician")
    assert run(*argv, "--home-site", "SITE-01")[0] == 0


def _shift(run: Runner, code: str, starts: str, ends: str, duty: str = "operations"):
    return run(
        "shift",
        "add",
        code,
        "--crew",
        "CR-01",
        "--site",
        "SITE-01",
        "--duty",
        duty,
        "--starts-at",
        starts,
        "--ends-at",
        ends,
    )


def _cert(run: Runner, code: str, kind: str, expires: str):
    return run(
        "cert",
        "add",
        code,
        "--crew",
        "CR-01",
        "--kind",
        kind,
        "--issued-on",
        "2025-01-01",
        "--expires-on",
        expires,
    )


def test_shift_requires_certification(seeded: Runner) -> None:
    _crew(seeded)
    window = ("2026-02-01T08:00:00Z", "2026-02-01T16:00:00Z")
    status, payload, _ = _shift(seeded, "SH-01", *window, duty="electrical")
    assert status == 1
    assert payload["error"] == "certification_required"  # type: ignore[index]
    assert _cert(seeded, "CERT-01", "electrical", "2027-01-01")[0] == 0
    assert _shift(seeded, "SH-01", *window, duty="electrical")[0] == 0


def test_shift_overlap_rest_and_length(seeded: Runner) -> None:
    _crew(seeded)
    assert _shift(seeded, "SH-01", "2026-02-01T08:00:00Z", "2026-02-01T20:00:00Z")[0] == 0
    cases = [
        # Overlaps the 08:00-20:00 shift.
        ("2026-02-01T18:00:00Z", "2026-02-01T22:00:00Z", "shift_overlap"),
        # Only 6 hours rest before a 02:00 start next day.
        ("2026-02-02T02:00:00Z", "2026-02-02T10:00:00Z", "rest_violation"),
        # 13-hour shift exceeds the 12-hour maximum.
        ("2026-02-03T00:00:00Z", "2026-02-03T13:00:00Z", "shift_too_long"),
    ]
    for starts, ends, error in cases:
        status, payload, _ = _shift(seeded, "SH-02", starts, ends)
        assert status == 1, error
        assert payload["error"] == error  # type: ignore[index]
    # 12 hours rest is fine.
    assert _shift(seeded, "SH-02", "2026-02-02T08:00:00Z", "2026-02-02T16:00:00Z")[0] == 0
    assert seeded("shift", "cancel", "SH-02")[0] == 0
    status, payload, _ = seeded("shift", "list", "--crew", "CR-01")
    assert payload["count"] == 2  # type: ignore[index]


def test_cert_expiring_and_crew_status(seeded: Runner) -> None:
    _crew(seeded)
    assert _cert(seeded, "CERT-01", "electrical", "2026-03-01")[0] == 0
    assert _cert(seeded, "CERT-02", "battery", "2028-01-01")[0] == 0
    status, payload, _ = seeded("cert", "expiring", "--within-days", "60", "--as-of", "2026-01-15")
    assert payload["count"] == 1  # type: ignore[index]
    assert payload["certifications"][0]["code"] == "CERT-01"  # type: ignore[index]
    status, payload, _ = seeded("cert", "list", "--crew", "CR-01")
    assert payload["count"] == 2  # type: ignore[index]
    assert seeded("crew", "status", "CR-01", "inactive")[0] == 0
    status, payload, _ = _shift(seeded, "SH-01", "2026-02-01T08:00:00Z", "2026-02-01T16:00:00Z")
    assert payload["error"] == "crew_inactive"  # type: ignore[index]
    status, payload, _ = seeded("crew", "list", "--status", "inactive")
    assert payload["count"] == 1  # type: ignore[index]


def test_spare_part_consumption(seeded: Runner) -> None:
    seeded("work", "add", "WO-01", "--asset", "PV-01", "--title", "Replace fuses")
    assert seeded("part", "add", "PART-FUSE", "--name", "String fuse 15A")[0] == 0

    def consume(quantity: str):
        return seeded(
            "part",
            "consume",
            "--work-order",
            "WO-01",
            "--part",
            "PART-FUSE",
            "--quantity",
            quantity,
        )

    status, payload, _ = consume("4")
    assert status == 0
    assert payload["consumption"]["asset"] == "PV-01"  # type: ignore[index]
    assert consume("2")[0] == 0
    status, payload, _ = seeded("part", "report", "--work-order", "WO-01")
    assert payload["consumption"][0]["quantity"] == 6  # type: ignore[index]
    assert consume("0")[0] == 2
    seeded("work", "status", "WO-01", "in_progress")
    seeded("work", "status", "WO-01", "completed", "--note", "done")
    status, payload, _ = consume("1")
    assert payload["error"] == "work_closed"  # type: ignore[index]
    status, payload, _ = seeded("part", "list")
    assert payload["count"] == 1  # type: ignore[index]
