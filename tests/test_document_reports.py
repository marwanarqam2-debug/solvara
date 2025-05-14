"""Document report depth: review horizons and manual coverage scopes.

The CLI tests cover one overdue and one due-soon document; these
pin the boundary arithmetic directly against ``document_reports``:
due today is not overdue, the horizon day itself is due soon, the
day after is invisible, and only the approved revision of a family
can flag. Coverage is checked scope by scope, because an asset
manual, a site manual and a fleet manual are three different
promises and a manual for the wrong site covers nothing.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from solvara import document_reports
from solvara.errors import ValidationError
from solvara.store import Store
from tests.conftest import Runner, add_second_site, ok


def _doc(
    run: Runner,
    code: str,
    *,
    review: str,
    kind: str = "manual",
    extra: str = "",
    revision: int = 1,
    approve: bool = True,
) -> None:
    ok(
        run,
        f"document add {code} --revision {revision} --kind {kind}"
        f" --title {code}Title --review-due-on {review} {extra}".strip(),
    )
    if approve:
        ok(
            run,
            f"document approve {code} --revision {revision} --effective-on 2025-01-01",
            actor="doc.controller",
        )


def _review_seed(run: Runner) -> None:
    # As-of 2026-03-11, a 30-day horizon ends 2026-04-10.
    _doc(run, "DOC-C", review="2026-02-09")  # 30 days overdue
    _doc(run, "DOC-B", review="2026-03-01")  # 10 days, tie broken by code
    _doc(run, "DOC-A", review="2026-03-01")  # 10 days
    _doc(run, "DOC-TODAY", review="2026-03-11")  # due today: not overdue
    _doc(run, "DOC-HORIZON", review="2026-04-10")  # horizon day: included
    _doc(run, "DOC-BEYOND", review="2026-04-11")  # one day past: invisible
    _doc(run, "DOC-DRAFT", review="2026-01-01", approve=False)
    # A superseded revision keeps its old review date in history; only
    # the approved successor (due next year) may flag.
    _doc(run, "DOC-SUP", review="2026-01-01")
    _doc(run, "DOC-SUP", review="2027-01-01", revision=2)
    # A withdrawn approved procedure leaves the report entirely.
    _doc(run, "DOC-GONE", review="2026-01-15", kind="procedure", extra="--site SITE-01")
    ok(run, "document withdraw DOC-GONE --reason retired")


def test_review_report_boundaries_sorting_and_exclusions(seeded: Runner, db_path: Path) -> None:
    _review_seed(seeded)
    with Store(db_path) as store:
        report = document_reports.review_report(store, as_of="2026-03-11", within_days=30)
    assert report["as_of"] == "2026-03-11" and report["within_days"] == 30
    assert [(row["code"], row["days_overdue"]) for row in report["overdue"]] == [
        ("DOC-C", 30),
        ("DOC-A", 10),
        ("DOC-B", 10),
    ]
    assert [(row["code"], row["days_until_due"]) for row in report["due_soon"]] == [
        ("DOC-TODAY", 0),
        ("DOC-HORIZON", 30),
    ]
    assert report["overdue_count"] == 3 and report["due_soon_count"] == 2
    # Approved: A, B, C, TODAY, HORIZON, BEYOND and DOC-SUP revision 2.
    # The draft, the superseded revision and the withdrawn procedure
    # are not approved documents and never inflate the denominator.
    assert report["approved_count"] == 7
    flagged = {row["code"] for row in report["overdue"] + report["due_soon"]}
    assert flagged.isdisjoint({"DOC-BEYOND", "DOC-DRAFT", "DOC-GONE"})
    assert all("days_until_due" not in row for row in report["overdue"])
    assert all("days_overdue" not in row for row in report["due_soon"])


def test_review_report_zero_horizon_and_validation(seeded: Runner, db_path: Path) -> None:
    _review_seed(seeded)
    with Store(db_path) as store:
        today_only = document_reports.review_report(store, as_of="2026-03-11", within_days=0)
        # Widening by one day admits exactly the beyond-horizon document.
        wider = document_reports.review_report(store, as_of="2026-03-11", within_days=31)
        with pytest.raises(ValidationError) as caught:
            document_reports.review_report(store, as_of="2026-03-11", within_days=-1)
        with pytest.raises(ValidationError) as bad_day:
            document_reports.review_report(store, as_of="11-03-2026")
    assert [row["code"] for row in today_only["due_soon"]] == ["DOC-TODAY"]
    assert today_only["overdue_count"] == 3  # horizon never hides overdue
    assert [row["code"] for row in wider["due_soon"]] == [
        "DOC-TODAY",
        "DOC-HORIZON",
        "DOC-BEYOND",
    ]
    assert wider["due_soon"][-1]["days_until_due"] == 31
    assert caught.value.code == "negative_value"
    assert bad_day.value.code == "bad_date"


def test_review_report_empty_fleet_is_clean(run: Runner, db_path: Path) -> None:
    ok(run, "init")
    with Store(db_path) as store:
        report = document_reports.review_report(store, as_of="2026-03-11")
    assert report == {
        "as_of": "2026-03-11",
        "within_days": 90,  # documented default horizon
        "overdue": [],
        "overdue_count": 0,
        "due_soon": [],
        "due_soon_count": 0,
        "approved_count": 0,
    }


def test_coverage_scopes_stack_and_wrong_site_covers_nothing(seeded: Runner, db_path: Path) -> None:
    # PV-01 and BAT-01 operate at SITE-01; PV-02 operates at SITE-02 and
    # PV-03 is only installed, so it is outside the coverage question.
    add_second_site(seeded)
    ok(seeded, "asset add PV-02 --site SITE-02 --kind solar_array --name South --rated-kw 100")
    ok(seeded, "asset status PV-02 installed")
    ok(seeded, "asset status PV-02 operating")
    ok(seeded, "asset add PV-03 --site SITE-01 --kind solar_array --name Spare --rated-kw 50")
    ok(seeded, "asset status PV-03 installed")
    _doc(seeded, "DOC-PV", review="2027-01-01", extra="--asset PV-01")
    _doc(seeded, "DOC-SITE", review="2027-01-01", extra="--site SITE-01")
    # An approved drawing for PV-02 is not a manual and covers nothing.
    _doc(seeded, "DOC-DRAW", review="2027-01-01", kind="drawing", extra="--asset PV-02")
    with Store(db_path) as store:
        report = document_reports.coverage_report(store, as_of="2026-03-11")
    assert report["operating_assets"] == 3
    covered = {row["asset"]: row["manuals"] for row in report["covered"]}
    # Asset and site manuals stack, in document-code order; BAT-01 is
    # covered by the site manual alone.
    assert covered == {"PV-01": ["DOC-PV@1", "DOC-SITE@1"], "BAT-01": ["DOC-SITE@1"]}
    assert report["uncovered"] == [
        {"asset": "PV-02", "kind": "solar_array", "site": "SITE-02", "manuals": []}
    ]
    assert report["covered_count"] == 2 and report["uncovered_count"] == 1


def test_coverage_fleet_manual_and_draft_manual(seeded: Runner, db_path: Path) -> None:
    _doc(seeded, "DOC-FLEET-DRAFT", review="2027-01-01", approve=False)
    with Store(db_path) as store:
        draft_only = document_reports.coverage_report(store, as_of="2026-03-11")
    assert draft_only["covered_count"] == 0 and draft_only["uncovered_count"] == 2
    ok(
        seeded,
        "document approve DOC-FLEET-DRAFT --revision 1 --effective-on 2026-01-01",
        actor="doc.controller",
    )
    with Store(db_path) as store:
        approved = document_reports.coverage_report(store, as_of="2026-03-11")
    # One fleet-wide manual (no site, no asset) covers every operating
    # asset, and rows come back ordered by site then asset code.
    assert [row["asset"] for row in approved["covered"]] == ["BAT-01", "PV-01"]
    assert all(row["manuals"] == ["DOC-FLEET-DRAFT@1"] for row in approved["covered"])
    assert approved["uncovered"] == [] and approved["as_of"] == "2026-03-11"
