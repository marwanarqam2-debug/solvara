"""Mitigation actions for noise and shadow-flicker compliance.

A mitigation is a planned remedy at a receptor — a curtailment mode,
night shutdown, barrier, insulation, maintenance, planting — linked
to the complaint and/or the exceedance reading that prompted it.
Links must agree on the receptor: a mitigation cannot claim to fix a
complaint at one dwelling while sitting on another.

Actions move planned -> in_progress -> completed -> verified, or are
cancelled before completion. Completion is dated and may not precede
the plan; verification is a second person to whoever completed the
work, because a completed mitigation is what lets an exceedance be
marked mitigated and a complaint be closed.
"""

from __future__ import annotations

from solvara import complaints, entity, errors, noise, noise_readings, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import now_utc, parse_day
from solvara.units import format_cents

ACTION_TYPES = (
    "noise_curtailment",
    "night_shutdown",
    "barrier",
    "insulation",
    "maintenance",
    "vegetation",
    "flicker_curtailment",
    "other",
)
MITIGATION_STATUSES = ("planned", "in_progress", "completed", "verified", "cancelled")
MITIGATION_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "planned": ("in_progress", "completed", "cancelled"),
    "in_progress": ("completed", "cancelled"),
    "completed": ("verified",),
    "verified": (),
    "cancelled": (),
}

_SELECT = (
    "SELECT mitigation_actions.*, noise_receptors.code AS receptor_code,"
    " sites.code AS site_code, noise_complaints.code AS complaint_code,"
    " noise_readings.code AS reading_code FROM mitigation_actions"
    " JOIN noise_receptors ON noise_receptors.id = mitigation_actions.receptor_id"
    " JOIN sites ON sites.id = noise_receptors.site_id"
    " LEFT JOIN noise_complaints"
    "   ON noise_complaints.id = mitigation_actions.complaint_id"
    " LEFT JOIN noise_readings ON noise_readings.id = mitigation_actions.reading_id"
)
_SPEC: entity.Spec = (
    "code",
    ("receptor", "receptor_code"),
    ("site", "site_code"),
    ("complaint", "complaint_code"),
    ("reading", "reading_code"),
    "action_type",
    "description",
    "planned_on",
    "due_on",
    "cost_cents",
    entity.cents_field("cost", "cost_cents"),
    "status",
    "created_by",
    "completed_by",
    "completed_on",
    "verified_by",
    "verified_on",
    *entity.SPEC_TAIL,
)
mitigation_row = entity.row_lookup(_SELECT, "mitigation_actions", "mitigation action")


def present_mitigation(_store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    presented["is_open"] = row["status"] in ("planned", "in_progress")
    presented["completed_late"] = row["completed_on"] is not None and str(
        row["completed_on"]
    ) > str(row["due_on"])
    if row["completed_on"] is not None:
        presented["days_to_complete"] = (
            parse_day(str(row["completed_on"])) - parse_day(str(row["planned_on"]))
        ).days
    else:
        presented["days_to_complete"] = None
    return presented


get_mitigation = entity.derived_presenter(mitigation_row, present_mitigation)

list_mitigations = entity.presenting_lister(
    "list_mitigations",
    _SELECT,
    _SPEC,
    "mitigation_actions.due_on, mitigation_actions.code",
    (
        ("receptor_code", "noise_receptors.code", validate.optional_code),
        ("site_code", "sites.code", validate.optional_code),
        ("complaint_code", "noise_complaints.code", validate.optional_code),
        ("reading_code", "noise_readings.code", validate.optional_code),
        (
            "status",
            "mitigation_actions.status",
            validate.choice_filter(MITIGATION_STATUSES, "status"),
        ),
        (
            "action_type",
            "mitigation_actions.action_type",
            validate.choice_filter(ACTION_TYPES, "action_type"),
        ),
    ),
    get_mitigation,
)


def add_mitigation(
    store: Store,
    actor: str,
    *,
    code: str,
    receptor_code: str,
    action_type: str,
    description: str,
    planned_on: str,
    due_on: str,
    complaint_code: str | None = None,
    reading_code: str | None = None,
    cost_cents: int = 0,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    action_type = validate.require_choice(action_type, ACTION_TYPES, "action_type")
    description = validate.require_name(description, "description", max_len=500)
    planned = parse_day(planned_on, "planned_on")
    due = parse_day(due_on, "due_on")
    if due < planned:
        raise errors.ValidationError("due_on must not precede planned_on", code="bad_period")
    if cost_cents < 0:
        raise errors.ValidationError("cost must not be negative", code="negative_value")
    note = validate.optional_text(note, "note")
    with store.transaction():
        receptor = noise.require_live_receptor(store, receptor_code)
        complaint_id: object = None
        reading_id: object = None
        if complaint_code is not None:
            complaint = complaints.complaint_row(store, complaint_code)
            if int(complaint["receptor_id"]) != int(receptor["id"]):
                raise errors.ValidationError(
                    f"complaint {complaint_code} is at receptor"
                    f" {complaint['receptor_code']}, not {receptor_code}",
                    code="mitigation_receptor_mismatch",
                )
            if complaint["status"] in ("closed", "rejected"):
                raise errors.ConflictError(
                    f"complaint {complaint_code} is {complaint['status']};"
                    " it takes no new mitigation",
                    code="complaint_closed",
                )
            complaint_id = complaint["id"]
        if reading_code is not None:
            reading = noise_readings.reading_row(store, reading_code)
            if int(reading["receptor_id"]) != int(receptor["id"]):
                raise errors.ValidationError(
                    f"reading {reading_code} is at receptor"
                    f" {reading['receptor_code']}, not {receptor_code}",
                    code="mitigation_receptor_mismatch",
                )
            if reading["exceedance_status"] == "compliant":
                raise errors.ConflictError(
                    f"reading {reading_code} is compliant;" " there is no exceedance to mitigate",
                    code="no_exceedance",
                )
            if reading["status"] == "invalidated":
                raise errors.ConflictError(
                    f"reading {reading_code} is invalidated;" " it takes no mitigation",
                    code="reading_invalidated",
                )
            reading_id = reading["id"]
        return entity.create_row(
            store,
            actor,
            table="mitigation_actions",
            label="mitigation action",
            values={
                "code": code,
                "receptor_id": receptor["id"],
                "complaint_id": complaint_id,
                "reading_id": reading_id,
                "action_type": action_type,
                "description": description,
                "planned_on": planned.isoformat(),
                "due_on": due.isoformat(),
                "cost_cents": cost_cents,
                "status": "planned",
                "created_by": actor,
                "note": note,
            },
            audit_action="mitigation.add",
            entity="mitigation_action",
            detail=(
                f"{action_type} at {receptor_code} due {due.isoformat()}"
                f" cost {format_cents(cost_cents)}"
            ),
            present_row=lambda s, c: get_mitigation(s, c),
        )


def set_mitigation_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    """planned -> in_progress -> completed -> verified (second person)."""
    target = validate.require_choice(status, MITIGATION_STATUSES, "status")
    day = parse_day(on, "on").isoformat() if on else now_utc().date().isoformat()
    with store.transaction():
        row = mitigation_row(store, code)
        entity.check_transition(
            "mitigation action", code, str(row["status"]), target, MITIGATION_TRANSITIONS
        )
        extra: dict[str, object] = {}
        if target == "completed":
            if day < str(row["planned_on"]):
                raise errors.ValidationError(
                    f"completed_on {day} precedes the plan on {row['planned_on']}",
                    code="completed_before_planned",
                )
            extra = {"completed_by": actor, "completed_on": day}
        elif target == "verified":
            if day < str(row["completed_on"]):
                raise errors.ValidationError(
                    f"verified_on {day} precedes completion on {row['completed_on']}",
                    code="verified_before_completed",
                )
            entity.require_second_person(
                row["completed_by"],
                actor,
                f"mitigation {code} was completed by {actor};" " a second person must verify it",
            )
            extra = {"verified_by": actor, "verified_on": day}
        entity.apply_status_change(
            store,
            actor,
            table="mitigation_actions",
            label="mitigation action",
            row=row,
            target=target,
            transitions=MITIGATION_TRANSITIONS,
            audit_action="mitigation.status",
            entity="mitigation_action",
            extra=extra,
        )
        return get_mitigation(store, code)
