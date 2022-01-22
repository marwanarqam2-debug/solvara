from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path

import pytest

from solvara.cli import main

Runner = Callable[..., tuple[int, object, str]]


@pytest.fixture()
def db_path(tmp_path: Path) -> Path:
    return tmp_path / "solvara.db"


@pytest.fixture()
def run(db_path: Path, capsys: pytest.CaptureFixture[str]) -> Runner:
    def _run(*argv: str, actor: str = "ops.lead", as_json: bool = True) -> tuple[int, object, str]:
        args = ["--db", str(db_path), "--actor", actor]
        if as_json:
            args.append("--json")
        status = main([*args, *argv])
        captured = capsys.readouterr()
        payload: object = None
        text = captured.out if status == 0 or captured.out else captured.err
        if as_json and text.strip():
            payload = json.loads(text)
        return status, payload, captured.out + captured.err

    return _run


@pytest.fixture()
def seeded(run: Runner) -> Runner:
    """A hybrid site with one operating solar array and one battery."""
    assert (
        run(
            "site",
            "add",
            "SITE-01",
            "--name",
            "North Field",
            "--kind",
            "hybrid",
            "--grid-limit-kw",
            "1000",
        )[0]
        == 0
    )
    assert (
        run(
            "asset",
            "add",
            "PV-01",
            "--site",
            "SITE-01",
            "--kind",
            "solar_array",
            "--name",
            "Array 1",
            "--rated-kw",
            "500",
        )[0]
        == 0
    )
    assert (
        run(
            "asset",
            "add",
            "BAT-01",
            "--site",
            "SITE-01",
            "--kind",
            "battery",
            "--name",
            "Battery 1",
            "--rated-kw",
            "250",
            "--capacity-kwh",
            "1000",
        )[0]
        == 0
    )
    for code in ("PV-01", "BAT-01"):
        assert run("asset", "status", code, "installed")[0] == 0
        assert run("asset", "status", code, "operating")[0] == 0
    assert run("site", "status", "SITE-01", "commissioning")[0] == 0
    assert run("site", "status", "SITE-01", "operating")[0] == 0
    return run
