"""Shared entity helpers: lookup, uniqueness, listing, insertion.

Presentation lives in entity_present and lifecycle transitions in
entity_lifecycle; both are re-exported here so domain modules keep a
single import surface. Lookup, duplicate-code and listing checks live
here once, so every entity reports missing rows and duplicate codes
with the same message shape and stable error codes.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Sequence

from solvara.entity_decisions import (
    DatedDecision as DatedDecision,
)
from solvara.entity_decisions import (
    activation_guard as activation_guard,
)
from solvara.entity_decisions import (
    confirmed_lifecycle as confirmed_lifecycle,
)
from solvara.entity_decisions import (
    count_flag as count_flag,
)
from solvara.entity_decisions import (
    count_where as count_where,
)
from solvara.entity_decisions import (
    grouped_rows as grouped_rows,
)
from solvara.entity_decisions import (
    lifecycle_status as lifecycle_status,
)
from solvara.entity_decisions import (
    second_person_dated_status as second_person_dated_status,
)
from solvara.entity_decisions import (
    status_guard as status_guard,
)
from solvara.entity_decisions import (
    status_setter as status_setter,
)
from solvara.entity_decisions import (
    total_of as total_of,
)
from solvara.entity_decisions import (
    two_state_status as two_state_status,
)
from solvara.entity_lifecycle import (
    TransitionSpec as TransitionSpec,
)
from solvara.entity_lifecycle import (
    apply_status_change as apply_status_change,
)
from solvara.entity_lifecycle import (
    approve_row as approve_row,
)
from solvara.entity_lifecycle import (
    check_transition as check_transition,
)
from solvara.entity_lifecycle import (
    require_row_status as require_row_status,
)
from solvara.entity_lifecycle import (
    require_second_person as require_second_person,
)
from solvara.entity_lifecycle import (
    require_status_change as require_status_change,
)
from solvara.entity_lifecycle import (
    second_person as second_person,
)
from solvara.entity_lifecycle import (
    set_status as set_status,
)
from solvara.entity_lifecycle import (
    transition_binder as transition_binder,
)
from solvara.entity_lifecycle import (
    transitioned as transitioned,
)
from solvara.entity_lifecycle import (
    transitioner as transitioner,
)
from solvara.entity_lifecycle import (
    update_row as update_row,
)
from solvara.entity_present import (
    Field as Field,
)
from solvara.entity_present import (
    Spec as Spec,
)
from solvara.entity_present import (
    bool_field as bool_field,
)
from solvara.entity_present import (
    bp_field as bp_field,
)
from solvara.entity_present import (
    cents_field as cents_field,
)
from solvara.entity_present import (
    derived_presenter as derived_presenter,
)
from solvara.entity_present import (
    formatted_field as formatted_field,
)
from solvara.entity_present import (
    kg_field as kg_field,
)
from solvara.entity_present import (
    kw_field as kw_field,
)
from solvara.entity_present import (
    kwh_field as kwh_field,
)
from solvara.entity_present import (
    milli_field as milli_field,
)
from solvara.entity_present import (
    present as present,
)
from solvara.entity_present import (
    present_all as present_all,
)
from solvara.entity_present import (
    presenter as presenter,
)
from solvara.entity_present import (
    price_field as price_field,
)
from solvara.entity_present import (
    row_presenter as row_presenter,
)
from solvara.entity_present import (
    tenths_field as tenths_field,
)
from solvara.entity_present import (
    tonnes_field as tonnes_field,
)
from solvara.errors import ConflictError, NotFoundError, ValidationError
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.tables import CODED_TABLES
from solvara.timeutil import now_stamp
from solvara.validate import require_code

_COLUMN_RE = re.compile(r"^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)?$")


def _require_coded_table(table: str) -> None:
    """Refuse a table name outside the coded-table allowlist."""
    if table not in CODED_TABLES:
        raise ValidationError(f"unknown coded table: {table}", code="unknown_table")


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


def require_written(row: Row | None) -> Row:
    """Return a row just written in this transaction, or raise.

    The row was inserted or updated moments earlier under the same
    lock, so a missing row means the write path is broken, not that
    the operator named something unknown.
    """
    if row is None:  # pragma: no cover - row was just written in this transaction
        raise NotFoundError("record vanished after write", code="not_found")
    return row


def require_row(row: Row | None, label: str, code: str, error_code: str | None = None) -> Row:
    """Return ``row`` or raise the entity's typed not-found error."""
    if row is None:
        raise NotFoundError(
            f"{label} not found: {code}",
            code=error_code or f"{label.replace(' ', '_')}_not_found",
        )
    return row


def optional_fault_id(store: Store, fault_code: str | None) -> int | None:
    """Resolve an optional fault link to its id, typed not-found."""
    if fault_code is None:
        return None
    fault = store.fetch_one("SELECT id FROM faults WHERE code = ?", (fault_code,))
    if fault is None:
        raise ValidationError(f"fault {fault_code} not found", code="not_found")
    return int(fault["id"])


def require_unique_code(store: Store, table: str, code: str, label: str) -> None:
    """Refuse a code that already exists in ``table`` (allowlisted)."""
    _require_coded_table(table)
    if store.fetch_one(f"SELECT id FROM {table} WHERE code = ?", (code,)) is not None:  # noqa: S608
        raise ConflictError(f"{label} code already exists: {code}", code="duplicate_code")


def overlapping_code(
    store: Store,
    table: str,
    *,
    equals: dict[str, object],
    statuses: tuple[str, ...],
    row: Row,
    start_column: str = "starts_on",
    end_column: str = "ends_on",
) -> str | None:
    """Code of a live row whose date range overlaps [starts, ends).

    Equality filters and range columns are literal identifiers from
    call sites, checked against the coded-table allowlist and the
    column pattern; every value is a bound parameter.
    """
    _require_coded_table(table)
    columns = [*equals, start_column, end_column]
    if not all(_COLUMN_RE.match(column) for column in columns):
        raise ValidationError("unknown overlap column", code="unknown_column")
    clauses = [f"{column} = ?" for column in equals]
    placeholders = ", ".join("?" for _ in statuses)
    clauses.append(f"status IN ({placeholders})")
    clauses.append(f"{start_column} < ? AND ? < {end_column}")
    clauses.append("id != ?")
    params: list[object] = [
        *equals.values(),
        *statuses,
        row[end_column],
        row[start_column],
        row["id"],
    ]
    found = store.fetch_one(
        f"SELECT code FROM {table} WHERE {' AND '.join(clauses)} LIMIT 1",  # noqa: S608
        params,
    )
    return str(found["code"]) if found is not None else None


def insert_coded_row(
    store: Store,
    actor: str,
    *,
    table: str,
    values: dict[str, object],
    audit_action: str,
    entity: str,
    detail: str = "",
    stamps: tuple[str, ...] = ("created_at", "updated_at"),
) -> None:
    """Insert one coded register row and audit it, inside the caller's tx.

    Column names are literal identifiers from call sites, checked
    against the coded-table allowlist and the column pattern; values
    are bound parameters. Stamp columns are supplied here so every
    register row is stamped identically; ``stamps`` names the ones
    the table carries (some registers have ``created_at`` only).
    """
    _require_coded_table(table)
    if not all(_COLUMN_RE.match(column) for column in (*values, *stamps)):
        raise ValidationError("unknown insert column", code="unknown_column")
    stamp = now_stamp()
    columns = [*values, *stamps]
    placeholders = ", ".join("?" for _ in columns)
    store.execute(
        f"INSERT INTO {table}({', '.join(columns)}) VALUES ({placeholders})",  # noqa: S608
        (*values.values(), *(stamp for _ in stamps)),
    )
    store.audit(actor, audit_action, entity, str(values["code"]), detail)


def create_row(
    store: Store,
    actor: str,
    *,
    table: str,
    label: str,
    values: dict[str, object],
    audit_action: str,
    entity: str,
    detail: str = "",
    lookup: Callable[[Store, str], Row] | None = None,
    spec: Spec | None = None,
    present_row: Callable[[Store, str], Payload] | None = None,
    stamps: tuple[str, ...] = ("created_at", "updated_at"),
) -> Payload:
    """Unique-check, insert, audit and present one coded row.

    Runs inside the caller's transaction, after the caller has
    resolved references and guards, so error precedence and the
    check-then-write atomicity of each ``add_*`` are unchanged.
    """
    require_unique_code(store, table, str(values["code"]), label)
    insert_coded_row(
        store,
        actor,
        table=table,
        values=values,
        audit_action=audit_action,
        entity=entity,
        detail=detail,
        stamps=stamps,
    )
    if present_row is not None:
        return present_row(store, str(values["code"]))
    if lookup is None or spec is None:  # pragma: no cover - call-site contract
        raise ValidationError("create_row needs a presenter", code="unknown_presenter")
    return present(lookup(store, str(values["code"])), spec)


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


# Presentation tail shared by coded registers carrying note/created_at.
SPEC_TAIL: Spec = ("note", "created_at")

# Tail for draft/confirmed/locked registers carrying confirmer stamps.
CONFIRMED_SPEC_TAIL: Spec = ("status", "created_by", "confirmed_by", "confirmed_on", *SPEC_TAIL)


def presenting_lister(
    name: str,
    select: str,
    spec: Spec,
    order_by: str,
    filter_defs: Sequence[FilterDef],
    get_one: Callable[[Store, str], Payload],
) -> Callable[..., list[Payload]]:
    """Listing whose rows are re-presented through ``get_one``.

    For registers whose presentation derives totals the base select
    cannot carry (carbon projects, electrolysers, storage vessels,
    offtake contracts): the declarative lister filters, then each
    surviving code is presented exactly as ``show`` presents it, so
    list and show can never disagree.
    """
    base = lister(name, select, spec, order_by, filter_defs)

    def listing(store: Store, **kwargs: str | None) -> list[Payload]:
        return [get_one(store, str(row["code"])) for row in base(store, **kwargs)]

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


# Lifecycle shared by draft-first agreements: contracts and grid
# connection agreements move through exactly these states.
DRAFT_LIFECYCLE: dict[str, tuple[str, ...]] = {
    "draft": ("active", "terminated"),
    "active": ("suspended", "expired", "terminated"),
    "suspended": ("active", "terminated"),
    "expired": (),
    "terminated": (),
}

# Further lifecycles shared verbatim by several registers, declared
# once so a state-machine change cannot drift between domains that
# promise the same moves (plots/portfolios/plants/stations, verified
# readings, planned equipment, confirmed ledgers, work orders).
DRAFT_ACTIVE_LIFECYCLE: dict[str, tuple[str, ...]] = {
    "draft": ("active", "retired"),
    "active": ("suspended", "retired"),
    "suspended": ("active", "retired"),
    "retired": (),
}
RECORDED_VERIFIED_LIFECYCLE: dict[str, tuple[str, ...]] = {
    "recorded": ("verified", "void"),
    "verified": (),
    "void": (),
}
PLANNED_ACTIVE_LIFECYCLE: dict[str, tuple[str, ...]] = {
    "planned": ("active", "retired"),
    "active": ("maintenance", "retired"),
    "maintenance": ("active", "retired"),
    "retired": (),
}
ACTIVE_SUSPENDED_LIFECYCLE: dict[str, tuple[str, ...]] = {
    "active": ("suspended", "terminated"),
    "suspended": ("active", "terminated"),
    "terminated": (),
}
CONFIRMED_LOCKED_LIFECYCLE: dict[str, tuple[str, ...]] = {
    "draft": ("confirmed",),
    "confirmed": ("locked",),
    "locked": (),
}
CONFIRMED_SETTLED_LIFECYCLE: dict[str, tuple[str, ...]] = {
    "draft": ("confirmed", "void"),
    "confirmed": ("settled", "void"),
    "settled": (),
    "void": (),
}
CONFIRMED_VOID_LIFECYCLE: dict[str, tuple[str, ...]] = {
    "draft": ("confirmed", "void"),
    "confirmed": (),
    "void": (),
}
PLANNED_WORK_LIFECYCLE: dict[str, tuple[str, ...]] = {
    "planned": ("approved", "cancelled"),
    "approved": ("in_progress", "cancelled"),
    "in_progress": ("completed", "cancelled"),
    "completed": (),
    "cancelled": (),
}


# Presentation head for rows presented with their work order,
# contractor, asset and site codes (assignments, cost entries).
WORK_CONTRACTOR_SPEC_HEAD: Spec = (
    "code",
    ("work_order", "work_order_code"),
    ("contractor", "contractor_code"),
    ("asset", "asset_code"),
    ("site", "site_code"),
)
WORK_ASSET_SITE_JOINS = (
    " JOIN assets ON assets.id = work_orders.asset_id" " JOIN sites ON sites.id = assets.site_id"
)
