"""Shared entity helpers: lookup, uniqueness, listing, insertion.

Presentation lives in entity_present, lifecycle transitions in
entity_lifecycle and dated decisions in entity_decisions; the names
domain modules use through this module are re-exported grouped by
defining module below, not one import statement per name.
Lookup, duplicate-code and listing checks live
here once, so every entity reports missing rows and duplicate codes
with the same message shape and stable error codes.
"""

# Grouped re-exports below are kept
# grouped by defining module; isort would split aliased imports
# back into one statement per name.
from __future__ import annotations  # noqa: I001

from collections.abc import Callable, Sequence

from solvara.entity_decisions import (
    DatedDecision as DatedDecision,
    activation_guard as activation_guard,
    confirmed_lifecycle as confirmed_lifecycle,
    count_flag as count_flag,
    count_where as count_where,
    grouped_rows as grouped_rows,
    lifecycle_status as lifecycle_status,
    require_no_blockers as require_no_blockers,
    second_person_dated_status as second_person_dated_status,
    status_guard as status_guard,
    status_setter as status_setter,
    total_of as total_of,
    two_state_status as two_state_status,
)
from solvara.entity_lifecycle import (
    ACTIVE_SUSPENDED_STATUSES as ACTIVE_SUSPENDED_STATUSES,
    CONFIRMED_LOCKED_STATUSES as CONFIRMED_LOCKED_STATUSES,
    CONFIRMED_SETTLED_STATUSES as CONFIRMED_SETTLED_STATUSES,
    CONFIRMED_VOID_STATUSES as CONFIRMED_VOID_STATUSES,
    DRAFT_ACTIVE_STATUSES as DRAFT_ACTIVE_STATUSES,
    DRAFT_STATUSES as DRAFT_STATUSES,
    PLANNED_STATUSES as PLANNED_STATUSES,
    PLANNED_TRANSITIONS as PLANNED_TRANSITIONS,
    PLANNED_WORK_STATUSES as PLANNED_WORK_STATUSES,
    RECORDED_VERIFIED_STATUSES as RECORDED_VERIFIED_STATUSES,
    ACTIVE_SUSPENDED_LIFECYCLE as ACTIVE_SUSPENDED_LIFECYCLE,
    CONFIRMED_LOCKED_LIFECYCLE as CONFIRMED_LOCKED_LIFECYCLE,
    CONFIRMED_SETTLED_LIFECYCLE as CONFIRMED_SETTLED_LIFECYCLE,
    CONFIRMED_VOID_LIFECYCLE as CONFIRMED_VOID_LIFECYCLE,
    DRAFT_ACTIVE_LIFECYCLE as DRAFT_ACTIVE_LIFECYCLE,
    DRAFT_LIFECYCLE as DRAFT_LIFECYCLE,
    PLANNED_ACTIVE_LIFECYCLE as PLANNED_ACTIVE_LIFECYCLE,
    PLANNED_WORK_LIFECYCLE as PLANNED_WORK_LIFECYCLE,
    RECORDED_VERIFIED_LIFECYCLE as RECORDED_VERIFIED_LIFECYCLE,
    TransitionSpec as TransitionSpec,
    apply_status_change as apply_status_change,
    approve_row as approve_row,
    check_transition as check_transition,
    require_row_status as require_row_status,
    require_second_person as require_second_person,
    require_status_change as require_status_change,
    second_person as second_person,
    set_status as set_status,
    transition_binder as transition_binder,
    transitioned as transitioned,
    transitioner as transitioner,
    update_row as update_row,
)
from solvara.entity_present import (
    Field as Field,
    Spec as Spec,
    bool_field as bool_field,
    bp_field as bp_field,
    cents_field as cents_field,
    derived_presenter as derived_presenter,
    int_totals as int_totals,
    kg_field as kg_field,
    kw_field as kw_field,
    kwh_field as kwh_field,
    milli_field as milli_field,
    present as present,
    present_all as present_all,
    presenter as presenter,
    price_field as price_field,
    row_presenter as row_presenter,
    tenths_field as tenths_field,
    tonnes_field as tonnes_field,
)
from solvara.errors import ConflictError, NotFoundError, ValidationError
from solvara import sqlident
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.tables import CODED_TABLES
from solvara.timeutil import now_stamp
from solvara.validate import require_code


def _require_coded_table(table: str) -> None:
    """Refuse a table name outside the coded-table allowlist."""
    sqlident.coded_table(table)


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
        row = store.fetch_one(sqlident.code_lookup_sql(select, table), (require_code(code),))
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


def active_row_guard(
    lookup: Callable[[Store, str], Row],
    *,
    label: str,
    terminal_status: str,
    not_active_code: str,
    terminal_code: str,
) -> Callable[..., Row]:
    """Declare a parent-row guard for child records as data.

    Parent registers repeated the same ``require_<entity>`` body:
    fetch the row, refuse a non-active parent when the caller needs
    a working one, and always refuse the terminal status. The
    active check runs first, so a retired parent asked for as
    active reports ``not_active_code``; the label, statuses and
    stable error codes stay exactly the register's own.
    """

    def require(store: Store, code: str, *, active: bool = False) -> Row:
        row = lookup(store, code)
        if active and row["status"] != "active":
            raise ConflictError(
                f"{label} {code} is {row['status']}, not active",
                code=not_active_code,
            )
        if row["status"] == terminal_status:
            raise ConflictError(f"{label} {code} is {terminal_status}", code=terminal_code)
        return row

    return require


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
    if store.fetch_one(sqlident.code_exists_sql(table), (code,)) is not None:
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
    params: list[object] = [
        *equals.values(),
        *statuses,
        row[end_column],
        row[start_column],
        row["id"],
    ]
    found = store.fetch_one(
        sqlident.overlap_sql(
            table,
            list(equals),
            len(statuses),
            start_column=start_column,
            end_column=end_column,
        ),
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
    stamp = now_stamp()
    columns = [*values, *stamps]
    store.execute(
        sqlident.insert_sql(table, columns),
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
    params: list[object] = []
    for _column, value in filters:
        params.extend((value, value))
    rows = store.fetch_all(
        sqlident.filtered_sql(select, [column for column, _ in filters], order_by), params
    )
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
    row = store.fetch_one(sqlident.asset_row_sql(table, ASSET_TABLES), (require_code(code),))
    return require_row(row, label, code, f"{label}_not_found")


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
