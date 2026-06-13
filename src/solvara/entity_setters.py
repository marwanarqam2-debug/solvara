"""Entity setters declared as data: confirmed and opening registers.

Split from entity_decisions at the declaration seam: that module
owns the dated-decision and lifecycle machinery itself, while the
factories here turn one register's declaration -- statuses, lookup,
presenter and a decision record -- into its ``set_<entity>_status``
function, so the validate-then-delegate body exists exactly once
per register shape instead of once per register.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from solvara.entity_decisions import DatedDecision, confirmed_lifecycle, dated_status_setter
from solvara.entity_lifecycle import apply_status_change, check_transition
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today


@dataclass(frozen=True, kw_only=True)
class ConfirmedDecision:
    """Declaration for a draft -> confirmed -> locked register.

    Confirmation is second-person and dated no earlier than the
    row's period column; ``period_label`` is how that column is
    named to the operator in the before-period refusal, which is
    not always the column name (``depot period``). The lifecycle
    map, table, label, entity and audit action stay the register's
    own; only the validate-then-delegate body is shared.
    """

    audit_action: str
    entity: str
    label: str
    period_column: str
    period_label: str
    table: str
    transitions: dict[str, tuple[str, ...]]


def confirmed_status_setter(
    statuses: tuple[str, ...],
    *,
    lookup: Callable[[Store, str], Row],
    present_row: Callable[[Store, str], Payload],
    decision: ConfirmedDecision,
) -> Callable[[Store, str, str, str, str | None], Payload]:
    """Declare one register's confirmed-lifecycle setter as data.

    Every plain ``set_<entity>_status`` over ``confirmed_lifecycle``
    repeated the same body: validate the target against the
    register's statuses, then run the shared second-person
    confirmation and present the row. Registers whose confirmation
    carries extra domain checks (an overlap or band check before
    confirming) keep their own function and call
    ``confirmed_lifecycle`` directly; the plain ones declare only
    their statuses, lookup, presenter and decision here, so the
    validate-then-delegate body exists exactly once. The decision
    date defaults to today (UTC) inside ``confirmed_lifecycle``
    when ``on`` is not given, and an invalid date is refused
    under the ``confirmed_on`` label there.
    """

    def setter(store: Store, actor: str, code: str, status: str, on: str | None = None) -> Payload:
        from solvara import validate

        target = validate.require_choice(status, statuses, "status")
        return confirmed_lifecycle(
            store,
            actor,
            lookup=lookup,
            code=code,
            target=target,
            transitions=decision.transitions,
            table=decision.table,
            label=decision.label,
            entity=decision.entity,
            audit_action=decision.audit_action,
            present_row=present_row,
            period_column=decision.period_column,
            period_label=decision.period_label,
            on=on,
        )

    return setter


@dataclass(frozen=True, kw_only=True)
class OpenedDecision:
    """Declaration for a draft -> active register that stamps opening.

    The first move to ``active_status`` stamps ``opened_column``
    with the decision date; later suspensions and reactivations
    keep the original opening date, because it records when the
    register first opened, not when it last resumed. The
    lifecycle map, table, label, entity and audit action stay the
    register's own.
    """

    audit_action: str
    entity: str
    label: str
    table: str
    transitions: dict[str, tuple[str, ...]]
    active_status: str = "active"
    opened_column: str = "opened_on"


def opened_status_setter(
    statuses: tuple[str, ...],
    *,
    lookup: Callable[[Store, str], Row],
    get_one: Callable[[Store, str], Payload],
    decision: OpenedDecision,
    guard_factory: Callable[[Store, str, str], Callable[[Row], None]] | None = None,
) -> Callable[[Store, str, str, str, str | None], Payload]:
    """Declare one register's opening lifecycle setter as data.

    Plants, terminals, production lines, buildings and trading
    communities repeated the same body: validate the target,
    resolve the decision date (today UTC when ``on`` is omitted,
    refused under the ``on`` label when malformed), check the
    transition, run the register's own guard -- the one genuinely
    domain-specific part, supplied as
    ``guard_factory(store, code, target)`` -- stamp ``opened_on``
    on first activation only, then apply the status change and
    its audit entry in the same transaction and present the row.
    The transition is checked before the guard, so an illegal
    move reports ``bad_transition`` even when the guard would
    also refuse; the guard runs before the stamp is computed, so
    a refused activation never writes an opening date.
    """

    def setter(store: Store, actor: str, code: str, status: str, on: str | None = None) -> Payload:
        from solvara import validate

        target = validate.require_choice(status, statuses, "status")
        day = day_or_today(on)
        with store.transaction():
            row = lookup(store, code)
            check_transition(decision.label, code, str(row["status"]), target, decision.transitions)
            if guard_factory is not None:
                guard_factory(store, code, target)(row)
            extra: dict[str, object] = {}
            if target == decision.active_status and row[decision.opened_column] is None:
                extra = {decision.opened_column: day}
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

    return setter


def verified_status_setter(
    statuses: tuple[str, ...],
    *,
    lookup: Callable[[Store, str], Row],
    get_one: Callable[[Store, str], Payload],
    transitions: dict[str, tuple[str, ...]],
    table: str,
    label: str,
    entity: str,
    audit_action: str,
    anchor_column: str,
    before_code: str,
) -> Callable[[Store, str, str, str, str | None], Payload]:
    """Declare a recorded/verified/void register's setter as data.

    Eleven child registers (DAC, DRI, gigafactory, SAF and
    heat-pump assays, batches, lots and checks) restated the same
    body: second-person verification, a verified date that may
    not precede the record's anchor date, and the shared dated
    transition. Only the table, label, audit shape, anchor and
    stable before-code differ, so they are the declaration; the
    segregation message and error codes are unchanged.
    """
    return dated_status_setter(
        statuses,
        lookup=lookup,
        get_one=get_one,
        decision=DatedDecision(
            anchor_column=anchor_column,
            audit_action=audit_action,
            before_code=before_code,
            by_column="verified_by",
            date_label="verified_on",
            decisive="verified",
            entity=entity,
            label=label,
            message=f"{label} {{code}} was recorded by {{actor}};"
            " a second person must verify it",
            on_column="verified_on",
            table=table,
            transitions=transitions,
        ),
    )
