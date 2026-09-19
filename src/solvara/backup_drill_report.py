"""Drill report assembly: probed facts in, payload and checks out.

The seam between probing a scratch restore (``backup_scratch``)
and answering the operator. Every check carries a scope:
``backup``-scope failures mean the file is not a sound,
restorable Solvara backup and always fail the drill; ``live``-
scope failures mean the backup differs from the live database as
it stands now, so ``--allow-drift`` reports them as drift without
failing while the default fails on any mismatch. Warnings are
listed separately and fail only under ``--strict`` in the CLI
handler, as in ``health``.
"""

from __future__ import annotations

from pathlib import Path

from solvara.backup_manifest import Manifest, compare_manifests
from solvara.render import Payload
from solvara.schema import SCHEMA_VERSION

_SAMPLE_CAP = 20


def drill_check(name: str, scope: str, status: str, detail: str) -> Payload:
    """One named drill check, in the shape ``health`` checks use."""
    return {"name": name, "scope": scope, "status": status, "detail": detail}


def _comparison_checks(
    manifest: Manifest | None, comparison: dict[str, object], manifest_error: str
) -> list[Payload]:
    """Live-scope checks from the manifest comparison."""
    if manifest is None:
        detail = f"backup manifest unreadable: {manifest_error}"
        return [
            drill_check(name, "live", "fail", detail)
            for name in ("table_set", "row_counts", "manifest_checksum", "schema_objects")
        ]
    return [
        drill_check(
            "table_set",
            "live",
            "pass"
            if not comparison["missing_table_count"] and not comparison["extra_table_count"]
            else "fail",
            f"{comparison['missing_table_count']} tables only in live, "
            f"{comparison['extra_table_count']} only in backup",
        ),
        drill_check(
            "row_counts",
            "live",
            "pass" if not comparison["mismatched_table_count"] else "fail",
            f"{comparison['mismatched_table_count']} tables with differing row counts",
        ),
        drill_check(
            "manifest_checksum",
            "live",
            "pass" if comparison["manifest_checksum_match"] else "fail",
            "backup contents checksum matches live"
            if comparison["manifest_checksum_match"]
            else "backup contents checksum differs from live",
        ),
        drill_check(
            "schema_objects",
            "live",
            "pass" if comparison["schema_objects_match"] else "fail",
            "schema objects identical to live"
            if comparison["schema_objects_match"]
            else f"{comparison['missing_object_count']} objects only in live, "
            f"{comparison['extra_object_count']} only in backup, "
            f"{comparison['changed_object_count']} changed",
        ),
    ]


def _empty_comparison(live: Manifest) -> dict[str, object]:
    """Comparison fragment when the backup manifest could not be read."""
    return {
        "missing_tables": sorted(live.tables)[:50],
        "missing_table_count": len(live.tables),
        "extra_tables": [],
        "extra_table_count": 0,
        "mismatched_tables": [],
        "mismatched_table_count": 0,
        "manifest_checksum_match": False,
        "schema_objects_match": False,
        "missing_objects": sorted(live.objects)[:50],
        "missing_object_count": len(live.objects),
        "extra_objects": [],
        "extra_object_count": 0,
        "changed_objects": [],
        "changed_object_count": 0,
    }


def assemble_payload(
    *,
    path: Path,
    size: int,
    file_sha256: str,
    scratch_sha256: str,
    expected_sha256: str,
    expected_schema: int | None,
    allow_drift: bool,
    live: Manifest,
    manifest: Manifest | None,
    manifest_error: str,
    probed_schema_version: int | None,
    integrity_messages: list[str],
    fk_rows: list[Payload],
    migration: Payload,
    registered: Payload | None,
    migrated_to: int | None,
    checks: list[Payload],
) -> Payload:
    """Build the drill payload and its check list from probed facts."""
    checks = list(checks)
    integrity_ok = integrity_messages == ["ok"]
    version = manifest.schema_version if manifest is not None else probed_schema_version
    checks.append(
        drill_check(
            "restore_copy",
            "backup",
            "pass" if file_sha256 == scratch_sha256 else "fail",
            "scratch copy is byte-identical to the backup file"
            if file_sha256 == scratch_sha256
            else "scratch copy differs from the backup file (source changed during drill?)",
        )
    )
    if expected_sha256:
        match = expected_sha256 == file_sha256
        checks.append(
            drill_check(
                "file_checksum",
                "backup",
                "pass" if match else "fail",
                "backup file SHA-256 matches the expected digest"
                if match
                else "backup file SHA-256 does not match the expected digest",
            )
        )
    first_integrity = integrity_messages[0] if integrity_messages else "no answer"
    checks.append(
        drill_check(
            "integrity",
            "backup",
            "pass" if integrity_ok else "fail",
            f"SQLite integrity_check: {first_integrity}",
        )
    )
    checks.append(
        drill_check(
            "foreign_keys",
            "backup",
            "pass" if not fk_rows else "fail",
            f"foreign_key_check failed: {fk_rows[0]['error']}"
            if fk_rows and "error" in fk_rows[0]
            else f"{len(fk_rows)} foreign-key violations in the restored copy",
        )
    )
    checks.append(
        drill_check(
            "manifest_read",
            "backup",
            "pass" if manifest is not None else "fail",
            "scratch manifest read"
            if manifest is not None
            else f"scratch manifest unreadable: {manifest_error}",
        )
    )
    supported = version is not None and 1 <= version <= SCHEMA_VERSION
    checks.append(
        drill_check(
            "schema_supported",
            "backup",
            "pass" if supported else "fail",
            f"backup schema {version}, this build supports 1..{SCHEMA_VERSION}",
        )
    )
    if expected_schema is not None:
        checks.append(
            drill_check(
                "schema_matches_expected",
                "backup",
                "pass" if version == expected_schema else "fail",
                f"backup schema {version}, expected {expected_schema}",
            )
        )
    checks.append(
        drill_check(
            "schema_matches_live",
            "live",
            "pass" if version == live.schema_version else "fail",
            f"backup schema {version}, live schema {live.schema_version}",
        )
    )
    checks.append(migration)
    if registered is not None:
        checks.append(registered)
    comparison = (
        compare_manifests(manifest, live) if manifest is not None else _empty_comparison(live)
    )
    checks.extend(_comparison_checks(manifest, comparison, manifest_error))
    failed = [str(c["name"]) for c in checks if c["status"] == "fail" and c["scope"] == "backup"]
    drift = [str(c["name"]) for c in checks if c["status"] == "fail" and c["scope"] == "live"]
    warnings = [str(c["name"]) for c in checks if c["status"] == "warn"]
    return {
        "path": str(path),
        "bytes": size,
        "file_sha256": file_sha256,
        "expected_sha256": expected_sha256 or None,
        "file_checksum_match": expected_sha256 == file_sha256 if expected_sha256 else None,
        "schema_version": version,
        "live_schema_version": live.schema_version,
        "expected_schema_version": expected_schema,
        "schema_match": version == live.schema_version,
        "tool_schema_version": SCHEMA_VERSION,
        "migrated_to": migrated_to,
        "integrity": first_integrity,
        "integrity_messages": integrity_messages[:_SAMPLE_CAP],
        "foreign_key_violations": len(fk_rows),
        "foreign_key_violation_rows": fk_rows[:_SAMPLE_CAP],
        "table_count": len(manifest.tables) if manifest is not None else 0,
        "live_table_count": len(live.tables),
        "counts": manifest.counts if manifest is not None else {},
        "live_counts": live.counts,
        "total_rows": manifest.total_rows if manifest is not None else 0,
        "live_total_rows": live.total_rows,
        "manifest_checksum": manifest.checksum if manifest is not None else None,
        "live_manifest_checksum": live.checksum,
        **comparison,
        "checks": checks,
        "failed_checks": failed,
        "drift": drift,
        "warnings": warnings,
        "allow_drift": allow_drift,
        "valid": not failed and (allow_drift or not drift),
    }
