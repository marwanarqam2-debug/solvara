"""Shared CLI handler shapes so each cli_* module stays a thin wiring layer."""

from __future__ import annotations

from collections.abc import Callable

from solvara.render import Payload, kv, table
from solvara.validate import require_actor

Columns = list[tuple[str, str]]


def listing(key: str, rows: list[Payload], columns: Columns) -> tuple[Payload, list[str], int]:
    return {key: rows, "count": len(rows)}, table(rows, columns), 0


def showing(key: str, row: Payload, keys: Columns) -> tuple[Payload, list[str], int]:
    return {key: row}, kv(row, keys), 0


def status_change(
    key: str,
    actor: str,
    change: Callable[[str], Payload],
) -> tuple[Payload, list[str], int]:
    row = change(require_actor(actor))
    return {key: row}, [f"{row['code']} is now {row['status']}"], 0
