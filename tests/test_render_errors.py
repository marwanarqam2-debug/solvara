"""Output rendering and the typed-error contract.

Every command's text and JSON shapes funnel through render.py, and
every failure's exit status through errors.py; these tests pin both
seams directly so a refactor cannot quietly change what scripts
parse or what a shell wrapper branches on.
"""

from __future__ import annotations

import json

import pytest

from solvara import render
from solvara.errors import (
    ConflictError,
    EnvironmentError_,
    NotFoundError,
    PermissionDeniedError,
    SolvaraError,
    ValidationError,
)


def test_emit_json_is_sorted_and_text_is_lines(
    capsys: pytest.CaptureFixture[str],
) -> None:
    render.emit({"b": 2, "a": 1}, ["ignored"], as_json=True)
    out = capsys.readouterr().out
    assert json.loads(out) == {"a": 1, "b": 2}
    assert out.index('"a"') < out.index('"b"')
    render.emit({"a": 1}, ["one", "two"], as_json=False)
    assert capsys.readouterr().out == "one\ntwo\n"
    render.emit({}, [], as_json=False)
    assert capsys.readouterr().out == ""


def test_emit_error_text_json_and_request_id(
    capsys: pytest.CaptureFixture[str],
) -> None:
    payload = {"error": "bad_code", "message": "nope", "request_id": "req-7"}
    render.emit_error(payload, as_json=False)
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == "error [bad_code]: nope (request_id req-7)\n"
    render.emit_error({"error": "bad_code", "message": "nope"}, as_json=False)
    assert capsys.readouterr().err == "error [bad_code]: nope\n"
    render.emit_error(payload, as_json=True)
    assert json.loads(capsys.readouterr().err) == payload


def test_table_alignment_headings_and_empty() -> None:
    rows = [
        {"code": "PV-01", "kw": 500, "note": "ok"},
        {"code": "PV-100", "kw": 5},
    ]
    lines = render.table(rows, ["code", ("kw", "rated_kw"), "note"])
    assert lines[0] == "code    rated_kw  note"
    assert lines[1] == "------  --------  ----"
    assert lines[2] == "PV-01   500       ok"
    # Missing keys render blank and trailing padding is trimmed.
    assert lines[3] == "PV-100  5"
    assert render.table([], ["code"]) == ["(none)"]


def test_kv_aligns_labels_and_blanks_missing() -> None:
    lines = render.kv(
        {"code": "SITE-01", "kind": "hybrid"},
        ["code", ("kind", "site_kind"), "missing"],
    )
    assert lines == [
        "code       SITE-01",
        "site_kind  hybrid",
        "missing    ",
    ]


@pytest.mark.parametrize(
    ("error", "code", "exit_status"),
    [
        (SolvaraError("x"), "solvara_error", 2),
        (ValidationError("x"), "validation_error", 2),
        (NotFoundError("x"), "not_found", 1),
        (ConflictError("x"), "conflict", 1),
        (PermissionDeniedError("x"), "permission_denied", 1),
        (EnvironmentError_("x"), "environment_error", 2),
    ],
)
def test_error_codes_and_exit_statuses(error: SolvaraError, code: str, exit_status: int) -> None:
    assert error.code == code
    assert error.exit_status == exit_status
    assert error.payload() == {"error": code, "message": "x"}
    assert str(error) == "x"


def test_error_code_override_is_per_instance() -> None:
    overridden = ValidationError("bad", code="bad_code")
    assert overridden.code == "bad_code"
    assert overridden.payload() == {"error": "bad_code", "message": "bad"}
    # The class default is untouched for the next raiser.
    assert ValidationError("other").code == "validation_error"
    assert ValidationError.code == "validation_error"


def test_table_and_kv_render_none_as_empty_not_literal() -> None:
    lines = render.table(
        [{"code": "PV-01", "note": None}, {"code": "BAT-01", "note": "ok"}],
        ["code", "note"],
    )
    assert "None" not in "\n".join(lines)
    assert lines[2].rstrip() == "PV-01"
    assert render.kv({"code": "PV-01", "note": None}, ["code", "note"]) == [
        "code  PV-01",
        "note  ",
    ]


def test_table_cells_stay_on_one_line() -> None:
    lines = render.table([{"code": "PV-01", "note": "line one\nline\ttwo"}], ["code", "note"])
    assert len(lines) == 3  # header, rule, one row
    assert "line one line two" in lines[2]


def test_emit_error_malformed_payload_does_not_raise(
    capsys: pytest.CaptureFixture[str],
) -> None:
    render.emit_error({}, as_json=False)
    assert "error [error]:" in capsys.readouterr().err
    render.emit_error({"message": "only message"}, as_json=False)
    assert "only message" in capsys.readouterr().err
