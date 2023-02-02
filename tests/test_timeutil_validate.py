import pytest

from solvara.errors import ValidationError
from solvara.timeutil import (
    format_instant,
    overlap_seconds,
    overlaps,
    parse_day,
    parse_instant,
    parse_month,
    require_period,
)
from solvara.validate import escape_like, require_actor, require_choice, require_code


def test_parse_instant_normalises_to_utc() -> None:
    moment = parse_instant("2026-01-01T03:00:00+03:00")
    assert format_instant(moment) == "2026-01-01T00:00:00Z"
    assert format_instant(parse_instant("2026-01-01T00:00:00Z")) == "2026-01-01T00:00:00Z"


def test_naive_timestamp_refused() -> None:
    with pytest.raises(ValidationError) as exc:
        parse_instant("2026-01-01T00:00:00")
    assert exc.value.code == "naive_timestamp"


def test_period_and_overlap_are_half_open() -> None:
    a = parse_instant("2026-01-01T00:00:00Z")
    b = parse_instant("2026-01-01T06:00:00Z")
    c = parse_instant("2026-01-01T12:00:00Z")
    assert overlaps(a, b, b, c) is False
    assert overlaps(a, c, b, c) is True
    assert overlap_seconds(a, c, b, c) == 6 * 3600
    with pytest.raises(ValidationError):
        require_period(b, b)


def test_parse_day_refuses_garbage() -> None:
    assert parse_day("2026-02-28").isoformat() == "2026-02-28"
    with pytest.raises(ValidationError):
        parse_day("28/02/2026")


def test_code_and_choice_validation() -> None:
    assert require_code("SITE-01") == "SITE-01"
    for bad in ["site-01", "S", "SITE 01", "-SITE"]:
        with pytest.raises(ValidationError):
            require_code(bad)
    assert require_choice("solar", ("solar", "wind"), "kind") == "solar"
    with pytest.raises(ValidationError):
        require_choice("hydro", ("solar", "wind"), "kind")


def test_actor_required_and_like_escaped() -> None:
    with pytest.raises(ValidationError):
        require_actor("  ")
    assert require_actor(" ops.lead ") == "ops.lead"
    assert escape_like("50%_x\\") == "50\\%\\_x\\\\"


def test_parse_month_windows_and_refusals() -> None:
    start, end = parse_month("2026-01")
    assert (start.isoformat(), end.isoformat()) == ("2026-01-01", "2026-02-01")
    start, end = parse_month("2026-12")
    assert (start.isoformat(), end.isoformat()) == ("2026-12-01", "2027-01-01")
    start, end = parse_month("2028-02")  # leap February
    assert (end - start).days == 29
    for bad in ("2026-13", "2026-00", "Jan", "2026-1", "0000-01"):
        with pytest.raises(ValidationError) as exc:
            parse_month(bad)
        assert exc.value.code == "bad_month"
    with pytest.raises(ValidationError) as exc:
        parse_month("2026-13", "period", code="bad_period")
    assert exc.value.code == "bad_period"


def test_validity_within_days_bounds() -> None:
    from solvara.validity import require_window, require_within_days

    assert require_within_days(0) == 0
    assert require_within_days(3650, 3650) == 3650
    with pytest.raises(ValidationError) as exc:
        require_within_days(-1)
    assert exc.value.code == "negative_value"
    with pytest.raises(ValidationError) as exc:
        require_within_days(3651, 3650)
    assert exc.value.code == "days_out_of_range"
    day = parse_day("2026-01-01")
    require_window(day, parse_day("2026-02-01"), "enrollment")
    with pytest.raises(ValidationError) as exc:
        require_window(day, day, "enrollment")
    assert exc.value.code == "bad_period"
