"""Field-validation edges beyond test_timeutil_validate: code shape,
name normalisation, optional text, choices, actors, LIKE escaping,
the declarative filter validators, and completion actuals."""

from __future__ import annotations

import pytest

from solvara.errors import ValidationError
from solvara.validate import (
    choice_filter,
    escape_like,
    name_filter,
    optional_choice,
    optional_code,
    optional_text,
    require_actor,
    require_actuals,
    require_choice,
    require_code,
    require_name,
)


@pytest.mark.parametrize(
    "code",
    [
        "AB",
        "A1",
        "1A",
        "SITE-01",
        "PV_ARRAY_2",
        "A" * 32,
        "Z9-_X",
        "123456",
    ],
)
def test_require_code_accepts_speakable_codes(code: str) -> None:
    assert require_code(code) == code
    # Surrounding whitespace is stripped, not stored.
    assert require_code(f"  {code}  ") == code


@pytest.mark.parametrize(
    "code",
    [
        "",
        " ",
        "A",  # one char is below the minimum
        "A" * 33,  # one over the maximum
        "site-01",  # lowercase is refused, never upper-cased silently
        "Site-01",
        "-SITE",
        "_SITE",
        "SITE 01",
        "SITE.01",
        "SITE/01",
        "SITÉ-01",
    ],
)
def test_require_code_refusals(code: str) -> None:
    with pytest.raises(ValidationError) as exc:
        require_code(code, "site")
    assert exc.value.code == "bad_code"
    assert "site" in exc.value.message
    assert exc.value.exit_status == 2


def test_require_code_field_name_defaults() -> None:
    with pytest.raises(ValidationError) as exc:
        require_code("bad code")
    assert exc.value.message.startswith("code must be")


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("North Field", "North Field"),
        ("  North   Field  ", "North Field"),
        ("North\tField\nAnnex", "North Field Annex"),
        ("x", "x"),
        ("A" * 160, "A" * 160),
    ],
)
def test_require_name_normalises_whitespace(text: str, expected: str) -> None:
    assert require_name(text) == expected


@pytest.mark.parametrize("text", ["", "   ", "\t\n"])
def test_require_name_refuses_blank(text: str) -> None:
    with pytest.raises(ValidationError) as exc:
        require_name(text, "site name")
    assert exc.value.code == "blank_value"
    assert "site name" in exc.value.message


def test_require_name_length_measured_after_normalisation() -> None:
    assert require_name("A" * 161, max_len=161) == "A" * 161
    with pytest.raises(ValidationError) as exc:
        require_name("A" * 161)
    assert exc.value.code == "value_too_long"
    # Padding collapses before the length check.
    padded = "word" + " " * 200 + "word"
    assert require_name(padded, max_len=9) == "word word"
    with pytest.raises(ValidationError):
        require_name(padded, max_len=8)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (None, ""),
        ("", ""),
        ("   ", ""),
        ("  note text  ", "note text"),
        ("inner  spacing kept", "inner  spacing kept"),
        ("x" * 500, "x" * 500),
    ],
)
def test_optional_text_table(text: str | None, expected: str) -> None:
    assert optional_text(text, "note") == expected


def test_optional_text_length_guard() -> None:
    with pytest.raises(ValidationError) as exc:
        optional_text("x" * 501, "note")
    assert exc.value.code == "value_too_long"
    assert "note" in exc.value.message
    assert optional_text("x" * 11, "note", max_len=11) == "x" * 11
    with pytest.raises(ValidationError):
        optional_text("x" * 12, "note", max_len=11)


def test_require_choice_exact_and_stripped() -> None:
    choices = ("solar", "wind", "battery")
    assert require_choice("solar", choices, "kind") == "solar"
    assert require_choice(" wind ", choices, "kind") == "wind"
    for bad in ("Solar", "SOLAR", "hydro", "", "solar wind"):
        with pytest.raises(ValidationError) as exc:
            require_choice(bad, choices, "kind")
        assert exc.value.code == "bad_choice"
        # The message names every allowed choice for the operator.
        assert "solar, wind, battery" in exc.value.message


@pytest.mark.parametrize(
    ("text", "expected"),
    [("ops.lead", "ops.lead"), ("  ops.lead ", "ops.lead"), ("a" * 80, "a" * 80)],
)
def test_require_actor_accepts(text: str, expected: str) -> None:
    assert require_actor(text) == expected


@pytest.mark.parametrize("text", [None, "", "   "])
def test_require_actor_refuses_missing(text: str | None) -> None:
    with pytest.raises(ValidationError) as exc:
        require_actor(text)
    assert exc.value.code == "actor_required"


def test_require_actor_length_guard() -> None:
    with pytest.raises(ValidationError) as exc:
        require_actor("a" * 81)
    assert exc.value.code == "value_too_long"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("plain", "plain"),
        ("50%", "50\\%"),
        ("a_b", "a\\_b"),
        ("a\\b", "a\\\\b"),
        ("%_\\", "\\%\\_\\\\"),
        ("100%_done\\", "100\\%\\_done\\\\"),
        ("", ""),
    ],
)
def test_escape_like_table(text: str, expected: str) -> None:
    assert escape_like(text) == expected
    # Escaping is not idempotent by design: the backslash it added
    # is itself escaped on a second pass, so callers apply it once.
    if "\\" in expected:
        assert escape_like(expected) != expected


def test_optional_code_and_choice_pass_none() -> None:
    assert optional_code(None) is None
    assert optional_code("SITE-01") == "SITE-01"
    with pytest.raises(ValidationError) as exc:
        optional_code("site-01", "site")
    assert exc.value.code == "bad_code"
    assert optional_choice(None, ("a", "b"), "kind") is None
    assert optional_choice("a", ("a", "b"), "kind") == "a"
    with pytest.raises(ValidationError) as exc:
        optional_choice("c", ("a", "b"), "kind")
    assert exc.value.code == "bad_choice"


def test_choice_filter_validator() -> None:
    validate = choice_filter(("active", "retired"), "status")
    assert validate(None) is None
    assert validate("active") == "active"
    assert validate(" retired ") == "retired"
    with pytest.raises(ValidationError) as exc:
        validate("paused")
    assert exc.value.code == "bad_choice"
    assert "status" in exc.value.message


def test_name_filter_validator() -> None:
    validate = name_filter("region", max_len=80)
    assert validate(None) is None
    assert validate("  North   Region ") == "North Region"
    with pytest.raises(ValidationError) as exc:
        validate("   ")
    assert exc.value.code == "blank_value"
    with pytest.raises(ValidationError) as exc:
        validate("x" * 81)
    assert exc.value.code == "value_too_long"


def test_require_actuals_all_present() -> None:
    actuals = {"hours": 8, "cost_cents": 0, "parts": 3}
    assert require_actuals("work order", actuals) == actuals
    assert require_actuals("work order", {}) == {}


def test_require_actuals_names_every_missing_field() -> None:
    with pytest.raises(ValidationError) as exc:
        require_actuals("completion", {"hours": None, "cost_cents": 100, "parts": None})
    assert exc.value.code == "actuals_required"
    # One error naming both gaps, in the order supplied.
    assert exc.value.message == "completion; missing hours, parts"


def test_require_actuals_zero_is_present() -> None:
    # Zero actuals are real measurements, not missing values.
    assert require_actuals("completion", {"hours": 0}) == {"hours": 0}


def test_choice_rank_and_ranker() -> None:
    from solvara import validate

    grades = ("storage", "industrial", "reject")
    assert [validate.choice_rank(grades, grade) for grade in grades] == [0, 1, 2]
    ranker = validate.choice_ranker(grades)
    assert [ranker(grade) for grade in grades] == [0, 1, 2]
    reverse = validate.choice_ranker(grades, reverse=True)
    assert [reverse(grade) for grade in grades] == [2, 1, 0]
    for fn in (ranker, reverse):
        with pytest.raises(ValidationError) as caught:
            fn("food")
        assert caught.value.code == "bad_choice"
