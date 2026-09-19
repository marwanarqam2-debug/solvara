"""Canonical manifest of one database, for backup-drill comparison.

A manifest is everything a restore drill needs to say about a
database without trusting it: schema version, the table set, the
per-table row counts, a checksum of the table contents, and the
schema-object set (tables, indexes, triggers, views with their
definitions). The live database and the scratch-restored backup are
both reduced to manifests by this one reader, so the comparison in
``backup_drill`` is between like and like.

The contents checksum is canonical in a way the export checksum is
not required to be: rows are encoded with their value types tagged
(so integer ``1``, real ``1.0`` and text ``"1"`` differ), blobs are
hex-encoded, and the encoded rows are sorted before hashing, so
physical row order -- which a vacuum, a reinsert or a page split
may legitimately change -- never masquerades as data drift. Only
registered tables are read, through ``sqlident``; an unregistered
table in a backup is reported by name from ``sqlite_master`` and
never queried, because its name is attacker-controlled text as far
as SQL construction is concerned.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from dataclasses import dataclass, field

from solvara import sqlident
from solvara.tables import TABLE_ORDER

# Diff lists in a drill payload are capped so a wildly divergent
# backup (an older schema missing a hundred objects) stays a
# readable answer; the uncapped counts ride alongside.
DIFF_CAP = 50


@dataclass(frozen=True)
class Manifest:
    """One database reduced to comparable facts."""

    schema_version: int
    tables: tuple[str, ...]
    counts: dict[str, int]
    checksum: str
    objects: dict[str, str] = field(default_factory=dict)

    @property
    def total_rows(self) -> int:
        return sum(self.counts.values())

    @property
    def registered_missing(self) -> list[str]:
        """Registered tables absent from this database, in registry order."""
        present = set(self.tables)
        return [name for name in TABLE_ORDER if name not in present]

    @property
    def unregistered(self) -> list[str]:
        """Tables present that this build does not know, sorted."""
        return sorted(set(self.tables) - set(TABLE_ORDER))


def _encode_value(value: object) -> list[object]:
    """One cell as a type-tagged JSON value; blobs become hex text."""
    if value is None:
        return ["null", None]
    if isinstance(value, bool):  # sqlite never returns bool; be exact anyway
        return ["bool", value]
    if isinstance(value, int):
        return ["int", value]
    if isinstance(value, float):
        # repr keeps 1.0 distinct from 1 and is exact for doubles;
        # SQLite stores NaN as NULL, so no non-finite text can occur.
        return ["real", repr(value)]
    if isinstance(value, bytes):
        return ["blob", value.hex()]
    return ["text", str(value)]


def _encode_row(row: sqlite3.Row) -> str:
    encoded = {key: _encode_value(row[key]) for key in row.keys()}  # noqa: SIM118
    return json.dumps(encoded, sort_keys=True, separators=(",", ":"))


def _table_checksum(conn: sqlite3.Connection, tables: set[str]) -> tuple[dict[str, int], str]:
    """Row counts and the canonical contents checksum, one pass."""
    counts: dict[str, int] = {}
    digest = hashlib.sha256()
    for name in TABLE_ORDER:
        if name not in tables:
            continue
        rows = conn.execute(sqlident.select_all_sql(name)).fetchall()
        counts[name] = len(rows)
        digest.update(name.encode())
        digest.update(b"\0")
        for encoded in sorted(_encode_row(row) for row in rows):
            digest.update(encoded.encode())
            digest.update(b"\n")
    return counts, digest.hexdigest()


def _objects(conn: sqlite3.Connection) -> dict[str, str]:
    """Schema objects as ``type:name`` -> hash of the normalised SQL.

    Two databases at the same schema version must carry the same
    objects with the same definitions; a dropped index or a
    hand-edited table definition is drift even when every row
    count still matches. Whitespace is collapsed so a definition
    re-wrapped by a migration tool does not read as a change.
    """
    objects: dict[str, str] = {}
    rows = conn.execute(
        "SELECT type, name, sql FROM sqlite_master"
        " WHERE name NOT LIKE 'sqlite_%' ORDER BY type, name"
    ).fetchall()
    for row in rows:
        normalised = " ".join(str(row["sql"] or "").split())
        objects[f"{row['type']}:{row['name']}"] = hashlib.sha256(normalised.encode()).hexdigest()
    return objects


def read_manifest(conn: sqlite3.Connection) -> Manifest:
    """Reduce an open database connection to its manifest.

    Read-only: every statement is a SELECT or a PRAGMA read. The
    caller owns the connection and its row factory must yield
    ``sqlite3.Row`` (both ``Store`` and the drill's scratch probe
    arrange that). Raises ``sqlite3.Error`` on a malformed file;
    translating that into a drill answer is the caller's job.
    """
    version = int(conn.execute("PRAGMA user_version").fetchone()[0])
    tables = tuple(
        str(row[0])
        for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table'"
            " AND name NOT LIKE 'sqlite_%' ORDER BY name"
        ).fetchall()
    )
    counts, checksum = _table_checksum(conn, set(tables))
    return Manifest(
        schema_version=version,
        tables=tables,
        counts=counts,
        checksum=checksum,
        objects=_objects(conn),
    )


def _capped(names: list[str]) -> tuple[list[str], int]:
    return names[:DIFF_CAP], len(names)


def compare_manifests(backup: Manifest, live: Manifest) -> dict[str, object]:
    """The live-comparison fragment of a drill payload.

    Everything here is a statement about the backup *relative to
    the live database*: tables only one side has, per-table count
    differences, contents-checksum equality and schema-object
    differences. Whether a difference fails the drill or is
    reported as tolerated drift is the caller's policy, not this
    function's.
    """
    backup_tables, live_tables = set(backup.tables), set(live.tables)
    missing, missing_count = _capped(sorted(live_tables - backup_tables))
    extra, extra_count = _capped(sorted(backup_tables - live_tables))
    mismatched = [
        {
            "table": name,
            "backup_rows": backup.counts.get(name, 0),
            "live_rows": live.counts.get(name, 0),
        }
        for name in TABLE_ORDER
        if backup.counts.get(name, 0) != live.counts.get(name, 0)
    ]
    backup_objects, live_objects = set(backup.objects), set(live.objects)
    missing_objects, missing_object_count = _capped(sorted(live_objects - backup_objects))
    extra_objects, extra_object_count = _capped(sorted(backup_objects - live_objects))
    changed_objects, changed_object_count = _capped(
        sorted(
            name
            for name in backup_objects & live_objects
            if backup.objects[name] != live.objects[name]
        )
    )
    return {
        "missing_tables": missing,
        "missing_table_count": missing_count,
        "extra_tables": extra,
        "extra_table_count": extra_count,
        "mismatched_tables": mismatched,
        "mismatched_table_count": len(mismatched),
        "manifest_checksum_match": backup.checksum == live.checksum,
        "schema_objects_match": backup.objects == live.objects,
        "missing_objects": missing_objects,
        "missing_object_count": missing_object_count,
        "extra_objects": extra_objects,
        "extra_object_count": extra_object_count,
        "changed_objects": changed_objects,
        "changed_object_count": changed_object_count,
    }
