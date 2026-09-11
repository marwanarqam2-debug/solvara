"""Marine incidents, near misses, vessel fuel and emissions.

Split from ``marine_safety`` at the head seam: register constants, spec and read helpers
live here; mutations stay in ``marine_safety``, which
import surface.
"""

from __future__ import annotations

from solvara import entity, errors, marine, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import format_instant, parse_instant
from solvara.units import require_non_negative

INCIDENT_KINDS = (
    "collision",
    "grounding",
    "person_overboard",
    "medical",
    "fire",
    "pollution",
    "near_miss",
    "equipment_failure",
)
SEVERITIES = ("minor", "major", "critical")
INCIDENT_STATUSES = ("reported", "investigating", "root_cause", "closed")
INCIDENT_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "reported": ("investigating", "closed"),
    "investigating": ("root_cause",),
    "root_cause": ("closed",),
    "closed": (),
}
FUEL_KINDS = ("marine_diesel", "hvo", "methanol", "lng")
FUEL_STATUSES = entity.RECORDED_VERIFIED_STATUSES
# Tank-to-wake CO2 factors, grams per litre burned.
CO2_GRAMS_PER_LITRE: dict[str, int] = {
    "marine_diesel": 2680,
    "hvo": 2530,
    "methanol": 1375,
    "lng": 1620,
}

_INCIDENT_SELECT = (
    "SELECT marine_incidents.*, marine_vessels.code AS vessel_code,"
    " sites.code AS site_code FROM marine_incidents"
    " JOIN marine_vessels ON marine_vessels.id = marine_incidents.vessel_id"
    " JOIN sites ON sites.id = marine_incidents.site_id"
)
_INCIDENT_SPEC: entity.Spec = (
    "code",
    ("vessel", "vessel_code"),
    ("site", "site_code"),
    "incident_kind",
    "severity",
    "occurred_at",
    "description",
    "persons_involved",
    "lost_time_milli_hours",
    entity.milli_field("lost_time_hours", "lost_time_milli_hours"),
    "status",
    "root_cause",
    "corrective_action",
    "created_by",
    "closed_by",
    "closed_on",
    *entity.SPEC_TAIL,
)
incident_row = entity.row_lookup(_INCIDENT_SELECT, "marine_incidents", "marine incident")


def present_incident(_store: Store, row: Row) -> Payload:
    presented = entity.present(row, _INCIDENT_SPEC)
    presented["is_near_miss"] = row["incident_kind"] == "near_miss"
    presented["open"] = row["status"] != "closed"
    return presented


get_incident = entity.derived_presenter(incident_row, present_incident)

list_incidents = entity.presenting_lister(
    "list_incidents",
    _INCIDENT_SELECT,
    _INCIDENT_SPEC,
    "marine_incidents.occurred_at, marine_incidents.code",
    (
        ("vessel_code", "marine_vessels.code", validate.optional_code),
        ("site_code", "sites.code", validate.optional_code),
        ("status", "marine_incidents.status", validate.choice_filter(INCIDENT_STATUSES, "status")),
        (
            "incident_kind",
            "marine_incidents.incident_kind",
            validate.choice_filter(INCIDENT_KINDS, "incident_kind"),
        ),
        ("severity", "marine_incidents.severity", validate.choice_filter(SEVERITIES, "severity")),
    ),
    get_incident,
)


def add_incident(
    store: Store,
    actor: str,
    *,
    code: str,
    vessel_code: str,
    incident_kind: str,
    severity: str,
    occurred_at: str,
    description: str,
    persons_involved: int = 0,
    lost_time_milli_hours: int = 0,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    incident_kind = validate.require_choice(incident_kind, INCIDENT_KINDS, "incident_kind")
    severity = validate.require_choice(severity, SEVERITIES, "severity")
    occurred = format_instant(parse_instant(occurred_at, "occurred_at"))
    description = validate.require_name(description, "description", max_len=500)
    require_non_negative(persons_involved, "persons_involved")
    require_non_negative(lost_time_milli_hours, "lost_time_hours")
    if incident_kind == "person_overboard" and persons_involved < 1:
        raise errors.ValidationError(
            "a person-overboard incident involves at least one person",
            code="persons_involved_required",
        )
    if incident_kind == "near_miss" and lost_time_milli_hours > 0:
        raise errors.ValidationError(
            "a near miss hurt nobody and lost no time; record lost time"
            " under the incident kind that actually occurred",
            code="near_miss_lost_time",
        )
    if incident_kind == "near_miss" and severity == "critical":
        raise errors.ValidationError(
            "a critical near miss is an incident; classify what happened",
            code="near_miss_critical",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        vessel = marine.require_live_vessel(store, vessel_code)
        return entity.create_row(
            store,
            actor,
            table="marine_incidents",
            label="marine incident",
            values={
                "code": code,
                "vessel_id": vessel["id"],
                "site_id": vessel["site_id"],
                "incident_kind": incident_kind,
                "severity": severity,
                "occurred_at": occurred,
                "description": description,
                "persons_involved": persons_involved,
                "lost_time_milli_hours": lost_time_milli_hours,
                "status": "reported",
                "created_by": actor,
                "note": note,
            },
            audit_action="marineincident.add",
            entity="marine_incident",
            detail=f"{severity} {incident_kind} on {vessel_code} at {occurred}",
            present_row=lambda s, c: get_incident(s, c),
        )
