"""Robustness against hostile and malformed operator input.

Every value an operator types crosses the same seams -- code and
name validation, exact decimal parsing, ISO timestamps -- so these
suites attack those seams directly and through the CLI: SQL-shaped
names stored literally, LIKE wildcards that must not widen a
search, unicode names, absurd magnitudes that must fail as
validation rather than crash integer conversion, fractional units
that must never round silently, and timestamps whose offset makes
them the same instant as one already stored. A refused input must
also write nothing.
"""

from __future__ import annotations

import pytest

from solvara import timeutil, units, validate
from solvara.errors import ValidationError
from tests.conftest import Runner, add_generation_meter, err, ok


def error_code(call: object) -> str:
    with pytest.raises(ValidationError) as excinfo:
        call()  # type: ignore[operator]
    return excinfo.value.code


def test_sql_shaped_and_unicode_names_are_stored_literally(run: Runner) -> None:
    hostile = "North '); DROP TABLE sites;--"
    status, created, _ = run(
        "site",
        "add",
        "SITE-01",
        "--name",
        hostile,
        "--kind",
        "solar",
        "--grid-limit-kw",
        "100",
    )
    assert status == 0
    assert created["site"]["name"] == hostile  # type: ignore[index]
    # The table plainly still exists and holds exactly that row.
    listed = ok(run, "site list")
    assert listed["count"] == 1 and listed["sites"][0]["name"] == hostile
    unicode_name = "Ünïcödé ☀ محطة 100%_x"
    status, payload, _ = run(
        "site",
        "add",
        "SITE-02",
        "--name",
        unicode_name,
        "--kind",
        "solar",
        "--grid-limit-kw",
        "10",
    )
    assert status == 0
    assert payload["site"]["name"] == unicode_name  # type: ignore[index]
    # Whitespace runs collapse, so a padded name stores canonically.
    status, payload, _ = run(
        "site",
        "add",
        "SITE-03",
        "--name",
        "  Spaced \t Out   Name  ",
        "--kind",
        "solar",
        "--grid-limit-kw",
        "10",
    )
    assert status == 0
    assert payload["site"]["name"] == "Spaced Out Name"  # type: ignore[index]


def test_search_wildcards_match_literally(run: Runner) -> None:
    ok(run, "site add SITE-01 --name Plain --kind solar --grid-limit-kw 10")
    status, _, _ = run(
        "site",
        "add",
        "SITE-02",
        "--name",
        "100%_Cover \\ Ridge",
        "--kind",
        "solar",
        "--grid-limit-kw",
        "10",
    )
    assert status == 0
    # %, _ and backslash are data, not pattern: each search finds
    # only the site whose name literally contains the character.
    for needle in ("%", "_", "\\", "100%_"):
        status, payload, _ = run("site", "list", "--search", needle)
        assert status == 0
        assert [site["code"] for site in payload["sites"]] == ["SITE-02"]  # type: ignore[index]
    # A search that matches nothing is an empty answer, not an error.
    status, payload, _ = run("site", "list", "--search", "'; DROP")
    assert status == 0 and payload["count"] == 0  # type: ignore[index]


def test_absurd_numbers_fail_as_validation_not_crashes(run: Runner) -> None:
    cases = [
        ("1e100000", "out_of_range"),
        ("99999999999999999999999999", "out_of_range"),
        ("NaN", "not_finite"),
        ("Infinity", "not_finite"),
        ("-Infinity", "not_finite"),
        ("0.0001", "fractional_unit"),  # a tenth of a watt: refused
        ("ten", "not_a_number"),
        ("1,000", "not_a_number"),
        ("", "blank_value"),
    ]
    for value, code in cases:
        status, payload, _ = run(
            "site",
            "add",
            "SITE-01",
            "--name",
            "North",
            "--kind",
            "solar",
            f"--grid-limit-kw={value}",
        )
        assert (status, payload["error"]) == (2, code), value  # type: ignore[index]
    # Nine refused attempts wrote nothing at all.
    assert ok(run, "site list")["count"] == 0
    assert ok(run, "status")["counts"]["sites"] == 0
    # The largest storable magnitude still parses exactly at the seam.
    assert units.parse_power_w("9223372036854775.807") == units.MAX_STORED_INT
    assert error_code(lambda: units.parse_power_w("9223372036854775.808")) == "out_of_range"
    assert error_code(lambda: units.parse_money_cents("1.005")) == "fractional_unit"
    assert units.parse_money_cents(" 12.34 ") == 1234
    assert units.parse_money_cents("-0.01") == -1


def test_code_name_and_actor_boundaries(run: Runner) -> None:
    assert validate.require_code("A" * 32) == "A" * 32
    for bad in ("A", "A" * 33, "-ABC", "_ABC", "abc", "AB C", "AB.C", "ÄB", ""):
        assert error_code(lambda bad=bad: validate.require_code(bad)) == "bad_code", bad
    assert validate.require_name("x" * 160) == "x" * 160
    assert error_code(lambda: validate.require_name("x" * 161)) == "value_too_long"
    assert error_code(lambda: validate.require_name("   ")) == "blank_value"
    assert error_code(lambda: validate.require_actor("")) == "actor_required"
    assert error_code(lambda: validate.require_actor(None)) == "actor_required"
    assert error_code(lambda: validate.require_actor("a" * 81)) == "value_too_long"
    # Through the CLI the same boundaries hold and write nothing.
    assert (
        err(run, f"site add {'A' * 33} --name North --kind solar --grid-limit-kw 10")
        == "bad_code"
    )
    status, payload, _ = run(
        "site",
        "add",
        "SITE-01",
        "--name",
        "   ",
        "--kind",
        "solar",
        "--grid-limit-kw",
        "10",
    )
    assert (status, payload["error"]) == (2, "blank_value")  # type: ignore[index]
    assert ok(run, "site list")["count"] == 0


def test_timestamp_offsets_and_impossible_dates(seeded: Runner) -> None:
    add_generation_meter(seeded)
    ok(seeded, "reading add M-GEN-01 --at 2026-06-01T12:00:00+02:00 --cumulative-kwh 100")
    listed = ok(seeded, "reading list M-GEN-01")
    # Stored canonically in UTC whatever offset the operator used.
    assert listed["readings"][0]["at"] == "2026-06-01T10:00:00Z"
    # The same instant spelled in UTC is a duplicate, not a new row.
    assert (
        err(
            seeded,
            "reading add M-GEN-01 --at 2026-06-01T10:00:00Z --cumulative-kwh 101",
        )
        == "duplicate_reading"
    )
    cases = [
        ("2026-06-01T10:00:00", "naive_timestamp"),
        ("2026-02-30T10:00:00Z", "bad_timestamp"),
        ("2026-13-01T10:00:00Z", "bad_timestamp"),
        ("not-a-time", "bad_timestamp"),
        ("2026-06-01", "naive_timestamp"),
    ]
    for at, code in cases:
        status, payload, _ = seeded(
            "reading", "add", "M-GEN-01", "--at", at, "--cumulative-kwh", "200"
        )
        assert (status, payload["error"]) == (2, code), at  # type: ignore[index]
    assert ok(seeded, "reading list M-GEN-01")["count"] == 1
    # Date seams reject impossible and out-of-range days the same way.
    assert error_code(lambda: timeutil.parse_day("2026-02-30")) == "bad_date"
    assert error_code(lambda: timeutil.parse_month("2026-13")) == "bad_month"
    assert error_code(lambda: timeutil.parse_month("2026-6")) == "bad_month"
    assert timeutil.parse_day("2024-02-29").isoformat() == "2024-02-29"
    assert error_code(lambda: timeutil.parse_day("2026-02-29")) == "bad_date"
