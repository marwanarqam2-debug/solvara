"""Predicted shadow-flicker events on a calendar.

Split from flicker.py at the event seam: events are the modelled
windows from a named turbine, confirmed, occurred with signed-off
actual minutes, or cancelled. They may not overlap at a receptor,
because flicker from two turbines at the same minute is still one
minute of flicker.
"""

from __future__ import annotations

from solvara import entity, errors, flicker, noise, sites, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import format_instant, parse_instant

EVENT_STATUSES = ("predicted", "confirmed", "occurred", "cancelled")
EVENT_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "predicted": ("confirmed", "occurred", "cancelled"),
    "confirmed": ("occurred", "cancelled"),
    "occurred": (),
    "cancelled": (),
}


_EVENT_SELECT = (
    "SELECT flicker_events.*, flicker_calendars.code AS calendar_code,"
    " flicker_calendars.year AS calendar_year,"
    " noise_receptors.code AS receptor_code, sites.code AS site_code,"
    " assets.code AS asset_code FROM flicker_events"
    " JOIN flicker_calendars ON flicker_calendars.id = flicker_events.calendar_id"
    " JOIN noise_receptors ON noise_receptors.id = flicker_calendars.receptor_id"
    " JOIN sites ON sites.id = noise_receptors.site_id"
    " JOIN assets ON assets.id = flicker_events.asset_id"
)
_EVENT_SPEC: entity.Spec = (
    "code",
    ("calendar", "calendar_code"),
    ("receptor", "receptor_code"),
    ("site", "site_code"),
    ("turbine", "asset_code"),
    "starts_at",
    "ends_at",
    "status",
    "actual_minutes",
    "created_by",
    *entity.SPEC_TAIL,
)
event_row = entity.row_lookup(_EVENT_SELECT, "flicker_events", "flicker event")


def present_event(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _EVENT_SPEC)
    window = flicker.overlap_minutes(
        str(row["starts_at"]), str(row["ends_at"]), str(row["starts_at"]), str(row["ends_at"])
    )
    presented["predicted_minutes"] = window
    presented["curtailed_minutes"] = (
        flicker.curtailment_saved_minutes(store, row) if row["status"] != "occurred" else 0
    )
    presented["effective_minutes"] = flicker.event_effective_minutes(store, row)
    return presented


get_event = entity.derived_presenter(event_row, present_event)

list_events = entity.presenting_lister(
    "list_events",
    _EVENT_SELECT,
    _EVENT_SPEC,
    "flicker_events.starts_at, flicker_events.code",
    (
        ("calendar_code", "flicker_calendars.code", validate.optional_code),
        ("receptor_code", "noise_receptors.code", validate.optional_code),
        ("site_code", "sites.code", validate.optional_code),
        ("asset_code", "assets.code", validate.optional_code),
        ("status", "flicker_events.status", validate.choice_filter(EVENT_STATUSES, "status")),
    ),
    get_event,
)


def add_event(
    store: Store,
    actor: str,
    *,
    code: str,
    calendar_code: str,
    asset_code: str,
    starts_at: str,
    ends_at: str,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    starts = parse_instant(starts_at, "starts_at")
    ends = parse_instant(ends_at, "ends_at")
    minutes = flicker.window_minutes(starts, ends, "flicker event")
    if minutes > 720:
        raise errors.ValidationError(
            f"a flicker event may not exceed 720 minutes: {minutes}",
            code="event_too_long",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        calendar = flicker.calendar_row(store, calendar_code)
        if calendar["status"] in ("superseded", "closed"):
            raise errors.ConflictError(
                f"flicker calendar {calendar_code} is {calendar['status']};"
                " it takes no new events",
                code="calendar_closed",
            )
        if starts.year != int(calendar["year"]):
            raise errors.ValidationError(
                f"event starts in {starts.year}, outside calendar"
                f" {calendar_code} year {calendar['year']}",
                code="event_outside_calendar_year",
            )
        receptor = noise.require_live_receptor(store, str(calendar["receptor_code"]))
        site = sites.get_site_row(store, str(calendar["site_code"]))
        turbine = noise.require_turbine(store, site, asset_code)
        overlap = store.fetch_one(
            "SELECT flicker_events.code AS code FROM flicker_events"
            " JOIN flicker_calendars"
            "   ON flicker_calendars.id = flicker_events.calendar_id"
            " WHERE flicker_calendars.receptor_id = ?"
            " AND flicker_events.status != 'cancelled'"
            " AND flicker_events.starts_at < ? AND ? < flicker_events.ends_at"
            " ORDER BY flicker_events.code LIMIT 1",
            (receptor["id"], format_instant(ends), format_instant(starts)),
        )
        if overlap is not None:
            raise errors.ConflictError(
                f"flicker event overlaps {overlap['code']} at receptor"
                f" {receptor['code']}; overlapping flicker counts once",
                code="event_overlap",
            )
        return entity.create_row(
            store,
            actor,
            table="flicker_events",
            label="flicker event",
            values={
                "code": code,
                "calendar_id": calendar["id"],
                "asset_id": turbine["id"],
                "starts_at": format_instant(starts),
                "ends_at": format_instant(ends),
                "status": "predicted",
                "created_by": actor,
                "note": note,
            },
            audit_action="flicker.event_add",
            entity="flicker_event",
            detail=f"{minutes} min from {asset_code} on {calendar_code}",
            present_row=lambda s, c: get_event(s, c),
        )


def set_event_status(
    store: Store,
    actor: str,
    code: str,
    status: str,
    *,
    actual_minutes: int | None = None,
) -> Payload:
    """predicted -> confirmed/occurred (second person)/cancelled."""
    target = validate.require_choice(status, EVENT_STATUSES, "status")
    if target == "occurred" and actual_minutes is None:
        raise errors.ValidationError(
            "an occurred flicker event needs its actual minutes",
            code="actual_minutes_required",
        )
    if target != "occurred" and actual_minutes is not None:
        raise errors.ValidationError(
            "actual minutes belong to an occurred event only",
            code="actual_minutes_not_allowed",
        )
    if actual_minutes is not None and not 0 <= actual_minutes <= 1440:
        raise errors.ValidationError(
            f"actual_minutes must be 0..1440: {actual_minutes}",
            code="actual_minutes_out_of_range",
        )
    with store.transaction():
        row = event_row(store, code)
        entity.check_transition(
            "flicker event", code, str(row["status"]), target, EVENT_TRANSITIONS
        )
        extra: dict[str, object] = {}
        if target == "occurred":
            entity.second_person(
                row,
                "created_by",
                actor,
                "flicker event",
                code,
                "predicted",
                "sign off what actually occurred",
            )
            extra = {"actual_minutes": actual_minutes}
        if target == "cancelled":
            live = store.fetch_one(
                "SELECT code FROM flicker_curtailments WHERE event_id = ?"
                " AND status IN ('scheduled','approved') ORDER BY code LIMIT 1",
                (row["id"],),
            )
            if live is not None:
                raise errors.ConflictError(
                    f"flicker event {code} still has live curtailment"
                    f" {live['code']}; cancel it first",
                    code="event_curtailment_live",
                )
        entity.apply_status_change(
            store,
            actor,
            table="flicker_events",
            label="flicker event",
            row=row,
            target=target,
            transitions=EVENT_TRANSITIONS,
            audit_action="flicker.event_status",
            entity="flicker_event",
            extra=extra,
        )
        return get_event(store, code)
