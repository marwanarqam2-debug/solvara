"""Shared entity helpers: lookup, uniqueness, listing, creation.

Presentation specs live in ``entity_present``, lifecycle transitions
in ``entity_lifecycle`` and second-person dated decisions in
``entity_decisions``; all three are re-exported here so every entity
reports missing rows, duplicate codes and illegal transitions with
the same message shape and stable error codes.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence

from solvara.entity_decisions import (
    DatedDecision,
    activation_guard,
    confirmed_lifecycle,
    second_person_dated_status,
    two_state_status,
)
from solvara.entity_lifecycle import (
    _COLUMN_RE,
    DRAFT_LIFECYCLE,
    TransitionSpec,
    _require_coded_table,
    apply_status_change,
    approve_row,
    check_transition,
    lifecycle_status,
    require_second_person,
    require_status_change,
    set_status,
    transition_binder,
    transitioned,
    transitioner,
    update_row,
)
from solvara.entity_present import (
    CONFIRMED_SPEC_TAIL,
    SPEC_TAIL,
    WORK_CONTRACTOR_SPEC_HEAD,
    Field,
    Spec,
    bool_field,
    bp_field,
    cents_field,
    derived_presenter,
    formatted_field,
    grouped_rows,
    kw_field,
    kwh_field,
    milli_field,
    present,
    present_all,
    presenter,
    price_field,
    row_presenter,
)
from solvara.errors import ConflictError, NotFoundError, ValidationError
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.tables import CODED_TABLES
from solvara.timeutil import now_stamp
from solvara.validate import require_code

# Presentation, lifecycle and decision helpers re-exported for call sites.
__all__ = [
    "CONFIRMED_SPEC_TAIL",
    "DRAFT_LIFECYCLE",
    "SPEC_TAIL",
    "WORK_CONTRACTOR_SPEC_HEAD",
    "DatedDecision",
    "Field",
    "Spec",
    "TransitionSpec",
    "activation_guard",
    "apply_status_change",
    "approve_row",
    "bool_field",
    "bp_field",
    "cents_field",
    "check_transition",
    "confirmed_lifecycle",
    "derived_presenter",
    "formatted_field",
    "grouped_rows",
    "kw_field",
    "kwh_field",
    "lifecycle_status",
    "milli_field",
    "overlapping_code",
    "present",
    "present_all",
    "presenter",
    "price_field",
    "require_second_person",
    "require_status_change",
    "row_presenter",
    "second_person_dated_status",
    "set_status",
    "transition_binder",
    "transitioned",
    "transitioner",
    "two_state_status",
    "update_row",
]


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


def require_row_status(
    row: Row, expected: str, message: str, *, error_code: str = "bad_transition"
) -> Row:
    """Return ``row`` when it is in ``expected`` status, else conflict."""
    if row["status"] != expected:
        raise ConflictError(message, code=error_code)
    return row


# Join tail from a work order to its asset and site, shared by every
WORK_ASSET_SITE_JOINS = (
    " JOIN assets ON assets.id = work_orders.asset_id" " JOIN sites ON sites.id = assets.site_id"
)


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


# Tail for draft/confirmed/locked registers carrying confirmer stamps.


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
