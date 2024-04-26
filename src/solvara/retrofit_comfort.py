"""Occupant comfort complaints against retrofit buildings.

A retrofit that saves energy but leaves occupants cold, draughty
or short of fresh air has failed half its job, so comfort is
tracked on the same ledger as the savings. A complaint names its
category and severity and moves open -> investigating -> resolved
(second person, dated, with the resolution recorded) -> closed;
an open complaint may also resolve directly when the fix is
immediate. Severity is never downgraded by the lifecycle: what
was reported critical stays critical in every report until it is
resolved.
"""

from __future__ import annotations

from solvara import entity, errors, validate
from solvara.render import Payload
from solvara.retrofit_buildings import require_live_building
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day

COMPLAINT_CATEGORIES = (
    "too_hot",
    "too_cold",
    "draught",
    "humidity",
    "noise",
    "air_quality",
    "other",
)
COMPLAINT_SEVERITIES = ("low", "medium", "high", "critical")
COMPLAINT_STATUSES = ("open", "investigating", "resolved", "closed")
COMPLAINT_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "open": ("investigating", "resolved"),
    "investigating": ("resolved",),
    "resolved": ("closed",),
    "closed": (),
}

_SELECT = (
    "SELECT retrofit_complaints.*, retrofit_buildings.code AS building_code"
    " FROM retrofit_complaints"
    " JOIN retrofit_buildings"
    "   ON retrofit_buildings.id = retrofit_complaints.building_id"
)
_SPEC: entity.Spec = (
    "code",
    ("building", "building_code"),
    "category",
    "severity",
    "reported_on",
    "description",
    "status",
    "resolved_by",
    "resolved_on",
    "resolution",
    "created_by",
    *entity.SPEC_TAIL,
)
complaint_row = entity.row_lookup(_SELECT, "retrofit_complaints", "comfort complaint")


def present_complaint(_store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    presented["is_open"] = row["status"] in ("open", "investigating")
    presented["is_severe"] = row["severity"] in ("high", "critical")
    if row["resolved_on"] is not None:
        presented["resolution_days"] = (
            parse_day(str(row["resolved_on"]), "resolved_on")
            - parse_day(str(row["reported_on"]), "reported_on")
        ).days
    else:
        presented["resolution_days"] = None
    return presented


get_complaint = entity.derived_presenter(complaint_row, present_complaint)
list_complaints = entity.presenting_lister(
    "list_complaints",
    _SELECT,
    _SPEC,
    "retrofit_complaints.reported_on, retrofit_complaints.code",
    (
        ("building_code", "retrofit_buildings.code", validate.optional_code),
        (
            "status",
            "retrofit_complaints.status",
            validate.choice_filter(COMPLAINT_STATUSES, "status"),
        ),
        (
            "category",
            "retrofit_complaints.category",
            validate.choice_filter(COMPLAINT_CATEGORIES, "category"),
        ),
        (
            "severity",
            "retrofit_complaints.severity",
            validate.choice_filter(COMPLAINT_SEVERITIES, "severity"),
        ),
    ),
    get_complaint,
)


def add_complaint(
    store: Store,
    actor: str,
    *,
    code: str,
    building_code: str,
    category: str,
    severity: str,
    reported_on: str,
    description: str,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    category = validate.require_choice(category, COMPLAINT_CATEGORIES, "category")
    severity = validate.require_choice(severity, COMPLAINT_SEVERITIES, "severity")
    day = parse_day(reported_on, "reported_on").isoformat()
    description = validate.require_name(description, "description", max_len=500)
    note = validate.optional_text(note, "note")
    with store.transaction():
        building = require_live_building(store, building_code)
        return entity.create_row(
            store,
            actor,
            table="retrofit_complaints",
            label="comfort complaint",
            values={
                "code": code,
                "building_id": building["id"],
                "category": category,
                "severity": severity,
                "reported_on": day,
                "description": description,
                "status": "open",
                "resolved_by": None,
                "resolved_on": None,
                "resolution": "",
                "created_by": actor,
                "note": note,
            },
            audit_action="rbcomfort.add",
            entity="retrofit_complaint",
            detail=f"{severity} {category} complaint at {building_code}",
            present_row=lambda s, c: get_complaint(s, c),
        )


def set_complaint_status(
    store: Store,
    actor: str,
    code: str,
    status: str,
    *,
    on: str | None = None,
    resolution: str = "",
) -> Payload:
    """open -> investigating -> resolved (second person, resolution
    recorded) -> closed."""
    target = validate.require_choice(status, COMPLAINT_STATUSES, "status")
    day = day_or_today(on)
    resolution = validate.optional_text(resolution, "resolution")
    with store.transaction():
        row = complaint_row(store, code)
        entity.check_transition(
            "comfort complaint", code, str(row["status"]), target, COMPLAINT_TRANSITIONS
        )
        extra: dict[str, object] = {}
        if target == "resolved":
            entity.require_second_person(
                row["created_by"],
                actor,
                f"complaint {code} was logged by {actor};" " a second person must resolve it",
            )
            if day < str(row["reported_on"]):
                raise errors.ValidationError(
                    f"resolved_on {day} precedes reported_on {row['reported_on']}",
                    code="resolved_before_reported",
                )
            if not resolution:
                raise errors.ValidationError(
                    "resolving a complaint requires --resolution",
                    code="resolution_required",
                )
            extra = {
                "resolved_by": actor,
                "resolved_on": day,
                "resolution": resolution,
            }
        entity.apply_status_change(
            store,
            actor,
            table="retrofit_complaints",
            label="comfort complaint",
            row=row,
            target=target,
            transitions=COMPLAINT_TRANSITIONS,
            audit_action="rbcomfort.status",
            entity="retrofit_complaint",
            extra=extra,
        )
        return get_complaint(store, code)
