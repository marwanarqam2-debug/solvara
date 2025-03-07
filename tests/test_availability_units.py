"""Guarantee-grade availability measurement (availability.py) directly:
interval unioning, the measured-to-date slice, and capacity-weighted
measurement over the seeded fleet with overlapping, planned, open and
period-straddling outages. CLI report views live in test_availability."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from pathlib import Path

import pytest

from solvara.availability import measure_availability, partial_window, union_seconds
from solvara.errors import ConflictError
from solvara.store import Store
from solvara.timeutil import UTC
from tests.conftest import Runner, ok

BASE = datetime(2026, 2, 1, tzinfo=UTC)


def _at(hours: float) -> datetime:
    return BASE + timedelta(hours=hours)


@pytest.mark.parametrize(
    ("intervals", "expected"),
    [
        ([], 0),
        ([(0, 1)], 3600),
        ([(0, 1), (2, 3)], 7200),  # disjoint
        ([(0, 2), (1, 3)], 3 * 3600),  # overlap counted once
        ([(0, 4), (1, 2)], 4 * 3600),  # containment
        ([(1, 2), (0, 4)], 4 * 3600),  # order does not matter
        ([(0, 1), (1, 2)], 7200),  # touching merges seamlessly
        ([(0, 1), (0, 1)], 3600),  # identical records charge once
        ([(2, 2)], 0),  # empty interval
        ([(3, 1)], 0),  # reversed interval contributes nothing
        ([(0, 1), (0.5, 1.5), (1.25, 2)], 7200),  # chained overlaps
        ([(0, 1), (3, 4), (3.5, 5)], 3600 + 7200),
    ],
)
def test_union_seconds_table(intervals: list[tuple[float, float]], expected: int) -> None:
    spans = [(_at(start), _at(end)) for start, end in intervals]
    assert union_seconds(spans) == expected
    # Reversing the input order changes nothing.
    assert union_seconds(list(reversed(spans))) == expected


@pytest.mark.parametrize(
    ("start", "end", "as_of", "expected"),
    [
        # as_of is an exclusive bound, like every period end.
        ("2026-01-01", "2026-02-01", "2025-12-31", None),
        ("2026-01-01", "2026-02-01", "2026-01-01", None),
        (
            "2026-01-01",
            "2026-02-01",
            "2026-01-02",
            (date(2026, 1, 1), date(2026, 1, 2)),
        ),
        (
            "2026-01-01",
            "2026-02-01",
            "2026-01-15",
            (date(2026, 1, 1), date(2026, 1, 15)),
        ),
        (
            "2026-01-01",
            "2026-02-01",
            "2026-02-01",
            (date(2026, 1, 1), date(2026, 2, 1)),
        ),
        (
            "2026-01-01",
            "2026-02-01",
            "2026-03-01",
            (date(2026, 1, 1), date(2026, 2, 1)),
        ),
    ],
)
def test_partial_window_table(
    start: str, end: str, as_of: str, expected: tuple[date, date] | None
) -> None:
    result = partial_window(
        date.fromisoformat(start), date.fromisoformat(end), date.fromisoformat(as_of)
    )
    assert result == expected


def _measure(db_path: Path, start: str, end: str) -> dict:  # type: ignore[type-arg]
    with Store(db_path) as store:
        site = store.fetch_one("SELECT id FROM sites WHERE code = ?", ("SITE-01",))
        assert site is not None
        return measure_availability(
            store,
            site_id=int(site["id"]),
            start_day=date.fromisoformat(start),
            end_day=date.fromisoformat(end),
        )


def _outage(run: Runner, code: str, asset: str, starts: str, ends: str | None, *extra: str) -> None:
    argv = ["outage", "add", code, "--asset", asset, "--starts-at", starts, *extra]
    if ends:
        argv += ["--ends-at", ends]
    assert run(*argv)[0] == 0, argv


def test_measure_clean_fleet_is_full_availability(seeded: Runner, db_path: Path) -> None:
    report = _measure(db_path, "2026-02-01", "2026-02-02")
    assert report["period_days"] == 1
    assert report["period_seconds"] == 86_400
    # PV-01 500 kW + BAT-01 250 kW of installed base.
    assert report["total_rated_w"] == 750_000
    assert report["asset_count"] == 2
    assert report["unplanned_outages"] == 0
    assert report["planned_outages"] == 0
    assert report["weighted_unavailable_w_seconds"] == 0
    assert report["measured_bp"] == 10_000
    assert report["measured_percent"] == "100.00%"
    assert [row["asset"] for row in report["assets"]] == ["BAT-01", "PV-01"]
    assert all(row["availability_bp"] == 10_000 for row in report["assets"])
    kinds = {row["kind"]: row for row in report["by_kind"]}
    assert kinds["solar_array"]["rated_w"] == 500_000
    assert kinds["battery"]["rated_w"] == 250_000
    assert all(row["availability_bp"] == 10_000 for row in kinds.values())


def test_measure_unions_overlaps_and_weights_by_capacity(seeded: Runner, db_path: Path) -> None:
    # PV-01: two overlapping unplanned outages union to 02:00-05:00
    # (3 h, not 2 h + 2 h), plus 1 h planned that is reported but
    # never charged. BAT-01: open outage from 20:00 clips at the
    # period end (4 h).
    _outage(seeded, "OUT-01", "PV-01", "2026-02-01T02:00:00Z", "2026-02-01T04:00:00Z")
    _outage(seeded, "OUT-02", "PV-01", "2026-02-01T03:00:00Z", "2026-02-01T05:00:00Z")
    _outage(
        seeded,
        "OUT-03",
        "PV-01",
        "2026-02-01T06:00:00Z",
        "2026-02-01T07:00:00Z",
        "--cause",
        "maintenance",
        "--planned",
    )
    _outage(seeded, "OUT-04", "BAT-01", "2026-02-01T20:00:00Z", None)
    report = _measure(db_path, "2026-02-01", "2026-02-02")
    rows = {row["asset"]: row for row in report["assets"]}
    assert rows["PV-01"]["outage_seconds"] == 3 * 3600
    assert rows["PV-01"]["planned_outage_seconds"] == 3600
    assert rows["PV-01"]["availability_bp"] == 8750
    assert rows["BAT-01"]["outage_seconds"] == 4 * 3600
    assert rows["BAT-01"]["planned_outage_seconds"] == 0
    assert rows["BAT-01"]["availability_bp"] == 8333
    assert report["unplanned_outages"] == 3
    assert report["planned_outages"] == 1
    # 500 kW x 3 h + 250 kW x 4 h of weighted unavailability over
    # 750 kW x 24 h: 1 - 9.0/64.8 = 86.11%.
    assert report["weighted_unavailable_w_seconds"] == 9_000_000_000
    assert report["measured_bp"] == 8611
    assert report["measured_percent"] == "86.11%"
    kinds = {row["kind"]: row for row in report["by_kind"]}
    assert kinds["solar_array"]["outage_seconds"] == 3 * 3600
    assert kinds["solar_array"]["availability_percent"] == "87.50%"
    assert kinds["battery"]["availability_percent"] == "83.33%"


def test_measure_clips_outages_straddling_the_period(seeded: Runner, db_path: Path) -> None:
    # Starts the day before, ends 1 h into the period: 1 h charged.
    _outage(
        seeded,
        "OUT-01",
        "PV-01",
        "2026-01-31T23:00:00Z",
        "2026-02-01T01:00:00Z",
        "--cause",
        "grid",
    )
    # Entirely after the period: not charged to it.
    _outage(seeded, "OUT-02", "PV-01", "2026-02-03T00:00:00Z", "2026-02-03T02:00:00Z")
    report = _measure(db_path, "2026-02-01", "2026-02-02")
    rows = {row["asset"]: row for row in report["assets"]}
    assert rows["PV-01"]["outage_seconds"] == 3600
    assert rows["BAT-01"]["outage_seconds"] == 0
    # Only PV-01's clipped hour weighs: 1 - (500k x 3600)/(750k x 86400).
    assert report["measured_bp"] == 9722


def test_measure_multi_day_period_scales_denominator(seeded: Runner, db_path: Path) -> None:
    _outage(seeded, "OUT-01", "PV-01", "2026-02-01T00:00:00Z", "2026-02-02T00:00:00Z")
    report = _measure(db_path, "2026-02-01", "2026-02-03")
    assert report["period_days"] == 2
    rows = {row["asset"]: row for row in report["assets"]}
    # A full day down inside a two-day period is 50% for that asset.
    assert rows["PV-01"]["availability_bp"] == 5000
    # Fleet: 1 - (500k x 86400)/(750k x 172800) = 66.67%.
    assert report["measured_bp"] == 6667


def test_measure_refuses_site_without_installed_base(run: Runner, db_path: Path) -> None:
    ok(run, "site add SOL-01 --name Field --kind solar --grid-limit-kw 1000")
    # A planned asset is not installed base; availability of nothing
    # is undefined rather than a flattering 100%.
    ok(
        run,
        "asset add PV-09 --site SOL-01 --kind solar_array" " --name Future --rated-kw 100",
    )
    with Store(db_path) as store:
        site = store.fetch_one("SELECT id FROM sites WHERE code = ?", ("SOL-01",))
        assert site is not None
        with pytest.raises(ConflictError) as exc:
            measure_availability(
                store,
                site_id=int(site["id"]),
                start_day=date(2026, 2, 1),
                end_day=date(2026, 2, 2),
            )
    assert exc.value.code == "no_installed_capacity"
    assert exc.value.exit_status == 1
