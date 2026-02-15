"""Round 108: restore probes the backup it was actually given.

The read-only probe built its SQLite URI by hand, so a backup file
named with ``?`` or ``#`` was truncated at that character: the probe
opened a fresh empty database, reported schema 0, and restore
wrote an empty target over whatever was there. An empty file was
likewise accepted as a schema-0 backup. Both refuse now, and a
refusal leaves an existing target untouched even with ``--force``.
"""

from __future__ import annotations

from pathlib import Path

from solvara.schema import SCHEMA_VERSION
from tests.conftest import Runner, ok


def _backup(run: Runner, path: Path) -> Path:
    status, payload, _ = run("backup", str(path))
    assert status == 0, payload
    return path


def test_backup_named_with_uri_characters_restores_exactly(seeded: Runner, tmp_path: Path) -> None:
    for name in ("we?rd#1.db", "100% sure.db", "sp ace.db"):
        source = _backup(seeded, tmp_path / name)
        target = tmp_path / f"restored-{name}"
        status, payload, _ = seeded("restore", str(source), "--to", str(target))
        assert status == 0, (name, payload)
        result = payload["restore"]  # type: ignore[index]
        assert result["schema_version"] == SCHEMA_VERSION
        assert result["bytes"] == source.stat().st_size > 0
        assert target.read_bytes() == source.read_bytes()


def test_empty_file_is_not_a_backup(seeded: Runner, tmp_path: Path) -> None:
    empty = tmp_path / "empty.db"
    empty.write_bytes(b"")
    target = tmp_path / "restored.db"
    status, payload, _ = seeded("restore", str(empty), "--to", str(target))
    assert (status, payload["error"]) == (2, "environment_error")  # type: ignore[index]
    assert not target.exists()


def test_directory_source_refuses(seeded: Runner, tmp_path: Path) -> None:
    target = tmp_path / "restored.db"
    status, payload, _ = seeded("restore", str(tmp_path), "--to", str(target))
    assert (status, payload["error"]) == (2, "environment_error")  # type: ignore[index]
    assert not target.exists()


def test_refused_restore_leaves_existing_target_untouched(seeded: Runner, tmp_path: Path) -> None:
    target = tmp_path / "current.db"
    target.write_bytes(b"current database placeholder")
    junk = tmp_path / "junk.db"
    junk.write_bytes(b"not a database" * 32)
    status, _, _ = seeded("restore", str(junk), "--to", str(target), "--force")
    assert status == 2
    assert target.read_bytes() == b"current database placeholder"
    empty = tmp_path / "empty.db"
    empty.write_bytes(b"")
    status, _, _ = seeded("restore", str(empty), "--to", str(target), "--force")
    assert status == 2
    assert target.read_bytes() == b"current database placeholder"


def test_restored_database_answers_with_the_same_counts(seeded: Runner, tmp_path: Path) -> None:
    source = _backup(seeded, tmp_path / "backup?x.db")
    target = tmp_path / "restored.db"
    assert seeded("restore", str(source), "--to", str(target))[0] == 0
    counts = ok(seeded, "status")["counts"]
    assert counts["sites"] == 1 and counts["assets"] == 2
