"""Second-life safety incidents and end-of-life dispositions.

Split from ``secondlife_outcomes`` at the head seam: register constants, spec and read helpers
live here; mutations stay in ``secondlife_outcomes``, which
import surface.
"""

from __future__ import annotations

from solvara import entity, errors, validate
from solvara.entity_lifecycle import CONFIRMED_VOID_STATUSES
from solvara.render import Payload
from solvara.store import Store
from solvara.timeutil import day_or_today, parse_day

INCIDENT_KINDS = ("thermal", "swelling", "leak", "short_circuit", "fire", "mechanical")
INCIDENT_SEVERITIES = ("minor", "major", "critical")
INCIDENT_STATUSES = ("reported", "investigating", "contained", "resolved", "closed")
INCIDENT_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "reported": ("investigating", "contained"),
    "investigating": ("contained", "resolved"),
    "contained": ("resolved",),
    "resolved": ("closed",),
    "closed": (),
}
DISPOSITION_METHODS = ("recycling", "energy_recovery", "hazardous_disposal")
DISPOSITION_STATUSES = CONFIRMED_VOID_STATUSES
DISPOSITION_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("confirmed", "void"),
    "confirmed": (),
    "void": (),
}


_INCIDENT_SELECT = (
    "SELECT sl_incidents.*, sl_packs.code AS pack_code,"
    " sl_deployments.code AS deployment_code FROM sl_incidents"
    " LEFT JOIN sl_packs ON sl_packs.id = sl_incidents.pack_id"
    " LEFT JOIN sl_deployments ON sl_deployments.id = sl_incidents.deployment_id"
)
_INCIDENT_SPEC: entity.Spec = (
    "code",
    ("pack", "pack_code"),
    ("deployment", "deployment_code"),
    "kind",
    "severity",
    "detected_on",
    "status",
    "contained_on",
    "closed_by",
    "closed_on",
    "created_by",
    *entity.SPEC_TAIL,
)
incident_row = entity.row_lookup(_INCIDENT_SELECT, "sl_incidents", "safety incident")
get_incident = entity.presenter(incident_row, _INCIDENT_SPEC)
list_incidents = entity.lister(
    "list_incidents",
    _INCIDENT_SELECT,
    _INCIDENT_SPEC,
    "sl_incidents.detected_on, sl_incidents.code",
    (
        ("pack_code", "sl_packs.code", validate.optional_code),
        ("deployment_code", "sl_deployments.code", validate.optional_code),
        ("status", "sl_incidents.status", validate.choice_filter(INCIDENT_STATUSES, "status")),
        (
            "severity",
            "sl_incidents.severity",
            validate.choice_filter(INCIDENT_SEVERITIES, "severity"),
        ),
        ("kind", "sl_incidents.kind", validate.choice_filter(INCIDENT_KINDS, "kind")),
    ),
)


def add_incident(
    store: Store,
    actor: str,
    *,
    code: str,
    pack_code: str | None = None,
    deployment_code: str | None = None,
    kind: str,
    severity: str,
    detected_on: str,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    kind = validate.require_choice(kind, INCIDENT_KINDS, "kind")
    severity = validate.require_choice(severity, INCIDENT_SEVERITIES, "severity")
    day = parse_day(detected_on, "detected_on").isoformat()
    if bool(pack_code) == bool(deployment_code):
        raise errors.ValidationError(
            "exactly one of pack or deployment must be named",
            code="incident_scope_required",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        pack_id = deployment_id = None
        scope = ""
        if pack_code:
            from solvara.secondlife_packs import pack_row

            pack = pack_row(store, pack_code)
            if day < str(pack["received_on"]):
                raise errors.ValidationError(
                    f"detected_on {day} precedes pack received_on {pack['received_on']}",
                    code="detected_before_received",
                )
            pack_id, scope = pack["id"], f"pack {pack_code}"
        else:
            from solvara.secondlife_commercial import deployment_row

            deployment = deployment_row(store, str(deployment_code))
            deployment_id, scope = deployment["id"], f"deployment {deployment_code}"
        return entity.create_row(
            store,
            actor,
            table="sl_incidents",
            label="safety incident",
            values={
                "code": code,
                "pack_id": pack_id,
                "deployment_id": deployment_id,
                "kind": kind,
                "severity": severity,
                "detected_on": day,
                "status": "reported",
                "contained_on": None,
                "closed_by": None,
                "closed_on": None,
                "created_by": actor,
                "note": note,
            },
            audit_action="slincident.add",
            entity="sl_incident",
            detail=f"{severity} {kind} incident on {scope}",
            present_row=lambda s, c: get_incident(s, c),
        )


def set_incident_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, INCIDENT_STATUSES, "status")
    day = day_or_today(on, "on")
    with store.transaction():
        row = incident_row(store, code)
        entity.check_transition(
            "safety incident", code, str(row["status"]), target, INCIDENT_TRANSITIONS
        )
        extra: dict[str, object] = {}
        if target in ("contained", "closed") and day < str(row["detected_on"]):
            raise errors.ValidationError(
                f"{target}_on {day} precedes detected_on {row['detected_on']}",
                code="incident_date_before_detected",
            )
        if target == "contained":
            extra = {"contained_on": day}
        if target == "closed":
            entity.second_person(
                row, "created_by", actor, "safety incident", code, "reported", "close it"
            )
            extra = {"closed_by": actor, "closed_on": day}
            if row["contained_on"] is None:
                extra["contained_on"] = day
        entity.apply_status_change(
            store,
            actor,
            table="sl_incidents",
            label="safety incident",
            row=row,
            target=target,
            transitions=INCIDENT_TRANSITIONS,
            audit_action="slincident.status",
            entity="sl_incident",
            extra=extra,
        )
        return get_incident(store, code)
