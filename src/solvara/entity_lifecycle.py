"""Entity lifecycle: status transitions and second-person decisions.

Split from entity.py at the lifecycle seam: every entity reports
illegal transitions, stale statuses and same-actor approvals with the
same message shape and stable error codes, enforced here once.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from solvara import sqlident
from solvara.entity_present import Spec, present
from solvara.errors import ConflictError, ValidationError
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import now_stamp, now_utc, parse_day


def _require_coded_table(table: str) -> None:
    """Refuse a table name outside the coded-table allowlist."""
    sqlident.coded_table(table)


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


def second_person(
    row: Row, column: str, actor: str, label: str, code: str, verb: str, action: str
) -> None:
    """Second-person guard with the standard decision message.

    ``{label} {code} was {verb} by {actor}; a second person must
    {action}`` against ``row[column]``: the shape most dated
    decisions repeated verbatim over six lines.
    """
    require_second_person(
        row[column],
        actor,
        f"{label} {code} was {verb} by {actor}; a second person must {action}",
    )


# Join tail from a work order to its asset and site, shared by every
# select that presents work with its asset/site codes.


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
    if not values:
        raise ValidationError("unknown update column", code="unknown_column")
    columns = [*values, *(["updated_at"] if touch else [])]
    params: list[object] = [*values.values(), *([now_stamp()] if touch else [])]
    store.execute(sqlident.update_by_id_sql(table, columns), (*params, row_id))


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

# Status tuples derived from the lifecycle maps above, so a register
# that promises one of these lifecycles declares its statuses once
# here instead of repeating the literal tuple in every domain module;
# deriving from the map keys keeps tuple and transitions in sync.
DRAFT_STATUSES: tuple[str, ...] = tuple(DRAFT_LIFECYCLE)
DRAFT_ACTIVE_STATUSES: tuple[str, ...] = tuple(DRAFT_ACTIVE_LIFECYCLE)
RECORDED_VERIFIED_STATUSES: tuple[str, ...] = tuple(RECORDED_VERIFIED_LIFECYCLE)
PLANNED_STATUSES: tuple[str, ...] = tuple(PLANNED_ACTIVE_LIFECYCLE)
PLANNED_TRANSITIONS = PLANNED_ACTIVE_LIFECYCLE
ACTIVE_SUSPENDED_STATUSES: tuple[str, ...] = tuple(ACTIVE_SUSPENDED_LIFECYCLE)
CONFIRMED_LOCKED_STATUSES: tuple[str, ...] = tuple(CONFIRMED_LOCKED_LIFECYCLE)
CONFIRMED_SETTLED_STATUSES: tuple[str, ...] = tuple(CONFIRMED_SETTLED_LIFECYCLE)
CONFIRMED_VOID_STATUSES: tuple[str, ...] = tuple(CONFIRMED_VOID_LIFECYCLE)
PLANNED_WORK_STATUSES: tuple[str, ...] = tuple(PLANNED_WORK_LIFECYCLE)
