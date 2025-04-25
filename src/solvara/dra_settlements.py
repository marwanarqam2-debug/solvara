"""Aggregator settlements: one program period, priced from records.

A settlement snapshots a period inside the program window and
prices it entirely from stored records, never from typed amounts:
availability is the committed kilowatts at the program's monthly
rate pro-rated over the period days (a 30-day month), performance
pays verified curtailed energy capped at what was dispatched, and
the penalty charges verified shortfall at the program's penalty
rate. The net may go negative — an aggregator that repeatedly
under-delivers owes money — and a positive net splits between
participants and the aggregator at the registered share, while a
negative net stays with the aggregator whole.

Periods may not overlap another live settlement for the program,
so no event is ever paid twice. Confirmation is second-person,
on or after the period end, and is refused while an event in the
period is still unverified, so money never confirms over pending
measurement. Amounts are a snapshot: verifying an event after a
settlement is drafted does not rewrite it — void and re-draft.
"""

from __future__ import annotations

from solvara import dra_programs as programs
from solvara import entity, errors, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day
from solvara.units import half_up_div, ratio_bp

SETTLEMENT_STATUSES = ("draft", "confirmed", "settled", "void")
SETTLEMENT_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("confirmed", "void"),
    "confirmed": ("settled", "void"),
    "settled": (),
    "void": (),
}

_SELECT = (
    "SELECT dra_settlements.*, dra_programs.code AS program_code,"
    " dra_programs.status AS program_status,"
    " dra_aggregators.code AS aggregator_code,"
    " dra_aggregators.participant_share_bp AS participant_share_bp"
    " FROM dra_settlements"
    " JOIN dra_programs ON dra_programs.id = dra_settlements.program_id"
    " JOIN dra_aggregators ON dra_aggregators.id = dra_programs.aggregator_id"
)
_SPEC: entity.Spec = (
    "code",
    ("program", "program_code"),
    "program_status",
    ("aggregator", "aggregator_code"),
    "period_start",
    "period_end",
    "event_count",
    "dispatched_wh",
    entity.kwh_field("dispatched_kwh", "dispatched_wh"),
    "performance_wh",
    entity.kwh_field("performance_kwh", "performance_wh"),
    "shortfall_wh",
    entity.kwh_field("shortfall_kwh", "shortfall_wh"),
    "availability_cents",
    entity.cents_field("availability_usd", "availability_cents"),
    "performance_cents",
    entity.cents_field("performance_usd", "performance_cents"),
    "penalty_cents",
    entity.cents_field("penalty_usd", "penalty_cents"),
    "net_cents",
    entity.cents_field("net_usd", "net_cents"),
    "due_on",
    "status",
    "created_by",
    "confirmed_by",
    "confirmed_on",
    *entity.SPEC_TAIL,
)
settlement_row = entity.row_lookup(
    _SELECT, "dra_settlements", "aggregator settlement", "dra_settlement_not_found"
)


def present_settlement(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    net = int(row["net_cents"])
    participant = half_up_div(net * int(row["participant_share_bp"]), 10_000) if net > 0 else 0
    presented["participant_share_bp"] = int(row["participant_share_bp"])
    presented["participant_cents"] = participant
    presented["aggregator_cents"] = net - participant
    presented["performance_bp"] = ratio_bp(int(row["performance_wh"]), int(row["dispatched_wh"]))
    return presented


get_settlement = entity.derived_presenter(settlement_row, present_settlement)
list_settlements = entity.presenting_lister(
    "list_settlements",
    _SELECT,
    _SPEC,
    "dra_settlements.period_start, dra_settlements.code",
    (
        ("program_code", "dra_programs.code", validate.optional_code),
        (
            "status",
            "dra_settlements.status",
            validate.choice_filter(SETTLEMENT_STATUSES, "status"),
        ),
    ),
    get_settlement,
)


def price_period(
    *,
    committed_capacity_w: int,
    availability_cents_per_kw_month: int,
    performance_cents_per_mwh: int,
    penalty_cents_per_mwh: int,
    period_days: int,
    performance_wh: int,
    shortfall_wh: int,
) -> tuple[int, int, int, int]:
    """Availability, performance, penalty and net cents for a period.

    Integer half-up arithmetic throughout: availability pro-rates
    the monthly kilowatt rate over a 30-day month, performance and
    penalty price megawatt-hours from watt-hour totals.
    """
    availability = half_up_div(
        committed_capacity_w * availability_cents_per_kw_month * period_days,
        1000 * 30,
    )
    performance = half_up_div(performance_wh * performance_cents_per_mwh, 1_000_000)
    penalty = half_up_div(shortfall_wh * penalty_cents_per_mwh, 1_000_000)
    return availability, performance, penalty, availability + performance - penalty


def add_settlement(
    store: Store,
    actor: str,
    *,
    code: str,
    program_code: str,
    period_start: str,
    period_end: str,
    due_on: str,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    start = parse_day(period_start, "period_start")
    end = parse_day(period_end, "period_end")
    due = parse_day(due_on, "due_on").isoformat()
    if end <= start:
        raise errors.ValidationError(
            "period_end must fall after period_start",
            code="dra_settlement_period_invalid",
        )
    if due < end.isoformat():
        raise errors.ValidationError(
            "due_on must not precede period_end", code="dra_settlement_due_invalid"
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        program = programs.require_program(store, program_code)
        if program["status"] not in ("active", "completed"):
            raise errors.ConflictError(
                f"demand-response program {program_code} is"
                f" {program['status']}, not active or completed",
                code="dra_program_not_settleable",
            )
        if start.isoformat() < str(program["starts_on"]) or end.isoformat() > str(
            program["ends_on"]
        ):
            raise errors.ValidationError(
                "settlement period falls outside the program window",
                code="dra_settlement_outside_program",
            )
        overlap = store.fetch_one(
            "SELECT code FROM dra_settlements WHERE program_id = ?"
            " AND status IN ('draft','confirmed','settled')"
            " AND period_start < ? AND period_end > ? ORDER BY code LIMIT 1",
            (program["id"], end.isoformat(), start.isoformat()),
        )
        if overlap is not None:
            raise errors.ConflictError(
                f"settlement period overlaps live settlement {overlap['code']}",
                code="dra_settlement_overlap",
            )
        totals = entity.require_written(
            store.fetch_one(
                "SELECT COUNT(*) AS event_count,"
                " COALESCE(SUM(dispatched_wh), 0) AS dispatched_wh,"
                " COALESCE(SUM(MIN(curtailed_wh, dispatched_wh)), 0)"
                "   AS performance_wh,"
                " COALESCE(SUM(MAX(dispatched_wh - curtailed_wh, 0)), 0)"
                "   AS shortfall_wh"
                " FROM dra_events WHERE program_id = ? AND status = 'verified'"
                " AND event_on >= ? AND event_on < ?",
                (program["id"], start.isoformat(), end.isoformat()),
            )
        )
        period_days = (end - start).days
        availability, performance, penalty, net = price_period(
            committed_capacity_w=int(program["committed_capacity_w"]),
            availability_cents_per_kw_month=int(program["availability_cents_per_kw_month"]),
            performance_cents_per_mwh=int(program["performance_cents_per_mwh"]),
            penalty_cents_per_mwh=int(program["penalty_cents_per_mwh"]),
            period_days=period_days,
            performance_wh=int(totals["performance_wh"]),
            shortfall_wh=int(totals["shortfall_wh"]),
        )
        return entity.create_row(
            store,
            actor,
            table="dra_settlements",
            label="aggregator settlement",
            values={
                "code": code,
                "program_id": program["id"],
                "period_start": start.isoformat(),
                "period_end": end.isoformat(),
                "event_count": int(totals["event_count"]),
                "dispatched_wh": int(totals["dispatched_wh"]),
                "performance_wh": int(totals["performance_wh"]),
                "shortfall_wh": int(totals["shortfall_wh"]),
                "availability_cents": availability,
                "performance_cents": performance,
                "penalty_cents": penalty,
                "net_cents": net,
                "due_on": due,
                "status": "draft",
                "created_by": actor,
                "note": note,
            },
            audit_action="drasettle.add",
            entity="dra_settlement",
            detail=(
                f"{program_code} {start}..{end} net {net} cents"
                f" over {totals['event_count']} verified events"
            ),
            present_row=lambda s, c: get_settlement(s, c),
        )


def set_settlement_status(
    store: Store, actor: str, code: str, status: str, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, SETTLEMENT_STATUSES, "status")
    confirmed_on = day_or_today(on, "on") if target == "confirmed" else None
    if on is not None and target != "confirmed":
        parse_day(on, "on")
    with store.transaction():
        row: Row = settlement_row(store, code)

        def guard() -> None:
            if target != "confirmed":
                return
            entity.require_second_person(
                row["created_by"],
                actor,
                "the person who drafted the settlement cannot confirm it",
            )
            if str(confirmed_on) < str(row["period_end"]):
                raise errors.ValidationError(
                    "confirmation date precedes period_end",
                    code="dra_confirmed_before_period_end",
                )
            pending = store.fetch_one(
                "SELECT COUNT(*) AS n FROM dra_events"
                " WHERE program_id = ? AND status = 'recorded'"
                " AND event_on >= ? AND event_on < ?",
                (row["program_id"], row["period_start"], row["period_end"]),
            )
            if pending is not None and int(pending["n"]):
                raise errors.ConflictError(
                    f"aggregator settlement {code} period still has"
                    f" {pending['n']} unverified events",
                    code="dra_settlement_events_pending",
                )

        extra: dict[str, object] = {}
        if target == "confirmed":
            extra = {"confirmed_by": actor, "confirmed_on": confirmed_on}
        entity.apply_status_change(
            store,
            actor,
            table="dra_settlements",
            label="aggregator settlement",
            row=row,
            target=target,
            transitions=SETTLEMENT_TRANSITIONS,
            audit_action="drasettle.status",
            entity="dra_settlement",
            guard=guard,
            extra=extra,
        )
        return get_settlement(store, code)
