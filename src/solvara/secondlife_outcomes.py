"""Second-life safety incidents and end-of-life dispositions.

Split from secondlife_commercial at the aftercare seam: incidents
name exactly one pack or deployment and close second-person, and a
confirmed disposition recycles the pack and its loose modules in
the same transaction. Re-exported from secondlife_commercial so
existing callers keep one import surface.
"""

from __future__ import annotations

from solvara import entity, errors, validate
from solvara.entity_lifecycle import CONFIRMED_VOID_STATUSES
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day
from solvara.units import require_bp, require_non_negative, require_positive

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


_DISPOSITION_SELECT = (
    "SELECT sl_dispositions.*, sl_packs.code AS pack_code,"
    " sl_packs.status AS pack_status FROM sl_dispositions"
    " JOIN sl_packs ON sl_packs.id = sl_dispositions.pack_id"
)
_DISPOSITION_SPEC: entity.Spec = (
    "code",
    ("pack", "pack_code"),
    "method",
    "occurred_on",
    "mass_grams",
    entity.kg_field("mass_kg", "mass_grams"),
    "recovered_bp",
    entity.bp_field("recovered_percent", "recovered_bp"),
    "proceeds_cents",
    entity.cents_field("proceeds_usd", "proceeds_cents"),
    "cost_cents",
    entity.cents_field("cost_usd", "cost_cents"),
    "status",
    "created_by",
    "confirmed_by",
    "confirmed_on",
    *entity.SPEC_TAIL,
)
disposition_row = entity.row_lookup(_DISPOSITION_SELECT, "sl_dispositions", "pack disposition")


def present_disposition(_store: Store, row: Row) -> Payload:
    presented = entity.present(row, _DISPOSITION_SPEC)
    presented["net_cents"] = int(row["proceeds_cents"]) - int(row["cost_cents"])
    presented["recovered_grams"] = int(row["mass_grams"]) * int(row["recovered_bp"]) // 10000
    return presented


get_disposition = entity.derived_presenter(disposition_row, present_disposition)
list_dispositions = entity.presenting_lister(
    "list_dispositions",
    _DISPOSITION_SELECT,
    _DISPOSITION_SPEC,
    "sl_dispositions.occurred_on, sl_dispositions.code",
    (
        ("pack_code", "sl_packs.code", validate.optional_code),
        (
            "status",
            "sl_dispositions.status",
            validate.choice_filter(DISPOSITION_STATUSES, "status"),
        ),
        ("method", "sl_dispositions.method", validate.choice_filter(DISPOSITION_METHODS, "method")),
    ),
    get_disposition,
)


def add_disposition(
    store: Store,
    actor: str,
    *,
    code: str,
    pack_code: str,
    method: str,
    occurred_on: str,
    mass_grams: int,
    recovered_bp: int,
    proceeds_cents: int,
    cost_cents: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    method = validate.require_choice(method, DISPOSITION_METHODS, "method")
    day = parse_day(occurred_on, "occurred_on").isoformat()
    require_positive(mass_grams, "mass")
    require_bp(recovered_bp, "recovered", code="recovered_out_of_range")
    if method != "recycling" and recovered_bp:
        raise errors.ValidationError(
            f"{method} recovers no material; recovered must be 0%",
            code="recovered_not_recycling",
        )
    require_non_negative(proceeds_cents, "proceeds")
    require_non_negative(cost_cents, "cost")
    note = validate.optional_text(note, "note")
    with store.transaction():
        from solvara.secondlife_packs import pack_row

        pack = pack_row(store, pack_code)
        if pack["status"] in ("repurposing", "repurposed", "recycled"):
            raise errors.ConflictError(
                f"retired pack {pack_code} is {pack['status']}; disposition is closed",
                code="pack_disposition_closed",
            )
        if day < str(pack["received_on"]):
            raise errors.ValidationError(
                f"occurred_on {day} precedes received_on {pack['received_on']}",
                code="disposition_before_received",
            )
        draft = store.fetch_one(
            "SELECT code FROM sl_dispositions WHERE pack_id = ?"
            " AND status = 'draft' ORDER BY code LIMIT 1",
            (pack["id"],),
        )
        if draft is not None:
            raise errors.ConflictError(
                f"retired pack {pack_code} already has draft disposition {draft['code']}",
                code="disposition_draft_exists",
            )
        return entity.create_row(
            store,
            actor,
            table="sl_dispositions",
            label="pack disposition",
            values={
                "code": code,
                "pack_id": pack["id"],
                "method": method,
                "occurred_on": day,
                "mass_grams": mass_grams,
                "recovered_bp": recovered_bp,
                "proceeds_cents": proceeds_cents,
                "cost_cents": cost_cents,
                "status": "draft",
                "created_by": actor,
                "confirmed_by": None,
                "confirmed_on": None,
                "note": note,
            },
            audit_action="sldisposition.add",
            entity="sl_disposition",
            detail=f"{method} disposition of {pack_code}",
            present_row=lambda s, c: get_disposition(s, c),
        )


def set_disposition_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    """draft -> confirmed (second person, recycles the pack) / void."""
    target = validate.require_choice(status, DISPOSITION_STATUSES, "status")
    day = day_or_today(on, "on")
    with store.transaction():
        row = disposition_row(store, code)
        entity.check_transition(
            "pack disposition", code, str(row["status"]), target, DISPOSITION_TRANSITIONS
        )
        extra: dict[str, object] = {}
        if target == "confirmed":
            entity.second_person(
                row, "created_by", actor, "pack disposition", code, "recorded", "confirm it"
            )
            if day < str(row["occurred_on"]):
                raise errors.ValidationError(
                    f"confirmed_on {day} precedes occurred_on {row['occurred_on']}",
                    code="confirmed_before_occurred",
                )
            extra = {"confirmed_by": actor, "confirmed_on": day}
        entity.apply_status_change(
            store,
            actor,
            table="sl_dispositions",
            label="pack disposition",
            row=row,
            target=target,
            transitions=DISPOSITION_TRANSITIONS,
            audit_action="sldisposition.status",
            entity="sl_disposition",
            extra=extra,
        )
        if target == "confirmed":
            store.execute("UPDATE sl_packs SET status = 'recycled' WHERE id = ?", (row["pack_id"],))
            store.execute(
                "UPDATE sl_modules SET status = 'recycled' WHERE pack_id = ?"
                " AND status IN ('harvested','testing','passed','failed')",
                (row["pack_id"],),
            )
            store.audit(
                actor,
                "slpack.status",
                "sl_pack",
                str(row["pack_code"]),
                f"{row['pack_status']}->recycled",
            )
        return get_disposition(store, code)
