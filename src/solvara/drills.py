"""Resilience drills and their remediation actions.

A drill rehearses the thing nobody wants to discover during a real
blackout: starting a unit from cold, islanding a zone, shedding
load in tier order, running a restoration sequence end to end. It
is scheduled, conducted with a recorded result and duration, then
signed off by a second person who neither created nor conducted it.
A failed or partial drill cannot be signed off until at least one
remediation action is open against it — the lesson has to be owned
before the paperwork closes.

Remediations are the follow-up work: owned, dated, severity-rated,
and closed by a second person (completion or waiver alike), so the
person who raised the action cannot quietly bury it. Overdue open
remediations are what the drill report exits 1 on.
"""

from __future__ import annotations

from solvara import entity, islanding, restoration, sites, validate
from solvara.errors import ConflictError, ValidationError
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import now_utc, parse_day

DRILL_KINDS = ("black_start", "islanding", "load_shed", "restoration", "tabletop")
DRILL_RESULTS = ("pending", "pass", "fail", "partial")
DRILL_STATUSES = ("scheduled", "conducted", "signed_off", "cancelled")
REMEDIATION_SEVERITIES = ("minor", "major", "critical")
REMEDIATION_STATUSES = ("open", "in_progress", "completed", "waived")

DRILL_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "scheduled": ("conducted", "cancelled"),
    "conducted": ("signed_off",),
    "signed_off": (),
    "cancelled": (),
}
REMEDIATION_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "open": ("in_progress", "completed", "waived"),
    "in_progress": ("completed", "waived"),
    "completed": (),
    "waived": (),
}

_DRILL_SELECT = (
    "SELECT resilience_drills.*, sites.code AS site_code,"
    " island_zones.code AS zone_code,"
    " restoration_sequences.code AS sequence_code"
    " FROM resilience_drills"
    " JOIN sites ON sites.id = resilience_drills.site_id"
    " LEFT JOIN island_zones"
    "   ON island_zones.id = resilience_drills.zone_id"
    " LEFT JOIN restoration_sequences"
    "   ON restoration_sequences.id = resilience_drills.sequence_id"
)
_DRILL_SPEC: entity.Spec = (
    "code",
    ("site", "site_code"),
    ("zone", "zone_code"),
    ("sequence", "sequence_code"),
    "drill_kind",
    "scheduled_on",
    "conducted_on",
    "duration_minutes",
    "result",
    "status",
    "created_by",
    "conducted_by",
    "signed_off_by",
    "signed_off_on",
    *entity.SPEC_TAIL,
)
drill_row = entity.row_lookup(_DRILL_SELECT, "resilience_drills", "resilience drill")


def present_drill(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _DRILL_SPEC)
    totals = entity.require_written(
        store.fetch_one(
            "SELECT COUNT(*) AS total,"
            " SUM(CASE WHEN status IN ('open','in_progress')"
            "   THEN 1 ELSE 0 END) AS open_count,"
            " SUM(CASE WHEN status = 'completed' THEN 1 ELSE 0 END)"
            "   AS completed_count,"
            " SUM(CASE WHEN status = 'waived' THEN 1 ELSE 0 END)"
            "   AS waived_count,"
            " MIN(CASE WHEN status IN ('open','in_progress')"
            "   THEN due_on END) AS earliest_open_due_on"
            " FROM drill_remediations WHERE drill_id = ?",
            (row["id"],),
        )
    )
    presented["remediation_count"] = int(totals["total"])
    presented["open_remediation_count"] = int(totals["open_count"] or 0)
    presented["completed_remediation_count"] = int(totals["completed_count"] or 0)
    presented["waived_remediation_count"] = int(totals["waived_count"] or 0)
    presented["earliest_open_due_on"] = totals["earliest_open_due_on"]
    presented["remediation_required"] = row["result"] in ("fail", "partial")
    presented["passed"] = row["result"] == "pass"
    if row["conducted_on"]:
        presented["days_late"] = (
            parse_day(str(row["conducted_on"])) - parse_day(str(row["scheduled_on"]))
        ).days
    else:
        presented["days_late"] = None
    return presented


get_drill = entity.derived_presenter(drill_row, present_drill)

list_drills = entity.presenting_lister(
    "list_drills",
    _DRILL_SELECT,
    _DRILL_SPEC,
    "resilience_drills.scheduled_on, resilience_drills.code",
    (
        ("site_code", "sites.code", validate.optional_code),
        ("zone_code", "island_zones.code", validate.optional_code),
        (
            "sequence_code",
            "restoration_sequences.code",
            validate.optional_code,
        ),
        (
            "status",
            "resilience_drills.status",
            validate.choice_filter(DRILL_STATUSES, "status"),
        ),
        (
            "drill_kind",
            "resilience_drills.drill_kind",
            validate.choice_filter(DRILL_KINDS, "drill_kind"),
        ),
        (
            "result",
            "resilience_drills.result",
            validate.choice_filter(DRILL_RESULTS, "result"),
        ),
    ),
    get_drill,
)


def add_drill(
    store: Store,
    actor: str,
    *,
    code: str,
    site_code: str,
    drill_kind: str,
    scheduled_on: str,
    zone_code: str | None = None,
    sequence_code: str | None = None,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    drill_kind = validate.require_choice(drill_kind, DRILL_KINDS, "drill_kind")
    scheduled = parse_day(scheduled_on, "scheduled_on")
    if drill_kind in ("islanding", "load_shed") and zone_code is None:
        raise ValidationError(
            f"a {drill_kind} drill must name its island zone",
            code="drill_zone_required",
        )
    if drill_kind == "restoration" and sequence_code is None:
        raise ValidationError(
            "a restoration drill must name its sequence",
            code="drill_sequence_required",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        site = sites.require_open_site(store, site_code)
        zone_id: int | None = None
        if zone_code is not None:
            zone = islanding.require_live_zone(store, zone_code)
            if int(zone["site_id"]) != int(site["id"]):
                raise ValidationError(
                    f"island zone {zone_code} is not at site {site_code}",
                    code="zone_site_mismatch",
                )
            zone_id = int(zone["id"])
        sequence_id: int | None = None
        if sequence_code is not None:
            sequence = restoration.sequence_row(store, sequence_code)
            if sequence["status"] in ("superseded", "aborted"):
                raise ConflictError(
                    f"restoration sequence {sequence_code} is"
                    f" {sequence['status']} and cannot be drilled",
                    code="sequence_not_drillable",
                )
            if int(sequence["site_id"]) != int(site["id"]):
                raise ValidationError(
                    f"restoration sequence {sequence_code} is not at" f" site {site_code}",
                    code="sequence_site_mismatch",
                )
            sequence_id = int(sequence["id"])
        return entity.create_row(
            store,
            actor,
            table="resilience_drills",
            label="resilience drill",
            values={
                "code": code,
                "site_id": site["id"],
                "zone_id": zone_id,
                "sequence_id": sequence_id,
                "drill_kind": drill_kind,
                "scheduled_on": scheduled.isoformat(),
                "result": "pending",
                "status": "scheduled",
                "created_by": actor,
                "note": note,
            },
            audit_action="drill.add",
            entity="resilience_drill",
            detail=f"{drill_kind} drill on {scheduled.isoformat()} at {site_code}",
            present_row=lambda s, c: get_drill(s, c),
        )


def set_drill_status(
    store: Store,
    actor: str,
    code: str,
    status: str,
    *,
    on: str | None = None,
    result: str | None = None,
    duration_minutes: int | None = None,
) -> Payload:
    """scheduled -> conducted (result) -> signed_off (second person)."""
    target = validate.require_choice(status, DRILL_STATUSES, "status")
    day = parse_day(on, "on").isoformat() if on else None
    outcome = (
        validate.require_choice(result, DRILL_RESULTS, "result") if result is not None else None
    )
    with store.transaction():
        row = drill_row(store, code)
        entity.check_transition(
            "resilience drill", code, str(row["status"]), target, DRILL_TRANSITIONS
        )
        extra: dict[str, object] = {}
        if target == "conducted":
            if outcome is None or outcome == "pending":
                raise ValidationError(
                    "conducting a drill requires a pass, fail or partial result",
                    code="drill_result_required",
                )
            if duration_minutes is None or not 1 <= duration_minutes <= 10_080:
                raise ValidationError(
                    "duration_minutes must be 1..10080",
                    code="duration_out_of_range",
                )
            conducted = day or now_utc().date().isoformat()
            if conducted < str(row["scheduled_on"]):
                raise ValidationError(
                    f"conducted_on {conducted} precedes scheduled_on" f" {row['scheduled_on']}",
                    code="conducted_before_scheduled",
                )
            extra = {
                "conducted_on": conducted,
                "conducted_by": actor,
                "duration_minutes": duration_minutes,
                "result": outcome,
            }
        elif target == "signed_off":
            if outcome is not None or duration_minutes is not None:
                raise ValidationError(
                    "result and duration are recorded when conducting," " not at sign-off",
                    code="drill_signoff_fields",
                )
            entity.require_second_person(
                row["created_by"],
                actor,
                f"resilience drill {code} was created by {actor};"
                " a second person must sign it off",
            )
            entity.require_second_person(
                row["conducted_by"],
                actor,
                f"resilience drill {code} was conducted by {actor};"
                " a second person must sign it off",
            )
            signed = day or now_utc().date().isoformat()
            if signed < str(row["conducted_on"]):
                raise ValidationError(
                    f"signed_off_on {signed} precedes conducted_on" f" {row['conducted_on']}",
                    code="signed_off_before_conducted",
                )
            if row["result"] in ("fail", "partial"):
                owned = store.fetch_one(
                    "SELECT code FROM drill_remediations WHERE drill_id = ?"
                    " ORDER BY code LIMIT 1",
                    (row["id"],),
                )
                if owned is None:
                    raise ConflictError(
                        f"resilience drill {code} ended {row['result']}"
                        " with no remediation action; raise one before"
                        " sign-off",
                        code="drill_without_remediation",
                    )
            extra = {"signed_off_by": actor, "signed_off_on": signed}
        elif outcome is not None or duration_minutes is not None:
            raise ValidationError(
                "result and duration apply only when conducting a drill",
                code="drill_conduct_fields",
            )
        entity.apply_status_change(
            store,
            actor,
            table="resilience_drills",
            label="resilience drill",
            row=row,
            target=target,
            transitions=DRILL_TRANSITIONS,
            audit_action="drill.status",
            entity="resilience_drill",
            extra=extra,
            audit_detail=(
                f"{row['status']}->{target}"
                + (f" result {outcome}" if target == "conducted" else "")
            ),
        )
        return get_drill(store, code)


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
