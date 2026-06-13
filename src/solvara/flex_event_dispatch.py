"""Flexibility event dispatch: allocation to enrolled loads.

Split from ``flex_events`` (event register) at the dispatch seam:
allocation is greedy by ramp time over eligible loads, minimum
notice is enforced, and if eligible capacity cannot cover the
target the whole dispatch rolls back.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from solvara import entity, flex_events, validate
from solvara.entity_lifecycle import update_row
from solvara.errors import ConflictError, ValidationError
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import format_instant, parse_instant
from solvara.units import format_kw


def _eligible_loads(store: Store, event: Row, dispatched_at: datetime) -> list[Row]:
    start = parse_instant(str(event["starts_at"]))
    end = parse_instant(str(event["ends_at"]))
    minutes = flex_events.duration_minutes(event)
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
            # strftime, not datetime(): stored instants use a T
            # separator and Z suffix; a space-separated rendering
            # compares below every stored instant and would
            # silently disable this recovery check.
            " AND strftime('%Y-%m-%dT%H:%M:%SZ', flex_events.ends_at,"
            " '+' || ? || ' minutes') > ?"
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


def _dispatch_event(store: Store, actor: str, event: Row, at: str | None) -> None:
    if not at:
        raise ValidationError(
            "dispatching an event requires --at (the dispatch instant)",
            code="dispatch_time_required",
        )
    dispatched_at = flex_events.whole_minutes(parse_instant(at, "at"), "at")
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


def set_event_status(
    store: Store, actor: str, code: str, status: str, at: str | None = None
) -> Payload:
    target = validate.require_choice(status, flex_events.EVENT_STATUSES, "status")
    with store.transaction():
        event = flex_events.event_row(store, code)
        entity.check_transition(
            "flex event", code, str(event["status"]), target, flex_events.EVENT_TRANSITIONS
        )
        extra: dict[str, object] = {}
        if target == "dispatched":
            _dispatch_event(store, actor, event, at)
            extra = {
                "dispatched_by": actor,
                "dispatched_at": format_instant(parse_instant(str(at), "at")),
            }
        elif target == "completed":
            if at:
                completed_at = parse_instant(at, "at")
                if completed_at < parse_instant(str(event["ends_at"])):
                    raise ValidationError(
                        f"event {code} cannot complete at {format_instant(completed_at)}"
                        f" before it ends at {event['ends_at']}",
                        code="completed_before_end",
                    )
        elif target == "measured":
            pending = store.fetch_one(
                "SELECT flex_dispatches.code AS code FROM flex_dispatches"
                " WHERE flex_dispatches.event_id = ?"
                " AND flex_dispatches.status NOT IN ('opted_out','failed')"
                " AND NOT EXISTS (SELECT 1 FROM flex_measurements"
                "   WHERE flex_measurements.event_id = flex_dispatches.event_id"
                "   AND flex_measurements.load_id = flex_dispatches.load_id)"
                " ORDER BY flex_dispatches.code LIMIT 1",
                (event["id"],),
            )
            if pending is not None:
                raise ConflictError(
                    f"dispatch {pending['code']} has no measurement;"
                    f" event {code} cannot be measured yet",
                    code="measurement_missing",
                )
            measured = store.fetch_one(
                "SELECT COUNT(*) AS n FROM flex_measurements WHERE event_id = ?",
                (event["id"],),
            )
            if measured is None or int(measured["n"]) == 0:
                raise ConflictError(
                    f"event {code} has no measurements at all",
                    code="measurement_missing",
                )
        elif target == "settled":
            raise ConflictError(
                f"event {code} settles only by confirming its settlement,"
                " not by a direct status move",
                code="settlement_required",
            )
        elif target == "cancelled" and event["status"] == "dispatched":
            live = store.fetch_all(
                "SELECT * FROM flex_dispatches WHERE event_id = ?"
                " AND status IN ('instructed','acknowledged') ORDER BY code",
                (event["id"],),
            )
            for dispatch in live:
                update_row(store, "flex_dispatches", dispatch["id"], {"status": "failed"})
                store.audit(
                    actor,
                    "flexdispatch.status",
                    "flex_dispatch",
                    str(dispatch["code"]),
                    f"{dispatch['status']}->failed (event cancelled)",
                )
        entity.apply_status_change(
            store,
            actor,
            table="flex_events",
            label="flex event",
            row=event,
            target=target,
            transitions=flex_events.EVENT_TRANSITIONS,
            audit_action="flexevent.status",
            entity="flex_event",
            extra=extra,
        )
        return flex_events.get_event(store, code)
