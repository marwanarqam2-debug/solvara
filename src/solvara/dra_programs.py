"""Demand-response programs: committed capacity at stated prices.

A program commits part of an aggregator's envelope for a dated
window and fixes the three prices settlement later applies without
re-typing them: availability per kilowatt-month, performance per
megawatt-hour actually curtailed, and the penalty per megawatt-hour
of shortfall. Drafting checks the commitment against the envelope;
activation is second-person and re-checks the envelope against
every overlapping active program, so the same flexible load is
never sold twice. Completion is refused while events are still
unverified or settlements are still open, so a program cannot close
with money or measurement outstanding.
"""

from __future__ import annotations

from solvara import dra_aggregators as aggregators
from solvara import entity, errors, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day
from solvara.units import require_non_negative, require_positive

PROGRAM_KINDS = (
    "peak_shaving",
    "load_shifting",
    "emergency_curtailment",
    "frequency_response",
    "voltage_support",
)
PROGRAM_STATUSES = ("draft", "active", "completed", "cancelled")
PROGRAM_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("active", "cancelled"),
    "active": ("completed", "cancelled"),
    "completed": (),
    "cancelled": (),
}

_SELECT = (
    "SELECT dra_programs.*, dra_aggregators.code AS aggregator_code,"
    " dra_aggregators.status AS aggregator_status,"
    " dra_aggregators.max_capacity_w AS max_capacity_w"
    " FROM dra_programs"
    " JOIN dra_aggregators ON dra_aggregators.id = dra_programs.aggregator_id"
)
_SPEC: entity.Spec = (
    "code",
    ("aggregator", "aggregator_code"),
    "aggregator_status",
    "name",
    "kind",
    "starts_on",
    "ends_on",
    "committed_capacity_w",
    entity.kw_field("committed_capacity_kw", "committed_capacity_w"),
    "availability_cents_per_kw_month",
    entity.cents_field("availability_usd_per_kw_month", "availability_cents_per_kw_month"),
    "performance_cents_per_mwh",
    entity.cents_field("performance_usd_per_mwh", "performance_cents_per_mwh"),
    "penalty_cents_per_mwh",
    entity.cents_field("penalty_usd_per_mwh", "penalty_cents_per_mwh"),
    "status",
    "created_by",
    "confirmed_by",
    "confirmed_on",
    *entity.SPEC_TAIL,
)
program_row = entity.row_lookup(
    _SELECT, "dra_programs", "demand-response program", "dra_program_not_found"
)
get_program = entity.presenter(program_row, _SPEC)
list_programs = entity.lister(
    "list_programs",
    _SELECT,
    _SPEC,
    "dra_programs.starts_on, dra_programs.code",
    (
        ("aggregator_code", "dra_aggregators.code", validate.optional_code),
        ("status", "dra_programs.status", validate.choice_filter(PROGRAM_STATUSES, "status")),
        ("kind", "dra_programs.kind", validate.choice_filter(PROGRAM_KINDS, "kind")),
    ),
)


def require_program(store: Store, code: str, *, active: bool = False) -> Row:
    """Program row for a child record; optionally only an active one."""
    row = program_row(store, code)
    if active and row["status"] != "active":
        raise errors.ConflictError(
            f"demand-response program {code} is {row['status']}, not active",
            code="dra_program_not_active",
        )
    if row["status"] == "cancelled":
        raise errors.ConflictError(
            f"demand-response program {code} is cancelled",
            code="dra_program_cancelled",
        )
    return row


def add_program(
    store: Store,
    actor: str,
    *,
    code: str,
    aggregator_code: str,
    name: str,
    kind: str,
    starts_on: str,
    ends_on: str,
    committed_capacity_w: int,
    availability_cents_per_kw_month: int,
    performance_cents_per_mwh: int,
    penalty_cents_per_mwh: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    name = validate.require_name(name)
    kind = validate.require_choice(kind, PROGRAM_KINDS, "kind")
    starts = parse_day(starts_on, "starts_on").isoformat()
    ends = parse_day(ends_on, "ends_on").isoformat()
    if ends <= starts:
        raise errors.ValidationError(
            "ends_on must fall after starts_on", code="dra_program_window_invalid"
        )
    require_positive(committed_capacity_w, "committed_capacity")
    require_non_negative(availability_cents_per_kw_month, "availability_price")
    require_non_negative(performance_cents_per_mwh, "performance_price")
    require_non_negative(penalty_cents_per_mwh, "penalty_price")
    note = validate.optional_text(note, "note")
    with store.transaction():
        aggregator = aggregators.require_aggregator(store, aggregator_code)
        if committed_capacity_w > int(aggregator["max_capacity_w"]):
            raise errors.ValidationError(
                "committed capacity exceeds the aggregator maximum",
                code="dra_program_above_maximum",
            )
        return entity.create_row(
            store,
            actor,
            table="dra_programs",
            label="demand-response program",
            values={
                "code": code,
                "aggregator_id": aggregator["id"],
                "name": name,
                "kind": kind,
                "starts_on": starts,
                "ends_on": ends,
                "committed_capacity_w": committed_capacity_w,
                "availability_cents_per_kw_month": availability_cents_per_kw_month,
                "performance_cents_per_mwh": performance_cents_per_mwh,
                "penalty_cents_per_mwh": penalty_cents_per_mwh,
                "status": "draft",
                "created_by": actor,
                "note": note,
            },
            audit_action="draprog.add",
            entity="dra_program",
            detail=f"{aggregator_code} {kind} {committed_capacity_w}W {starts}..{ends}",
            lookup=program_row,
            spec=_SPEC,
        )


def _guard_activation(store: Store, row: Row, code: str) -> None:
    aggregator = aggregators.require_aggregator(store, str(row["aggregator_code"]), active=True)
    overlapping = store.fetch_one(
        "SELECT COALESCE(SUM(committed_capacity_w), 0) AS total"
        " FROM dra_programs WHERE aggregator_id = ?"
        " AND status = 'active' AND id <> ?"
        " AND starts_on < ? AND ends_on > ?",
        (row["aggregator_id"], row["id"], row["ends_on"], row["starts_on"]),
    )
    already = int(overlapping["total"]) if overlapping is not None else 0
    if already + int(row["committed_capacity_w"]) > int(aggregator["max_capacity_w"]):
        raise errors.ConflictError(
            f"demand-response program {code} would take overlapping"
            f" commitments to {already + int(row['committed_capacity_w'])}W,"
            f" above the aggregator maximum {aggregator['max_capacity_w']}W",
            code="dra_capacity_exceeded",
        )


def _guard_completion(store: Store, row: Row, code: str) -> None:
    pending = store.fetch_one(
        "SELECT"
        " (SELECT COUNT(*) FROM dra_events"
        "   WHERE program_id = ? AND status = 'recorded') AS events,"
        " (SELECT COUNT(*) FROM dra_settlements"
        "   WHERE program_id = ? AND status IN ('draft','confirmed'))"
        "   AS settlements",
        (row["id"], row["id"]),
    )
    if pending is not None and (int(pending["events"]) or int(pending["settlements"])):
        raise errors.ConflictError(
            f"demand-response program {code} still has"
            f" {pending['events']} unverified events and"
            f" {pending['settlements']} open settlements",
            code="dra_program_open_items",
        )


def set_program_status(
    store: Store, actor: str, code: str, status: str, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, PROGRAM_STATUSES, "status")
    confirmed_on = day_or_today(on, "on") if target == "active" else None
    if on is not None and target != "active":
        parse_day(on, "on")
    with store.transaction():
        row: Row = program_row(store, code)

        def guard() -> None:
            if target == "active":
                entity.require_second_person(
                    row["created_by"],
                    actor,
                    "the person who drafted the program cannot activate it",
                )
                _guard_activation(store, row, code)
            if target == "completed":
                _guard_completion(store, row, code)

        extra: dict[str, object] = {}
        if target == "active":
            extra = {"confirmed_by": actor, "confirmed_on": confirmed_on}
        entity.apply_status_change(
            store,
            actor,
            table="dra_programs",
            label="demand-response program",
            row=row,
            target=target,
            transitions=PROGRAM_TRANSITIONS,
            audit_action="draprog.status",
            entity="dra_program",
            guard=guard,
            extra=extra,
        )
        return get_program(store, code)
