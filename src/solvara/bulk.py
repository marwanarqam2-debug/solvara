"""Bulk CSV import with per-row typed failures.

Field data arrives in spreadsheets, not one command at a time. A
bulk import runs in one transaction with a savepoint per row: good
rows land, bad rows roll back to their savepoint and are reported
with their line number and the domain error code, and the answer is
partial (exit 1 at the CLI) whenever any row failed. Nothing is
silently skipped and a bad row never poisons its neighbours.
Supported kinds: meter readings and telemetry samples, the two
high-volume feeds.
"""

from __future__ import annotations

import csv
import io
from collections.abc import Callable
from pathlib import Path

from solvara.errors import SolvaraError, ValidationError
from solvara.metering import add_reading
from solvara.render import Payload
from solvara.store import Store
from solvara.telemetry import record_sample
from solvara.units import parse_energy_wh, parse_milliunits

BULK_KINDS = ("readings", "samples")
_COLUMNS: dict[str, tuple[str, ...]] = {
    "readings": ("meter", "at", "cumulative_kwh"),
    "samples": ("channel", "at", "value"),
}
_MAX_ROWS = 10_000


def _import_reading(store: Store, actor: str, row: dict[str, str]) -> None:
    add_reading(
        store,
        actor,
        meter_code=row["meter"],
        at=row["at"],
        cumulative_wh=parse_energy_wh(row["cumulative_kwh"], "cumulative_kwh"),
        quality=row.get("quality") or "actual",
        is_reset=(row.get("is_reset") or "").lower() in ("1", "true", "yes"),
        note=row.get("note") or "",
    )


def _import_sample(store: Store, actor: str, row: dict[str, str]) -> None:
    record_sample(
        store,
        actor,
        channel_code=row["channel"],
        at=row["at"],
        value_milli=parse_milliunits(row["value"], "value"),
        quality=row.get("quality") or "good",
        source=row.get("source") or "",
    )


_IMPORTERS: dict[str, Callable[[Store, str, dict[str, str]], None]] = {
    "readings": _import_reading,
    "samples": _import_sample,
}


def parse_csv(text: str, kind: str) -> list[tuple[int, dict[str, str]]]:
    """Parse CSV text into (line_number, row) pairs, header checked."""
    if kind not in BULK_KINDS:
        raise ValidationError(f"unknown bulk kind {kind!r}", code="bad_kind")
    reader = csv.DictReader(io.StringIO(text))
    if reader.fieldnames is None:
        raise ValidationError("bulk file has no header row", code="bad_csv")
    header = [name.strip() for name in reader.fieldnames]
    missing = [column for column in _COLUMNS[kind] if column not in header]
    if missing:
        raise ValidationError(
            f"bulk {kind} file is missing columns: {', '.join(missing)}",
            code="bad_csv",
        )
    rows: list[tuple[int, dict[str, str]]] = []
    for line_number, raw in enumerate(reader, start=2):
        row = {
            (key or "").strip(): (value or "").strip()
            for key, value in raw.items()
            if key is not None
        }
        if not any(row.values()):
            continue
        rows.append((line_number, row))
    if len(rows) > _MAX_ROWS:
        raise ValidationError(
            f"bulk file has {len(rows)} rows; the limit is {_MAX_ROWS}",
            code="too_many_rows",
        )
    return rows


def import_rows(
    store: Store, actor: str, *, kind: str, rows: list[tuple[int, dict[str, str]]]
) -> Payload:
    """Import parsed rows, one savepoint each, failures itemised."""
    importer = _IMPORTERS[kind]
    imported = 0
    failures: list[Payload] = []
    with store.transaction():
        for line_number, row in rows:
            store.execute("SAVEPOINT bulk_row")
            try:
                importer(store, actor, row)
            except SolvaraError as exc:
                store.execute("ROLLBACK TO bulk_row")
                store.execute("RELEASE bulk_row")
                failures.append({"line": line_number, "error": exc.code, "message": str(exc)})
            else:
                store.execute("RELEASE bulk_row")
                imported += 1
        store.audit(
            actor,
            "bulk.import",
            "bulk",
            kind,
            f"imported={imported} failed={len(failures)}",
        )
    return {
        "kind": kind,
        "rows": len(rows),
        "imported": imported,
        "failed": len(failures),
        "failures": failures,
        "partial": bool(failures),
    }


def import_file(store: Store, actor: str, *, kind: str, path: str) -> Payload:
    file_path = Path(path)
    if not file_path.is_file():
        raise ValidationError(f"bulk file {path} does not exist", code="not_found")
    rows = parse_csv(file_path.read_text(encoding="utf-8"), kind)
    result = import_rows(store, actor, kind=kind, rows=rows)
    result["path"] = path
    return result
