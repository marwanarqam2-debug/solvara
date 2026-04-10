"""Dispatch instructions issued to loads for a flex event.

Dispatch must happen at least the portfolio's minimum notice
before the event starts, and allocation is greedy by ramp time
(fastest first, code as tiebreak) over loads that are active, match
the direction, are inside their availability window for the whole
event, can sustain the duration, can ramp within the notice given,
and are not still recovering from a previous event. If eligible
capacity cannot cover the target the whole dispatch rolls back with
the event status move: a partial instruction set is never left
behind. Each instruction is a coded dispatch the load acknowledges,
opts out of, or fails; acknowledgement after the event starts is
refused — a late ack is not a commitment anyone can settle on.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from solvara import entity, validate
from solvara.errors import ConflictError, ValidationError
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import format_instant, parse_instant
from solvara.units import format_kw

DISPATCH_STATUSES = ("instructed", "acknowledged", "opted_out", "failed")
DISPATCH_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "instructed": ("acknowledged", "opted_out", "failed"),
    "acknowledged": ("opted_out", "failed"),
    "opted_out": (),
    "failed": (),
}


_DISPATCH_SELECT = (
    "SELECT flex_dispatches.*, flex_events.code AS event_code,"
    " flex_events.status AS event_status,"
    " flex_events.starts_at AS event_starts_at,"
    " flex_events.direction AS direction,"
    " flex_loads.code AS load_code FROM flex_dispatches"
    " JOIN flex_events ON flex_events.id = flex_dispatches.event_id"
    " JOIN flex_loads ON flex_loads.id = flex_dispatches.load_id"
)
_DISPATCH_SPEC: entity.Spec = (
    "code",
    ("event", "event_code"),
    ("load", "load_code"),
    "direction",
    "instructed_w",
    entity.kw_field("instructed_kw", "instructed_w"),
    "status",
    "acknowledged_at",
    "created_by",
    *entity.SPEC_TAIL,
)
dispatch_row = entity.row_lookup(_DISPATCH_SELECT, "flex_dispatches", "flex dispatch")
get_dispatch = entity.presenter(dispatch_row, _DISPATCH_SPEC)
list_dispatches = entity.lister(
    "list_dispatches",
    _DISPATCH_SELECT,
    _DISPATCH_SPEC,
    "flex_dispatches.code",
    (
        ("event_code", "flex_events.code", validate.optional_code),
        ("load_code", "flex_loads.code", validate.optional_code),
        ("status", "flex_dispatches.status", validate.choice_filter(DISPATCH_STATUSES, "status")),
    ),
)


def set_dispatch_status(
    store: Store, actor: str, code: str, status: str, at: str | None = None
) -> Payload:
    target = validate.require_choice(status, DISPATCH_STATUSES, "status")
    with store.transaction():
        dispatch = dispatch_row(store, code)
        entity.check_transition(
            "flex dispatch", code, str(dispatch["status"]), target, DISPATCH_TRANSITIONS
        )
        if dispatch["event_status"] != "dispatched":
            raise ConflictError(
                f"event {dispatch['event_code']} is {dispatch['event_status']};"
                f" dispatch {code} can no longer change",
                code="event_not_dispatched",
            )
        extra: dict[str, object] = {}
        if target == "acknowledged":
            if not at:
                raise ValidationError(
                    "acknowledging a dispatch requires --at", code="ack_time_required"
                )
            ack_at = whole_minutes(parse_instant(at, "at"), "at")
            if ack_at > parse_instant(str(dispatch["event_starts_at"])):
                raise ValidationError(
                    f"dispatch {code} acknowledged at {format_instant(ack_at)}"
                    f" after the event starts at {dispatch['event_starts_at']}",
                    code="ack_after_start",
                )
            extra = {"acknowledged_at": format_instant(ack_at)}
        entity.apply_status_change(
            store,
            actor,
            table="flex_dispatches",
            label="flex dispatch",
            row=dispatch,
            target=target,
            transitions=DISPATCH_TRANSITIONS,
            audit_action="flexdispatch.status",
            entity="flex_dispatch",
            extra=extra,
        )
        return get_dispatch(store, code)


def duration_minutes(row: Row) -> int:
    start = parse_instant(str(row["starts_at"]))
    end = parse_instant(str(row["ends_at"]))
    return int((end - start).total_seconds()) // 60


def whole_minutes(moment: datetime, field: str) -> datetime:
    if moment.second or moment.microsecond:
        raise ValidationError(
            f"{field} must be a whole minute: {format_instant(moment)}",
            code="not_whole_minute",
        )
    return moment


def _eligible_loads(store: Store, event: Row, dispatched_at: datetime) -> list[Row]:
    start = parse_instant(str(event["starts_at"]))
    end = parse_instant(str(event["ends_at"]))
    minutes = duration_minutes(event)
    start_minute = start.hour * 60 + start.minute
    loads = store.fetch_all(
        "SELECT * FROM flex_loads WHERE portfolio_id = ? AND status = 'active'"
        " AND direction = ? ORDER BY ramp_minutes, code",
        (event["portfolio_id"], event["direction"]),
    )
    eligible: list[Row] = []
    for load in loads:
        if int(load["max_duration_minutes"]) < minutes:
            continue
        if start_minute < int(load["window_start_minute"]):
            continue
        if start_minute + minutes > int(load["window_end_minute"]):
            continue
        # Elapsed compare: dispatched_at + ramp is unrepresentable
        # for a dispatch near the calendar maximum.
        if start - dispatched_at < timedelta(minutes=int(load["ramp_minutes"])):
            continue
        busy = store.fetch_one(
            "SELECT flex_dispatches.code AS code FROM flex_dispatches"
            " JOIN flex_events ON flex_events.id = flex_dispatches.event_id"
            " WHERE flex_dispatches.load_id = ?"
            " AND flex_dispatches.status IN ('instructed','acknowledged')"
            " AND flex_events.status IN ('dispatched','completed','measured','settled')"
            " AND flex_events.id != ?"
            " AND flex_events.starts_at < ?"
            " AND datetime(flex_events.ends_at, '+' || ? || ' minutes') > ?"
            " ORDER BY flex_dispatches.code LIMIT 1",
            (
                load["id"],
                event["id"],
                format_instant(end),
                int(load["recovery_minutes"]),
                format_instant(start),
            ),
        )
        if busy is not None:
            continue
        eligible.append(load)
    return eligible


def dispatch_event(store: Store, actor: str, event: Row, at: str | None) -> None:
    if not at:
        raise ValidationError(
            "dispatching an event requires --at (the dispatch instant)",
            code="dispatch_time_required",
        )
    dispatched_at = whole_minutes(parse_instant(at, "at"), "at")
    start = parse_instant(str(event["starts_at"]))
    notice = int(event["min_notice_minutes"])
    # Elapsed compare: start - notice underflows for an event
    # starting in the first hour of the calendar.
    if start - dispatched_at < timedelta(minutes=notice):
        raise ConflictError(
            f"dispatch at {format_instant(dispatched_at)} gives less than"
            f" the {notice} minutes' notice portfolio"
            f" {event['portfolio_code']} requires before"
            f" {format_instant(start)}",
            code="insufficient_notice",
        )
    loads = _eligible_loads(store, event, dispatched_at)
    capacity = sum(int(load["enrolled_w"]) for load in loads)
    target = int(event["target_w"])
    if capacity < target:
        raise ConflictError(
            f"only {format_kw(capacity)} kW of eligible {event['direction']}"
            f" capacity can serve event {event['code']};"
            f" target is {format_kw(target)} kW",
            code="insufficient_flexible_capacity",
        )
    remaining = target
    for index, load in enumerate(loads, start=1):
        if remaining <= 0:
            break
        instructed = min(int(load["enrolled_w"]), remaining)
        remaining -= instructed
        entity.insert_coded_row(
            store,
            actor,
            table="flex_dispatches",
            values={
                "code": f"{event['code']}-D{index:02d}",
                "event_id": event["id"],
                "load_id": load["id"],
                "instructed_w": instructed,
                "status": "instructed",
                "acknowledged_at": None,
                "created_by": actor,
                "note": "",
            },
            audit_action="flexdispatch.add",
            entity="flex_dispatch",
            detail=(
                f"{load['code']} instructed {format_kw(instructed)} kW"
                f" for event {event['code']}"
            ),
        )
