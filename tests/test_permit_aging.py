"""Safety-permit aging report: status ages, overdue locks, stale requests.

Everything is seeded through the CLI entry point (site/asset/work/
permit lifecycle). The one exception is the stamps: the lifecycle
commands stamp ``now`` and refuse an expiry in the past, so aged
permits are moved into place with a direct database update of the
timestamp columns, exactly the import/restore/direct-edit route an
aging audit exists to catch. Statuses themselves always arrive via
the real transitions.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from solvara.cli_mutating import MUTATING
from tests.conftest import Runner

AS_OF = "2026-03-28"  # evaluated at 2026-03-29T00:00:00Z, end of day


def aging(run: Runner, as_of: str = AS_OF, *extra: str) -> tuple[int, dict, str]:  # type: ignore[type-arg]
    status, payload, text = run("permit", "aging", "--as-of", as_of, *extra)
    report = (
        payload["permit_aging"] if isinstance(payload, dict) and "permit_aging" in payload else {}
    )
    return status, report, text


def item(report: dict, code: str) -> dict:  # type: ignore[type-arg]
    return next(entry for entry in report["permits"] if entry["code"] == code)


def ensure_asset(run: Runner, code: str, site: str = "SITE-01") -> None:
    if code in ("PV-01", "BAT-01"):
        return
    status, _, _ = run(
        "asset",
        "add",
        code,
        "--site",
        site,
        "--kind",
        "solar_array",
        "--name",
        code,
        "--rated-kw",
        "100",
    )
    assert status in (0, 1)  # 1 when an earlier permit already added it


def add_site(run: Runner, code: str) -> None:
    status, payload, _ = run(
        "site", "add", code, "--name", code, "--kind", "hybrid", "--grid-limit-kw", "500"
    )
    assert status == 0, payload


def backdate(
    db_path: Path,
    code: str,
    *,
    created_at: str,
    issued_at: str | None,
    expires_at: str | None,
    released_at: str | None,
    updated_at: str | None,
) -> None:
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            "UPDATE permits SET created_at = ?, issued_at = ?, expires_at = ?,"
            " released_at = ?, updated_at = ? WHERE code = ?",
            (created_at, issued_at, expires_at, released_at, updated_at, code),
        )


def permit(
    run: Runner,
    db_path: Path,
    code: str,
    status: str = "requested",
    *,
    asset: str = "PV-01",
    site: str = "SITE-01",
    created: str = "2026-03-01T00:00:00Z",
    issued: str | None = "2026-03-02T00:00:00Z",
    expires: str | None = "2026-04-01T00:00:00Z",
    released: str | None = "2026-03-10T00:00:00Z",
    updated: str | None = None,
) -> None:
    """Drive one permit through the lifecycle, then age its stamps."""
    ensure_asset(run, asset, site)
    work = f"WO-{code}"
    assert run("work", "add", work, "--asset", asset, "--title", "Job")[0] == 0
    assert run("permit", "request", code, "--work-order", work)[0] == 0
    if status == "cancelled":
        assert run("permit", "cancel", code)[0] == 0
        issued = expires = released = None
        updated = updated or "2026-03-05T00:00:00Z"
    elif status != "requested":
        # Issue refuses a past expiry, so issue far-future, backdate after.
        assert (
            run(
                "permit",
                "issue",
                code,
                "--lock-holder",
                "tech.a",
                "--expires-at",
                "2027-06-01T00:00:00Z",
                actor="safety.lead",
            )[0]
            == 0
        )
        if status in ("active", "released"):
            assert run("permit", "activate", code, actor="tech.a")[0] == 0
        if status == "released":
            assert run("permit", "release", code, actor="tech.a")[0] == 0
        if status == "issued":
            released = None
            updated = updated or issued
        elif status == "active":
            released = None
            updated = updated or "2026-03-03T00:00:00Z"
        else:
            updated = updated or released
    else:
        issued = expires = released = None
        updated = updated or created
    backdate(
        db_path,
        code,
        created_at=created,
        issued_at=issued,
        expires_at=expires,
        released_at=released,
        updated_at=updated,
    )


def test_empty_fleet_is_compliant(run: Runner) -> None:
    status, report, _ = aging(run)
    assert status == 0
    assert report["as_of"] == AS_OF
    assert report["as_of_end_exclusive"] == "2026-03-29T00:00:00Z"
    assert report["site"] is None
    assert report["stale_days"] == 7
    assert report["permits"] == []
    assert report["overdue_active"] == []
    assert report["issued_expired"] == []
    assert report["sites"] == []
    assert report["compliant"] is True
    assert report["rules"]["planned_end"] == "expires_at"
    assert report["rules"]["open_statuses"] == ["requested", "issued", "active"]
    for summary in report["by_status"].values():
        assert summary == {
            "count": 0,
            "buckets": {"0_1": 0, "2_7": 0, "8_30": 0, "over_30": 0},
            "mean_age_days": None,
            "max_age_days": None,
            "oldest": None,
        }
    assert report["requested_aging"]["count"] == 0
    assert report["requested_aging"]["stale_count"] == 0
    rollup = report["rollup"]
    assert rollup["total"] == 0
    assert rollup["open"] == 0
    assert rollup["terminal"] == 0
    assert rollup["by_status"] == {
        "requested": 0,
        "issued": 0,
        "active": 0,
        "released": 0,
        "cancelled": 0,
    }
    assert rollup["overdue_active"] == 0
    assert rollup["sites"] == 0
    assert rollup["compliant"] is True


def test_seeded_site_without_permits_still_rolls_up(seeded: Runner) -> None:
    status, report, _ = aging(seeded)
    assert status == 0
    assert report["sites"] == [
        {
            "site": "SITE-01",
            "total": 0,
            "open": 0,
            "by_status": {
                "requested": 0,
                "issued": 0,
                "active": 0,
                "released": 0,
                "cancelled": 0,
            },
            "overdue_active": 0,
            "stale_requested": 0,
            "issued_expired": 0,
            "oldest_open_age_days": None,
            "compliant": True,
        }
    ]
    assert report["rollup"]["sites"] == 1


def test_all_statuses_aged_from_their_own_stamp(seeded: Runner, db_path: Path) -> None:
    permit(seeded, db_path, "PER-REQ", "requested", created="2026-03-27T12:00:00Z")
    permit(
        seeded,
        db_path,
        "PER-ISS",
        "issued",
        asset="BAT-01",
        created="2026-03-01T00:00:00Z",
        issued="2026-03-25T00:00:00Z",
        expires="2026-04-05T00:00:00Z",
    )
    permit(
        seeded,
        db_path,
        "PER-ACT",
        "active",
        asset="PV-02",
        created="2026-03-01T00:00:00Z",
        issued="2026-03-02T00:00:00Z",
        expires="2026-04-10T00:00:00Z",
        updated="2026-03-20T00:00:00Z",
    )
    permit(
        seeded,
        db_path,
        "PER-REL",
        "released",
        asset="PV-03",
        released="2026-03-15T00:00:00Z",
        expires="2026-03-16T00:00:00Z",
    )
    permit(seeded, db_path, "PER-CAN", "cancelled", asset="PV-04", updated="2026-02-26T00:00:00Z")

    status, report, _ = aging(seeded)
    assert status == 0  # nothing overdue; the fresh request is not stale
    assert report["compliant"] is True
    assert report["rollup"]["total"] == 5
    assert report["rollup"]["open"] == 3
    assert report["rollup"]["terminal"] == 2
    assert report["rollup"]["by_status"] == {
        "requested": 1,
        "issued": 1,
        "active": 1,
        "released": 1,
        "cancelled": 1,
    }

    requested = item(report, "PER-REQ")
    assert requested["age_basis"] == "created_at"
    assert requested["age_hours"] == 36.0
    assert requested["age_days"] == 1
    assert requested["age_bucket"] == "0_1"
    assert requested["stale"] is False
    assert requested["days_to_expiry"] is None
    assert requested["flags"] == []

    issued = item(report, "PER-ISS")
    assert issued["age_basis"] == "issued_at"  # not the older created_at
    assert issued["age_days"] == 4
    assert issued["age_bucket"] == "2_7"
    assert issued["days_to_expiry"] == 7
    assert issued["lock_holder"] == "tech.a"
    assert issued["issued_by"] == "safety.lead"

    active = item(report, "PER-ACT")
    assert active["age_basis"] == "updated_at"  # the activation stamp
    assert active["status_since"] == "2026-03-20T00:00:00Z"
    assert active["age_days"] == 9
    assert active["age_bucket"] == "8_30"
    assert active["overdue"] is False
    assert active["days_to_expiry"] == 12

    released = item(report, "PER-REL")
    assert released["age_basis"] == "released_at"
    assert released["age_days"] == 14
    # Released before its planned end: terminal, never overdue.
    assert released["overdue"] is False
    assert released["flags"] == []

    cancelled = item(report, "PER-CAN")
    assert cancelled["age_basis"] == "updated_at"
    assert cancelled["age_days"] == 31
    assert cancelled["age_bucket"] == "over_30"

    assert report["by_status"]["active"]["oldest"] == {"code": "PER-ACT", "age_days": 9}
    assert report["by_status"]["cancelled"]["max_age_days"] == 31
    assert report["rollup"]["buckets"] == {"0_1": 1, "2_7": 1, "8_30": 2, "over_30": 1}
    site = report["sites"][0]
    assert site["total"] == 5
    assert site["open"] == 3
    assert site["oldest_open_age_days"] == 9
    assert site["compliant"] is True


def test_overdue_active_fails_and_lists_worst_first(seeded: Runner, db_path: Path) -> None:
    permit(
        seeded,
        db_path,
        "PER-LATE-1",
        "active",
        asset="PV-02",
        expires="2026-03-27T00:00:00Z",
        updated="2026-03-25T00:00:00Z",
    )
    permit(
        seeded,
        db_path,
        "PER-LATE-2",
        "active",
        asset="PV-03",
        expires="2026-03-20T12:00:00Z",
        updated="2026-03-18T00:00:00Z",
    )
    permit(
        seeded,
        db_path,
        "PER-OK",
        "active",
        asset="PV-04",
        expires="2026-04-01T00:00:00Z",
        updated="2026-03-26T00:00:00Z",
    )

    status, report, _ = aging(seeded)
    assert status == 1
    assert report["compliant"] is False
    assert report["rollup"]["overdue_active"] == 2
    assert report["rollup"]["sites_with_overdue"] == 1
    assert [row["code"] for row in report["overdue_active"]] == ["PER-LATE-2", "PER-LATE-1"]
    worst = report["overdue_active"][0]
    assert worst["site"] == "SITE-01"
    assert worst["asset"] == "PV-03"
    assert worst["work_order"] == "WO-PER-LATE-2"
    assert worst["lock_holder"] == "tech.a"
    assert worst["expires_at"] == "2026-03-20T12:00:00Z"
    assert worst["overdue_days"] == 8
    assert worst["overdue_hours"] == 204.0
    late = item(report, "PER-LATE-1")
    assert late["overdue"] is True
    assert late["overdue_days"] == 2
    assert late["days_to_expiry"] == -2
    assert late["flags"] == ["overdue_release"]
    assert item(report, "PER-OK")["flags"] == []
    assert report["sites"][0]["overdue_active"] == 2
    assert report["sites"][0]["compliant"] is False


@pytest.mark.parametrize(
    ("expires", "overdue", "overdue_days", "days_to_expiry"),
    [
        ("2026-03-20T00:00:00Z", True, 9, -9),
        ("2026-03-28T00:00:00Z", True, 1, -1),  # expires during the as-of day
        ("2026-03-28T23:59:59Z", True, 0, 0),  # one second past at day end
        ("2026-03-29T00:00:00Z", False, 0, 0),  # exactly the half-open bound
        ("2026-03-29T00:00:01Z", False, 0, 0),
        ("2026-03-30T00:00:00Z", False, 0, 1),
        ("2026-04-28T00:00:00Z", False, 0, 30),
    ],
)
def test_active_expiry_boundary_matrix(
    seeded: Runner,
    db_path: Path,
    expires: str,
    overdue: bool,
    overdue_days: int,
    days_to_expiry: int,
) -> None:
    permit(seeded, db_path, "PER-01", "active", expires=expires, updated="2026-03-10T00:00:00Z")
    status, report, _ = aging(seeded)
    assert status == (1 if overdue else 0)
    found = item(report, "PER-01")
    assert found["overdue"] is overdue
    assert found["overdue_days"] == overdue_days
    assert found["days_to_expiry"] == days_to_expiry
    assert report["compliant"] is (not overdue)


def test_issued_expired_before_activation_warns_only(seeded: Runner, db_path: Path) -> None:
    permit(
        seeded,
        db_path,
        "PER-STALE-ISS",
        "issued",
        asset="PV-02",
        issued="2026-03-10T00:00:00Z",
        expires="2026-03-15T00:00:00Z",
    )
    permit(
        seeded,
        db_path,
        "PER-LIVE-ISS",
        "issued",
        asset="PV-03",
        issued="2026-03-27T00:00:00Z",
        expires="2026-04-03T00:00:00Z",
    )
    status, report, _ = aging(seeded)
    assert status == 0  # no lock is on; this warns, it does not fail
    assert report["compliant"] is True
    assert report["rollup"]["issued_expired"] == 1
    assert report["issued_expired"] == [
        {
            "code": "PER-STALE-ISS",
            "site": "SITE-01",
            "asset": "PV-02",
            "issued_at": "2026-03-10T00:00:00Z",
            "expires_at": "2026-03-15T00:00:00Z",
            "days_to_expiry": -14,
        }
    ]
    assert item(report, "PER-STALE-ISS")["flags"] == ["expired_before_activation"]
    assert item(report, "PER-LIVE-ISS")["flags"] == []
    assert report["sites"][0]["issued_expired"] == 1


@pytest.mark.parametrize(
    ("created", "age_days", "bucket", "stale"),
    [
        ("2026-03-28T12:00:00Z", 0, "0_1", False),
        ("2026-03-27T00:00:00Z", 2, "2_7", False),
        ("2026-03-22T00:00:00Z", 7, "2_7", False),  # exactly at the threshold
        ("2026-03-21T23:59:59Z", 7, "2_7", True),  # one second past it
        ("2026-03-21T00:00:00Z", 8, "8_30", True),
        ("2026-02-27T00:00:00Z", 30, "8_30", True),
        ("2026-02-26T00:00:00Z", 31, "over_30", True),
    ],
)
def test_requested_aging_boundaries(
    seeded: Runner, db_path: Path, created: str, age_days: int, bucket: str, stale: bool
) -> None:
    permit(seeded, db_path, "PER-REQ", "requested", created=created)
    status, report, _ = aging(seeded)
    assert status == 0  # stale requests never fail the report
    found = item(report, "PER-REQ")
    assert found["age_days"] == age_days
    assert found["age_bucket"] == bucket
    assert found["stale"] is stale
    assert found["flags"] == (["stale_request"] if stale else [])
    assert report["requested_aging"]["stale_count"] == (1 if stale else 0)


def test_requested_aging_section_oldest_first(seeded: Runner, db_path: Path) -> None:
    permit(seeded, db_path, "PER-NEW", "requested", asset="PV-02", created="2026-03-27T00:00:00Z")
    permit(seeded, db_path, "PER-OLD", "requested", asset="PV-03", created="2026-03-01T00:00:00Z")
    permit(seeded, db_path, "PER-MID", "requested", asset="PV-04", created="2026-03-20T00:00:00Z")
    status, report, _ = aging(seeded)
    assert status == 0
    section = report["requested_aging"]
    assert section["count"] == 3
    assert section["stale_days"] == 7
    assert section["stale_count"] == 2
    assert [row["code"] for row in section["permits"]] == ["PER-OLD", "PER-MID", "PER-NEW"]
    assert [row["age_days"] for row in section["permits"]] == [28, 9, 2]
    assert [row["stale"] for row in section["permits"]] == [True, True, False]
    assert section["permits"][0]["requested_by"] == "ops.lead"
    assert section["oldest"] == {"code": "PER-OLD", "age_days": 28}
    assert section["mean_age_days"] == 13.0
    assert section["buckets"] == {"0_1": 0, "2_7": 1, "8_30": 2, "over_30": 0}
    assert report["rollup"]["stale_requested"] == 2


@pytest.mark.parametrize(
    ("stale_days", "expected_stale"),
    [("0", 1), ("1", 1), ("8", 1), ("9", 0), ("30", 0)],
)
def test_stale_threshold_is_configurable(
    seeded: Runner, db_path: Path, stale_days: str, expected_stale: int
) -> None:
    permit(seeded, db_path, "PER-REQ", "requested", created="2026-03-20T00:00:00Z")
    status, report, _ = aging(seeded, AS_OF, "--stale-days", stale_days)
    assert status == 0
    assert report["stale_days"] == int(stale_days)
    assert report["rollup"]["stale_requested"] == expected_stale


def test_site_filter_scopes_permits_and_rollup(seeded: Runner, db_path: Path) -> None:
    add_site(seeded, "SITE-02")
    permit(
        seeded,
        db_path,
        "PER-A",
        "active",
        asset="PV-02",
        expires="2026-03-20T00:00:00Z",
        updated="2026-03-18T00:00:00Z",
    )
    permit(
        seeded,
        db_path,
        "PER-B",
        "requested",
        asset="PV-09",
        site="SITE-02",
        created="2026-03-27T00:00:00Z",
    )
    add_site(seeded, "SITE-03")  # holds nothing, still rolls up unscoped

    status, report, _ = aging(seeded)
    assert status == 1
    assert [row["site"] for row in report["sites"]] == ["SITE-01", "SITE-02", "SITE-03"]
    assert report["rollup"]["sites"] == 3
    assert report["rollup"]["sites_with_overdue"] == 1
    by_site = {row["site"]: row for row in report["sites"]}
    assert by_site["SITE-01"]["overdue_active"] == 1
    assert by_site["SITE-01"]["compliant"] is False
    assert by_site["SITE-02"]["total"] == 1
    assert by_site["SITE-02"]["oldest_open_age_days"] == 2
    assert by_site["SITE-03"]["total"] == 0
    assert by_site["SITE-03"]["compliant"] is True

    # Scoped to the clean site, the overdue lock elsewhere is out of scope.
    status, scoped, _ = aging(seeded, AS_OF, "--site", "SITE-02")
    assert status == 0
    assert scoped["site"] == "SITE-02"
    assert [entry["code"] for entry in scoped["permits"]] == ["PER-B"]
    assert [row["site"] for row in scoped["sites"]] == ["SITE-02"]
    assert scoped["rollup"]["total"] == 1
    assert scoped["compliant"] is True

    status, scoped, _ = aging(seeded, AS_OF, "--site", "SITE-01")
    assert status == 1
    assert scoped["rollup"]["overdue_active"] == 1


@pytest.mark.parametrize(
    ("extra", "error", "expected_status"),
    [
        (("--as-of", "2026-13-01"), "bad_date", 2),
        (("--as-of", "28-03-2026"), "bad_date", 2),
        (("--as-of", "not-a-date"), "bad_date", 2),
        (("--as-of", "2026-02-30"), "bad_date", 2),
        (("--as-of", AS_OF, "--stale-days", "-1"), "negative_value", 2),
        (("--as-of", AS_OF, "--site", "bad code!"), "bad_code", 2),
        (("--as-of", AS_OF, "--site", "SITE-99"), "site_not_found", 1),
    ],
)
def test_bad_inputs_are_validation_errors(
    seeded: Runner, extra: tuple[str, ...], error: str, expected_status: int
) -> None:
    status, payload, _ = seeded("permit", "aging", *extra)
    assert status == expected_status
    assert payload["error"] == error  # type: ignore[index]


def test_future_dated_permit_clamps_and_flags(seeded: Runner, db_path: Path) -> None:
    permit(seeded, db_path, "PER-FUTURE", "requested", created="2026-04-15T00:00:00Z")
    status, report, _ = aging(seeded)
    assert status == 0
    found = item(report, "PER-FUTURE")
    assert found["age_seconds"] == 0
    assert found["age_days"] == 0
    assert found["age_bucket"] == "0_1"
    assert found["stale"] is False
    assert found["flags"] == ["future_dated"]
    assert report["rollup"]["future_dated"] == 1


def test_active_without_expiry_is_flagged_not_overdue(seeded: Runner, db_path: Path) -> None:
    permit(
        seeded,
        db_path,
        "PER-NOEXP",
        "active",
        asset="PV-02",
        expires=None,
        updated="2026-03-01T00:00:00Z",
    )
    status, report, _ = aging(seeded)
    assert status == 0  # no planned end recorded: flag it, cannot fail on it
    found = item(report, "PER-NOEXP")
    assert found["overdue"] is False
    assert found["days_to_expiry"] is None
    assert found["flags"] == ["missing_expiry"]
    assert report["rollup"]["active_missing_expiry"] == 1
    assert report["overdue_active"] == []


def test_missing_issued_stamp_falls_back_to_updated(seeded: Runner, db_path: Path) -> None:
    permit(
        seeded,
        db_path,
        "PER-NOISS",
        "issued",
        asset="PV-02",
        issued=None,
        expires="2026-04-01T00:00:00Z",
        updated="2026-03-24T00:00:00Z",
    )
    status, report, _ = aging(seeded)
    assert status == 0
    found = item(report, "PER-NOISS")
    assert found["age_basis"] == "updated_at"
    assert found["age_days"] == 5
    assert found["flags"] == ["missing_issued_at"]


def test_terminal_permits_never_fail(seeded: Runner, db_path: Path) -> None:
    # Released long after its planned end, and a cancelled permit:
    # history worth seeing in the ages, not a live overdue lock.
    permit(
        seeded,
        db_path,
        "PER-REL-LATE",
        "released",
        asset="PV-02",
        expires="2026-03-05T00:00:00Z",
        released="2026-03-20T00:00:00Z",
    )
    permit(seeded, db_path, "PER-CAN", "cancelled", asset="PV-03", updated="2026-03-01T00:00:00Z")
    status, report, _ = aging(seeded)
    assert status == 0
    assert report["compliant"] is True
    assert item(report, "PER-REL-LATE")["flags"] == []
    assert item(report, "PER-REL-LATE")["age_days"] == 9
    assert report["by_status"]["released"]["count"] == 1
    assert report["by_status"]["cancelled"]["count"] == 1


def test_by_status_mean_max_and_oldest(seeded: Runner, db_path: Path) -> None:
    permit(
        seeded, db_path, "PER-R1", "requested", asset="PV-02", created="2026-03-26T00:00:00Z"
    )  # 3 days
    permit(
        seeded, db_path, "PER-R2", "requested", asset="PV-03", created="2026-03-20T00:00:00Z"
    )  # 9 days
    permit(
        seeded, db_path, "PER-R3", "requested", asset="PV-04", created="2026-03-08T00:00:00Z"
    )  # 21 days
    status, report, _ = aging(seeded)
    assert status == 0
    summary = report["by_status"]["requested"]
    assert summary["count"] == 3
    assert summary["mean_age_days"] == 11.0
    assert summary["max_age_days"] == 21
    assert summary["oldest"] == {"code": "PER-R3", "age_days": 21}
    assert summary["buckets"] == {"0_1": 0, "2_7": 1, "8_30": 2, "over_30": 0}
    # Permits sort by site, then lifecycle status, then oldest first.
    assert [entry["code"] for entry in report["permits"]] == ["PER-R3", "PER-R2", "PER-R1"]


def test_report_is_read_only_and_repeatable(seeded: Runner, db_path: Path) -> None:
    permit(
        seeded,
        db_path,
        "PER-ACT",
        "active",
        asset="PV-02",
        expires="2026-04-01T00:00:00Z",
        updated="2026-03-20T00:00:00Z",
    )
    permit(seeded, db_path, "PER-REQ", "requested", asset="PV-03", created="2026-03-01T00:00:00Z")
    first_status, first, _ = aging(seeded)
    second_status, second, _ = aging(seeded)
    assert first_status == second_status == 0
    assert first == second
    status, payload, _ = seeded("permit", "list")
    assert status == 0
    assert payload["count"] == 2  # type: ignore[index]
    assert {row["status"] for row in payload["permits"]} == {"active", "requested"}  # type: ignore[index]
    assert "permit aging" not in MUTATING


def test_text_rendering_names_the_chase_lists(seeded: Runner, db_path: Path) -> None:
    permit(
        seeded,
        db_path,
        "PER-LATE",
        "active",
        asset="PV-02",
        expires="2026-03-26T00:00:00Z",
        updated="2026-03-24T00:00:00Z",
    )
    permit(seeded, db_path, "PER-STALE", "requested", asset="PV-03", created="2026-03-01T00:00:00Z")
    permit(
        seeded,
        db_path,
        "PER-UNACT",
        "issued",
        asset="PV-04",
        issued="2026-03-10T00:00:00Z",
        expires="2026-03-15T00:00:00Z",
    )
    status, _, text = seeded("permit", "aging", "--as-of", AS_OF, as_json=False)
    assert status == 1
    assert "fleet permit aging as of 2026-03-28: 3 permits (3 open, 0 terminal)" in text
    assert "1 overdue active, 1 stale requested (>7d), 1 expired before activation" in text
    assert "SITE-01" in text
    assert "overdue PER-LATE on PV-02 at SITE-01 (holder tech.a)" in text
    assert "planned end 2026-03-26T00:00:00Z, 3d 72.0h past" in text
    assert "stale request PER-STALE on PV-03 at SITE-01 by ops.lead: 28d unissued" in text
    assert "expired unactivated PER-UNACT on PV-04 at SITE-01" in text


def test_as_of_calendar_edges_do_not_crash(seeded: Runner, db_path: Path) -> None:
    permit(seeded, db_path, "PER-REQ", "requested", created="2026-03-01T00:00:00Z")
    status, report, _ = aging(seeded, "9999-12-31")
    assert status == 0
    assert item(report, "PER-REQ")["age_days"] > 2_900_000
    assert item(report, "PER-REQ")["stale"] is True
    status, report, _ = aging(seeded, "0001-01-01")
    assert status == 0
    assert item(report, "PER-REQ")["flags"] == ["future_dated"]
    assert item(report, "PER-REQ")["age_days"] == 0


def test_leap_day_ages_exactly(seeded: Runner, db_path: Path) -> None:
    permit(seeded, db_path, "PER-LEAP", "requested", created="2024-02-28T00:00:00Z")
    status, report, _ = aging(seeded, "2024-03-01")
    assert status == 0
    # End of 2024-03-01 is three midnights after 2024-02-28T00:00 (leap year).
    assert item(report, "PER-LEAP")["age_days"] == 3
    assert item(report, "PER-LEAP")["age_hours"] == 72.0


@pytest.mark.parametrize(
    ("created", "age_days", "bucket"),
    [
        ("2026-03-28T00:00:00Z", 1, "0_1"),
        ("2026-03-27T00:00:01Z", 1, "0_1"),  # 1d 23:59:59 old, still whole-day 1
        ("2026-03-27T00:00:00Z", 2, "2_7"),
        ("2026-03-22T00:00:00Z", 7, "2_7"),
        ("2026-03-21T00:00:00Z", 8, "8_30"),
        ("2026-02-27T00:00:00Z", 30, "8_30"),
        ("2026-02-26T00:00:00Z", 31, "over_30"),
        ("2025-03-29T00:00:00Z", 365, "over_30"),
    ],
)
def test_age_bucket_matrix(
    seeded: Runner, db_path: Path, created: str, age_days: int, bucket: str
) -> None:
    permit(seeded, db_path, "PER-REQ", "requested", created=created)
    status, report, _ = aging(seeded)
    assert status == 0
    found = item(report, "PER-REQ")
    assert found["age_days"] == age_days
    assert found["age_bucket"] == bucket
    assert report["by_status"]["requested"]["buckets"][bucket] == 1
    assert report["rollup"]["buckets"][bucket] == 1


@pytest.mark.parametrize(
    ("status_name", "expires", "expected_status", "expected_flags"),
    [
        ("issued", "2026-03-01T00:00:00Z", 0, ["expired_before_activation"]),
        ("issued", "2026-04-01T00:00:00Z", 0, []),
        ("active", "2026-03-01T00:00:00Z", 1, ["overdue_release"]),
        ("active", "2026-04-01T00:00:00Z", 0, []),
        ("released", "2026-03-01T00:00:00Z", 0, []),
        ("released", "2026-04-01T00:00:00Z", 0, []),
    ],
)
def test_expiry_judged_only_for_live_statuses(
    seeded: Runner,
    db_path: Path,
    status_name: str,
    expires: str,
    expected_status: int,
    expected_flags: list[str],
) -> None:
    permit(
        seeded,
        db_path,
        "PER-01",
        status_name,
        asset="PV-02",
        issued="2026-02-20T00:00:00Z",
        expires=expires,
        released="2026-03-10T00:00:00Z",
        updated="2026-02-21T00:00:00Z",
    )
    status, report, _ = aging(seeded)
    assert status == expected_status
    assert item(report, "PER-01")["flags"] == expected_flags
    assert report["compliant"] is (expected_status == 0)


def test_fractional_hours_are_exact(seeded: Runner, db_path: Path) -> None:
    permit(
        seeded,
        db_path,
        "PER-ACT",
        "active",
        asset="PV-02",
        expires="2026-03-28T18:30:00Z",
        updated="2026-03-28T06:15:00Z",
    )
    permit(seeded, db_path, "PER-REQ", "requested", asset="PV-03", created="2026-03-28T23:00:00Z")
    status, report, _ = aging(seeded)
    assert status == 1
    active = item(report, "PER-ACT")
    assert active["age_hours"] == 17.75
    assert active["age_days"] == 0
    assert active["overdue_hours"] == 5.5
    assert active["overdue_days"] == 0
    assert active["overdue_seconds"] == 19800
    requested = item(report, "PER-REQ")
    assert requested["age_hours"] == 1.0
    assert requested["age_seconds"] == 3600


def test_mean_age_rounds_to_two_places(seeded: Runner, db_path: Path) -> None:
    permit(
        seeded, db_path, "PER-R1", "requested", asset="PV-02", created="2026-03-27T00:00:00Z"
    )  # 2 days
    permit(
        seeded, db_path, "PER-R2", "requested", asset="PV-03", created="2026-03-26T00:00:00Z"
    )  # 3 days
    permit(
        seeded, db_path, "PER-R3", "requested", asset="PV-04", created="2026-03-26T00:00:00Z"
    )  # 3 days
    status, report, _ = aging(seeded)
    assert status == 0
    assert report["by_status"]["requested"]["mean_age_days"] == 2.67
    assert report["requested_aging"]["mean_age_days"] == 2.67


def test_multi_site_rollup_counts_each_finding(seeded: Runner, db_path: Path) -> None:
    add_site(seeded, "SITE-02")
    # SITE-01: one overdue, one stale request.
    permit(
        seeded,
        db_path,
        "PER-A1",
        "active",
        asset="PV-02",
        expires="2026-03-25T00:00:00Z",
        updated="2026-03-23T00:00:00Z",
    )
    permit(seeded, db_path, "PER-A2", "requested", asset="PV-03", created="2026-03-01T00:00:00Z")
    # SITE-02: one expired-unactivated, one fresh request, one released.
    permit(
        seeded,
        db_path,
        "PER-B1",
        "issued",
        asset="PV-09",
        site="SITE-02",
        issued="2026-03-10T00:00:00Z",
        expires="2026-03-12T00:00:00Z",
    )
    permit(
        seeded,
        db_path,
        "PER-B2",
        "requested",
        asset="PV-10",
        site="SITE-02",
        created="2026-03-27T00:00:00Z",
    )
    permit(
        seeded,
        db_path,
        "PER-B3",
        "released",
        asset="PV-11",
        site="SITE-02",
        released="2026-03-20T00:00:00Z",
    )

    status, report, _ = aging(seeded)
    assert status == 1
    assert report["rollup"]["total"] == 5
    assert report["rollup"]["open"] == 4
    assert report["rollup"]["terminal"] == 1
    assert report["rollup"]["overdue_active"] == 1
    assert report["rollup"]["stale_requested"] == 1
    assert report["rollup"]["issued_expired"] == 1
    by_site = {row["site"]: row for row in report["sites"]}
    assert by_site["SITE-01"]["by_status"] == {
        "requested": 1,
        "issued": 0,
        "active": 1,
        "released": 0,
        "cancelled": 0,
    }
    assert by_site["SITE-01"]["oldest_open_age_days"] == 28
    assert by_site["SITE-02"]["by_status"] == {
        "requested": 1,
        "issued": 1,
        "active": 0,
        "released": 1,
        "cancelled": 0,
    }
    assert by_site["SITE-02"]["oldest_open_age_days"] == 19
    assert by_site["SITE-02"]["compliant"] is True
    # Fleet permits sort site-major, then lifecycle order.
    assert [entry["code"] for entry in report["permits"]] == [
        "PER-A2",
        "PER-A1",
        "PER-B2",
        "PER-B1",
        "PER-B3",
    ]


def test_same_asset_permits_coexist_across_statuses(seeded: Runner, db_path: Path) -> None:
    permit(seeded, db_path, "PER-OLD", "released", asset="PV-01", released="2026-03-05T00:00:00Z")
    permit(
        seeded,
        db_path,
        "PER-NOW",
        "active",
        asset="PV-01",
        expires="2026-04-02T00:00:00Z",
        updated="2026-03-27T00:00:00Z",
    )
    permit(seeded, db_path, "PER-NEXT", "requested", asset="PV-01", created="2026-03-28T00:00:00Z")
    status, report, _ = aging(seeded)
    assert status == 0
    assert report["rollup"]["total"] == 3
    assert {entry["asset"] for entry in report["permits"]} == {"PV-01"}
    assert item(report, "PER-NOW")["age_days"] == 2
    assert item(report, "PER-OLD")["age_days"] == 24


def test_report_shape_is_stable(seeded: Runner, db_path: Path) -> None:
    permit(seeded, db_path, "PER-01", "requested", created="2026-03-27T00:00:00Z")
    status, report, _ = aging(seeded)
    assert status == 0
    assert set(report) == {
        "as_of",
        "as_of_end_exclusive",
        "site",
        "stale_days",
        "rules",
        "permits",
        "by_status",
        "overdue_active",
        "requested_aging",
        "issued_expired",
        "sites",
        "rollup",
        "compliant",
    }
    assert set(item(report, "PER-01")) == {
        "code",
        "site",
        "asset",
        "work_order",
        "status",
        "requested_by",
        "issued_by",
        "lock_holder",
        "requested_at",
        "issued_at",
        "expires_at",
        "released_at",
        "status_since",
        "age_basis",
        "age_seconds",
        "age_hours",
        "age_days",
        "age_bucket",
        "days_to_expiry",
        "overdue",
        "overdue_seconds",
        "overdue_hours",
        "overdue_days",
        "stale",
        "flags",
    }
    assert set(report["rollup"]) == {
        "total",
        "open",
        "terminal",
        "by_status",
        "buckets",
        "overdue_active",
        "stale_requested",
        "issued_expired",
        "active_missing_expiry",
        "future_dated",
        "sites",
        "sites_with_overdue",
        "compliant",
    }


def test_scoped_text_rendering_names_the_site(seeded: Runner, db_path: Path) -> None:
    permit(seeded, db_path, "PER-REQ", "requested", created="2026-03-27T00:00:00Z")
    status, _, text = seeded(
        "permit", "aging", "--as-of", AS_OF, "--site", "SITE-01", as_json=False
    )
    assert status == 0
    assert "SITE-01 permit aging as of 2026-03-28: 1 permits (1 open, 0 terminal)" in text
    assert "0 overdue active, 0 stale requested (>7d), 0 expired before activation" in text


@pytest.mark.parametrize("as_of", ["2026-03-25", "2026-03-26", "2026-03-27", "2026-03-28"])
def test_overdue_arrives_the_day_after_planned_end(
    seeded: Runner, db_path: Path, as_of: str
) -> None:
    # Planned end 2026-03-27T00:00: clean through the 26th, overdue
    # from the 27th (it expires during that day) onwards.
    permit(
        seeded,
        db_path,
        "PER-ACT",
        "active",
        asset="PV-02",
        expires="2026-03-27T00:00:00Z",
        updated="2026-03-24T00:00:00Z",
    )
    status, report, _ = aging(seeded, as_of)
    expected = as_of >= "2026-03-27"
    assert status == (1 if expected else 0)
    assert item(report, "PER-ACT")["overdue"] is expected


def test_stale_requests_count_per_site(seeded: Runner, db_path: Path) -> None:
    add_site(seeded, "SITE-02")
    permit(seeded, db_path, "PER-S1", "requested", asset="PV-02", created="2026-03-01T00:00:00Z")
    permit(seeded, db_path, "PER-S2", "requested", asset="PV-03", created="2026-03-10T00:00:00Z")
    permit(
        seeded,
        db_path,
        "PER-S3",
        "requested",
        asset="PV-09",
        site="SITE-02",
        created="2026-03-27T00:00:00Z",
    )
    status, report, _ = aging(seeded)
    assert status == 0
    assert report["rollup"]["stale_requested"] == 2
    by_site = {row["site"]: row for row in report["sites"]}
    assert by_site["SITE-01"]["stale_requested"] == 2
    assert by_site["SITE-02"]["stale_requested"] == 0
    # A wider threshold clears both without touching the ages.
    status, widened, _ = aging(seeded, AS_OF, "--stale-days", "30")
    assert status == 0
    assert widened["rollup"]["stale_requested"] == 0
    assert item(widened, "PER-S1")["age_days"] == 28
    assert item(widened, "PER-S1")["flags"] == []
