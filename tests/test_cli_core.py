"""Core commands: init, status and the audit listing.

These are the first commands a new operator runs and the ones the
container healthcheck depends on, so their payloads are pinned
here rather than only exercised in passing by domain tests.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from solvara import __version__
from solvara.cli import main
from solvara.schema import SCHEMA_VERSION
from tests.conftest import Runner, ok


def test_init_reports_database_schema_and_version(run: Runner, db_path: Path) -> None:
    payload = ok(run, "init")
    assert payload["database"] == str(db_path)
    assert payload["schema_version"] == SCHEMA_VERSION == 102
    assert payload["version"] == __version__
    # Init is idempotent: a second run migrates nothing and answers
    # the same, which is what container start scripts rely on.
    assert ok(run, "init") == payload


def test_init_text_shape(run: Runner, db_path: Path) -> None:
    status, _, text = run("init", as_json=False)
    assert status == 0
    assert text.strip() == f"database ready at {db_path} (schema {SCHEMA_VERSION})"


def test_status_counts_rows_per_table(run: Runner) -> None:
    empty = ok(run, "status")
    assert empty["version"] == __version__
    assert empty["schema_version"] == SCHEMA_VERSION
    assert empty["counts"]["sites"] == 0
    assert empty["counts"]["assets"] == 0
    ok(run, "site add SITE-01 --name North --kind solar --grid-limit-kw 100")
    ok(run, "asset add PV-01 --site SITE-01 --kind solar_array --name A --rated-kw 50")
    counts = ok(run, "status")["counts"]
    assert counts["sites"] == 1
    assert counts["assets"] == 1
    assert counts["audit_log"] >= 2
    status, _, text = run("status", as_json=False)
    assert status == 0
    assert text.splitlines()[0] == f"solvara {__version__} schema {SCHEMA_VERSION}"
    assert "sites: 1" in text


def test_audit_lists_mutations_in_order_with_filters(run: Runner) -> None:
    ok(run, "site add SITE-01 --name North --kind solar --grid-limit-kw 100")
    ok(run, "asset add PV-01 --site SITE-01 --kind solar_array --name A --rated-kw 50")
    ok(run, "asset status PV-01 installed", actor="ops.two")
    audit = ok(run, "audit")
    assert audit["count"] == len(audit["audit"]) >= 3
    actions = [(entry["entity"], entry["entity_code"]) for entry in audit["audit"]]
    assert actions[-3:] == [
        ("site", "SITE-01"),
        ("asset", "PV-01"),
        ("asset", "PV-01"),
    ]
    assert audit["audit"][-1]["actor"] == "ops.two"
    by_entity = ok(run, "audit --entity asset")
    assert {entry["entity"] for entry in by_entity["audit"]} == {"asset"}
    by_code = ok(run, "audit --code SITE-01")
    assert [entry["entity_code"] for entry in by_code["audit"]] == ["SITE-01"]
    limited = ok(run, "audit --limit 1")
    assert limited["count"] == 1
    # The limit takes the most recent entries, presented oldest first.
    assert limited["audit"][0]["id"] == audit["audit"][-1]["id"]


def test_audit_text_table_and_empty_filters(run: Runner) -> None:
    ok(run, "site add SITE-01 --name North --kind solar --grid-limit-kw 100")
    status, _, text = run("audit", as_json=False)
    assert status == 0
    assert "SITE-01" in text and "ops.lead" in text
    assert ok(run, "audit --entity nope") == {"audit": [], "count": 0}


def test_version_flag(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as excinfo:
        main(["--version"])
    assert excinfo.value.code == 0
    assert capsys.readouterr().out.strip() == f"solvara {__version__}"


def test_broken_pipe_keeps_the_command_status(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # `solvara ... | head` closes stdout mid-answer; the command
    # already answered, so main returns its status instead of
    # raising BrokenPipeError (and a second one at shutdown).
    import solvara.cli as cli

    def broken(*args: object, **kwargs: object) -> None:
        raise BrokenPipeError

    monkeypatch.setattr(cli, "emit", broken)
    monkeypatch.setattr(cli, "_silence_broken_pipe", lambda: None)
    assert main(["--db", str(db_path), "--actor", "ops.lead", "init"]) == 0
    monkeypatch.setattr(cli, "emit_error", broken)
    assert main(["--db", str(db_path), "--json", "site", "show", "NOPE-01"]) == 1
