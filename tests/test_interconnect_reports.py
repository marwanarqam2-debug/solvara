"""Interconnection queue report depth: clusters, boundaries, filters.

``interconnect_reports`` derives queue position and export-ahead per
cluster in one pass. Positions restart per cluster, export-ahead is
only the export queued in front within that cluster, an item due on
the as-of day is not yet overdue, and site/cluster filters scope both
the queued rows and the withdrawn-deposits-held concern.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from solvara import interconnect_reports
from solvara.errors import NotFoundError, ValidationError
from solvara.store import Store
from tests.conftest import (
    Runner,
    ix_add_deposit,
    ix_add_request,
    ix_add_study,
    ix_queued_request,
    ix_site,
    ok,
)


def _queued(run: Runner, code: str, site: str, cluster: str, submitted: str, export: str) -> None:
    ok(run, f"site add {site} --name Field{site[-2:]} --kind solar --grid-limit-kw 10000")
    ix_add_request(
        run,
        code,
        **{
            "--site": site,
            "--cluster": cluster,
            "--submitted-on": submitted,
            "--export-kw": export,
            "--capacity-kw": export,
            "--poi": f"Gate{code[-2:]}",
        },
    )
    ix_add_deposit(run, f"DEP-{code[-2:]}", **{"--request": code})
    ok(run, f"ixdeposit status DEP-{code[-2:]} paid --on 2026-01-15")
    ok(run, f"ixrequest status {code} submitted")


def test_empty_queue_report(run: Runner, db_path: Path) -> None:
    ok(run, "init")
    with Store(db_path) as store:
        report = interconnect_reports.queue_report(store, as_of="2026-03-01")
    assert report["request_count"] == 0
    assert report["cluster_count"] == 0
    assert report["queued_export_w"] == 0
    assert report["overdue_deposit_count"] == 0
    assert report["overdue_milestone_count"] == 0
    assert report["stale_study_count"] == 0
    assert report["withdrawn_holding_deposits"] == 0
    assert report["withdrawn_held_cents"] == 0
    assert report["has_queue_concern"] is False
    assert report["requests"] == []


def test_positions_and_export_ahead_restart_per_cluster(run: Runner, db_path: Path) -> None:
    ix_queued_request(run)  # IX-01, cluster C1, export 4500 kW, 2026-01-05
    _queued(run, "IX-02", "SOL-02", "C1", "2026-01-10", "2000")
    _queued(run, "IX-03", "SOL-03", "C2", "2026-01-01", "3000")
    with Store(db_path) as store:
        report = interconnect_reports.queue_report(store, as_of="2026-02-01")
    assert report["request_count"] == 3
    assert report["cluster_count"] == 2
    assert report["queued_export_w"] == 9_500_000
    rows = {row["request"]: row for row in report["requests"]}
    assert rows["IX-01"]["queue_position"] == 1
    assert rows["IX-01"]["export_ahead_w"] == 0
    assert rows["IX-02"]["queue_position"] == 2
    assert rows["IX-02"]["export_ahead_w"] == 4_500_000
    # Earliest submission overall, but alone in C2: position 1, none ahead.
    assert rows["IX-03"]["queue_position"] == 1
    assert rows["IX-03"]["export_ahead_w"] == 0
    assert rows["IX-03"]["deposits_paid_cents"] == 1_000_000
    assert report["has_queue_concern"] is False


def test_due_today_is_not_overdue_and_stale_study_counts(run: Runner, db_path: Path) -> None:
    ix_queued_request(run)
    ix_add_deposit(
        run, "DEP-09", **{"--kind": "study", "--amount-usd": "5000", "--due-on": "2026-03-01"}
    )
    ok(run, "ixmilestone add MS-01 --request IX-01 --kind permits --due-on 2026-03-01")
    ix_add_study(run, "ST-01", **{"--due-on": "2026-02-15"})
    ok(run, "ixstudy status ST-01 in_progress")
    with Store(db_path) as store:
        on_day = interconnect_reports.queue_report(store, as_of="2026-03-01")
        day_after = interconnect_reports.queue_report(store, as_of="2026-03-02")
    row = on_day["requests"][0]
    assert row["overdue_deposits"] == 0  # due today, not overdue
    assert row["overdue_milestones"] == 0
    assert row["stale_studies"] == 1  # study due 2026-02-15, still running
    assert on_day["stale_study_count"] == 1
    assert on_day["has_queue_concern"] is True
    later = day_after["requests"][0]
    assert later["overdue_deposits"] == 1
    assert later["overdue_milestones"] == 1
    assert day_after["overdue_deposit_count"] == 1
    assert day_after["overdue_milestone_count"] == 1


def test_site_and_cluster_filters_scope_rows(run: Runner, db_path: Path) -> None:
    ix_queued_request(run)
    _queued(run, "IX-02", "SOL-02", "C2", "2026-01-10", "2000")
    with Store(db_path) as store:
        by_site = interconnect_reports.queue_report(store, site_code="SOL-02", as_of="2026-02-01")
        by_cluster = interconnect_reports.queue_report(store, cluster="C1", as_of="2026-02-01")
        no_cluster = interconnect_reports.queue_report(store, cluster="C9", as_of="2026-02-01")
    assert [row["request"] for row in by_site["requests"]] == ["IX-02"]
    assert by_site["requests"][0]["queue_position"] == 1
    assert [row["request"] for row in by_cluster["requests"]] == ["IX-01"]
    assert by_cluster["cluster_count"] == 1
    assert no_cluster["request_count"] == 0
    assert no_cluster["has_queue_concern"] is False


def test_withdrawn_held_cents_and_filter_exclusion(run: Runner, db_path: Path) -> None:
    ix_queued_request(run)
    ok(
        run,
        "ixwithdrawal add WD-01 --request IX-01 --requested-on 2026-03-01"
        " --reason LandLost --refund-usd 8000",
    )
    ok(run, "ixwithdrawal status WD-01 approved --on 2026-03-05", actor="ops.two")
    with Store(db_path) as store:
        report = interconnect_reports.queue_report(store, as_of="2026-03-15")
        other = interconnect_reports.queue_report(store, cluster="C2", as_of="2026-03-15")
    assert report["request_count"] == 0  # withdrawn leaves the queue
    assert report["withdrawn_holding_deposits"] == 1
    assert report["withdrawn_held_cents"] == 1_000_000
    assert report["has_queue_concern"] is True
    assert other["withdrawn_holding_deposits"] == 0
    assert other["withdrawn_held_cents"] == 0
    assert other["has_queue_concern"] is False


def test_queue_report_error_paths(run: Runner, db_path: Path) -> None:
    ix_site(run)
    with Store(db_path) as store:
        with pytest.raises(NotFoundError):
            interconnect_reports.queue_report(store, site_code="SOL-99", as_of="2026-03-01")
        with pytest.raises(ValidationError):
            interconnect_reports.queue_report(store, as_of="2026-02-30")
        # An unmatched cluster name is an empty queue, not an error:
        # cluster is a free-form label, only the site filter resolves.
        odd = interconnect_reports.queue_report(store, cluster="nope", as_of="2026-03-01")
        assert odd["request_count"] == 0
