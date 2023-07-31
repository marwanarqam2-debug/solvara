"""Shadow-flicker curtailment scheduling.

A curtailment is a planned turbine stop covering part or all of a
predicted flicker event. It is scheduled, approved by a second
person, then executed or cancelled. Only approved and executed
curtailments reduce an event's effective minutes, so a merely
scheduled stop cannot make an over-budget calendar look compliant.

The window must overlap its event and name the same turbine: a stop
on another turbine, or at another time, saves no flicker at this
receptor. Approved curtailments on one event may not overlap each
other, so saved minutes are never counted twice.
"""

from __future__ import annotations

from solvara import entity, errors, flicker, flicker_events, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import format_instant, now_utc, parse_day, parse_instant

CURTAILMENT_STATUSES = ("scheduled", "approved", "executed", "cancelled")
CURTAILMENT_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "scheduled": ("approved", "cancelled"),
    "approved": ("executed", "cancelled"),
    "executed": (),
    "cancelled": (),
}

_SELECT = (
    "SELECT flicker_curtailments.*, flicker_events.code AS event_code,"
    " flicker_events.starts_at AS event_starts_at,"
    " flicker_events.ends_at AS event_ends_at,"
    " flicker_calendars.code AS calendar_code,"
    " noise_receptors.code AS receptor_code, sites.code AS site_code,"
    " assets.code AS asset_code FROM flicker_curtailments"
    " JOIN flicker_events ON flicker_events.id = flicker_curtailments.event_id"
    " JOIN flicker_calendars ON flicker_calendars.id = flicker_events.calendar_id"
    " JOIN noise_receptors ON noise_receptors.id = flicker_calendars.receptor_id"
    " JOIN sites ON sites.id = noise_receptors.site_id"
    " JOIN assets ON assets.id = flicker_curtailments.asset_id"
)
_SPEC: entity.Spec = (
    "code",
    ("event", "event_code"),
    ("calendar", "calendar_code"),
    ("receptor", "receptor_code"),
    ("site", "site_code"),
    ("turbine", "asset_code"),
    "starts_at",
    "ends_at",
    "status",
    "created_by",
    "approved_by",
    "approved_on",
    *entity.SPEC_TAIL,
)
curtailment_row = entity.row_lookup(_SELECT, "flicker_curtailments", "flicker curtailment")


def present_curtailment(_store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    presented["window_minutes"] = flicker.overlap_minutes(
        str(row["starts_at"]), str(row["ends_at"]), str(row["starts_at"]), str(row["ends_at"])
    )
    presented["saved_minutes"] = flicker.overlap_minutes(
        str(row["event_starts_at"]),
        str(row["event_ends_at"]),
        str(row["starts_at"]),
        str(row["ends_at"]),
    )
    presented["counts_toward_budget"] = row["status"] in ("approved", "executed")
    return presented


get_curtailment = entity.derived_presenter(curtailment_row, present_curtailment)

list_curtailments = entity.presenting_lister(
    "list_curtailments",
    _SELECT,
    _SPEC,
    "flicker_curtailments.starts_at, flicker_curtailments.code",
    (
        ("event_code", "flicker_events.code", validate.optional_code),
        ("calendar_code", "flicker_calendars.code", validate.optional_code),
        ("receptor_code", "noise_receptors.code", validate.optional_code),
        ("site_code", "sites.code", validate.optional_code),
        ("asset_code", "assets.code", validate.optional_code),
        (
            "status",
            "flicker_curtailments.status",
            validate.choice_filter(CURTAILMENT_STATUSES, "status"),
        ),
    ),
    get_curtailment,
)


def add_curtailment(
    store: Store,
    actor: str,
    *,
    code: str,
    event_code: str,
    starts_at: str,
    ends_at: str,
    asset_code: str | None = None,
    note: str = "",
) -> Payload:
    """Schedule a stop over a predicted/confirmed event.

    The turbine defaults to the event's turbine; naming a different
    one is refused, because stopping another turbine saves no
    flicker from this event.
    """
    code = validate.require_code(code)
    starts = parse_instant(starts_at, "starts_at")
    ends = parse_instant(ends_at, "ends_at")
    flicker.window_minutes(starts, ends, "curtailment")
    note = validate.optional_text(note, "note")
    with store.transaction():
        event = flicker_events.event_row(store, event_code)
        if event["status"] not in ("predicted", "confirmed"):
            raise errors.ConflictError(
                f"flicker event {event_code} is {event['status']};"
                " only predicted or confirmed events can be curtailed",
                code="event_not_curtailable",
            )
        if asset_code is not None and asset_code != event["asset_code"]:
            raise errors.ValidationError(
                f"curtailment turbine {asset_code} is not the event turbine"
                f" {event['asset_code']}; stopping it saves no flicker here",
                code="curtailment_turbine_mismatch",
            )
        saved = flicker.overlap_minutes(
            str(event["starts_at"]),
            str(event["ends_at"]),
            format_instant(starts),
            format_instant(ends),
        )
        if saved == 0:
            raise errors.ValidationError(
                f"curtailment window does not overlap flicker event {event_code}"
                f" ({event['starts_at']} to {event['ends_at']})",
                code="curtailment_no_overlap",
            )
        return entity.create_row(
            store,
            actor,
            table="flicker_curtailments",
            label="flicker curtailment",
            values={
                "code": code,
                "event_id": event["id"],
                "asset_id": event["asset_id"],
                "starts_at": format_instant(starts),
                "ends_at": format_instant(ends),
                "status": "scheduled",
                "created_by": actor,
                "note": note,
            },
            audit_action="flicker.curtail_add",
            entity="flicker_curtailment",
            detail=f"saves {saved} min of {event_code} at {event['receptor_code']}",
            present_row=lambda s, c: get_curtailment(s, c),
        )


def set_curtailment_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    """scheduled -> approved (second person) -> executed/cancelled."""
    target = validate.require_choice(status, CURTAILMENT_STATUSES, "status")
    day = parse_day(on, "approved_on").isoformat() if on else now_utc().date().isoformat()
    with store.transaction():
        row = curtailment_row(store, code)
        entity.check_transition(
            "flicker curtailment", code, str(row["status"]), target, CURTAILMENT_TRANSITIONS
        )
        extra: dict[str, object] = {}
        if target == "approved":
            entity.require_second_person(
                row["created_by"],
                actor,
                f"flicker curtailment {code} was scheduled by {actor};"
                " a second person must approve the stop",
            )
            overlap = store.fetch_one(
                "SELECT code FROM flicker_curtailments WHERE event_id = ?"
                " AND status IN ('approved','executed') AND id != ?"
                " AND starts_at < ? AND ? < ends_at"
                " ORDER BY code LIMIT 1",
                (row["event_id"], row["id"], row["ends_at"], row["starts_at"]),
            )
            if overlap is not None:
                raise errors.ConflictError(
                    f"flicker curtailment {code} overlaps approved curtailment"
                    f" {overlap['code']} on event {row['event_code']};"
                    " saved minutes would count twice",
                    code="curtailment_overlap",
                )
            extra = {"approved_by": actor, "approved_on": day}
        if target == "executed" and day < str(row["starts_at"])[:10]:
            raise errors.ValidationError(
                f"executed_on {day} precedes the curtailment window"
                f" starting {str(row['starts_at'])[:10]}",
                code="executed_before_window",
            )
        entity.apply_status_change(
            store,
            actor,
            table="flicker_curtailments",
            label="flicker curtailment",
            row=row,
            target=target,
            transitions=CURTAILMENT_TRANSITIONS,
            audit_action="flicker.curtail_status",
            entity="flicker_curtailment",
            extra=extra,
        )
        return get_curtailment(store, code)
