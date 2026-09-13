"""Fire drills, incident investigations and insurance inspections.

Split from ``bessfire_response`` at the head seam: register constants, spec and read helpers
live here; mutations stay in ``bessfire_response``, which
import surface.
"""

from __future__ import annotations  # noqa: I001

from solvara import entity, errors, validate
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
from solvara.render import Payload
from solvara.store import Store
from solvara.timeutil import parse_day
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

_DRILL_SELECT = (
    "SELECT bf_drills.*, bf_enclosures.code AS enclosure_code FROM bf_drills"
    " JOIN bf_enclosures ON bf_enclosures.id = bf_drills.enclosure_id"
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
