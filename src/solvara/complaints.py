"""Noise and shadow-flicker complaints with SLA deadlines.

A complaint is received against a receptor, acknowledged,
investigated, resolved with recorded findings, and closed by a
second person; it may instead be rejected with findings stating
why. Deadlines are fixed at intake from severity: acknowledgement
within two days for every complaint, resolution within 7 days
(critical), 14 days (major) or 30 days (minor). The deadlines are
stored, not recomputed, so changing the policy later cannot move a
deadline a complainant was already promised.

Resolution is signed off by someone other than the investigator,
closure by someone other than the resolver, and rejection by
someone other than whoever logged the complaint: no complaint is
talked away by one person end to end.
"""

from __future__ import annotations

from datetime import timedelta

from solvara import entity, errors, noise, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import now_utc, parse_day

CHANNELS = ("phone", "email", "letter", "portal", "in_person")
CATEGORIES = ("noise", "flicker", "both", "other")
SEVERITIES = ("minor", "major", "critical")
COMPLAINT_STATUSES = (
    "received",
    "acknowledged",
    "investigating",
    "resolved",
    "closed",
    "rejected",
)
COMPLAINT_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "received": ("acknowledged", "rejected"),
    "acknowledged": ("investigating", "rejected"),
    "investigating": ("resolved", "rejected"),
    "resolved": ("closed",),
    "closed": (),
    "rejected": (),
}
ACK_SLA_DAYS = 2
RESOLVE_SLA_DAYS = {"critical": 7, "major": 14, "minor": 30}
OPEN_STATUSES = ("received", "acknowledged", "investigating")

_SELECT = (
    "SELECT noise_complaints.*, noise_receptors.code AS receptor_code,"
    " sites.code AS site_code FROM noise_complaints"
    " JOIN noise_receptors ON noise_receptors.id = noise_complaints.receptor_id"
    " JOIN sites ON sites.id = noise_receptors.site_id"
)
_SPEC: entity.Spec = (
    "code",
    ("receptor", "receptor_code"),
    ("site", "site_code"),
    "received_on",
    "complainant",
    "channel",
    "category",
    "severity",
    "description",
    "status",
    "ack_due_on",
    "resolve_due_on",
    "acknowledged_by",
    "acknowledged_on",
    "investigated_by",
    "findings",
    "resolved_by",
    "resolved_on",
    "closed_by",
    "closed_on",
    "created_by",
    *entity.SPEC_TAIL,
)
complaint_row = entity.row_lookup(_SELECT, "noise_complaints", "noise complaint")


def _days_between(start: object, end: object) -> int | None:
    if start is None or end is None:
        return None
    return (parse_day(str(end)) - parse_day(str(start))).days


def present_complaint(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    presented["ack_sla_days"] = ACK_SLA_DAYS
    presented["resolve_sla_days"] = RESOLVE_SLA_DAYS[str(row["severity"])]
    presented["days_to_acknowledge"] = _days_between(row["received_on"], row["acknowledged_on"])
    presented["days_to_resolve"] = _days_between(row["received_on"], row["resolved_on"])
    presented["acknowledged_late"] = row["acknowledged_on"] is not None and str(
        row["acknowledged_on"]
    ) > str(row["ack_due_on"])
    presented["resolved_late"] = row["resolved_on"] is not None and str(row["resolved_on"]) > str(
        row["resolve_due_on"]
    )
    presented["is_open"] = row["status"] in OPEN_STATUSES
    totals = entity.require_written(
        store.fetch_one(
            "SELECT COUNT(*) AS mitigation_count,"
            " SUM(CASE WHEN status IN ('planned','in_progress')"
            "     THEN 1 ELSE 0 END) AS open_mitigations"
            " FROM mitigation_actions WHERE complaint_id = ?",
            (row["id"],),
        )
    )
    presented["mitigation_count"] = int(totals["mitigation_count"])
    presented["open_mitigations"] = int(totals["open_mitigations"] or 0)
    return presented


get_complaint = entity.derived_presenter(complaint_row, present_complaint)

list_complaints = entity.presenting_lister(
    "list_complaints",
    _SELECT,
    _SPEC,
    "noise_complaints.received_on, noise_complaints.code",
    (
        ("receptor_code", "noise_receptors.code", validate.optional_code),
        ("site_code", "sites.code", validate.optional_code),
        (
            "status",
            "noise_complaints.status",
            validate.choice_filter(COMPLAINT_STATUSES, "status"),
        ),
        ("category", "noise_complaints.category", validate.choice_filter(CATEGORIES, "category")),
        ("severity", "noise_complaints.severity", validate.choice_filter(SEVERITIES, "severity")),
    ),
    get_complaint,
)


def add_complaint(
    store: Store,
    actor: str,
    *,
    code: str,
    receptor_code: str,
    received_on: str,
    complainant: str,
    channel: str,
    category: str,
    severity: str,
    description: str,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    channel = validate.require_choice(channel, CHANNELS, "channel")
    category = validate.require_choice(category, CATEGORIES, "category")
    severity = validate.require_choice(severity, SEVERITIES, "severity")
    complainant = validate.require_name(complainant, "complainant", max_len=120)
    description = validate.require_name(description, "description", max_len=500)
    received = parse_day(received_on, "received_on")
    ack_due = received + timedelta(days=ACK_SLA_DAYS)
    resolve_due = received + timedelta(days=RESOLVE_SLA_DAYS[severity])
    note = validate.optional_text(note, "note")
    with store.transaction():
        receptor = noise.require_live_receptor(store, receptor_code)
        return entity.create_row(
            store,
            actor,
            table="noise_complaints",
            label="noise complaint",
            values={
                "code": code,
                "receptor_id": receptor["id"],
                "received_on": received.isoformat(),
                "complainant": complainant,
                "channel": channel,
                "category": category,
                "severity": severity,
                "description": description,
                "status": "received",
                "ack_due_on": ack_due.isoformat(),
                "resolve_due_on": resolve_due.isoformat(),
                "created_by": actor,
                "note": note,
            },
            audit_action="complaint.add",
            entity="noise_complaint",
            detail=(
                f"{severity} {category} complaint at {receptor_code};"
                f" resolve by {resolve_due.isoformat()}"
            ),
            present_row=lambda s, c: get_complaint(s, c),
        )


def set_complaint_status(
    store: Store,
    actor: str,
    code: str,
    status: str,
    *,
    on: str | None = None,
    findings: str = "",
) -> Payload:
    """received -> acknowledged -> investigating -> resolved -> closed."""
    target = validate.require_choice(status, COMPLAINT_STATUSES, "status")
    day = parse_day(on, "on").isoformat() if on else now_utc().date().isoformat()
    findings = validate.optional_text(findings, "findings")
    with store.transaction():
        row = complaint_row(store, code)
        entity.check_transition(
            "noise complaint", code, str(row["status"]), target, COMPLAINT_TRANSITIONS
        )
        if day < str(row["received_on"]):
            raise errors.ValidationError(
                f"on {day} precedes the complaint received on {row['received_on']}",
                code="complaint_before_received",
            )
        extra: dict[str, object] = {}
        if target == "acknowledged":
            extra = {"acknowledged_by": actor, "acknowledged_on": day}
        elif target == "investigating":
            if day < str(row["acknowledged_on"]):
                raise errors.ValidationError(
                    f"investigation on {day} precedes acknowledgement"
                    f" on {row['acknowledged_on']}",
                    code="complaint_out_of_order",
                )
            extra = {"investigated_by": actor}
        elif target == "resolved":
            if not findings:
                raise errors.ValidationError(
                    "resolving a complaint needs recorded findings",
                    code="findings_required",
                )
            entity.require_second_person(
                row["investigated_by"],
                actor,
                f"complaint {code} was investigated by {actor};"
                " a second person must sign off its resolution",
            )
            extra = {"findings": findings, "resolved_by": actor, "resolved_on": day}
        elif target == "closed":
            if day < str(row["resolved_on"]):
                raise errors.ValidationError(
                    f"closure on {day} precedes resolution on {row['resolved_on']}",
                    code="complaint_out_of_order",
                )
            entity.require_second_person(
                row["resolved_by"],
                actor,
                f"complaint {code} was resolved by {actor};" " a second person must close it",
            )
            open_mitigation = store.fetch_one(
                "SELECT code FROM mitigation_actions WHERE complaint_id = ?"
                " AND status IN ('planned','in_progress')"
                " ORDER BY code LIMIT 1",
                (row["id"],),
            )
            if open_mitigation is not None:
                raise errors.ConflictError(
                    f"complaint {code} still has open mitigation"
                    f" {open_mitigation['code']}; finish it before closing",
                    code="complaint_mitigation_open",
                )
            extra = {"closed_by": actor, "closed_on": day}
        elif target == "rejected":
            if not findings:
                raise errors.ValidationError(
                    "rejecting a complaint needs findings stating why",
                    code="findings_required",
                )
            entity.require_second_person(
                row["created_by"],
                actor,
                f"complaint {code} was logged by {actor};" " a second person must reject it",
            )
            extra = {"findings": findings}
        entity.apply_status_change(
            store,
            actor,
            table="noise_complaints",
            label="noise complaint",
            row=row,
            target=target,
            transitions=COMPLAINT_TRANSITIONS,
            audit_action="complaint.status",
            entity="noise_complaint",
            extra=extra,
        )
        return get_complaint(store, code)
