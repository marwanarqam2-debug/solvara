"""Every solvara command documented in the README must actually work.

The console blocks are executed in order against a fresh database, so
the quick start and the battery example cannot drift away from the
CLI they describe. Development commands (uv, pytest, …) are not
solvara commands and are skipped.
"""

from __future__ import annotations

import re
import shlex
from pathlib import Path

import pytest

from solvara.cli import main

README = Path(__file__).resolve().parent.parent / "README.md"


def _documented_commands() -> list[list[str]]:
    blocks = re.findall(r"```console\n(.*?)```", README.read_text(), re.S)
    commands = []
    for block in blocks:
        for line in block.splitlines():
            line = line.strip()
            if line.startswith("$ solvara "):
                commands.append(shlex.split(line[2:])[1:])
    return commands


def test_readme_examples_run_end_to_end(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    commands = _documented_commands()
    # Quick start (6) plus battery example (6); guard against the
    # parser silently matching nothing after a README restructure.
    assert len(commands) >= 12
    db = str(tmp_path / "fleet.db")
    outputs = []
    for argv in commands:
        argv = [db if arg == "fleet.db" else arg for arg in argv]
        status = main(argv)
        captured = capsys.readouterr()
        assert status == 0, (argv, captured.out, captured.err)
        outputs.append(captured.out)
    joined = "\n".join(outputs)
    # The README prose promises these exact numbers.
    assert "58.50%" in joined
    assert "-150" in joined or "57" in joined
