"""Backup restore drill: scratch restore, manifest comparison, exits.

Every test goes through the real CLI. The drill's contract: a fresh
backup passes with per-table counts and matching checksums; a
tampered, truncated or schema-mismatched backup fails with exit 1
and a payload naming the failed checks; unusable input (missing,
not SQLite, the live database itself, malformed expectations) is a
typed exit 2; differences from the live database are drift, fatal
by default and report-only under ``--allow-drift``; warnings fail
only under ``--strict``. Neither the live database nor the backup
file is ever written, and the scratch directory is always removed.
"""

from __future__ import annotations

import hashlib
import sqlite3
from pathlib import Path

import pytest

from solvara.schema import MIGRATIONS, SCHEMA_VERSION
from solvara.tables import TABLE_ORDER
from tests.conftest import Runner, assert_cli_surface


def _backup(run: Runner, tmp_path: Path, name: str = "backup.db") -> Path:
    path = tmp_path / name
    assert run("backup", str(path))[0] == 0
    return path


def _drill(run: Runner, path: Path, *extra: str) -> tuple[int, dict, str]:  # type: ignore[type-arg]
    status, payload, text = run("backup-drill", str(path), *extra)
    result = (
        payload["backup_drill"]
        if isinstance(payload, dict) and "backup_drill" in payload
        else payload
    )  # type: ignore[index]
    return status, result, text  # type: ignore[return-value]


def _tamper(path: Path, *statements: str) -> None:
    """Edit a backup copy directly, as bit-rot or an intruder would."""
    conn = sqlite3.connect(str(path))
    try:
        conn.execute("PRAGMA foreign_keys = OFF")
        for statement in statements:
            conn.execute(statement)
        conn.commit()
    finally:
        conn.close()


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_fresh_backup_drill_passes(seeded: Runner, tmp_path: Path) -> None:
    backup = _backup(seeded, tmp_path)
    status, result, _ = _drill(seeded, backup)
    assert status == 0
    assert result["valid"] is True
    assert result["failed_checks"] == [] and result["drift"] == []
    assert result["warnings"] == []
    assert result["schema_version"] == SCHEMA_VERSION
    assert result["live_schema_version"] == SCHEMA_VERSION
    assert result["schema_match"] is True
    assert result["integrity"] == "ok"
    assert result["foreign_key_violations"] == 0
    assert result["table_count"] == result["live_table_count"] == len(TABLE_ORDER)
    assert result["counts"]["sites"] == 1 and result["counts"]["assets"] == 2
    assert set(result["counts"]) == set(TABLE_ORDER)
    assert result["counts"] == result["live_counts"]
    assert result["total_rows"] == result["live_total_rows"] > 0
    assert result["mismatched_tables"] == [] and result["mismatched_table_count"] == 0
    assert result["missing_tables"] == [] and result["extra_tables"] == []
    assert result["manifest_checksum"] == result["live_manifest_checksum"]
    assert result["manifest_checksum_match"] is True
    assert result["schema_objects_match"] is True
    assert result["file_sha256"] == _sha256(backup)
    assert result["expected_sha256"] is None and result["file_checksum_match"] is None
    assert result["migrated_to"] is None
    assert result["scratch_removed"] is True
    assert result["bytes"] == backup.stat().st_size
    checks = {check["name"]: check for check in result["checks"]}
    for name in (
        "restore_copy",
        "integrity",
        "foreign_keys",
        "manifest_read",
        "schema_supported",
        "schema_matches_live",
        "migration",
        "registered_tables",
        "table_set",
        "row_counts",
        "manifest_checksum",
        "schema_objects",
    ):
        assert checks[name]["status"] == "pass", name
    assert checks["row_counts"]["scope"] == "live"
    assert checks["integrity"]["scope"] == "backup"


def test_drill_text_mode(seeded: Runner, tmp_path: Path) -> None:
    backup = _backup(seeded, tmp_path)
    status, _, text = seeded("backup-drill", str(backup), as_json=False)
    assert status == 0
    assert "backup drill passed" in text
    assert f"schema {SCHEMA_VERSION} (live {SCHEMA_VERSION})" in text
    assert "manifest checksum match" in text
    # Passing checks are noise; none are listed in text mode.
    assert "pass integrity" not in text


def test_drill_leaves_live_and_backup_unchanged(
    seeded: Runner, tmp_path: Path, db_path: Path
) -> None:
    backup = _backup(seeded, tmp_path)
    live_before, backup_before = _sha256(db_path), _sha256(backup)
    assert _drill(seeded, backup)[0] == 0
    assert _sha256(db_path) == live_before
    assert _sha256(backup) == backup_before
    # Also on a failing drill: the answer is a payload, not a write.
    _tamper(backup, "UPDATE sites SET name = 'Tampered'")
    backup_tampered = _sha256(backup)
    assert _drill(seeded, backup)[0] == 1
    assert _sha256(db_path) == live_before
    assert _sha256(backup) == backup_tampered
    # The register still answers exactly as before.
    status, payload, _ = seeded("site", "list")
    assert status == 0 and payload["count"] == 1  # type: ignore[index]


def test_scratch_directory_is_removed(
    seeded: Runner, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    scratch_root = tmp_path / "scratch-root"
    scratch_root.mkdir()
    monkeypatch.setenv("TMPDIR", str(scratch_root))
    backup = _backup(seeded, tmp_path)
    assert _drill(seeded, backup)[0] == 0
    assert list(scratch_root.iterdir()) == []
    _tamper(backup, "DELETE FROM assets WHERE code = 'BAT-01'")
    assert _drill(seeded, backup)[0] == 1
    assert list(scratch_root.iterdir()) == []


def test_missing_and_unusable_files_are_typed(seeded: Runner, tmp_path: Path) -> None:
    status, payload, _ = seeded("backup-drill", str(tmp_path / "nope.db"))
    assert status == 2 and payload["error"] == "backup_not_found"  # type: ignore[index]
    status, payload, _ = seeded("backup-drill", str(tmp_path))
    assert status == 2 and payload["error"] == "backup_not_found"  # type: ignore[index]
    garbage = tmp_path / "garbage.db"
    garbage.write_bytes(b"this is not a database at all, just text" * 10)
    status, payload, _ = seeded("backup-drill", str(garbage))
    assert status == 2 and payload["error"] == "backup_unreadable"  # type: ignore[index]
    empty = tmp_path / "empty.db"
    empty.write_bytes(b"")
    status, payload, _ = seeded("backup-drill", str(empty))
    assert status == 2 and payload["error"] == "backup_unreadable"  # type: ignore[index]
    # A JSON export is not a backup; verify is its command.
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    status, payload, _ = seeded("backup-drill", str(export))
    assert status == 2 and payload["error"] == "backup_unreadable"  # type: ignore[index]


def test_live_database_is_not_its_own_backup(seeded: Runner, tmp_path: Path, db_path: Path) -> None:
    status, payload, _ = seeded("backup-drill", str(db_path))
    assert status == 2 and payload["error"] == "backup_is_live_database"  # type: ignore[index]
    link = tmp_path / "link.db"
    link.symlink_to(db_path)
    status, payload, _ = seeded("backup-drill", str(link))
    assert status == 2 and payload["error"] == "backup_is_live_database"  # type: ignore[index]


@pytest.mark.parametrize("keep", ["half", "first_page"])
def test_truncated_backup_fails_with_payload(seeded: Runner, tmp_path: Path, keep: str) -> None:
    backup = _backup(seeded, tmp_path)
    data = backup.read_bytes()
    truncated = tmp_path / f"truncated-{keep}.db"
    truncated.write_bytes(data[: len(data) // 2] if keep == "half" else data[:4096])
    truncated.chmod(0o600)
    status, result, _ = _drill(seeded, truncated)
    assert status == 1
    assert result["valid"] is False
    assert "integrity" in result["failed_checks"]
    assert "manifest_read" in result["failed_checks"]
    # The version it claims is still reported from the header probe.
    assert result["schema_version"] == SCHEMA_VERSION
    assert result["scratch_removed"] is True
    # Drift tolerance never rescues a structurally broken backup.
    status, result, _ = _drill(seeded, truncated, "--allow-drift")
    assert status == 1 and result["valid"] is False


def test_tampered_value_breaks_manifest_checksum(seeded: Runner, tmp_path: Path) -> None:
    backup = _backup(seeded, tmp_path)
    _tamper(backup, "UPDATE sites SET name = 'Tampered'")
    status, result, text = seeded("backup-drill", str(backup), as_json=False)
    assert status == 1 and "backup drill FAILED" in text
    assert "manifest checksum MISMATCH" in text
    status, result, _ = _drill(seeded, backup)
    assert status == 1 and result["valid"] is False
    # Counts still match; only the contents checksum catches this.
    assert result["mismatched_tables"] == []
    assert result["manifest_checksum_match"] is False
    assert result["drift"] == ["manifest_checksum"]
    assert result["failed_checks"] == []
    # As drift it is reportable without failing: the backup itself
    # is sound, it just is not the live database any more.
    status, result, _ = _drill(seeded, backup, "--allow-drift")
    assert status == 0 and result["valid"] is True
    assert result["drift"] == ["manifest_checksum"] and result["allow_drift"] is True


def test_deleted_row_reports_per_table_counts(seeded: Runner, tmp_path: Path) -> None:
    backup = _backup(seeded, tmp_path)
    _tamper(backup, "DELETE FROM assets WHERE code = 'BAT-01'")
    status, result, _ = _drill(seeded, backup)
    assert status == 1 and result["valid"] is False
    assert result["mismatched_tables"] == [{"table": "assets", "backup_rows": 1, "live_rows": 2}]
    assert "row_counts" in result["drift"]
    assert result["counts"]["assets"] == 1 and result["live_counts"]["assets"] == 2
    status, _, text = seeded("backup-drill", str(backup), as_json=False)
    assert status == 1 and "count assets: backup 1 live 2" in text


def test_live_moving_on_is_drift_not_corruption(seeded: Runner, tmp_path: Path) -> None:
    """Last night's backup against today's fleet: --allow-drift's case."""
    backup = _backup(seeded, tmp_path)
    assert (
        seeded(
            "site",
            "add",
            "SITE-02",
            "--name",
            "Two",
            "--kind",
            "solar",
            "--grid-limit-kw",
            "10",
        )[0]
        == 0
    )
    status, result, _ = _drill(seeded, backup)
    assert status == 1 and result["valid"] is False
    assert {"table": "sites", "backup_rows": 1, "live_rows": 2} in result["mismatched_tables"]
    status, result, _ = _drill(seeded, backup, "--allow-drift")
    assert status == 0 and result["valid"] is True
    assert "row_counts" in result["drift"] and "manifest_checksum" in result["drift"]
    assert result["failed_checks"] == []


def test_row_order_does_not_read_as_drift(seeded: Runner, tmp_path: Path) -> None:
    """Delete + reinsert the same row: physical order changes, data does not."""
    backup = _backup(seeded, tmp_path)
    conn = sqlite3.connect(str(backup))
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA foreign_keys = OFF")
        rows = [dict(row) for row in conn.execute("SELECT * FROM assets ORDER BY id")]
        conn.execute("DELETE FROM assets")
        for row in reversed(rows):
            columns = ", ".join(row)
            marks = ", ".join("?" for _ in row)
            conn.execute(
                f"INSERT INTO assets ({columns}) VALUES ({marks})",  # noqa: S608 - columns from the row itself
                list(row.values()),
            )
        conn.commit()
    finally:
        conn.close()
    status, result, _ = _drill(seeded, backup)
    assert status == 0 and result["valid"] is True
    assert result["manifest_checksum_match"] is True


def test_foreign_key_violation_fails_even_with_drift(seeded: Runner, tmp_path: Path) -> None:
    backup = _backup(seeded, tmp_path)
    _tamper(backup, "UPDATE assets SET site_id = 999999 WHERE code = 'PV-01'")
    status, result, _ = _drill(seeded, backup, "--allow-drift")
    assert status == 1 and result["valid"] is False
    assert "foreign_keys" in result["failed_checks"]
    assert result["foreign_key_violations"] >= 1
    assert result["foreign_key_violation_rows"][0]["table"] == "assets"


def test_dropped_table_and_extra_table_fail(seeded: Runner, tmp_path: Path) -> None:
    backup = _backup(seeded, tmp_path)
    _tamper(backup, "DROP TABLE tariffs")
    status, result, _ = _drill(seeded, backup, "--allow-drift")
    assert status == 1 and result["valid"] is False
    assert "registered_tables" in result["failed_checks"]
    assert result["missing_tables"] == ["tariffs"]
    assert result["table_count"] == len(TABLE_ORDER) - 1

    backup = _backup(seeded, tmp_path, "extra.db")
    _tamper(backup, "CREATE TABLE secrets (note TEXT)")
    status, result, _ = _drill(seeded, backup, "--allow-drift")
    assert status == 1 and result["valid"] is False
    assert "registered_tables" in result["failed_checks"]
    assert result["extra_tables"] == ["secrets"]


def test_dropped_index_breaks_schema_objects(seeded: Runner, tmp_path: Path) -> None:
    backup = _backup(seeded, tmp_path)
    conn = sqlite3.connect(str(backup))
    try:
        index = conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'index'"
            " AND name NOT LIKE 'sqlite_%' ORDER BY name LIMIT 1"
        ).fetchone()[0]
        conn.execute(f"DROP INDEX {index}")  # name from sqlite_master
        conn.commit()
    finally:
        conn.close()
    status, result, _ = _drill(seeded, backup)
    assert status == 1 and result["valid"] is False
    # Rows and counts are untouched; only the object manifest sees it.
    assert result["manifest_checksum_match"] is True
    assert result["schema_objects_match"] is False
    assert result["missing_objects"] == [f"index:{index}"]
    assert result["drift"] == ["schema_objects"]


def _older_schema_backup(tmp_path: Path) -> tuple[Path, int]:
    """A genuine previous-schema database: every migration but the last."""
    path = tmp_path / "older.db"
    conn = sqlite3.connect(str(path), isolation_level=None)
    try:
        # One transaction, as Store.migrate applies them; statement
        # at a time autocommit would fsync every CREATE.
        conn.execute("BEGIN")
        for _version, statements in MIGRATIONS[:-1]:
            for statement in statements:
                conn.execute(statement)
        old_version = MIGRATIONS[-2][0]
        conn.execute(f"PRAGMA user_version = {old_version}")  # int from the registry
        conn.execute("COMMIT")
    finally:
        conn.close()
    path.chmod(0o600)
    return path, old_version


def test_older_schema_backup_migrates_in_scratch(seeded: Runner, tmp_path: Path) -> None:
    backup, old_version = _older_schema_backup(tmp_path)
    before = _sha256(backup)
    status, result, _ = _drill(seeded, backup)
    # Schema mismatch against live is reported and fails by default…
    assert status == 1 and result["valid"] is False
    assert result["schema_version"] == old_version
    assert result["schema_match"] is False
    assert "schema_matches_live" in result["drift"]
    # …but the scratch copy proved it migrates to the current schema.
    assert result["migrated_to"] == SCHEMA_VERSION
    checks = {check["name"]: check for check in result["checks"]}
    assert checks["migration"]["status"] == "pass"
    assert checks["registered_tables"]["status"] == "pass"
    assert checks["schema_supported"]["status"] == "pass"
    assert result["failed_checks"] == []
    # With drift tolerated, a sound older backup is a passing drill.
    status, result, _ = _drill(seeded, backup, "--allow-drift")
    assert status == 0 and result["valid"] is True
    # The backup file itself was never migrated or otherwise written.
    assert _sha256(backup) == before
    conn = sqlite3.connect(str(backup))
    try:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == old_version
    finally:
        conn.close()


def test_newer_and_zero_schema_fail(seeded: Runner, tmp_path: Path) -> None:
    backup = _backup(seeded, tmp_path)
    _tamper(backup, f"PRAGMA user_version = {SCHEMA_VERSION + 1}")
    status, result, _ = _drill(seeded, backup, "--allow-drift")
    assert status == 1 and result["valid"] is False
    assert result["schema_version"] == SCHEMA_VERSION + 1
    assert "schema_supported" in result["failed_checks"]
    assert "migration" in result["failed_checks"]

    foreign = tmp_path / "foreign.db"
    conn = sqlite3.connect(str(foreign))
    try:
        conn.execute("CREATE TABLE notes (body TEXT)")
        conn.commit()
    finally:
        conn.close()
    foreign.chmod(0o600)
    status, result, _ = _drill(seeded, foreign, "--allow-drift")
    assert status == 1 and result["valid"] is False
    assert result["schema_version"] == 0
    assert "schema_supported" in result["failed_checks"]
    assert result["extra_tables"] == ["notes"]


def test_expected_checksum_and_schema(seeded: Runner, tmp_path: Path) -> None:
    backup = _backup(seeded, tmp_path)
    digest = _sha256(backup)
    status, result, _ = _drill(seeded, backup, "--checksum", digest.upper())
    assert status == 0 and result["file_checksum_match"] is True
    assert result["expected_sha256"] == digest
    status, result, _ = _drill(seeded, backup, "--checksum", "0" * 64, "--allow-drift")
    assert status == 1 and result["valid"] is False
    assert result["file_checksum_match"] is False
    assert "file_checksum" in result["failed_checks"]
    status, payload, _ = seeded("backup-drill", str(backup), "--checksum", "not-hex")
    assert status == 2 and payload["error"] == "bad_checksum"  # type: ignore[index]

    status, result, _ = _drill(seeded, backup, "--expect-schema", str(SCHEMA_VERSION))
    assert status == 0 and result["expected_schema_version"] == SCHEMA_VERSION
    status, result, _ = _drill(
        seeded, backup, "--expect-schema", str(SCHEMA_VERSION - 1), "--allow-drift"
    )
    assert status == 1 and result["valid"] is False
    assert "schema_matches_expected" in result["failed_checks"]
    status, payload, _ = seeded("backup-drill", str(backup), "--expect-schema=0")
    assert status == 2 and payload["error"] == "invalid_expected_schema"  # type: ignore[index]


def test_warnings_fail_only_under_strict(seeded: Runner, tmp_path: Path) -> None:
    backup = _backup(seeded, tmp_path)
    backup.chmod(0o644)
    status, result, _ = _drill(seeded, backup)
    assert status == 0 and result["valid"] is True
    assert result["warnings"] == ["backup_permissions"]
    status, result, _ = _drill(seeded, backup, "--strict")
    assert status == 1 and result["valid"] is True
    backup.chmod(0o600)

    sidecar = tmp_path / "backup.db-wal"
    sidecar.write_bytes(b"uncheckpointed pages")
    status, result, _ = _drill(seeded, backup)
    assert status == 0 and result["warnings"] == ["wal_sidecar"]
    status, _, _ = _drill(seeded, backup, "--strict")
    assert status == 1
    sidecar.unlink()
    assert _drill(seeded, backup, "--strict")[0] == 0


def test_backup_path_with_spaces_and_question_mark(seeded: Runner, tmp_path: Path) -> None:
    backup = _backup(seeded, tmp_path, "back up?.db")
    status, result, _ = _drill(seeded, backup)
    assert status == 0 and result["valid"] is True


def test_drill_is_a_read_for_roles(seeded: Runner, tmp_path: Path) -> None:
    """Like verify/health, not admin-only like restore/import."""
    assert (
        seeded("user", "add", "ADMIN1", "--name", "Ada", "--role", "admin", actor="ADMIN1")[0] == 0
    )
    assert (
        seeded("user", "add", "VIEWER1", "--name", "Vic", "--role", "viewer", actor="ADMIN1")[0]
        == 0
    )
    assert (
        seeded("user", "add", "OP1", "--name", "Op", "--role", "operator", actor="ADMIN1")[0] == 0
    )
    # Backup after the users exist, so the drill has no drift to
    # report and only the role decision decides the exit code.
    backup = tmp_path / "backup.db"
    assert seeded("backup", str(backup), actor="ADMIN1")[0] == 0
    # Viewer and operator may drill; restore would refuse both.
    assert seeded("backup-drill", str(backup), actor="VIEWER1")[0] == 0
    assert seeded("backup-drill", str(backup), actor="OP1")[0] == 0
    status, payload, _ = seeded("backup-drill", str(backup), actor="GHOST")
    assert status == 1 and payload["error"] == "unknown_actor"  # type: ignore[index]


def test_cli_surface_classification() -> None:
    assert_cli_surface(set(), {"backup-drill"})
    from solvara.cli import build_parser, leaf_commands
    from solvara.cli_mutating import ADMIN_ONLY, MUTATING

    leaves = leaf_commands(build_parser())
    assert "backup-drill" in leaves
    assert "backup-drill" not in MUTATING
    assert "backup-drill" not in ADMIN_ONLY
    # The pre-existing flat transfer leaves keep their shapes.
    for leaf in ("backup", "restore", "verify", "export", "import"):
        assert leaf in leaves
