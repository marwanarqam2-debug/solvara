"""Shared entity helpers: presentation, lookup, uniqueness, transitions.

Each domain module declares a field spec — (payload key, source column
or callable) — instead of hand-writing a presenter dict per entity.
Lookup, duplicate-code and lifecycle checks also live here once, so
every entity reports missing rows, duplicate codes and illegal
transitions with the same message shape and stable error codes.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Sequence

from solvara.errors import ConflictError, NotFoundError, ValidationError
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.validate import require_code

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
        "stock_movements",
        "dispatch_plans",
        "forecasts",
        "contracts",
        "billing_periods",
        "decommission_plans",
        "users",
    }
)


def row_lookup(
    select: str, table: str, label: str, error_code: str | None = None
) -> Callable[[Store, str], Row]:
    """Build the coded-row lookup for one entity from its SELECT.

    The table name is interpolated into SQL, so it must be on the
    coded-table allowlist; the code itself is always a bound parameter
    validated by ``require_code``.
    """
    if table not in CODED_TABLES:
        raise ValueError(f"table {table} is not a coded table")

    def lookup(store: Store, code: str) -> Row:
        row = store.fetch_one(f"{select} WHERE {table}.code = ?", (require_code(code),))
        return require_row(row, label, code, error_code)

    return lookup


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


_COLUMN_RE = re.compile(r"^[a-z_]+(\.[a-z_]+)?$")


def list_filtered(
    store: Store,
    select: str,
    spec: Spec,
    order_by: str,
    filters: Sequence[tuple[str, object]],
) -> list[Payload]:
    """List rows with optional equality filters, presented via ``spec``.

    Filter columns are literal ``table.column`` names from call sites,
    checked against a closed identifier pattern; values are always
    bound parameters, with None meaning "no filter" via the nullable
    parameter idiom. ``select`` and ``order_by`` are fixed literals in
    the calling module, never user input.
    """
    clauses: list[str] = []
    params: list[object] = []
    for column, value in filters:
        if not _COLUMN_RE.match(column):
            raise ValidationError(f"unknown filter column: {column}", code="unknown_column")
        clauses.append(f"(? IS NULL OR {column} = ?)")
        params.extend((value, value))
    where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = store.fetch_all(f"{select}{where} ORDER BY {order_by}", params)
    return present_all(rows, spec)


FilterDef = tuple[str, str, Callable[[str | None], str | None]]


def lister(
    name: str,
    select: str,
    spec: Spec,
    order_by: str,
    filter_defs: Sequence[FilterDef],
) -> Callable[..., list[Payload]]:
    """Build a listing function from a declaration.

    Each filter definition is (parameter name, literal column,
    validator). The generated function takes the store plus those
    parameters as optional keyword arguments, validates each value,
    and refuses unknown parameters instead of ignoring them. Domain
    modules declare their listings as data, like CLI registration.
    """
    known = {param for param, _, _ in filter_defs}

    def listing(store: Store, **kwargs: str | None) -> list[Payload]:
        unknown = sorted(set(kwargs) - known)
        if unknown:
            raise ValidationError(
                f"unknown listing filter: {', '.join(unknown)}", code="unknown_filter"
            )
        filters = [(column, validate(kwargs.get(param))) for param, column, validate in filter_defs]
        return list_filtered(store, select, spec, order_by, filters)

    listing.__name__ = name
    listing.__qualname__ = name
    return listing


# Tables whose rows belong to one asset and are looked up by code with
# the asset code joined in for presentation.
ASSET_TABLES = frozenset({"work_orders", "permits", "inspections", "faults", "outages"})


def asset_entity_row(store: Store, table: str, code: str, label: str) -> Row:
    """Fetch an asset-owned row by code, or raise its not-found error."""
    if table not in ASSET_TABLES:
        raise ValidationError(f"unknown asset table: {table}", code="unknown_table")
    row = store.fetch_one(
        f"SELECT {table}.*, assets.code AS asset_code FROM {table}"  # noqa: S608
        f" JOIN assets ON assets.id = {table}.asset_id WHERE {table}.code = ?",
        (require_code(code),),
    )
    return require_row(row, label, code, f"{label}_not_found")
