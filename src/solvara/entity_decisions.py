"""Entity decisions: dated approvals and confirmed lifecycles.

Split from entity_lifecycle at the decision seam: two-state and
second-person dated decisions share one audit shape, enforced here.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from solvara.entity_lifecycle import (
    apply_status_change,
    check_transition,
    require_second_person,
    transitioned,
)
from solvara.entity_present import Spec, present
from solvara.errors import ConflictError, ValidationError
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import now_utc, parse_day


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


def total_of(rows: list[Payload], key: str) -> int:
    """Sum one integer field over report rows; missing/None counts 0.

    The aggregation behind every report total, instead of each
    report restating ``sum(int(row[key] or 0) for row in rows)``.
    """
    return sum(int(row.get(key) or 0) for row in rows)


def count_flag(rows: list[Payload], key: str) -> int:
    """Count report rows whose ``key`` flag is truthy."""
    return sum(1 for row in rows if row.get(key))


def count_where(rows: list[Payload], key: str, value: object) -> int:
    """Count report rows whose ``key`` equals ``value``."""
    return sum(1 for row in rows if row.get(key) == value)
