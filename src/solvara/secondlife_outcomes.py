"""Second-life safety incidents and end-of-life dispositions.

Split from secondlife_commercial at the aftercare seam: incidents
name exactly one pack or deployment and close second-person, and a
confirmed disposition recycles the pack and its loose modules in
the same transaction. Re-exported from secondlife_commercial so
existing callers keep one import surface.
"""

from __future__ import annotations  # noqa: I001

from solvara import entity, errors, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day
from solvara.units import require_bp, require_non_negative, require_positive

from solvara.secondlife_outcomes_records import (
    INCIDENT_KINDS as INCIDENT_KINDS,
    INCIDENT_SEVERITIES as INCIDENT_SEVERITIES,
    INCIDENT_STATUSES as INCIDENT_STATUSES,
    INCIDENT_TRANSITIONS as INCIDENT_TRANSITIONS,
    DISPOSITION_METHODS as DISPOSITION_METHODS,
    DISPOSITION_STATUSES as DISPOSITION_STATUSES,
    DISPOSITION_TRANSITIONS as DISPOSITION_TRANSITIONS,
    _INCIDENT_SELECT as _INCIDENT_SELECT,
    _INCIDENT_SPEC as _INCIDENT_SPEC,
    incident_row as incident_row,
    get_incident as get_incident,
    list_incidents as list_incidents,
    add_incident as add_incident,
    set_incident_status as set_incident_status,
)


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
