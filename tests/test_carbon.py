"""Carbon registry: projects, batches, movements, emissions, reports."""

from __future__ import annotations

from tests.conftest import Runner, err, err_status, ok


def add_project(run: Runner, code: str = "CP-01", **over: str) -> dict:  # type: ignore[type-arg]
    fields = {
        "--site": "SITE-01",
        "--standard": "vcs",
        "--project-type": "renewable_energy",
        "--vintage-start": "2024",
        "--vintage-end": "2026",
        "--expected-annual-tco2e": "1000",
        "--validator": "VerifierCo",
    }
    fields.update(over)
    argv = ["carbon", "project-add", code]
    for flag, value in fields.items():
        if value:
            argv += [flag, value]
    status, payload, _ = run(*argv)
    assert status == 0, payload
    return payload["carbon_project"]  # type: ignore[index,return-value]


def verify_project(run: Runner, code: str = "CP-01") -> None:
    ok(run, f"carbon project-status {code} validated")
    ok(run, f"carbon project-status {code} verified")


def issue_batch(run: Runner, code: str = "CB-01", **over: str) -> dict:  # type: ignore[type-arg]
    fields = {
        "--project": "CP-01",
        "--vintage-year": "2025",
        "--quantity-tco2e": "500",
        "--serial-start": "1001",
        "--serial-end": "1500",
        "--issued-on": "2026-02-01",
    }
    fields.update(over)
    argv = ["credit", "issue", code]
    for flag, value in fields.items():
        if value:
            argv += [flag, value]
    status, payload, _ = run(*argv)
    assert status == 0, payload
    return payload["credit_batch"]  # type: ignore[index,return-value]


def live_batch(run: Runner, code: str = "CB-01", **over: str) -> dict:  # type: ignore[type-arg]
    batch = issue_batch(run, code, **over)
    ok(run, f"credit activate {code}")
    return batch


def seeded_project(run: Runner) -> None:
    add_project(run)
    verify_project(run)


# -- projects ---------------------------------------------------------


def test_project_lifecycle_and_totals(seeded: Runner) -> None:
    project = add_project(seeded)
    assert project["status"] == "registered"
    assert project["site"] == "SITE-01" and project["standard"] == "vcs"
    assert project["batch_count"] == 0 and project["issued_tco2e"] == 0
    assert project["expected_total_tco2e"] == 3000
    # Cannot skip validation.
    assert err(seeded, "carbon project-status CP-01 verified") == "bad_transition"
    assert err(seeded, "carbon project-status CP-01 registered") == "already_in_status"
    verify_project(seeded)
    shown = ok(seeded, "carbon project-show CP-01")["carbon_project"]
    assert shown["status"] == "verified" and shown["validator"] == "VerifierCo"
    # Suspend and reinstate through validation again.
    ok(seeded, "carbon project-status CP-01 suspended")
    assert err(seeded, "carbon project-status CP-01 verified") == "bad_transition"
    ok(seeded, "carbon project-status CP-01 validated")
    ok(seeded, "carbon project-status CP-01 verified")
    listed = ok(seeded, "carbon project-list --site SITE-01 --status verified")
    assert listed["count"] == 1
    assert ok(seeded, "carbon project-list --standard gold_standard")["count"] == 0
    assert err_status(seeded, "carbon project-show CP-99")[0] == 1


def test_project_validation_rules(seeded: Runner) -> None:
    base = (
        "carbon project-add {code} --site SITE-01 --standard vcs"
        " --project-type avoidance --vintage-start {start} --vintage-end {end}"
        " --expected-annual-tco2e {expected}"
    )
    assert err(seeded, base.format(code="CP-02", start=2027, end=2026, expected=10)) == (
        "bad_vintage_range"
    )
    assert err(seeded, base.format(code="CP-02", start=1800, end=2026, expected=10)) == (
        "bad_vintage"
    )
    assert err(seeded, base.format(code="CP-02", start=2024, end=2026, expected=0)) == (
        "non_positive_value"
    )
    assert err(
        seeded,
        "carbon project-add CP-02 --site SITE-99 --standard vcs"
        " --project-type avoidance --vintage-start 2024 --vintage-end 2026"
        " --expected-annual-tco2e 10",
    )
    add_project(seeded)
    assert (
        err(
            seeded,
            "carbon project-add CP-01 --site SITE-01 --standard other"
            " --project-type removal --vintage-start 2024 --vintage-end 2026"
            " --expected-annual-tco2e 10",
        )
        == "duplicate_code"
    )


def test_project_without_validator_cannot_validate(seeded: Runner) -> None:
    add_project(seeded, **{"--validator": ""})
    assert err(seeded, "carbon project-status CP-01 validated") == "validator_required"
    # Closing a registered project with no batches is fine.
    ok(seeded, "carbon project-status CP-01 closed")
    assert err(seeded, "carbon project-status CP-01 validated") == "bad_transition"


def test_project_close_blocked_by_live_batches(seeded: Runner) -> None:
    seeded_project(seeded)
    live_batch(seeded)
    assert err(seeded, "carbon project-status CP-01 closed") == "project_has_live_batches"
    ok(
        seeded,
        "retire add RT-01 --batch CB-01 --quantity-tco2e 500 --beneficiary Buyer"
        " --purpose offset --retired-on 2026-03-01",
    )
    closed = ok(seeded, "carbon project-status CP-01 closed")["carbon_project"]
    assert closed["status"] == "closed" and closed["retired_tco2e"] == 500


# -- batches ----------------------------------------------------------


def test_batch_issue_activate_and_serial_lookup(seeded: Runner) -> None:
    seeded_project(seeded)
    batch = issue_batch(seeded)
    assert batch["status"] == "issued" and batch["available_tco2e"] == 500
    assert batch["project"] == "CP-01" and batch["site"] == "SITE-01"
    # Movements refuse an unactivated batch.
    assert (
        err(
            seeded,
            "retire add RT-01 --batch CB-01 --quantity-tco2e 1 --beneficiary B"
            " --purpose offset --retired-on 2026-03-01",
        )
        == "batch_not_movable"
    )
    ok(seeded, "credit activate CB-01")
    assert err(seeded, "credit activate CB-01") == "already_in_status"
    found = ok(seeded, "credit serial 1001")["serial"]
    assert found["code"] == "CB-01" and found["offset_in_batch"] == 0
    assert ok(seeded, "credit serial 1500")["serial"]["offset_in_batch"] == 499
    assert err(seeded, "credit serial 1501") == "serial_not_found"
    assert err(seeded, "credit serial 0") == "non_positive_value"
    listed = ok(seeded, "credit list --project CP-01 --vintage-year 2025")
    assert listed["count"] == 1
    assert ok(seeded, "credit list --status retired")["count"] == 0


def test_batch_serial_range_and_overlap_rules(seeded: Runner) -> None:
    seeded_project(seeded)
    issue = (
        "credit issue {code} --project CP-01 --vintage-year {vintage}"
        " --quantity-tco2e {qty} --serial-start {start} --serial-end {end}"
        " --issued-on {on}"
    )
    # Range length must equal quantity.
    assert (
        err(
            seeded,
            issue.format(
                code="CB-01", vintage=2025, qty=500, start=1001, end=1499, on="2026-02-01"
            ),
        )
        == "serial_range_mismatch"
    )
    assert (
        err(
            seeded,
            issue.format(code="CB-01", vintage=2025, qty=1, start=100, end=99, on="2026-02-01"),
        )
        == "bad_serial_range"
    )
    # Vintage outside the project range, and issuance before vintage.
    assert (
        err(
            seeded,
            issue.format(code="CB-01", vintage=2027, qty=10, start=1, end=10, on="2027-02-01"),
        )
        == "vintage_out_of_range"
    )
    assert (
        err(
            seeded,
            issue.format(code="CB-01", vintage=2025, qty=10, start=1, end=10, on="2024-12-31"),
        )
        == "issued_before_vintage"
    )
    issue_batch(seeded)  # serials 1001..1500
    # Overlap at either edge and fully inside are all refused.
    for start, end in ((1500, 1599), (901, 1001), (1100, 1199), (1, 2000)):
        qty = end - start + 1
        assert (
            err(
                seeded,
                issue.format(
                    code="CB-02", vintage=2025, qty=qty, start=start, end=end, on="2026-02-02"
                ),
            )
            == "serial_overlap"
        ), (start, end)
    # Adjacent serials are fine.
    issue_batch(
        seeded,
        "CB-02",
        **{"--quantity-tco2e": "100", "--serial-start": "1501", "--serial-end": "1600"},
    )
    assert ok(seeded, "credit list --project CP-01")["count"] == 2


def test_batch_requires_verified_project(seeded: Runner) -> None:
    add_project(seeded)
    assert (
        err(
            seeded,
            "credit issue CB-01 --project CP-01 --vintage-year 2025"
            " --quantity-tco2e 10 --serial-start 1 --serial-end 10 --issued-on 2026-02-01",
        )
        == "project_not_verified"
    )
    ok(seeded, "carbon project-status CP-01 validated")
    assert (
        err(
            seeded,
            "credit issue CB-01 --project CP-01 --vintage-year 2025"
            " --quantity-tco2e 10 --serial-start 1 --serial-end 10 --issued-on 2026-02-01",
        )
        == "project_not_verified"
    )
    assert err_status(seeded, "credit show CB-99")[0] == 1
