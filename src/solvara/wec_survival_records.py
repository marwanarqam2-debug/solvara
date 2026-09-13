"""WEC survival-mode events and the array report.

Split from ``wec_survival`` at the head seam: register constants, spec and read helpers
live here; mutations stay in ``wec_survival``, which
import surface.
"""

from __future__ import annotations

from solvara import entity, errors, validate
from solvara import wec_devices as devices
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import parse_day

TRIGGER_KINDS = ("forecast", "observed", "drill")
EVENT_STATUSES = ("entered", "exited", "void")
EVENT_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "entered": ("exited", "void"),
    "exited": (),
    "void": (),
}
TEST_STALE_DAYS = 180
SURVIVAL_STALE_DAYS = 14

_SELECT = (
    "SELECT wec_survival_events.*, wec_devices.code AS device_code,"
    " wec_devices.survival_hs_tenths AS survival_hs_tenths"
    " FROM wec_survival_events"
    " JOIN wec_devices ON wec_devices.id = wec_survival_events.device_id"
)
_SPEC: entity.Spec = (
    "code",
    ("device", "device_code"),
    "trigger_kind",
    "started_on",
    "peak_hs_tenths",
    "peak_wind_kmh",
    "status",
    "ended_on",
    "exited_by",
    "created_by",
    *entity.SPEC_TAIL,
)
event_row = entity.row_lookup(
    _SELECT, "wec_survival_events", "WEC survival event", "wec_survival_not_found"
)


def present_event(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    presented["exceedance_tenths"] = int(row["peak_hs_tenths"]) - int(row["survival_hs_tenths"])
    if row["ended_on"] is None:
        presented["duration_days"] = None
    else:
        started = parse_day(str(row["started_on"]), "started_on")
        ended = parse_day(str(row["ended_on"]), "ended_on")
        presented["duration_days"] = (ended - started).days
    return presented


get_event = entity.derived_presenter(event_row, present_event)
list_events = entity.presenting_lister(
    "list_events",
    _SELECT,
    _SPEC,
    "wec_survival_events.started_on, wec_survival_events.code",
    (
        ("device_code", "wec_devices.code", validate.optional_code),
        (
            "trigger_kind",
            "wec_survival_events.trigger_kind",
            validate.choice_filter(TRIGGER_KINDS, "trigger_kind"),
        ),
        (
            "status",
            "wec_survival_events.status",
            validate.choice_filter(EVENT_STATUSES, "status"),
        ),
    ),
    get_event,
)


def add_event(
    store: Store,
    actor: str,
    *,
    code: str,
    device_code: str,
    trigger_kind: str,
    started_on: str,
    peak_hs_tenths: int,
    peak_wind_kmh: int = 0,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    trigger_kind = validate.require_choice(trigger_kind, TRIGGER_KINDS, "trigger_kind")
    started = parse_day(started_on, "started_on").isoformat()
    if not 1 <= peak_hs_tenths <= 300:
        raise errors.ValidationError(
            "peak_hs_tenths must be between 1 and 300",
            code="wec_peak_hs_out_of_range",
        )
    if not 0 <= peak_wind_kmh <= 300:
        raise errors.ValidationError(
            "peak_wind_kmh must be between 0 and 300",
            code="wec_peak_wind_out_of_range",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        device = devices.require_operating_device(store, device_code)
        if started < str(device["commissioned_on"]):
            raise errors.ValidationError(
                f"started_on {started} precedes device commissioned_on"
                f" {device['commissioned_on']}",
                code="wec_survival_before_device",
            )
        if trigger_kind != "drill" and peak_hs_tenths < int(device["survival_hs_tenths"]):
            raise errors.ValidationError(
                f"peak Hs {peak_hs_tenths} never reaches survival Hs"
                f" {device['survival_hs_tenths']}; a {trigger_kind}"
                " entry below the threshold is a drill, not survival",
                code="wec_survival_below_threshold",
            )
        clash = store.fetch_one(
            "SELECT code FROM wec_survival_events WHERE device_id = ?" " AND status = 'entered'",
            (device["id"],),
        )
        if clash is not None:
            raise errors.ConflictError(
                f"device {device_code} is already in survival mode" f" under event {clash['code']}",
                code="wec_survival_already_open",
            )
        return entity.create_row(
            store,
            actor,
            table="wec_survival_events",
            label="WEC survival event",
            values={
                "code": code,
                "device_id": device["id"],
                "trigger_kind": trigger_kind,
                "started_on": started,
                "peak_hs_tenths": peak_hs_tenths,
                "peak_wind_kmh": peak_wind_kmh,
                "status": "entered",
                "ended_on": None,
                "exited_by": None,
                "created_by": actor,
                "note": note,
            },
            audit_action="wecsurvival.add",
            entity="wec_survival_event",
            detail=f"{trigger_kind} Hs {peak_hs_tenths} on {device_code}",
            present_row=lambda s, c: get_event(s, c),
        )
