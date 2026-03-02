"""Microseismic events: induced seismicity under a traffic light.

An event is one located rock-failure detection: the monitor
array that located it, the well whose stimulation it is
attributed to, optionally the stage that was pumping, the
detected instant, magnitude in milli-units, hypocentre depth,
distance from the well and location uncertainty with a quality
grade that must agree with that uncertainty. No event may be
claimed below its array's detection threshold, at a different
site from the well, or before the well was drilled. The
traffic light is derived from magnitude alone -- green below
M1.0, amber to M2.0, red at or above -- so the same magnitude
always earns the same response, and verification is
second-person.
"""

from __future__ import annotations

from solvara import egs_monitors as monitors
from solvara import egs_stages as stages
from solvara import egs_wells as wells
from solvara import entity, errors, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, format_instant, parse_instant

EVENT_QUALITIES = ("good", "fair", "poor")
EVENT_STATUSES = ("recorded", "verified", "void")
EVENT_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "recorded": ("verified", "void"),
    "verified": ("void",),
    "void": (),
}
AMBER_MAGNITUDE_MILLI = 1_000
RED_MAGNITUDE_MILLI = 2_000
FELT_MAGNITUDE_MILLI = 2_500

_SELECT = (
    "SELECT egs_seismic_events.*, egs_monitors.code AS monitor_code,"
    " egs_wells.code AS well_code, egs_stages.code AS stage_code,"
    " sites.code AS site_code"
    " FROM egs_seismic_events"
    " JOIN egs_monitors"
    " ON egs_monitors.id = egs_seismic_events.monitor_id"
    " JOIN egs_wells ON egs_wells.id = egs_seismic_events.well_id"
    " LEFT JOIN egs_stages"
    " ON egs_stages.id = egs_seismic_events.stage_id"
    " JOIN sites ON sites.id = egs_wells.site_id"
)
_SPEC: entity.Spec = (
    "code",
    ("monitor", "monitor_code"),
    ("well", "well_code"),
    ("stage", "stage_code"),
    ("site", "site_code"),
    "detected_at",
    "magnitude_milli",
    entity.milli_field("magnitude", "magnitude_milli"),
    "depth_milli_m",
    entity.milli_field("depth_m", "depth_milli_m"),
    "distance_milli_m",
    entity.milli_field("distance_m", "distance_milli_m"),
    "uncertainty_milli_m",
    "quality",
    "status",
    "created_by",
    "verified_by",
    "verified_on",
    *entity.SPEC_TAIL,
)
event_row = entity.row_lookup(
    _SELECT, "egs_seismic_events", "microseismic event", "egs_event_not_found"
)


def traffic_light(magnitude_milli: int) -> str:
    """Traffic-light band derived from magnitude alone."""
    if magnitude_milli >= RED_MAGNITUDE_MILLI:
        return "red"
    if magnitude_milli >= AMBER_MAGNITUDE_MILLI:
        return "amber"
    return "green"


def present_event(_store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    magnitude = int(row["magnitude_milli"])
    presented["traffic_light"] = traffic_light(magnitude)
    presented["felt_likely"] = magnitude >= FELT_MAGNITUDE_MILLI
    presented["requires_pause"] = magnitude >= RED_MAGNITUDE_MILLI
    return presented


get_event = entity.derived_presenter(event_row, present_event)
list_events = entity.presenting_lister(
    "list_events",
    _SELECT,
    _SPEC,
    "egs_seismic_events.detected_at, egs_seismic_events.code",
    (
        ("monitor_code", "egs_monitors.code", validate.optional_code),
        ("well_code", "egs_wells.code", validate.optional_code),
        ("stage_code", "egs_stages.code", validate.optional_code),
        (
            "quality",
            "egs_seismic_events.quality",
            validate.choice_filter(EVENT_QUALITIES, "quality"),
        ),
        (
            "status",
            "egs_seismic_events.status",
            validate.choice_filter(EVENT_STATUSES, "status"),
        ),
    ),
    get_event,
)


def _require_range(label: str, value: int, low: int, high: int) -> None:
    if not low <= value <= high:
        raise errors.ValidationError(
            f"{label} must be between {low} and {high}",
            code=f"egs_{label}_out_of_range",
        )


def add_event(
    store: Store,
    actor: str,
    *,
    code: str,
    monitor_code: str,
    well_code: str,
    detected_at: str,
    magnitude_milli: int,
    depth_milli_m: int,
    distance_milli_m: int,
    uncertainty_milli_m: int,
    quality: str,
    stage_code: str | None = None,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    quality = validate.require_choice(quality, EVENT_QUALITIES, "quality")
    stage_code = validate.optional_code(stage_code, "stage")
    detected = parse_instant(detected_at, "detected_at")
    _require_range("magnitude_milli", magnitude_milli, -3_000, 7_000)
    _require_range("depth_milli_m", depth_milli_m, 0, 12_000_000)
    _require_range("distance_milli_m", distance_milli_m, 0, 50_000_000)
    _require_range("uncertainty_milli_m", uncertainty_milli_m, 0, 10_000_000)
    if quality == "good" and uncertainty_milli_m > 500_000:
        raise errors.ValidationError(
            "a good location is uncertain by at most 500 m;"
            f" uncertainty_milli_m {uncertainty_milli_m} is not good",
            code="egs_event_quality_uncertainty",
        )
    if quality == "fair" and uncertainty_milli_m > 2_000_000:
        raise errors.ValidationError(
            "a fair location is uncertain by at most 2000 m;"
            f" uncertainty_milli_m {uncertainty_milli_m} is poor",
            code="egs_event_quality_uncertainty",
        )
    if uncertainty_milli_m > distance_milli_m + 2_000_000:
        raise errors.ValidationError(
            "location uncertainty cannot exceed the event distance"
            " by more than 2000 m; the hypocentre is not located",
            code="egs_event_uncertainty_above_distance",
        )
    note = validate.optional_text(note, "note")
    detected_iso = format_instant(detected)
    with store.transaction():
        monitor = monitors.require_active_monitor(store, monitor_code)
        well = wells.require_open_well(store, well_code)
        if int(monitor["site_id"]) != int(well["site_id"]):
            raise errors.ValidationError(
                f"monitor {monitor_code} and well {well_code}"
                " are at different sites; an array cannot locate"
                " another field's stimulation",
                code="egs_event_site_mismatch",
            )
        if detected_iso[:10] < str(well["drilled_on"]):
            raise errors.ValidationError(
                f"detected_at {detected_iso} precedes the well's"
                f" drilled_on {well['drilled_on']}",
                code="egs_event_before_drilled",
            )
        if detected_iso[:10] < str(monitor["installed_on"]):
            raise errors.ValidationError(
                f"detected_at {detected_iso} precedes the array's"
                f" installed_on {monitor['installed_on']}",
                code="egs_event_before_installed",
            )
        threshold = int(monitor["detection_threshold_milli_mag"])
        if magnitude_milli < threshold:
            raise errors.ValidationError(
                f"magnitude_milli {magnitude_milli} is below array"
                f" {monitor_code}'s detection threshold {threshold};"
                " the event cannot be claimed as located",
                code="egs_event_below_threshold",
            )
        stage_id: int | None = None
        if stage_code is not None:
            stage = stages.require_stage_for_event(store, stage_code, well["id"])
            if detected_iso[:10] < str(stage["scheduled_on"]):
                raise errors.ValidationError(
                    f"detected_at {detected_iso} precedes stage"
                    f" {stage_code}'s scheduled_on"
                    f" {stage['scheduled_on']}",
                    code="egs_event_before_stage",
                )
            stage_id = int(stage["id"])
        clash = store.fetch_one(
            "SELECT code FROM egs_seismic_events"
            " WHERE monitor_id = ? AND detected_at = ?"
            " AND magnitude_milli = ? AND status <> 'void'",
            (monitor["id"], detected_iso, magnitude_milli),
        )
        if clash is not None:
            raise errors.ConflictError(
                f"monitor {monitor_code} already has live event"
                f" {clash['code']} at {detected_iso} with"
                f" magnitude_milli {magnitude_milli}",
                code="egs_event_duplicate_detection",
            )
        return entity.create_row(
            store,
            actor,
            table="egs_seismic_events",
            label="microseismic event",
            values={
                "code": code,
                "monitor_id": monitor["id"],
                "well_id": well["id"],
                "stage_id": stage_id,
                "detected_at": detected_iso,
                "magnitude_milli": magnitude_milli,
                "depth_milli_m": depth_milli_m,
                "distance_milli_m": distance_milli_m,
                "uncertainty_milli_m": uncertainty_milli_m,
                "quality": quality,
                "status": "recorded",
                "created_by": actor,
                "verified_by": None,
                "verified_on": None,
                "note": note,
            },
            audit_action="egsseis.add",
            entity="egs_seismic_event",
            detail=(
                f"{well_code} {traffic_light(magnitude_milli)}" f" magnitude {magnitude_milli}"
            ),
            present_row=lambda s, c: get_event(s, c),
        )


def set_event_status(
    store: Store, actor: str, code: str, status: str, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, EVENT_STATUSES, "status")
    day = day_or_today(on, "on")
    with store.transaction():
        row = event_row(store, code)
        entity.check_transition(
            "microseismic event",
            code,
            str(row["status"]),
            target,
            EVENT_TRANSITIONS,
        )
        extra: dict[str, object] = {}
        if target == "verified":
            entity.second_person(
                row,
                "created_by",
                actor,
                "microseismic event",
                code,
                "recorded",
                "verify it",
            )
            if day < str(row["detected_at"])[:10]:
                raise errors.ValidationError(
                    f"verified_on {day} precedes detected_at" f" {row['detected_at']}",
                    code="egs_event_verified_before_detected",
                )
            extra = {"verified_by": actor, "verified_on": day}
        if target == "void" and row["status"] == "verified":
            entity.second_person(
                row,
                "verified_by",
                actor,
                "microseismic event",
                code,
                "verified",
                "void it",
            )
            extra = {"verified_by": None, "verified_on": None}
        entity.apply_status_change(
            store,
            actor,
            table="egs_seismic_events",
            label="microseismic event",
            row=row,
            target=target,
            transitions=EVENT_TRANSITIONS,
            audit_action="egsseis.status",
            entity="egs_seismic_event",
            extra=extra,
        )
        return get_event(store, code)
