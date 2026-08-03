"""Report-row aggregation seam: grouping, totals, ages, windows.

Round 126 moved these derivations out of entity_decisions and the
private copies in the DAC/IHP/SAF/EV/noise reports into
report_rows; these tests pin the shared semantics directly so a
report cannot drift by re-deriving them.
"""

from __future__ import annotations

from datetime import date

import pytest

from solvara import entity, report_rows
from solvara.errors import ValidationError
from solvara.report_rows import (
    age_days,
    count_flag,
    count_where,
    day_in_window,
    grouped_by_id,
    grouped_rows,
    grouper,
    total_of,
)


def test_entity_reexports_are_the_report_rows_objects() -> None:
    for name in ("grouped_rows", "total_of", "count_flag", "count_where"):
        assert getattr(entity, name) is getattr(report_rows, name)


def test_grouped_rows_sorts_buckets_and_totals_each_once() -> None:
    rows = [
        {"crop": "wheat", "yield_milli_t": 10},
        {"crop": "barley", "yield_milli_t": 4},
        {"crop": "wheat", "yield_milli_t": 6},
        {"crop": "oats", "yield_milli_t": 1},
    ]
    grouped = grouped_rows(
        rows,
        "crop",
        lambda group: {
            "plots": len(group),
            "yield_milli_t": total_of(group, "yield_milli_t"),
        },
    )
    assert grouped == [
        {"crop": "barley", "plots": 1, "yield_milli_t": 4},
        {"crop": "oats", "plots": 1, "yield_milli_t": 1},
        {"crop": "wheat", "plots": 2, "yield_milli_t": 16},
    ]


def test_grouped_rows_empty_and_single_bucket() -> None:
    assert grouped_rows([], "crop", lambda group: {"n": len(group)}) == []
    rows = [{"status": "active", "wh": 3}, {"status": "active", "wh": 4}]
    assert grouped_rows(rows, "status", lambda g: {"wh": total_of(g, "wh")}) == [
        {"status": "active", "wh": 7}
    ]


def test_grouped_rows_keys_are_stringified() -> None:
    rows = [{"year": 2026, "wh": 1}, {"year": 2025, "wh": 2}]
    grouped = grouped_rows(rows, "year", lambda g: {"wh": total_of(g, "wh")})
    assert [row["year"] for row in grouped] == ["2025", "2026"]


@pytest.mark.parametrize(
    ("rows", "expected"),
    [
        ([], 0),
        ([{"wh": 5}], 5),
        ([{"wh": 5}, {"wh": None}, {}, {"wh": 0}, {"wh": -3}], 2),
        ([{"wh": 10**18}, {"wh": 10**18}], 2 * 10**18),
    ],
)
def test_total_of_missing_and_none_count_zero(rows: list, expected: int) -> None:  # type: ignore[type-arg]
    assert total_of(rows, "wh") == expected


def test_count_flag_and_count_where() -> None:
    rows = [
        {"status": "active", "concern": True},
        {"status": "draft", "concern": False},
        {"status": "active"},
        {"status": "retired", "concern": 1},
    ]
    assert count_flag(rows, "concern") == 2
    assert count_where(rows, "status", "active") == 2
    assert count_where(rows, "status", "missing") == 0
    assert count_where([], "status", "active") == 0
    assert count_flag([], "concern") == 0


def test_grouped_by_id_keeps_query_order_within_parent() -> None:
    rows = [
        {"unit_id": 2, "code": "RUN-B1"},
        {"unit_id": 1, "code": "RUN-A1"},
        {"unit_id": 2, "code": "RUN-B2"},
        {"unit_id": 1, "code": "RUN-A2"},
    ]
    grouped = grouped_by_id(rows, "unit_id")
    assert [row["code"] for row in grouped[1]] == ["RUN-A1", "RUN-A2"]
    assert [row["code"] for row in grouped[2]] == ["RUN-B1", "RUN-B2"]
    assert grouped_by_id([], "unit_id") == {}
    by_unit = grouper("unit_id")
    assert by_unit(rows) == grouped
    assert by_unit([]) == {}


@pytest.mark.parametrize(
    ("latest", "expected"),
    [
        (None, None),
        ("", None),
        ("2026-12-25", 0),
        ("2026-12-18", 7),
        ("2025-12-25", 365),
        ("2026-12-26", -1),
        ("0001-01-01", 739_974),
    ],
)
def test_age_days_boundaries(latest: object, expected: int | None) -> None:
    assert age_days(date(2026, 12, 25), latest, "sampled_on") == expected


def test_age_days_bad_latest_names_the_field() -> None:
    with pytest.raises(ValidationError) as caught:
        age_days(date(2026, 12, 25), "not-a-day", "checked_on")
    assert caught.value.code == "bad_date"
    assert "checked_on" in caught.value.message


@pytest.mark.parametrize(
    ("day", "start", "end", "expected"),
    [
        ("2026-06-15", None, None, True),
        ("2026-06-15", "2026-06-15", None, True),
        ("2026-06-15", None, "2026-06-15", True),
        ("2026-06-15", "2026-06-16", None, False),
        ("2026-06-15", None, "2026-06-14", False),
        ("2026-06-15", "2026-06-01", "2026-06-30", True),
        ("0001-01-01", "0001-01-01", "9999-12-31", True),
        ("9999-12-31", "9999-12-31", "9999-12-31", True),
    ],
)
def test_day_in_window_inclusive_bounds(
    day: str, start: str | None, end: str | None, expected: bool
) -> None:
    assert day_in_window(day, start, end) is expected


def test_share_bp_counts_listed_values_half_up() -> None:
    rows = [{"result": "pass"}, {"result": "fail"}, {"result": "pass"}]
    assert report_rows.share_bp(rows, "result", "pass") == 6667
    assert report_rows.share_bp(rows, "result", "fail") == 3333
    assert report_rows.share_bp([], "result", "pass") is None
    assert report_rows.share_bp(rows, "result", "void") == 0


def test_share_bp_multiple_counted_values() -> None:
    rows = [{"grade": g} for g in ("prime", "standard", "offspec", "reject")]
    assert report_rows.share_bp(rows, "grade", "prime", "standard") == 5000
    checker = report_rows.share_checker("grade", "prime", "standard")
    assert checker(rows) == 5000
    assert checker([]) is None


def test_share_helpers_not_on_entity_wall() -> None:
    # Defining-module imports only: the entity re-export wall is
    # pinned shrinking (tests/test_entity_imports.py).
    assert not hasattr(entity, "share_bp")
    assert not hasattr(entity, "share_checker")


def test_age_days_is_the_timeutil_object() -> None:
    from solvara import timeutil

    assert report_rows.age_days is timeutil.age_days
