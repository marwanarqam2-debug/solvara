"""Stale/trailing report windows at the start of the calendar.

``horizon_day`` already caps forward horizons at 9999-12-31; the
mirror case crashed: a report as of 0001-01-01 subtracted its
stale window (14/30/45/90 days) with raw ``timedelta`` arithmetic
and raised ``OverflowError`` out of the CLI. ``trailing_bound``
returns the empty string when the bound precedes the calendar --
it sorts before every ISO day, so ``recorded < bound`` is never
stale and ``recorded > bound`` keeps a 0001-01-01 row inside the
trailing window. These tests pin the bound table and every report
that adopted it, on an empty store and through the CLI.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import date
from pathlib import Path

import pytest

from solvara import avnx_reports, brec_reports, dlr_reports, ldts_reports, ofl_reports
from solvara.render import Payload
from solvara.store import Store
from solvara.validity import trailing_bound
from tests.conftest import Runner

Report = Callable[..., Payload]

REPORTS: tuple[tuple[str, Report, str], ...] = (
    ("dlr", dlr_reports.capacity_report, "line_count"),
    ("avnx", avnx_reports.nexus_report, "system_count"),
    ("brec", brec_reports.trace_report, "passport_count"),
    ("ldts", ldts_reports.inventory_report, "store_count"),
    ("ofl", ofl_reports.logistics_report, "base_count"),
)


@pytest.mark.parametrize(
    ("day", "days", "expected"),
    [
        (date(2026, 2, 5), 30, "2026-01-06"),
        (date(2026, 1, 31), 30, "2026-01-01"),
        # The bound landing exactly on 0001-01-01 is representable
        # and stays a real day: a row that day is not stale, and a
        # trailing ``> bound`` window still excludes it, exactly as
        # ordinary arithmetic would.
        (date(1, 1, 31), 30, "0001-01-01"),
        (date(1, 2, 15), 45, "0001-01-01"),
        # One day earlier and the bound precedes the calendar.
        (date(1, 1, 30), 30, ""),
        (date(1, 1, 15), 14, "0001-01-01"),
        (date(1, 1, 14), 14, ""),
        (date.min, 0, "0001-01-01"),
        (date.min, 1, ""),
        (date.min, 90, ""),
        (date.max, 90, "9999-10-02"),
    ],
)
def test_trailing_bound_table(day: date, days: int, expected: str) -> None:
    assert trailing_bound(day, days) == expected


def test_empty_bound_sorts_before_every_iso_day() -> None:
    bound = trailing_bound(date.min, 30)
    assert bound == ""
    # Both compare shapes the reports use stay exact at the floor.
    assert not "0001-01-01" < bound  # never stale
    assert "0001-01-01" > bound  # still inside the trailing window


@pytest.mark.parametrize(("name", "report", "count_key"), REPORTS)
@pytest.mark.parametrize("as_of", ["0001-01-01", "0001-01-15", "0001-02-01"])
def test_reports_at_calendar_floor(
    tmp_path: Path, name: str, report: Report, count_key: str, as_of: str
) -> None:
    with Store(tmp_path / f"{name}.db") as store:
        store.migrate()
        payload = report(store, as_of=as_of)
    assert payload["as_of"] == as_of, name
    assert payload[count_key] == 0, name
    assert payload["concern_count"] == 0, name


def test_dlr_report_cli_at_calendar_floor(run: Runner) -> None:
    status, payload, _ = run("dlrline", "report", "--as-of", "0001-01-01")
    assert status == 0
    report = payload["dlr_capacity_report"]  # type: ignore[index]
    assert report["as_of"] == "0001-01-01" and report["line_count"] == 0
