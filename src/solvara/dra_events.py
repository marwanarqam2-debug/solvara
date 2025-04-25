"""Dispatch events: baseline against actual, never a typed reduction.

When the grid operator calls a program, the event records what was
dispatched (capacity for a duration), the counterfactual baseline
energy and the metered actual. Curtailed energy, delivered capacity
and performance against the dispatch all derive from those three
measurements in integer arithmetic: actual above baseline is a
negative response and curtails nothing, and over-delivery is
visible in performance but capped when settlement pays for it.
Verification is second-person, and only a verified event earns
performance money or draws a shortfall penalty.
"""

from __future__ import annotations

from solvara import dra_aggregators as aggregators
from solvara import dra_programs as programs
from solvara import entity, errors, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import parse_day
from solvara.units import half_up_div, ratio_bp, require_non_negative, require_positive

EVENT_STATUSES = ("recorded", "verified", "void")
EVENT_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "recorded": ("verified", "void"),
    "verified": (),
    "void": (),
}

_SELECT = (
    "SELECT dra_events.*, dra_programs.code AS program_code,"
    " dra_programs.status AS program_status,"
    " dra_aggregators.code AS aggregator_code"
    " FROM dra_events"
    " JOIN dra_programs ON dra_programs.id = dra_events.program_id"
    " JOIN dra_aggregators ON dra_aggregators.id = dra_programs.aggregator_id"
)
_SPEC: entity.Spec = (
    "code",
    ("program", "program_code"),
    "program_status",
    ("aggregator", "aggregator_code"),
    "event_on",
    "duration_minutes",
    "dispatched_capacity_w",
    entity.kw_field("dispatched_capacity_kw", "dispatched_capacity_w"),
    "dispatched_wh",
    entity.kwh_field("dispatched_kwh", "dispatched_wh"),
    "baseline_wh",
    entity.kwh_field("baseline_kwh", "baseline_wh"),
    "actual_wh",
    entity.kwh_field("actual_kwh", "actual_wh"),
    "curtailed_wh",
    entity.kwh_field("curtailed_kwh", "curtailed_wh"),
    "delivered_capacity_w",
    entity.kw_field("delivered_capacity_kw", "delivered_capacity_w"),
    "status",
    "created_by",
    "verified_by",
    "verified_on",
    *entity.SPEC_TAIL,
)
event_row = entity.row_lookup(_SELECT, "dra_events", "demand-response event", "dra_event_not_found")


def present_event(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    dispatched_wh = int(row["dispatched_wh"])
    curtailed_wh = int(row["curtailed_wh"])
    presented["performance_bp"] = ratio_bp(curtailed_wh, dispatched_wh)
    presented["shortfall_wh"] = max(dispatched_wh - curtailed_wh, 0)
    presented["over_delivered"] = curtailed_wh > dispatched_wh
    return presented


get_event = entity.derived_presenter(event_row, present_event)
list_events = entity.presenting_lister(
    "list_events",
    _SELECT,
    _SPEC,
    "dra_events.event_on, dra_events.code",
    (
        ("program_code", "dra_programs.code", validate.optional_code),
        ("status", "dra_events.status", validate.choice_filter(EVENT_STATUSES, "status")),
    ),
    get_event,
)


def add_event(
    store: Store,
    actor: str,
    *,
    code: str,
    program_code: str,
    event_on: str,
    duration_minutes: int,
    dispatched_capacity_w: int,
    baseline_wh: int,
    actual_wh: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    event_day = parse_day(event_on, "event_on").isoformat()
    if not 1 <= duration_minutes <= 1440:
        raise errors.ValidationError(
            "duration_minutes must be between 1 and 1440",
            code="dra_event_duration_out_of_range",
        )
    require_positive(dispatched_capacity_w, "dispatched_capacity")
    require_positive(baseline_wh, "baseline")
    require_non_negative(actual_wh, "actual")
    note = validate.optional_text(note, "note")
    with store.transaction():
        program = programs.require_program(store, program_code, active=True)
        aggregators.require_aggregator(store, str(program["aggregator_code"]), active=True)
        if not str(program["starts_on"]) <= event_day < str(program["ends_on"]):
            raise errors.ValidationError(
                "event_on falls outside the program window",
                code="dra_event_outside_program",
            )
        if dispatched_capacity_w > int(program["committed_capacity_w"]):
            raise errors.ValidationError(
                "dispatched capacity exceeds the program commitment",
                code="dra_event_above_commitment",
            )
        curtailed_wh = max(baseline_wh - actual_wh, 0)
        dispatched_wh = half_up_div(dispatched_capacity_w * duration_minutes, 60)
        delivered_w = half_up_div(curtailed_wh * 60, duration_minutes)
        return entity.create_row(
            store,
            actor,
            table="dra_events",
            label="demand-response event",
            values={
                "code": code,
                "program_id": program["id"],
                "event_on": event_day,
                "duration_minutes": duration_minutes,
                "dispatched_capacity_w": dispatched_capacity_w,
                "dispatched_wh": dispatched_wh,
                "baseline_wh": baseline_wh,
                "actual_wh": actual_wh,
                "curtailed_wh": curtailed_wh,
                "delivered_capacity_w": delivered_w,
                "status": "recorded",
                "created_by": actor,
                "note": note,
            },
            audit_action="draevent.add",
            entity="dra_event",
            detail=(
                f"{program_code} {event_day} curtailed {curtailed_wh}Wh"
                f" of {dispatched_wh}Wh dispatched"
            ),
            present_row=lambda s, c: get_event(s, c),
        )


_EVENT_DECISION = entity.DatedDecision(
    anchor_column="event_on",
    audit_action="draevent.status",
    before_code="dra_verified_before_event",
    by_column="verified_by",
    date_label="verified_on",
    decisive="verified",
    entity="dra_event",
    label="demand-response event",
    message=(
        "demand-response event {code} was recorded by {actor};" " a second person must verify it"
    ),
    on_column="verified_on",
    table="dra_events",
    transitions=EVENT_TRANSITIONS,
)


def set_event_status(
    store: Store, actor: str, code: str, status: str, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, EVENT_STATUSES, "status")
    return entity.second_person_dated_status(
        store,
        actor,
        lookup=event_row,
        get_one=get_event,
        code=code,
        target=target,
        on=on,
        decision=_EVENT_DECISION,
    )
