"""Expiring-soon horizons at the calendar ceiling.

``validity.horizon_day`` caps a report horizon at 9999-12-31, but
eleven expiring-soon reports still added ``within_days`` with raw
``timedelta`` arithmetic: an as-of day near the calendar maximum
(or a within-days count larger than the calendar, where the
reports set no cap) raised ``OverflowError`` instead of
classifying everything as inside the horizon. They now share
``horizon_day``; a horizon payload field therefore reads
9999-12-31 when the true bound is unrepresentable.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from datetime import date
from pathlib import Path

import pytest

from solvara import (
    ancillary_reports,
    contractors,
    crew,
    grid_reports,
    gridforming_reports,
    h2net_reports,
    marine_compliance_reports,
    planning_reports,
    tidal_health_reports,
    training_reports,
    warranties,
)
from solvara.render import Payload
from solvara.store import Store
from solvara.validity import horizon_day

MAX_DAY = "9999-12-31"


@pytest.fixture(scope="module")
def empty_store(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Store]:
    path: Path = tmp_path_factory.mktemp("horizon") / "empty.db"
    with Store(path) as store:
        store.migrate()
        yield store


@pytest.mark.parametrize(
    ("day", "within_days", "expected"),
    [
        (date(2026, 1, 1), 30, date(2026, 1, 31)),
        (date(9999, 12, 1), 30, date.max),
        (date(9999, 12, 1), 29, date(9999, 12, 30)),
        (date.max, 0, date.max),
        (date.max, 90, date.max),
        (date(2026, 1, 1), 10**12, date.max),
        (date.min, 0, date.min),
    ],
)
def test_horizon_day_table(day: date, within_days: int, expected: date) -> None:
    assert horizon_day(day, within_days) == expected


# (name, call at the calendar maximum, payload count key)
REPORTS: tuple[tuple[str, Callable[[Store], Payload], str], ...] = (
    (
        "ancillary",
        lambda s: ancillary_reports.expiring_enrollments(s, as_of=MAX_DAY),
        "count",
    ),
    ("contractors", lambda s: contractors.expiring_insurance(s, as_of=MAX_DAY), "count"),
    (
        "grid",
        lambda s: grid_reports.agreement_outlook(s, as_of=MAX_DAY, within_days=30),
        "expiring_count",
    ),
    (
        "gridforming",
        lambda s: gridforming_reports.contract_report(s, as_of=MAX_DAY),
        "contract_count",
    ),
    ("h2net", lambda s: h2net_reports.capacity_report(s, as_of=MAX_DAY), "booking_count"),
    ("marine", lambda s: marine_compliance_reports.permit_report(s, as_of=MAX_DAY), "active_count"),
    ("planning", lambda s: planning_reports.due_report(s, as_of=MAX_DAY), "count"),
    (
        "tidal",
        lambda s: tidal_health_reports.inspection_report(s, as_of=MAX_DAY),
        "inspection_count",
    ),
    ("training", lambda s: training_reports.expiring_training(s, as_of=MAX_DAY), "count"),
    ("warranties", lambda s: warranties.expiring_warranties(s, as_of=MAX_DAY), "count"),
)


@pytest.mark.parametrize(("name", "call", "count_key"), REPORTS)
def test_expiring_reports_at_calendar_ceiling(
    empty_store: Store, name: str, call: Callable[[Store], Payload], count_key: str
) -> None:
    payload = call(empty_store)
    assert payload["as_of"] == MAX_DAY, name
    assert payload[count_key] == 0, name


def test_horizon_payload_caps_at_date_max(empty_store: Store) -> None:
    ancillary = ancillary_reports.expiring_enrollments(empty_store, as_of="9999-12-15")
    assert ancillary["horizon"] == MAX_DAY
    training = training_reports.expiring_training(empty_store, as_of=MAX_DAY)
    assert training["horizon"] == MAX_DAY
    grid = grid_reports.agreement_outlook(empty_store, as_of=MAX_DAY, within_days=365)
    assert grid["horizon"] == MAX_DAY


def test_uncapped_within_days_beyond_calendar(empty_store: Store) -> None:
    # These reports set no within-days cap, so a count larger than
    # the whole calendar must still classify, not overflow.
    huge = 10**12
    assert (
        contractors.expiring_insurance(empty_store, as_of="2026-01-01", within_days=huge)["count"]
        == 0
    )
    assert crew.expiring_certifications(empty_store, within_days=huge, as_of="2026-01-01") == []
    assert crew.expiring_certifications(empty_store, within_days=30, as_of=MAX_DAY) == []
    outlook = grid_reports.agreement_outlook(empty_store, as_of="2026-01-01", within_days=huge)
    assert outlook["horizon"] == MAX_DAY
    assert (
        planning_reports.due_report(empty_store, as_of="2026-01-01", within_days=huge)["count"] == 0
    )
