"""Core commands: init, status, audit listing."""

from __future__ import annotations

import argparse
from typing import Any

from solvara import __version__
from solvara.render import Payload, table
from solvara.store import Store


def _init(args: argparse.Namespace, store: Store) -> tuple[Payload, list[str], int]:
    payload: Payload = {
        "database": str(store.path),
        "schema_version": store.schema_version(),
        "version": __version__,
    }
    return payload, [f"database ready at {store.path} (schema {store.schema_version()})"], 0


def _status(args: argparse.Namespace, store: Store) -> tuple[Payload, list[str], int]:
    counts = {name: store.count_rows(name) for name in store.table_names()}
    payload: Payload = {
        "version": __version__,
        "schema_version": store.schema_version(),
        "counts": counts,
    }
    lines = [f"solvara {__version__} schema {store.schema_version()}"]
    lines += [f"{name}: {count}" for name, count in counts.items()]
    return payload, lines, 0


def _audit(args: argparse.Namespace, store: Store) -> tuple[Payload, list[str], int]:
    rows = store.fetch_all(
        "SELECT * FROM audit_log"
        " WHERE (? IS NULL OR entity = ?)"
        " AND (? IS NULL OR entity_code = ?)"
        " ORDER BY id DESC LIMIT ?",
        (args.entity, args.entity, args.code, args.code, args.limit),
    )
    entries = [dict(row) for row in reversed(rows)]
    lines = table(
        entries,
        [
            ("id", "id"),
            ("at", "at"),
            ("actor", "actor"),
            ("action", "action"),
            ("entity", "entity"),
            ("entity_code", "code"),
            ("detail", "detail"),
        ],
    )
    return {"audit": entries, "count": len(entries)}, lines, 0


def register(sub: Any) -> None:
    init = sub.add_parser("init", help="create or migrate the database")
    init.set_defaults(handler=_init)
    status = sub.add_parser("status", help="version, schema and row counts")
    status.set_defaults(handler=_status)
    audit = sub.add_parser("audit", help="show the audit trail")
    audit.add_argument("--entity")
    audit.add_argument("--code")
    audit.add_argument("--limit", type=int, default=50)
    audit.set_defaults(handler=_audit)
