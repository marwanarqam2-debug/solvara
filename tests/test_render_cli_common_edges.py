"""Round 108: thin render/cli_common seams at their edges.

``kv`` with no keys crashed on ``max()`` of an empty sequence and
``table`` with rows but no columns emitted blank lines; both now
render the empty shape. The handler factories' exit-code and
actor contracts are pinned directly, since every cli_* module
inherits them.
"""

from __future__ import annotations

import argparse
import json

import pytest

from solvara.cli_common import listing, report_handler, showing, status_change
from solvara.errors import ValidationError
from solvara.render import emit, emit_error, kv, table


def test_kv_and_table_empty_shapes() -> None:
    assert kv({"a": 1}, []) == []
    assert kv({}, []) == []
    assert table([{"a": 1}], []) == ["(none)"]
    assert table([], ["a"]) == ["(none)"]


def test_kv_alignment_and_missing_keys() -> None:
    assert kv({"name": "North", "kw": 500}, ["name", ("kw", "rated_kw")]) == [
        "name      North",
        "rated_kw  500",
    ]
    assert kv({}, ["missing"]) == ["missing  "]


def test_table_alignment_headings_and_missing_keys() -> None:
    lines = table(
        [{"code": "PV-01", "kw": 500}, {"code": "BAT-01"}],
        ["code", ("kw", "rated_kw")],
    )
    assert lines[0].split() == ["code", "rated_kw"]
    assert set(lines[1].replace(" ", "")) == {"-"}
    assert lines[2].split() == ["PV-01", "500"]
    assert lines[3] == "BAT-01"


def test_emit_json_and_text(capsys: pytest.CaptureFixture[str]) -> None:
    emit({"b": 1, "a": 2}, ["ignored"], as_json=True)
    assert json.loads(capsys.readouterr().out) == {"a": 2, "b": 1}
    emit({"a": 2}, ["first", "second"], as_json=False)
    assert capsys.readouterr().out == "first\nsecond\n"


def test_emit_error_text_carries_code_and_correlation(
    capsys: pytest.CaptureFixture[str],
) -> None:
    emit_error({"error": "bad_code", "message": "nope"}, as_json=False)
    assert capsys.readouterr().err == "error [bad_code]: nope\n"
    emit_error(
        {"error": "bad_code", "message": "nope", "request_id": "r-1", "error_report": "e.json"},
        as_json=False,
    )
    err = capsys.readouterr().err
    assert "(request_id r-1)" in err and "[report e.json]" in err
    emit_error({"error": "bad_code", "message": "nope"}, as_json=True)
    assert json.loads(capsys.readouterr().err)["error"] == "bad_code"


def test_listing_and_showing_shapes() -> None:
    payload, lines, status = listing("sites", [{"code": "SITE-01"}], ["code"])
    assert (payload, status) == ({"sites": [{"code": "SITE-01"}], "count": 1}, 0)
    assert lines[2] == "SITE-01"
    payload, lines, status = showing("site", {"code": "SITE-01"}, ["code"])
    assert (payload, lines, status) == ({"site": {"code": "SITE-01"}}, ["code  SITE-01"], 0)


def test_status_change_requires_an_actor() -> None:
    with pytest.raises(ValidationError) as raised:
        status_change("site", "  ", lambda actor: {"code": "SITE-01", "status": "operating"})
    assert raised.value.code == "actor_required"
    payload, lines, status = status_change(
        "site", "ops.lead", lambda actor: {"code": "SITE-01", "status": "operating"}
    )
    assert (lines, status) == (["SITE-01 is now operating"], 0)
    assert payload["site"]["status"] == "operating"


def test_report_handler_exit_code_follows_bad_news() -> None:
    args = argparse.Namespace()
    healthy = report_handler("report", lambda a, s: {"as_of": "2026-01-01", "open_count": 0})
    _payload, lines, status = healthy(args, None)  # type: ignore[arg-type]
    assert status == 0 and lines[0] == "report as of 2026-01-01"
    overdue = report_handler(
        "report",
        lambda a, s: {"as_of": "2026-01-01", "overdue": True},
        "overdue",
    )
    assert overdue(args, None)[2] == 1  # type: ignore[arg-type]
    predicate = report_handler(
        "report", lambda a, s: {"open_count": 3}, lambda report: report["open_count"] > 0
    )
    assert predicate(args, None)[2] == 1  # type: ignore[arg-type]
