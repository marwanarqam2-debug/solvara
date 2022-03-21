"""Shared entity helpers: presentation, lookup, uniqueness, transitions.

Each domain module declares a field spec — (payload key, source column
or callable) — instead of hand-writing a presenter dict per entity.
Lookup, duplicate-code and lifecycle checks also live here once, so
every entity reports missing rows, duplicate codes and illegal
transitions with the same message shape and stable error codes.
"""

from __future__ import annotations

from collections.abc import Callable

from solvara.errors import ConflictError, NotFoundError, ValidationError
from solvara.render import Payload
from solvara.store import Row, Store

Field = tuple[str, str | Callable[[Row], object]]
Spec = tuple[Field, ...]


def present(row: Row, spec: Spec) -> Payload:
    payload: Payload = {}
    for key, source in spec:
        payload[key] = source(row) if callable(source) else row[source]
    return payload


def present_all(rows: list[Row], spec: Spec) -> list[Payload]:
    return [present(row, spec) for row in rows]


# Tables whose rows carry a unique operator-facing code. SQL identifiers
# cannot be bound parameters, so the table name is checked against this
# closed allowlist before it is interpolated.
CODED_TABLES = frozenset(
    {
        "sites",
        "assets",
        "meters",
        "tariffs",
        "curtailments",
        "settlements",
        "work_orders",
        "permits",
        "inspections",
        "faults",
        "outages",
        "crew_members",
        "certifications",
        "shifts",
        "spare_parts",
        "dispatch_plans",
        "forecasts",
        "contracts",
        "billing_periods",
        "users",
    }
)


def require_row(row: Row | None, label: str, code: str, error_code: str | None = None) -> Row:
    """Return ``row`` or raise the entity's typed not-found error."""
    if row is None:
        raise NotFoundError(
            f"{label} not found: {code}",
            code=error_code or f"{label.replace(' ', '_')}_not_found",
        )
    return row


def require_unique_code(store: Store, table: str, code: str, label: str) -> None:
    """Refuse a code that already exists in ``table`` (allowlisted)."""
    if table not in CODED_TABLES:
        raise ValidationError(f"unknown coded table: {table}", code="unknown_table")
    if store.fetch_one(f"SELECT id FROM {table} WHERE code = ?", (code,)) is not None:  # noqa: S608
        raise ConflictError(f"{label} code already exists: {code}", code="duplicate_code")


def require_status_change(label: str, code: str, current: str, target: str) -> None:
    """Refuse a no-op status change; it is a conflict, not a success."""
    if target == current:
        raise ConflictError(f"{label} {code} is already {target}", code="already_in_status")


def check_transition(
    label: str,
    code: str,
    current: str,
    target: str,
    transitions: dict[str, tuple[str, ...]],
) -> None:
    """Enforce a lifecycle map, including the no-op case."""
    require_status_change(label, code, current, target)
    if target not in transitions[current]:
        raise ConflictError(
            f"{label} {code} cannot move from {current} to {target}",
            code="bad_transition",
        )
