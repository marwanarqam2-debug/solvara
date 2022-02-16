from tests.conftest import Runner


def _crew(run: Runner) -> None:
    assert (
        run(
            "crew",
            "add",
            "CR-01",
            "--name",
            "Alex Tech",
            "--role",
            "electrician",
            "--home-site",
            "SITE-01",
        )[0]
        == 0
    )


def test_shift_requires_certification(seeded: Runner) -> None:
    _crew(seeded)
    status, payload, _ = seeded(
        "shift",
        "add",
        "SH-01",
        "--crew",
        "CR-01",
        "--site",
        "SITE-01",
        "--duty",
        "electrical",
        "--starts-at",
        "2026-02-01T08:00:00Z",
        "--ends-at",
        "2026-02-01T16:00:00Z",
    )
    assert status == 1
    assert payload["error"] == "certification_required"  # type: ignore[index]
    assert (
        seeded(
            "cert",
            "add",
            "CERT-01",
            "--crew",
            "CR-01",
            "--kind",
            "electrical",
            "--issued-on",
            "2025-01-01",
            "--expires-on",
            "2027-01-01",
        )[0]
        == 0
    )
    assert (
        seeded(
            "shift",
            "add",
            "SH-01",
            "--crew",
            "CR-01",
            "--site",
            "SITE-01",
            "--duty",
            "electrical",
            "--starts-at",
            "2026-02-01T08:00:00Z",
            "--ends-at",
            "2026-02-01T16:00:00Z",
        )[0]
        == 0
    )


def test_shift_overlap_rest_and_length(seeded: Runner) -> None:
    _crew(seeded)
    seeded(
        "shift",
        "add",
        "SH-01",
        "--crew",
        "CR-01",
        "--site",
        "SITE-01",
        "--duty",
        "operations",
        "--starts-at",
        "2026-02-01T08:00:00Z",
        "--ends-at",
        "2026-02-01T20:00:00Z",
    )
    status, payload, _ = seeded(
        "shift",
        "add",
        "SH-02",
        "--crew",
        "CR-01",
        "--site",
        "SITE-01",
        "--duty",
        "operations",
        "--starts-at",
        "2026-02-01T18:00:00Z",
        "--ends-at",
        "2026-02-01T22:00:00Z",
    )
    assert payload["error"] == "shift_overlap"  # type: ignore[index]
    # Only 6 hours rest before a 02:00 start next day.
    status, payload, _ = seeded(
        "shift",
        "add",
        "SH-02",
        "--crew",
        "CR-01",
        "--site",
        "SITE-01",
        "--duty",
        "operations",
        "--starts-at",
        "2026-02-02T02:00:00Z",
        "--ends-at",
        "2026-02-02T10:00:00Z",
    )
    assert payload["error"] == "rest_violation"  # type: ignore[index]
    # 13-hour shift refused.
    status, payload, _ = seeded(
        "shift",
        "add",
        "SH-02",
        "--crew",
        "CR-01",
        "--site",
        "SITE-01",
        "--duty",
        "operations",
        "--starts-at",
        "2026-02-03T00:00:00Z",
        "--ends-at",
        "2026-02-03T13:00:00Z",
    )
    assert payload["error"] == "shift_too_long"  # type: ignore[index]
    # 12 hours rest is fine.
    assert (
        seeded(
            "shift",
            "add",
            "SH-02",
            "--crew",
            "CR-01",
            "--site",
            "SITE-01",
            "--duty",
            "operations",
            "--starts-at",
            "2026-02-02T08:00:00Z",
            "--ends-at",
            "2026-02-02T16:00:00Z",
        )[0]
        == 0
    )
    assert seeded("shift", "cancel", "SH-02")[0] == 0
    status, payload, _ = seeded("shift", "list", "--crew", "CR-01")
    assert payload["count"] == 2  # type: ignore[index]


def test_cert_expiring_and_crew_status(seeded: Runner) -> None:
    _crew(seeded)
    seeded(
        "cert",
        "add",
        "CERT-01",
        "--crew",
        "CR-01",
        "--kind",
        "electrical",
        "--issued-on",
        "2025-01-01",
        "--expires-on",
        "2026-03-01",
    )
    seeded(
        "cert",
        "add",
        "CERT-02",
        "--crew",
        "CR-01",
        "--kind",
        "battery",
        "--issued-on",
        "2025-01-01",
        "--expires-on",
        "2028-01-01",
    )
    status, payload, _ = seeded("cert", "expiring", "--within-days", "60", "--as-of", "2026-01-15")
    assert payload["count"] == 1  # type: ignore[index]
    assert payload["certifications"][0]["code"] == "CERT-01"  # type: ignore[index]
    status, payload, _ = seeded("cert", "list", "--crew", "CR-01")
    assert payload["count"] == 2  # type: ignore[index]
    assert seeded("crew", "status", "CR-01", "inactive")[0] == 0
    status, payload, _ = seeded(
        "shift",
        "add",
        "SH-01",
        "--crew",
        "CR-01",
        "--site",
        "SITE-01",
        "--duty",
        "operations",
        "--starts-at",
        "2026-02-01T08:00:00Z",
        "--ends-at",
        "2026-02-01T16:00:00Z",
    )
    assert payload["error"] == "crew_inactive"  # type: ignore[index]
    status, payload, _ = seeded("crew", "list", "--status", "inactive")
    assert payload["count"] == 1  # type: ignore[index]


def test_spare_part_consumption(seeded: Runner) -> None:
    seeded("work", "add", "WO-01", "--asset", "PV-01", "--title", "Replace fuses")
    assert seeded("part", "add", "PART-FUSE", "--name", "String fuse 15A")[0] == 0
    status, payload, _ = seeded(
        "part", "consume", "--work-order", "WO-01", "--part", "PART-FUSE", "--quantity", "4"
    )
    assert status == 0
    assert payload["consumption"]["asset"] == "PV-01"  # type: ignore[index]
    seeded("part", "consume", "--work-order", "WO-01", "--part", "PART-FUSE", "--quantity", "2")
    status, payload, _ = seeded("part", "report", "--work-order", "WO-01")
    assert payload["consumption"][0]["quantity"] == 6  # type: ignore[index]
    status, payload, _ = seeded(
        "part", "consume", "--work-order", "WO-01", "--part", "PART-FUSE", "--quantity", "0"
    )
    assert status == 2
    seeded("work", "status", "WO-01", "in_progress")
    seeded("work", "status", "WO-01", "completed", "--note", "done")
    status, payload, _ = seeded(
        "part", "consume", "--work-order", "WO-01", "--part", "PART-FUSE", "--quantity", "1"
    )
    assert payload["error"] == "work_closed"  # type: ignore[index]
    status, payload, _ = seeded("part", "list")
    assert payload["count"] == 1  # type: ignore[index]
