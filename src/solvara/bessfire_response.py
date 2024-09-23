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

from __future__ import annotations

from solvara import entity, errors, validate
from solvara.bessfire_detection import RECORD_STATUSES, RECORD_TRANSITIONS, SEVERITIES, thermal_row
from solvara.bessfire_enclosures import require_live_enclosure
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import add_months, day_or_today, parse_day
from solvara.units import require_non_negative, require_positive

DRILL_KINDS = ("evacuation", "suppression", "isolation", "thermal")
DRILL_OUTCOMES = ("pass", "partial", "fail")
DRILL_STATUSES = ("planned", "completed", "cancelled")
DRILL_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "planned": ("completed", "cancelled"),
    "completed": (),
    "cancelled": (),
}
INCIDENT_CAUSES = (
    "cell_failure",
    "cooling_failure",
    "electrical",
    "external",
    "maintenance",
    "unknown",
)
INCIDENT_STATUSES = ("reported", "investigating", "closed")
INCIDENT_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "reported": ("investigating", "closed"),
    "investigating": ("closed",),
    "closed": (),
}
# Below this score an insurer will not renew without remediation.
INSURABLE_FLOOR_BP = 6000

_DRILL_SELECT = (
    "SELECT bf_drills.*, bf_enclosures.code AS enclosure_code FROM bf_drills"
    " JOIN bf_enclosures ON bf_enclosures.id = bf_drills.enclosure_id"
)
_INSURANCE_SELECT = (
    "SELECT bf_insurance_inspections.*,"
    " bf_enclosures.code AS enclosure_code FROM bf_insurance_inspections"
    " JOIN bf_enclosures"
    " ON bf_enclosures.id = bf_insurance_inspections.enclosure_id"
)


_DRILL_SPEC: entity.Spec = (
    "code",
    ("enclosure", "enclosure_code"),
    "kind",
    "scheduled_on",
    "participants",
    "duration_minutes",
    "evacuation_seconds",
    "outcome",
    "status",
    "created_by",
    "completed_by",
    "completed_on",
    *entity.SPEC_TAIL,
)
drill_row = entity.row_lookup(_DRILL_SELECT, "bf_drills", "fire drill")
get_drill = entity.presenter(drill_row, _DRILL_SPEC)
list_drills = entity.lister(
    "list_drills",
    _DRILL_SELECT,
    _DRILL_SPEC,
    "bf_drills.scheduled_on, bf_drills.code",
    (
        ("enclosure_code", "bf_enclosures.code", validate.optional_code),
        ("kind", "bf_drills.kind", validate.choice_filter(DRILL_KINDS, "kind")),
        ("status", "bf_drills.status", validate.choice_filter(DRILL_STATUSES, "status")),
    ),
)


def add_drill(
    store: Store,
    actor: str,
    *,
    code: str,
    enclosure_code: str,
    kind: str,
    scheduled_on: str,
    participants: int,
    duration_minutes: int,
    evacuation_seconds: int,
    outcome: str,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    kind = validate.require_choice(kind, DRILL_KINDS, "kind")
    outcome = validate.require_choice(outcome, DRILL_OUTCOMES, "outcome")
    day = parse_day(scheduled_on, "scheduled_on").isoformat()
    require_positive(participants, "participants")
    require_positive(duration_minutes, "duration_minutes")
    require_non_negative(evacuation_seconds, "evacuation_seconds")
    if kind == "evacuation" and evacuation_seconds == 0:
        raise errors.ValidationError(
            "an evacuation drill records its evacuation time",
            code="evacuation_time_required",
        )
    if evacuation_seconds > duration_minutes * 60:
        raise errors.ValidationError(
            "evacuation time exceeds the drill duration; refused, not clamped",
            code="evacuation_past_duration",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        enclosure = require_live_enclosure(store, enclosure_code)
        if day < str(enclosure["commissioned_on"]):
            raise errors.ValidationError(
                f"scheduled_on {day} precedes enclosure commissioning"
                f" {enclosure['commissioned_on']}",
                code="drill_before_commissioning",
            )
        clash = store.fetch_one(
            "SELECT code FROM bf_drills WHERE enclosure_id = ? AND kind = ?"
            " AND scheduled_on = ? AND status != 'cancelled'"
            " ORDER BY code LIMIT 1",
            (enclosure["id"], kind, day),
        )
        if clash is not None:
            raise errors.ConflictError(
                f"enclosure {enclosure_code} already has {kind} drill" f" {clash['code']} on {day}",
                code="drill_exists",
            )
        return entity.create_row(
            store,
            actor,
            table="bf_drills",
            label="fire drill",
            values={
                "code": code,
                "enclosure_id": enclosure["id"],
                "kind": kind,
                "scheduled_on": day,
                "participants": participants,
                "duration_minutes": duration_minutes,
                "evacuation_seconds": evacuation_seconds,
                "outcome": outcome,
                "status": "planned",
                "created_by": actor,
                "completed_by": None,
                "completed_on": None,
                "note": note,
            },
            audit_action="bfdrill.add",
            entity="bf_drill",
            detail=f"{kind} on {enclosure_code}",
            lookup=drill_row,
            spec=_DRILL_SPEC,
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
    return entity.second_person_dated_status(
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
    return entity.second_person_dated_status(
        store,
        actor,
        lookup=incident_row,
        get_one=get_incident,
        code=code,
        target=target,
        on=on,
        decision=_INCIDENT_DECISION,
    )


_INSURANCE_SPEC: entity.Spec = (
    "code",
    ("enclosure", "enclosure_code"),
    "insurer",
    "inspected_on",
    "score_bp",
    entity.bp_field("score_percent", "score_bp"),
    "findings_count",
    "critical_count",
    "premium_cents",
    entity.cents_field("premium_usd", "premium_cents"),
    "status",
    "created_by",
    "verified_by",
    "verified_on",
    *entity.SPEC_TAIL,
)
insurance_row = entity.row_lookup(
    _INSURANCE_SELECT, "bf_insurance_inspections", "insurance inspection"
)


def present_insurance(_store: Store, row: Row) -> Payload:
    presented = entity.present(row, _INSURANCE_SPEC)
    presented["next_due_on"] = add_months(parse_day(str(row["inspected_on"])), 12).isoformat()
    presented["below_insurable_floor"] = int(row["score_bp"]) < INSURABLE_FLOOR_BP
    return presented


get_insurance = entity.derived_presenter(insurance_row, present_insurance)
list_insurance = entity.presenting_lister(
    "list_insurance",
    _INSURANCE_SELECT,
    _INSURANCE_SPEC,
    "bf_insurance_inspections.inspected_on, bf_insurance_inspections.code",
    (
        ("enclosure_code", "bf_enclosures.code", validate.optional_code),
        (
            "status",
            "bf_insurance_inspections.status",
            validate.choice_filter(RECORD_STATUSES, "status"),
        ),
    ),
    get_insurance,
)


def add_insurance(
    store: Store,
    actor: str,
    *,
    code: str,
    enclosure_code: str,
    insurer: str,
    inspected_on: str,
    score_bp: int,
    findings_count: int,
    critical_count: int,
    premium_cents: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    insurer = validate.require_name(insurer, "insurer")
    day = parse_day(inspected_on, "inspected_on").isoformat()
    if not 0 <= score_bp <= 10000:
        raise errors.ValidationError(
            "score must be between 0% and 100%; refused, not clamped",
            code="score_out_of_range",
        )
    require_non_negative(findings_count, "findings_count")
    require_non_negative(critical_count, "critical_count")
    if critical_count > findings_count:
        raise errors.ValidationError(
            "critical findings cannot exceed total findings",
            code="critical_past_findings",
        )
    require_non_negative(premium_cents, "premium")
    note = validate.optional_text(note, "note")
    with store.transaction():
        enclosure = require_live_enclosure(store, enclosure_code)
        if day < str(enclosure["commissioned_on"]):
            raise errors.ValidationError(
                f"inspected_on {day} precedes enclosure commissioning"
                f" {enclosure['commissioned_on']}",
                code="inspected_before_commissioning",
            )
        clash = store.fetch_one(
            "SELECT code FROM bf_insurance_inspections WHERE enclosure_id = ?"
            " AND insurer = ? AND inspected_on = ? AND status != 'void'"
            " ORDER BY code LIMIT 1",
            (enclosure["id"], insurer, day),
        )
        if clash is not None:
            raise errors.ConflictError(
                f"{insurer} already inspected enclosure {enclosure_code}"
                f" on {day} ({clash['code']})",
                code="insurance_inspection_exists",
            )
        return entity.create_row(
            store,
            actor,
            table="bf_insurance_inspections",
            label="insurance inspection",
            values={
                "code": code,
                "enclosure_id": enclosure["id"],
                "insurer": insurer,
                "inspected_on": day,
                "score_bp": score_bp,
                "findings_count": findings_count,
                "critical_count": critical_count,
                "premium_cents": premium_cents,
                "status": "recorded",
                "created_by": actor,
                "verified_by": None,
                "verified_on": None,
                "note": note,
            },
            audit_action="bfinsurance.add",
            entity="bf_insurance_inspection",
            detail=f"{insurer} on {enclosure_code}",
            present_row=lambda s, c: get_insurance(s, c),
        )


_INSURANCE_DECISION = entity.DatedDecision(
    anchor_column="inspected_on",
    audit_action="bfinsurance.status",
    before_code="verified_before_inspected",
    by_column="verified_by",
    date_label="verified_on",
    decisive="verified",
    entity="bf_insurance_inspection",
    label="insurance inspection",
    message=(
        "insurance inspection {code} was recorded by {actor};" " a second person must verify it"
    ),
    on_column="verified_on",
    table="bf_insurance_inspections",
    transitions=RECORD_TRANSITIONS,
)


def set_insurance_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, RECORD_STATUSES, "status")
    day_or_today(on, "on")
    return entity.second_person_dated_status(
        store,
        actor,
        lookup=insurance_row,
        get_one=get_insurance,
        code=code,
        target=target,
        on=on,
        decision=_INSURANCE_DECISION,
    )
