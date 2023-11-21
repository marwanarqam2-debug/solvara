"""Drill remediation actions: the follow-up work a drill creates.

Split from drills.py at the remediation seam. Remediations are
owned, dated and severity-rated, and closed by a second person
(completion or waiver alike), so the person who raised the action
cannot quietly bury it; critical remediations cannot be waived.
"""

from __future__ import annotations

from solvara import entity, validate
from solvara.drills import drill_row
from solvara.errors import ConflictError, ValidationError
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import now_utc, parse_day

REMEDIATION_SEVERITIES = ("minor", "major", "critical")
REMEDIATION_STATUSES = ("open", "in_progress", "completed", "waived")
REMEDIATION_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "open": ("in_progress", "completed", "waived"),
    "in_progress": ("completed", "waived"),
    "completed": (),
    "waived": (),
}

_REMEDIATION_SELECT = (
    "SELECT drill_remediations.*, resilience_drills.code AS drill_code,"
    " resilience_drills.result AS drill_result,"
    " sites.code AS site_code FROM drill_remediations"
    " JOIN resilience_drills"
    "   ON resilience_drills.id = drill_remediations.drill_id"
    " JOIN sites ON sites.id = resilience_drills.site_id"
)
_REMEDIATION_SPEC: entity.Spec = (
    "code",
    ("drill", "drill_code"),
    ("site", "site_code"),
    "title",
    "owner",
    "due_on",
    "severity",
    "status",
    "created_by",
    "closed_by",
    "closed_on",
    *entity.SPEC_TAIL,
)
remediation_row = entity.row_lookup(_REMEDIATION_SELECT, "drill_remediations", "drill remediation")


def present_remediation(_store: Store, row: Row) -> Payload:
    presented = entity.present(row, _REMEDIATION_SPEC)
    presented["drill_result"] = row["drill_result"]
    presented["open"] = row["status"] in ("open", "in_progress")
    if row["closed_on"]:
        presented["days_late"] = (
            parse_day(str(row["closed_on"])) - parse_day(str(row["due_on"]))
        ).days
    else:
        presented["days_late"] = None
    return presented


get_remediation = entity.derived_presenter(remediation_row, present_remediation)

list_remediations = entity.presenting_lister(
    "list_remediations",
    _REMEDIATION_SELECT,
    _REMEDIATION_SPEC,
    "drill_remediations.due_on, drill_remediations.code",
    (
        ("drill_code", "resilience_drills.code", validate.optional_code),
        ("site_code", "sites.code", validate.optional_code),
        (
            "status",
            "drill_remediations.status",
            validate.choice_filter(REMEDIATION_STATUSES, "status"),
        ),
        (
            "severity",
            "drill_remediations.severity",
            validate.choice_filter(REMEDIATION_SEVERITIES, "severity"),
        ),
    ),
    get_remediation,
)


def add_remediation(
    store: Store,
    actor: str,
    *,
    code: str,
    drill_code: str,
    title: str,
    owner: str,
    due_on: str,
    severity: str = "major",
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    title = validate.require_name(title, "title", max_len=160)
    owner = validate.require_name(owner, "owner", max_len=120)
    severity = validate.require_choice(severity, REMEDIATION_SEVERITIES, "severity")
    due = parse_day(due_on, "due_on")
    note = validate.optional_text(note, "note")
    with store.transaction():
        drill = drill_row(store, drill_code)
        if drill["status"] not in ("conducted", "signed_off"):
            raise ConflictError(
                f"resilience drill {drill_code} is {drill['status']};"
                " remediations follow a conducted drill",
                code="drill_not_conducted",
            )
        if drill["result"] == "pass":
            raise ConflictError(
                f"resilience drill {drill_code} passed; it needs no remediation",
                code="drill_passed",
            )
        if due.isoformat() < str(drill["conducted_on"]):
            raise ValidationError(
                f"due_on {due.isoformat()} precedes conducted_on" f" {drill['conducted_on']}",
                code="due_before_conducted",
            )
        return entity.create_row(
            store,
            actor,
            table="drill_remediations",
            label="drill remediation",
            values={
                "code": code,
                "drill_id": drill["id"],
                "title": title,
                "owner": owner,
                "due_on": due.isoformat(),
                "severity": severity,
                "status": "open",
                "created_by": actor,
                "note": note,
            },
            audit_action="remediation.add",
            entity="drill_remediation",
            detail=f"{severity} for {drill_code} due {due.isoformat()}",
            present_row=lambda s, c: get_remediation(s, c),
        )


def set_remediation_status(
    store: Store,
    actor: str,
    code: str,
    status: str,
    *,
    on: str | None = None,
) -> Payload:
    """open -> in_progress -> completed/waived (second person)."""
    target = validate.require_choice(status, REMEDIATION_STATUSES, "status")
    day = parse_day(on, "closed_on").isoformat() if on else None
    with store.transaction():
        row = remediation_row(store, code)
        entity.check_transition(
            "drill remediation",
            code,
            str(row["status"]),
            target,
            REMEDIATION_TRANSITIONS,
        )
        extra: dict[str, object] = {}
        if target in ("completed", "waived"):
            entity.require_second_person(
                row["created_by"],
                actor,
                f"drill remediation {code} was raised by {actor};" " a second person must close it",
            )
            if target == "waived" and row["severity"] == "critical":
                raise ConflictError(
                    f"critical remediation {code} cannot be waived",
                    code="critical_remediation_waive",
                )
            extra = {
                "closed_by": actor,
                "closed_on": day or now_utc().date().isoformat(),
            }
        entity.apply_status_change(
            store,
            actor,
            table="drill_remediations",
            label="drill remediation",
            row=row,
            target=target,
            transitions=REMEDIATION_TRANSITIONS,
            audit_action="remediation.status",
            entity="drill_remediation",
            extra=extra,
        )
        return get_remediation(store, code)
