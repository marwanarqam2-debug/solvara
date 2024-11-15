"""Every solvara command documented for onboarding must actually work.

The console blocks in the README and the getting-started guide are
executed in order against a fresh database, so the quick start,
the battery example and the guided tour cannot drift away from
the CLI they describe. Development commands (uv, pytest, …) are
not solvara commands and are skipped. The decision-record index
is checked the same way: every record it lists must exist, and
every record on disk must be listed.
"""

from __future__ import annotations

import re
import shlex
from pathlib import Path

import pytest

from solvara.cli import main

ROOT = Path(__file__).resolve().parent.parent
README = ROOT / "README.md"
GETTING_STARTED = ROOT / "docs" / "getting-started.md"
ADR_DIR = ROOT / "docs" / "adr"


def _documented_commands(path: Path) -> list[list[str]]:
    blocks = re.findall(r"```console\n(.*?)```", path.read_text(), re.S)
    commands = []
    for block in blocks:
        for line in block.splitlines():
            line = line.strip()
            if line.startswith("$ solvara "):
                commands.append(shlex.split(line[2:])[1:])
    return commands


def _run_documented(path: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> list[str]:
    commands = _documented_commands(path)
    db = str(tmp_path / "fleet.db")
    outputs = []
    for argv in commands:
        argv = [db if arg == "fleet.db" else arg for arg in argv]
        status = main(argv)
        captured = capsys.readouterr()
        assert status == 0, (argv, captured.out, captured.err)
        outputs.append(captured.out)
    return outputs


def test_readme_examples_run_end_to_end(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    # Quick start (6) plus battery example (6); guard against the
    # parser silently matching nothing after a README restructure.
    assert len(_documented_commands(README)) >= 12
    joined = "\n".join(_run_documented(README, tmp_path, capsys))
    # The README prose promises these exact numbers.
    assert "58.50%" in joined
    assert "-150" in joined or "57" in joined


def test_getting_started_tour_runs_end_to_end(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # Site/asset setup, metering and settlement, a fault cycle and
    # the morning checks; guard the count so a restructure that
    # drops a section fails here instead of silently shrinking.
    assert len(_documented_commands(GETTING_STARTED)) >= 24
    joined = "\n".join(_run_documented(GETTING_STARTED, tmp_path, capsys))
    # The tour prose promises the January settlement nets 20000
    # cents (2400 kWh at 10c minus 200 kWh at 20c) and that the
    # morning health check passes.
    assert "20000" in joined or "200.00" in joined
    assert "status ok" in joined


def test_adr_index_matches_records_on_disk() -> None:
    index = (ADR_DIR / "README.md").read_text()
    listed = set(re.findall(r"\]\((\d{4}-[a-z0-9-]+\.md)\)", index))
    on_disk = {path.name for path in ADR_DIR.glob("[0-9][0-9][0-9][0-9]-*.md")}
    assert listed == on_disk
    assert len(on_disk) >= 7
    for name in sorted(on_disk):
        text = (ADR_DIR / name).read_text()
        # Every record carries the shape the index promises new
        # contributors: a status and the reasoning sections.
        assert "Status:" in text, name
        assert "## Context" in text, name
        assert "## Decision" in text, name
        assert "## Consequences" in text, name


def test_docs_links_from_readme_resolve() -> None:
    # Relative Markdown links in the README and getting-started
    # guide must point at files that exist, so onboarding never
    # dead-ends on a renamed document.
    for path in (README, GETTING_STARTED):
        for target in re.findall(r"\]\(([^)]+)\)", path.read_text()):
            if target.startswith(("http://", "https://", "#")):
                continue
            resolved = (path.parent / target.split("#")[0]).resolve()
            assert resolved.exists(), (path.name, target)
