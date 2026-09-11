"""Tracker fleets and stow events.

A tracker fleet is the moving half of a solar array: a count of
single- or dual-axis trackers with a combined rating, the wind
speed at which the fleet must stow, the angle it stows to, and the
travel limits that angle must sit inside. Fleets are planned,
activated, maintained and retired; retirement is refused while a
stow event is still open, and a fleet tied to an array may not
claim more rated power than the array itself.

A stow event records the fleet leaving tracking: wind, hail, snow,
maintenance or a grid instruction, from an instant until a second
person completes it with the energy lost while stowed. A wind stow
must be justified by a measured peak at or above the fleet's stow
threshold — pre-emptive stowing is recorded under its real reason,
not dressed as wind. Events on one fleet may not overlap, the stow
angle must sit inside the fleet's travel limits, and duration,
expected energy and loss share are derived from the stored
instants, rating and lost watt-hours.
"""

from __future__ import annotations  # noqa: I001

from collections.abc import Callable

from solvara import entity, errors, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import format_instant, parse_instant
from solvara.units import half_up_div, ratio_bp, require_non_negative

from solvara.trackers_records import (
    AXIS_KINDS as AXIS_KINDS,
    FLEET_STATUSES as FLEET_STATUSES,
    STOW_REASONS as STOW_REASONS,
    STOW_STATUSES as STOW_STATUSES,
    FLEET_TRANSITIONS as FLEET_TRANSITIONS,
    STOW_TRANSITIONS as STOW_TRANSITIONS,
    _FLEET_SELECT as _FLEET_SELECT,
    _FLEET_SPEC as _FLEET_SPEC,
    fleet_row as fleet_row,
    _STOW_SELECT as _STOW_SELECT,
    _STOW_SPEC as _STOW_SPEC,
    stow_row as stow_row,
    require_active_fleet as require_active_fleet,
    present_fleet as present_fleet,
    get_fleet as get_fleet,
    list_fleets as list_fleets,
    _require_angle as _require_angle,
    add_fleet as add_fleet,
)


def _set_fleet_status_guard(store: Store, code: str, target: str) -> Callable[[Row], None]:
    def guard(row: Row) -> None:
        if target == "retired":
            found = store.fetch_one(
                "SELECT code FROM tracker_stow_events WHERE fleet_id = ?"
                " AND status = 'active' ORDER BY code LIMIT 1",
                (row["id"],),
            )
            if found is not None:
                raise errors.ConflictError(
                    f"tracker fleet {code} still has open stow event {found['code']}",
                    code="fleet_stow_open",
                )

    return guard


set_fleet_status = entity.status_setter(
    FLEET_STATUSES,
    table="tracker_fleets",
    label="tracker fleet",
    lookup=fleet_row,
    transitions=FLEET_TRANSITIONS,
    audit_action="trackerfleet.status",
    entity="tracker_fleet",
    get_one=get_fleet,
    guard_factory=_set_fleet_status_guard,
)


def stow_duration_seconds(row: Row) -> int | None:
    """Stow duration in seconds; None while the event is open."""
    if row["ends_at"] is None:
        return None
    start = parse_instant(str(row["starts_at"]))
    end = parse_instant(str(row["ends_at"]))
    return int((end - start).total_seconds())


def present_stow(_store: Store, row: Row) -> Payload:
    presented = entity.present(row, _STOW_SPEC)
    seconds = stow_duration_seconds(row)
    presented["duration_seconds"] = seconds
    presented["duration_minutes"] = half_up_div(seconds, 60) if seconds is not None else None
    if seconds is not None and row["lost_energy_wh"] is not None:
        expected = half_up_div(int(row["fleet_rated_power_w"]) * seconds, 3600)
        presented["expected_energy_wh"] = expected
        presented["loss_share_bp"] = ratio_bp(int(row["lost_energy_wh"]), expected)
    else:
        presented["expected_energy_wh"] = None
        presented["loss_share_bp"] = None
    presented["fleet_stow_wind_tenths_ms"] = int(row["fleet_stow_wind_tenths_ms"])
    presented["wind_above_threshold"] = int(row["peak_wind_tenths_ms"]) >= int(
        row["fleet_stow_wind_tenths_ms"]
    )
    return presented


get_stow = entity.derived_presenter(stow_row, present_stow)

list_stows = entity.presenting_lister(
    "list_stows",
    _STOW_SELECT,
    _STOW_SPEC,
    "tracker_stow_events.starts_at, tracker_stow_events.code",
    (
        ("fleet_code", "tracker_fleets.code", validate.optional_code),
        ("site_code", "sites.code", validate.optional_code),
        ("status", "tracker_stow_events.status", validate.choice_filter(STOW_STATUSES, "status")),
        ("reason", "tracker_stow_events.reason", validate.choice_filter(STOW_REASONS, "reason")),
    ),
    get_stow,
)


def add_stow(
    store: Store,
    actor: str,
    *,
    code: str,
    fleet_code: str,
    reason: str,
    starts_at: str,
    peak_wind_tenths_ms: int,
    angle_tenths_deg: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    reason = validate.require_choice(reason, STOW_REASONS, "reason")
    start = parse_instant(starts_at, "starts_at")
    require_non_negative(peak_wind_tenths_ms, "peak_wind")
    _require_angle(angle_tenths_deg, "angle")
    note = validate.optional_text(note, "note")
    with store.transaction():
        fleet = require_active_fleet(store, fleet_code)
        if not (
            int(fleet["min_angle_tenths_deg"])
            <= angle_tenths_deg
            <= int(fleet["max_angle_tenths_deg"])
        ):
            raise errors.ValidationError(
                f"stow angle is outside fleet {fleet_code} travel limits",
                code="stow_angle_outside_limits",
            )
        if reason == "wind" and peak_wind_tenths_ms < int(fleet["stow_wind_tenths_ms"]):
            raise errors.ValidationError(
                f"peak wind is below fleet {fleet_code} stow threshold;"
                " a wind stow must be justified by measured wind",
                code="wind_below_stow_threshold",
            )
        clash = store.fetch_one(
            "SELECT code FROM tracker_stow_events WHERE fleet_id = ?"
            " AND status != 'cancelled'"
            " AND starts_at <= ? AND (ends_at IS NULL OR ? < ends_at)"
            " ORDER BY code LIMIT 1",
            (fleet["id"], format_instant(start), format_instant(start)),
        )
        if clash is not None:
            raise errors.ConflictError(
                f"fleet {fleet_code} already has stow event {clash['code']}" " covering this start",
                code="stow_overlap",
            )
        return entity.create_row(
            store,
            actor,
            table="tracker_stow_events",
            label="tracker stow event",
            values={
                "code": code,
                "fleet_id": fleet["id"],
                "reason": reason,
                "starts_at": format_instant(start),
                "peak_wind_tenths_ms": peak_wind_tenths_ms,
                "angle_tenths_deg": angle_tenths_deg,
                "status": "active",
                "created_by": actor,
                "note": note,
            },
            audit_action="stowevent.add",
            entity="tracker_stow_event",
            detail=f"{reason} stow on {fleet_code} from {format_instant(start)}",
            present_row=lambda s, c: get_stow(s, c),
        )


def set_stow_status(
    store: Store,
    actor: str,
    code: str,
    status: str,
    *,
    ends_at: str | None = None,
    lost_energy_wh: int | None = None,
) -> Payload:
    """active -> completed (second person, end + lost energy) or cancelled."""
    target = validate.require_choice(status, STOW_STATUSES, "status")
    with store.transaction():
        row = stow_row(store, code)
        entity.check_transition(
            "tracker stow event", code, str(row["status"]), target, STOW_TRANSITIONS
        )
        extra: dict[str, object] = {}
        if target == "completed":
            entity.second_person(
                row, "created_by", actor, "stow event", code, "recorded", "complete it"
            )
            if ends_at is None or lost_energy_wh is None:
                raise errors.ValidationError(
                    "completing a stow event records ends_at and lost_energy",
                    code="actuals_required",
                )
            end = parse_instant(ends_at, "ends_at")
            if end <= parse_instant(str(row["starts_at"])):
                raise errors.ValidationError("ends_at must be after starts_at", code="bad_period")
            require_non_negative(lost_energy_wh, "lost_energy")
            clash = store.fetch_one(
                "SELECT code FROM tracker_stow_events WHERE fleet_id = ?"
                " AND id != ? AND status = 'completed'"
                " AND starts_at < ? AND ? < ends_at ORDER BY code LIMIT 1",
                (row["fleet_id"], row["id"], format_instant(end), row["starts_at"]),
            )
            if clash is not None:
                raise errors.ConflictError(
                    f"stow event would overlap completed event {clash['code']}",
                    code="stow_overlap",
                )
            extra = {
                "ends_at": format_instant(end),
                "completed_by": actor,
                "lost_energy_wh": lost_energy_wh,
            }
        entity.apply_status_change(
            store,
            actor,
            table="tracker_stow_events",
            label="tracker stow event",
            row=row,
            target=target,
            transitions=STOW_TRANSITIONS,
            audit_action="stowevent.status",
            entity="tracker_stow_event",
            extra=extra,
        )
        return get_stow(store, code)
