"""Fire drills, incident investigations and insurance inspections.

A drill is planned with its crew size and outcome fields, then
completed second-person; an evacuation drill without an evacuation
time is refused whole. An incident investigation opens against an
enclosure (optionally the thermal event that started it, which
must belong to the same enclosure), moves reported to
investigating, and closes second-person with damage and downtime
on record. An insurance inspection scores the enclosure, counts
findings and critical findings (critical never past total), and
verifies second-person; the next inspection derives twelve months
out and a score below the insurable floor is flagged, not edited.
"""

from __future__ import annotations  # noqa: I001

from solvara import entity, errors, validate
from solvara.bessfire_detection import SEVERITIES, thermal_row
from solvara.bessfire_enclosures import require_live_enclosure
from solvara.bessfire_insurance import (
    INSURABLE_FLOOR_BP as INSURABLE_FLOOR_BP,
    add_insurance as add_insurance,
    get_insurance as get_insurance,
    insurance_row as insurance_row,
    list_insurance as list_insurance,
    present_insurance as present_insurance,
    set_insurance_status as set_insurance_status,
)
from solvara.entity_decisions import second_person_dated_status
from solvara.render import Payload
from solvara.store import Store
from solvara.timeutil import day_or_today, parse_day
from solvara.units import require_non_negative

from solvara.bessfire_response_records import (
    DRILL_KINDS as DRILL_KINDS,
    DRILL_OUTCOMES as DRILL_OUTCOMES,
    DRILL_STATUSES as DRILL_STATUSES,
    DRILL_TRANSITIONS as DRILL_TRANSITIONS,
    INCIDENT_CAUSES as INCIDENT_CAUSES,
    INCIDENT_STATUSES as INCIDENT_STATUSES,
    INCIDENT_TRANSITIONS as INCIDENT_TRANSITIONS,
    _DRILL_SELECT as _DRILL_SELECT,
    _DRILL_SPEC as _DRILL_SPEC,
    drill_row as drill_row,
    get_drill as get_drill,
    list_drills as list_drills,
    add_drill as add_drill,
)


_DRILL_DECISION = entity.DatedDecision(
    anchor_column="scheduled_on",
    audit_action="bfdrill.status",
    before_code="completed_before_scheduled",
    by_column="completed_by",
    date_label="completed_on",
    decisive="completed",
    entity="bf_drill",
    label="fire drill",
    message="fire drill {code} was planned by {actor}; a second person must complete it",
    on_column="completed_on",
    table="bf_drills",
    transitions=DRILL_TRANSITIONS,
)


def set_drill_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, DRILL_STATUSES, "status")
    day_or_today(on, "on")
    return second_person_dated_status(
        store,
        actor,
        lookup=drill_row,
        get_one=get_drill,
        code=code,
        target=target,
        on=on,
        decision=_DRILL_DECISION,
    )


_INCIDENT_SELECT = (
    "SELECT bf_incidents.*, bf_enclosures.code AS enclosure_code,"
    " bf_thermal_events.code AS thermal_code FROM bf_incidents"
    " JOIN bf_enclosures ON bf_enclosures.id = bf_incidents.enclosure_id"
    " LEFT JOIN bf_thermal_events"
    " ON bf_thermal_events.id = bf_incidents.thermal_event_id"
)
_INCIDENT_SPEC: entity.Spec = (
    "code",
    ("enclosure", "enclosure_code"),
    ("thermal_event", "thermal_code"),
    "occurred_on",
    "cause",
    "severity",
    "damage_cents",
    entity.cents_field("damage_usd", "damage_cents"),
    "downtime_tenths_h",
    entity.tenths_field("downtime_h", "downtime_tenths_h"),
    "status",
    "created_by",
    "closed_by",
    "closed_on",
    *entity.SPEC_TAIL,
)
incident_row = entity.row_lookup(_INCIDENT_SELECT, "bf_incidents", "incident investigation")
get_incident = entity.presenter(incident_row, _INCIDENT_SPEC)
list_incidents = entity.lister(
    "list_incidents",
    _INCIDENT_SELECT,
    _INCIDENT_SPEC,
    "bf_incidents.occurred_on, bf_incidents.code",
    (
        ("enclosure_code", "bf_enclosures.code", validate.optional_code),
        ("cause", "bf_incidents.cause", validate.choice_filter(INCIDENT_CAUSES, "cause")),
        ("severity", "bf_incidents.severity", validate.choice_filter(SEVERITIES, "severity")),
        ("status", "bf_incidents.status", validate.choice_filter(INCIDENT_STATUSES, "status")),
    ),
)


def add_incident(
    store: Store,
    actor: str,
    *,
    code: str,
    enclosure_code: str,
    thermal_code: str | None = None,
    occurred_on: str,
    cause: str,
    severity: str,
    damage_cents: int,
    downtime_tenths_h: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    cause = validate.require_choice(cause, INCIDENT_CAUSES, "cause")
    severity = validate.require_choice(severity, SEVERITIES, "severity")
    day = parse_day(occurred_on, "occurred_on").isoformat()
    require_non_negative(damage_cents, "damage")
    require_non_negative(downtime_tenths_h, "downtime")
    note = validate.optional_text(note, "note")
    with store.transaction():
        enclosure = require_live_enclosure(store, enclosure_code)
        if day < str(enclosure["commissioned_on"]):
            raise errors.ValidationError(
                f"occurred_on {day} precedes enclosure commissioning"
                f" {enclosure['commissioned_on']}",
                code="incident_before_commissioning",
            )
        thermal_id: int | None = None
        if thermal_code is not None:
            thermal = thermal_row(store, thermal_code)
            if int(thermal["enclosure_id"]) != int(enclosure["id"]):
                raise errors.ValidationError(
                    f"thermal event {thermal_code} belongs to enclosure"
                    f" {thermal['enclosure_code']}, not {enclosure_code}",
                    code="thermal_enclosure_mismatch",
                )
            if str(thermal["detected_on"]) > day:
                raise errors.ValidationError(
                    f"thermal event {thermal_code} was detected"
                    f" {thermal['detected_on']}, after the incident {day}",
                    code="thermal_after_incident",
                )
            thermal_id = int(thermal["id"])
        return entity.create_row(
            store,
            actor,
            table="bf_incidents",
            label="incident investigation",
            values={
                "code": code,
                "enclosure_id": enclosure["id"],
                "thermal_event_id": thermal_id,
                "occurred_on": day,
                "cause": cause,
                "severity": severity,
                "damage_cents": damage_cents,
                "downtime_tenths_h": downtime_tenths_h,
                "status": "reported",
                "created_by": actor,
                "closed_by": None,
                "closed_on": None,
                "note": note,
            },
            audit_action="bfincident.add",
            entity="bf_incident",
            detail=f"{cause} on {enclosure_code}",
            lookup=incident_row,
            spec=_INCIDENT_SPEC,
        )


_INCIDENT_DECISION = entity.DatedDecision(
    anchor_column="occurred_on",
    audit_action="bfincident.status",
    before_code="closed_before_occurred",
    by_column="closed_by",
    date_label="closed_on",
    decisive="closed",
    entity="bf_incident",
    label="incident investigation",
    message=(
        "incident investigation {code} was reported by {actor};" " a second person must close it"
    ),
    on_column="closed_on",
    table="bf_incidents",
    transitions=INCIDENT_TRANSITIONS,
)


def set_incident_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, INCIDENT_STATUSES, "status")
    day_or_today(on, "on")
    return second_person_dated_status(
        store,
        actor,
        lookup=incident_row,
        get_one=get_incident,
        code=code,
        target=target,
        on=on,
        decision=_INCIDENT_DECISION,
    )
