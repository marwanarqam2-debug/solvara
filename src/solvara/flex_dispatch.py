"""Dispatch instructions issued to loads for a flex event.

Dispatch allocation itself lives with the event lifecycle in
``flex_events`` (it must roll back with the status move); this
module owns the instruction register: presentation, listing and
the acknowledge / opt-out / fail moves a load can make while its
event is dispatched. Acknowledgement after the event starts is
refused — a late ack is not a commitment anyone can settle on.
"""

from __future__ import annotations

from solvara import entity, validate
from solvara.errors import ConflictError, ValidationError
from solvara.flex_events import whole_minutes
from solvara.render import Payload
from solvara.store import Store
from solvara.timeutil import format_instant, parse_instant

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
