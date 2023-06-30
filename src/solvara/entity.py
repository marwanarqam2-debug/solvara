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
from dataclasses import dataclass

from solvara.errors import ConflictError, NotFoundError, ValidationError
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.tables import CODED_TABLES
from solvara.timeutil import now_stamp, now_utc, parse_day
from solvara.units import (
    format_bp,
    format_cents,
    format_kw,
    format_kwh,
    format_milliunits,
    format_price_micro,
)
from solvara.validate import require_code

# A field is either a bare column name (payload key equals the
# column) or a (key, column-or-derivation) pair.
Field = str | tuple[str, str | Callable[[Row], object]]
Spec = tuple[Field, ...]


def present(row: Row, spec: Spec) -> Payload:
    payload: Payload = {}
    for field in spec:
        if isinstance(field, str):
            payload[field] = row[field]
        else:
            key, source = field
            payload[key] = source(row) if callable(source) else row[source]
    return payload


def present_all(rows: list[Row], spec: Spec) -> list[Payload]:
    return [present(row, spec) for row in rows]


def formatted_field(
    key: str,
    column: str,
    formatter: Callable[[int], str],
    *,
    optional: bool = False,
) -> Field:
    """Spec field formatting one integer column; optional keeps nulls.

    The one derivation behind every ``*_usd``/``*_kw``/``*_percent``
    presentation field, instead of a lambda per register restating
    the column, the cast and the null rule.
    """

    def derive(row: Row) -> str | None:
        value = row[column]
        if value is None and optional:
            return None
        return formatter(int(value))

    return (key, derive)


def cents_field(key: str, column: str, *, optional: bool = False) -> Field:
    return formatted_field(key, column, format_cents, optional=optional)


def kw_field(key: str, column: str, *, optional: bool = False) -> Field:
    return formatted_field(key, column, format_kw, optional=optional)


def kwh_field(key: str, column: str, *, optional: bool = False) -> Field:
    return formatted_field(key, column, format_kwh, optional=optional)


def price_field(key: str, column: str, *, optional: bool = False) -> Field:
    return formatted_field(key, column, format_price_micro, optional=optional)


def bp_field(key: str, column: str, *, optional: bool = False) -> Field:
    return formatted_field(key, column, lambda bp: format_bp(bp), optional=optional)


def milli_field(key: str, column: str, *, optional: bool = False) -> Field:
    return formatted_field(key, column, format_milliunits, optional=optional)


def bool_field(key: str, column: str | None = None) -> Field:
    """Spec field presenting a 0/1 column as a boolean."""
    source = column or key
    return (key, lambda row: bool(row[source]))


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


def require_row_status(
    row: Row, expected: str, message: str, *, error_code: str = "bad_transition"
) -> Row:
    """Return ``row`` when it is in ``expected`` status, else conflict."""
    if row["status"] != expected:
        raise ConflictError(message, code=error_code)
    return row


def require_second_person(owner: object, actor: str, message: str) -> None:
    """Segregation of duties: the originator cannot decide their own item."""
    if owner == actor:
        raise ConflictError(message, code="segregation_of_duties")


# Join tail from a work order to its asset and site, shared by every
# select that presents work with its asset/site codes.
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


def require_status_change(
    label: str, code: str, current: str, target: str, *, error_code: str = "already_in_status"
) -> None:
    """Refuse a no-op status change; it is a conflict, not a success."""
    if target == current:
        raise ConflictError(f"{label} {code} is already {target}", code=error_code)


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


_COLUMN_RE = re.compile(r"^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)?$")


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


def update_row(
    store: Store,
    table: str,
    row_id: object,
    values: dict[str, object],
    *,
    touch: bool = True,
) -> None:
    """Update literal columns of one coded row by id, bound values.

    The shared write behind status moves and field updates alike:
    column names are call-site literals checked against the coded
    allowlist and column pattern; ``touch`` stamps ``updated_at``
    for tables that carry it.
    """
    _require_coded_table(table)
    if not values or not all(_COLUMN_RE.match(column) for column in values):
        raise ValidationError("unknown update column", code="unknown_column")
    assignments = [f"{column} = ?" for column in values]
    params: list[object] = list(values.values())
    if touch:
        assignments.append("updated_at = ?")
        params.append(now_stamp())
    store.execute(
        f"UPDATE {table} SET {', '.join(assignments)} WHERE id = ?",  # noqa: S608
        (*params, row_id),
    )


def _update_status(
    store: Store,
    actor: str,
    table: str,
    row: Row,
    current: str,
    target: str,
    audit_action: str,
    entity: str,
    audit_detail: str | None = None,
    extra: dict[str, object] | None = None,
    touch: bool = True,
) -> None:
    update_row(store, table, row["id"], {"status": target, **(extra or {})}, touch=touch)
    detail = audit_detail if audit_detail is not None else f"{current}->{target}"
    store.audit(actor, audit_action, entity, str(row["code"]), detail)


def apply_status_change(
    store: Store,
    actor: str,
    *,
    table: str,
    label: str,
    row: Row,
    target: str,
    transitions: dict[str, tuple[str, ...]],
    audit_action: str,
    entity: str,
    guard: Callable[[], None] | None = None,
    expires_on: str | None = None,
    audit_detail: str | None = None,
    extra: dict[str, object] | None = None,
    touch: bool = True,
) -> None:
    """Move one coded row through its lifecycle inside the caller's tx.

    The transition map is checked first, then the entity's own guard
    (overlap, unpaid periods, operating assets), then the update and
    its audit entry land together. ``table`` must be a coded table;
    the timestamp column is ``updated_at`` on every lifecycle table.
    """
    _require_coded_table(table)
    current = str(row["status"])
    check_transition(label, str(row["code"]), current, target, transitions)
    if target == "expired" and expires_on is not None and parse_day(expires_on) > now_utc().date():
        raise ConflictError(
            f"{label} {row['code']} runs until {expires_on} and cannot expire yet",
            code="not_ended",
        )
    if guard is not None:
        guard()
    _update_status(
        store,
        actor,
        table,
        row,
        current,
        target,
        audit_action,
        entity,
        audit_detail,
        extra=extra,
        touch=touch,
    )


def set_status(
    store: Store,
    actor: str,
    *,
    table: str,
    label: str,
    current_row: Row,
    allowed_from: tuple[str, ...],
    target: str,
    entity: str,
    audit_action: str,
    guard: Callable[[Row], None] | None = None,
    audit_detail: str | None = None,
    extra: dict[str, object] | None = None,
    touch: bool = True,
    error_code: str | None = None,
) -> None:
    """One-step status move inside the caller's transaction.

    For terminal or near-terminal moves (void, end, deny, settle)
    where a full lifecycle map would be ceremony: the allowed source
    states are named at the call site, the no-op case keeps its
    ``already_in_status`` error, and update plus audit land together.
    """
    _require_coded_table(table)
    current = str(current_row["status"])
    if error_code is not None:
        # Callers whose historical error code covers both the no-op
        # and the wrong-state case (already_in_status, bad_transition).
        require_status_change(
            label, str(current_row["code"]), current, target, error_code=error_code
        )
    else:
        require_status_change(label, str(current_row["code"]), current, target)
    if current not in allowed_from:
        raise ConflictError(
            f"{label} {current_row['code']} cannot move from {current} to {target}",
            code=error_code or "bad_transition",
        )
    if guard is not None:
        guard(current_row)
    _update_status(
        store,
        actor,
        table,
        current_row,
        current,
        target,
        audit_action,
        entity,
        audit_detail,
        extra=extra,
        touch=touch,
    )


def approve_row(
    store: Store,
    actor: str,
    *,
    table: str,
    row: Row,
    entity: str,
    audit_action: str,
    segregation_message: str,
) -> None:
    """Approve one row: second person, status, approver and audit together.

    The caller checks the source status (and any domain guard) first;
    this owns the shared approval write for cost entries and budgets,
    whose tables both carry ``approved_by``.
    """
    _require_coded_table(table)
    require_second_person(row["created_by"], actor, segregation_message)
    update_row(store, table, row["id"], {"status": "approved", "approved_by": actor})
    store.audit(actor, audit_action, entity, str(row["code"]))


def transitioned(
    store: Store,
    actor: str,
    *,
    lookup: Callable[[Store, str], Row],
    code: str,
    spec: Spec | None = None,
    table: str,
    label: str,
    allowed_from: tuple[str, ...],
    target: str,
    entity: str,
    audit_action: str,
    present_row: Callable[[Store, str, Row], Payload] | None = None,
    guard: Callable[[Row], None] | None = None,
    audit_detail: str | None = None,
    extra: dict[str, object] | Callable[[Row], dict[str, object]] | None = None,
    touch: bool = True,
    error_code: str | None = None,
    audit_detail_fn: Callable[[Row], str] | None = None,
) -> Payload:
    """Run ``set_status`` in a transaction and present the fresh row.

    ``extra`` carries companion columns written with the status
    (closer, timestamps, realized amounts), as a dict or built from
    the current row; ``touch=False`` serves tables without
    ``updated_at``.
    """
    with store.transaction():
        row = lookup(store, code)
        set_status(
            store,
            actor,
            table=table,
            label=label,
            current_row=row,
            allowed_from=allowed_from,
            target=target,
            entity=entity,
            audit_action=audit_action,
            guard=guard,
            audit_detail=audit_detail_fn(row) if audit_detail_fn else audit_detail,
            extra=extra(row) if callable(extra) else extra,
            touch=touch,
            error_code=error_code,
        )
        if present_row is not None:
            return present_row(store, code, row)
        if spec is None:  # pragma: no cover - call-site contract
            raise ValidationError("transitioned needs a presenter", code="unknown_presenter")
        return present(lookup(store, code), spec)


@dataclass(frozen=True, kw_only=True)
class TransitionSpec:
    """Declaration for one fixed-target lifecycle transition."""

    allowed_from: tuple[str, ...]
    audit_action: str
    entity: str
    label: str
    table: str
    target: str
    audit_detail: str | None = None
    error_code: str | None = None
    present_row: Callable[[Store, str, Row], Payload] | None = None
    spec: Spec | None = None
    touch: bool = True
    # Companion columns built from the actor (cancelled_by and kin).
    companion: Callable[[str], dict[str, object]] | None = None


def transitioner(
    name: str,
    lookup: Callable[[Store, str], Row],
    options: TransitionSpec,
) -> Callable[[Store, str, str], Payload]:
    """Build a fixed-target lifecycle function from a declaration.

    Domain modules declare ``cancel_x = entity.transitioner(...)``
    instead of repeating the same ``transitioned`` wrapper body for
    every cancel/retire/void leaf; the generated function takes
    ``(store, actor, code)`` like the hand-written wrappers did.
    """

    def transition(store: Store, actor: str, code: str) -> Payload:
        return transitioned(
            store,
            actor,
            lookup=lookup,
            code=code,
            spec=options.spec,
            table=options.table,
            label=options.label,
            allowed_from=options.allowed_from,
            target=options.target,
            entity=options.entity,
            audit_action=options.audit_action,
            present_row=options.present_row,
            audit_detail=options.audit_detail,
            touch=options.touch,
            error_code=options.error_code,
            extra=options.companion(actor) if options.companion is not None else None,
        )

    transition.__name__ = name
    transition.__qualname__ = name
    return transition


def transition_binder(
    lookup: Callable[[Store, str], Row],
    *,
    spec: Spec | None,
    table: str,
    label: str,
    entity: str,
    present_row: Callable[[Store, str, Row], Payload] | None = None,
) -> Callable[..., Payload]:
    """Bind one register's identity for its variable-target moves.

    Registers whose leaves differ only in allowed-from, target, guard
    and companion columns declare lookup/spec/table/label/entity once
    here instead of restating them at every ``transitioned`` call.
    The bound mover takes ``(store, actor, code, allowed_from=...,
    target=..., audit_action=...)`` plus any ``transitioned`` extra.
    """

    def move(
        store: Store,
        actor: str,
        code: str,
        *,
        allowed_from: tuple[str, ...],
        target: str,
        audit_action: str,
        **kwargs: object,
    ) -> Payload:
        kwargs.setdefault("present_row", present_row)
        return transitioned(
            store,
            actor,
            lookup=lookup,
            code=code,
            spec=spec,
            table=table,
            label=label,
            allowed_from=allowed_from,
            target=target,
            entity=entity,
            audit_action=audit_action,
            **kwargs,  # type: ignore[arg-type]
        )

    return move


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


def row_presenter(spec: Spec) -> Callable[[Row], Payload]:
    """Build the ``_present(row)`` presenter for one register spec."""

    def present_row(row: Row) -> Payload:
        return present(row, spec)

    return present_row


def presenter(lookup: Callable[[Store, str], Row], spec: Spec) -> Callable[[Store, str], Payload]:
    """Build the ``get_<entity>(store, code)`` presenter for one register.

    Domain modules declare ``get_x = entity.presenter(x_row, _SPEC)``
    instead of repeating the lookup-and-present body per entity.
    """

    def present_one(store: Store, code: str) -> Payload:
        return present(lookup(store, code), spec)

    return present_one


def derived_presenter(
    lookup: Callable[[Store, str], Row],
    present_row: Callable[[Store, Row], Payload],
) -> Callable[[Store, str], Payload]:
    """Build ``get_<entity>`` for registers deriving presentation fields.

    The derived counterpart of ``presenter``: the register's own
    ``present_<entity>(store, row)`` adds totals the spec cannot
    carry, and this owns the lookup-and-present body once.
    """

    def present_one(store: Store, code: str) -> Payload:
        return present_row(store, lookup(store, code))

    return present_one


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


def two_state_status(
    *,
    lookup: Callable[[Store, str], Row],
    spec: Spec,
    table: str,
    label: str,
    statuses: tuple[str, ...],
    entity: str,
    audit_action: str,
) -> Callable[[Store, str, str, str], Payload]:
    """Status setter for two-state registers (active/retired and kin):
    either state may move to the other, audited as ``audit_action``."""

    def setter(store: Store, actor: str, code: str, status: str) -> Payload:
        from solvara import validate

        target = validate.require_choice(status, statuses, "status")
        return transitioned(
            store,
            actor,
            lookup=lookup,
            code=code,
            spec=spec,
            table=table,
            label=label,
            allowed_from=tuple(s for s in statuses if s != target),
            target=target,
            entity=entity,
            audit_action=audit_action,
        )

    return setter


def activation_guard(
    store: Store,
    *,
    target: str,
    overlap_check: Callable[[Store, Row], None],
    blocker_sql: str,
    blocker_message: str,
    blocker_code: str,
) -> Callable[[Row], None]:
    """Guard for draft lifecycles: no overlap on activation, and no
    outstanding child rows (``blocker_sql`` by parent id) on termination.
    ``blocker_message`` may use ``{code}`` and ``{blocker}``."""

    def guard(row: Row) -> None:
        if target == "active":
            overlap_check(store, row)
        if target == "terminated":
            blocker = store.fetch_one(blocker_sql, (row["id"],))
            if blocker is not None:
                raise ConflictError(
                    blocker_message.format(code=row["code"], blocker=blocker["code"]),
                    code=blocker_code,
                )

    return guard


def lifecycle_status(
    store: Store,
    actor: str,
    *,
    table: str,
    label: str,
    lookup: Callable[[Store, str], Row],
    code: str,
    target: str,
    transitions: dict[str, tuple[str, ...]],
    audit_action: str,
    entity: str,
    spec: Spec | None = None,
    present_row: Callable[[Store, str, Row], Payload] | None = None,
    guard: Callable[[Row], None] | None = None,
    expires_on: Callable[[Row], str | None] | str | None = None,
    audit_detail: str | None = None,
) -> Payload:
    """Run one lifecycle transition in a transaction and present it.

    The guard receives the current row (for overlap/unpaid checks);
    ``expires_on`` names the row's end-date column (or extracts it)
    for the expire guard.
    This replaces the transaction/lookup/apply/present body repeated
    by every ``set_<entity>_status``.
    """
    with store.transaction():
        row = lookup(store, code)
        apply_status_change(
            store,
            actor,
            table=table,
            label=label,
            row=row,
            target=target,
            transitions=transitions,
            audit_action=audit_action,
            entity=entity,
            guard=(lambda: guard(row)) if guard is not None else None,
            expires_on=(
                str(row[expires_on])
                if isinstance(expires_on, str)
                else expires_on(row)
                if expires_on is not None
                else None
            ),
            audit_detail=audit_detail,
        )
        if present_row is not None:
            return present_row(store, code, row)
        if spec is None:  # pragma: no cover - call-site contract
            raise ValidationError("lifecycle_status needs a presenter", code="unknown_presenter")
        return present(lookup(store, code), spec)


@dataclass(frozen=True, kw_only=True)
class DatedDecision:
    """Declaration for a second-person, dated lifecycle decision.

    One target status is the decision (verify, complete, approve):
    reaching it needs a second person, records who decided and when,
    and the decision date may not precede the row's anchor date.
    Other targets move through the same lifecycle without companions.
    """

    anchor_column: str
    audit_action: str
    before_code: str
    by_column: str
    date_label: str
    decisive: str
    entity: str
    label: str
    message: str
    on_column: str
    table: str
    transitions: dict[str, tuple[str, ...]]


def second_person_dated_status(
    store: Store,
    actor: str,
    *,
    lookup: Callable[[Store, str], Row],
    get_one: Callable[[Store, str], Payload],
    code: str,
    target: str,
    on: str | None,
    decision: DatedDecision,
) -> Payload:
    """Run one dated-decision lifecycle move and present the row.

    ``decision.message`` may use ``{code}`` and ``{actor}``. The
    decision date defaults to today (UTC) when ``on`` is not given.
    """
    day = parse_day(on, decision.date_label).isoformat() if on else now_utc().date().isoformat()
    with store.transaction():
        row = lookup(store, code)
        check_transition(decision.label, code, str(row["status"]), target, decision.transitions)
        extra: dict[str, object] = {}
        if target == decision.decisive:
            require_second_person(
                row["created_by"],
                actor,
                decision.message.format(code=code, actor=actor),
            )
            if day < str(row[decision.anchor_column]):
                raise ValidationError(
                    f"{decision.date_label} {day} precedes"
                    f" {decision.anchor_column} {row[decision.anchor_column]}",
                    code=decision.before_code,
                )
            extra = {decision.by_column: actor, decision.on_column: day}
        apply_status_change(
            store,
            actor,
            table=decision.table,
            label=decision.label,
            row=row,
            target=target,
            transitions=decision.transitions,
            audit_action=decision.audit_action,
            entity=decision.entity,
            extra=extra,
        )
        return get_one(store, code)


def confirmed_lifecycle(
    store: Store,
    actor: str,
    *,
    lookup: Callable[[Store, str], Row],
    code: str,
    target: str,
    transitions: dict[str, tuple[str, ...]],
    table: str,
    label: str,
    entity: str,
    audit_action: str,
    present_row: Callable[[Store, str], Payload],
    period_column: str,
    period_label: str,
    on: str | None = None,
) -> Payload:
    """draft -> confirmed (second person, dated) -> locked, once.

    Hydrogen production and depot energy share this exact shape: the
    recorder cannot confirm their own record, confirmation cannot
    predate the period it covers, and ``confirmed_by``/``confirmed_on``
    land with the status change and its audit entry.
    """
    day = parse_day(on, "confirmed_on").isoformat() if on else now_utc().date().isoformat()
    with store.transaction():
        row = lookup(store, code)
        check_transition(label, code, str(row["status"]), target, transitions)
        extra: dict[str, object] = {}
        if target == "confirmed":
            require_second_person(
                row["created_by"],
                actor,
                f"{label} {code} was recorded by {actor};" " a second person must confirm it",
            )
            if day < str(row[period_column]):
                raise ValidationError(
                    f"confirmed_on {day} precedes {period_label} {row[period_column]}",
                    code="confirmed_before_period",
                )
            extra = {"confirmed_by": actor, "confirmed_on": day}
        apply_status_change(
            store,
            actor,
            entity=entity,
            audit_action=audit_action,
            transitions=transitions,
            target=target,
            row=row,
            label=label,
            table=table,
            extra=extra,
        )
        return present_row(store, code)


def grouped_rows(
    rows: list[Payload],
    key: str,
    totals: Callable[[list[Payload]], dict[str, object]],
) -> list[Payload]:
    """Report rows bucketed by ``key`` (sorted), each totalled once.

    The grouping behind per-vehicle/per-charger/per-month report
    breakdowns, instead of a hand-rolled bucket loop per report.
    """
    buckets: dict[str, list[Payload]] = {}
    for row in rows:
        buckets.setdefault(str(row[key]), []).append(row)
    return [{key: name, **totals(buckets[name])} for name in sorted(buckets)]
