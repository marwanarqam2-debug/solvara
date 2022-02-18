"""Shared entity presentation: one home for row-to-payload mapping.

Each domain module declares a field spec — (payload key, source column
or callable) — instead of hand-writing a presenter dict per entity.
"""

from __future__ import annotations

from collections.abc import Callable

from solvara.render import Payload
from solvara.store import Row

Field = tuple[str, str | Callable[[Row], object]]
Spec = tuple[Field, ...]


def present(row: Row, spec: Spec) -> Payload:
    payload: Payload = {}
    for key, source in spec:
        payload[key] = source(row) if callable(source) else row[source]
    return payload


def present_all(rows: list[Row], spec: Spec) -> list[Payload]:
    return [present(row, spec) for row in rows]
