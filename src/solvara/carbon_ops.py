"""Credit movements: transfers out and retirements.

A transfer is requested by one person, approved by a second
(segregation of duties), then completed; approval reserves the
quantity so two approved transfers cannot promise the same credits,
and completion re-checks availability before the credits leave.
Rejection is possible from pending or approved and releases any
reservation. A retirement records credits consumed for a
beneficiary and purpose; cancelling one (second person, with the
certificate reference left on record) returns the credits to the
batch. Both movements re-derive the batch status in the same
transaction, so batch, ledger and audit never disagree.
"""

from __future__ import annotations

from solvara import carbon, entity, validate
from solvara.errors import ConflictError, ValidationError
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import now_utc, parse_day
from solvara.units import require_positive

TRANSFER_STATUSES = ("pending", "approved", "completed", "rejected")
RETIREMENT_STATUSES = ("recorded", "cancelled")
PURPOSES = ("offset", "compliance", "voluntary")

_MOVEMENT_JOINS = (
    " JOIN credit_batches ON credit_batches.id = {table}.batch_id"
    " JOIN carbon_projects ON carbon_projects.id = credit_batches.project_id"
    " JOIN sites ON sites.id = carbon_projects.site_id"
)


_MOVEMENT_TABLES = frozenset({"credit_transfers", "credit_retirements"})


def _movement_select(table: str) -> str:
    if table not in _MOVEMENT_TABLES:  # pragma: no cover - call-site literals only
        raise ValidationError(f"unknown movement table: {table}", code="unknown_table")
    return (
        f"SELECT {table}.*, credit_batches.code AS batch_code,"  # noqa: S608
        " credit_batches.vintage_year AS vintage_year,"
        " carbon_projects.code AS project_code, sites.code AS site_code"
        f" FROM {table}" + _MOVEMENT_JOINS.format(table=table)
    )


_TRANSFER_SPEC: entity.Spec = (
    "code",
    ("batch", "batch_code"),
    ("project", "project_code"),
    ("site", "site_code"),
    "vintage_year",
    "quantity_tco2e",
    "counterparty",
    "transfer_on",
    "status",
    "requested_by",
    "approved_by",
    "decided_on",
    "completed_on",
    "note",
    "created_at",
)
transfer_row = entity.row_lookup(
    _movement_select("credit_transfers"), "credit_transfers", "credit transfer"
)
get_transfer = entity.presenter(transfer_row, _TRANSFER_SPEC)

_RETIREMENT_SPEC: entity.Spec = (
    "code",
    ("batch", "batch_code"),
    ("project", "project_code"),
    ("site", "site_code"),
    "vintage_year",
    "quantity_tco2e",
    "beneficiary",
    "purpose",
    "retired_on",
    "certificate_ref",
    "status",
    "recorded_by",
    "cancelled_by",
    "cancelled_on",
    "note",
    "created_at",
)
retirement_row = entity.row_lookup(
    _movement_select("credit_retirements"), "credit_retirements", "credit retirement"
)
get_retirement = entity.presenter(retirement_row, _RETIREMENT_SPEC)

list_transfers = entity.lister(
    "list_transfers",
    _movement_select("credit_transfers"),
    _TRANSFER_SPEC,
    "credit_transfers.transfer_on, credit_transfers.code",
    (
        ("batch_code", "credit_batches.code", validate.optional_code),
        ("project_code", "carbon_projects.code", validate.optional_code),
        ("status", "credit_transfers.status", validate.choice_filter(TRANSFER_STATUSES, "status")),
    ),
)
list_retirements = entity.lister(
    "list_retirements",
    _movement_select("credit_retirements"),
    _RETIREMENT_SPEC,
    "credit_retirements.retired_on, credit_retirements.code",
    (
        ("batch_code", "credit_batches.code", validate.optional_code),
        ("project_code", "carbon_projects.code", validate.optional_code),
        (
            "status",
            "credit_retirements.status",
            validate.choice_filter(RETIREMENT_STATUSES, "status"),
        ),
        ("purpose", "credit_retirements.purpose", validate.choice_filter(PURPOSES, "purpose")),
    ),
)


def _movable_batch(store: Store, batch_code: str, quantity: int) -> Row:
    """Batch that may give up ``quantity`` credits right now.

    Approved transfers reserve their quantity, so the headroom for a
    new movement is available minus reserved.
    """
    batch = carbon.batch_row(store, batch_code)
    if batch["status"] not in carbon.MOVABLE_BATCH_STATUSES:
        raise ConflictError(
            f"credit batch {batch_code} is {batch['status']}; credits cannot move",
            code="batch_not_movable",
        )
    totals = carbon.batch_totals(store, int(batch["id"]))
    headroom = (
        int(batch["quantity_tco2e"])
        - totals["transferred"]
        - totals["retired"]
        - totals["reserved"]
    )
    if quantity > headroom:
        raise ConflictError(
            f"credit batch {batch_code} has {headroom} tCO2e unreserved;"
            f" cannot move {quantity}",
            code="insufficient_credits",
        )
    return batch


def _movement_day(text: str, field: str, batch: Row) -> str:
    day = parse_day(text, field)
    if day.isoformat() < str(batch["issued_on"]):
        raise ValidationError(
            f"{field} {day} precedes batch issuance {batch['issued_on']}",
            code="movement_before_issuance",
        )
    return day.isoformat()


def request_transfer(
    store: Store,
    actor: str,
    *,
    code: str,
    batch_code: str,
    quantity_tco2e: int,
    counterparty: str,
    transfer_on: str,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    require_positive(quantity_tco2e, "quantity_tco2e")
    counterparty = validate.require_name(counterparty, "counterparty")
    note = validate.optional_text(note, "note")
    with store.transaction():
        batch = _movable_batch(store, batch_code, quantity_tco2e)
        day = _movement_day(transfer_on, "transfer_on", batch)
        return entity.create_row(
            store,
            actor,
            table="credit_transfers",
            label="credit transfer",
            values={
                "code": code,
                "batch_id": batch["id"],
                "quantity_tco2e": quantity_tco2e,
                "counterparty": counterparty,
                "transfer_on": day,
                "status": "pending",
                "requested_by": actor,
                "note": note,
            },
            audit_action="transfer.request",
            entity="credit_transfer",
            detail=f"{quantity_tco2e} tCO2e from {batch_code} to {counterparty}",
            lookup=transfer_row,
            spec=_TRANSFER_SPEC,
        )


def _decide_transfer(
    store: Store, actor: str, code: str, *, approve: bool, on: str | None
) -> Payload:
    day = parse_day(on, "decided_on").isoformat() if on else now_utc().date().isoformat()
    with store.transaction():
        row = transfer_row(store, code)
        entity.require_second_person(
            row["requested_by"],
            actor,
            f"credit transfer {code} was requested by {actor};" " a second person must decide it",
        )
        if approve:
            # Reserving here is what makes completion safe: approved
            # quantities are subtracted from every later headroom.
            batch = carbon.batch_row(store, str(row["batch_code"]))
            totals = carbon.batch_totals(store, int(batch["id"]))
            headroom = (
                int(batch["quantity_tco2e"])
                - totals["transferred"]
                - totals["retired"]
                - totals["reserved"]
            )
            if int(row["quantity_tco2e"]) > headroom:
                raise ConflictError(
                    f"credit batch {row['batch_code']} has {headroom} tCO2e"
                    f" unreserved; cannot approve {row['quantity_tco2e']}",
                    code="insufficient_credits",
                )
        entity.set_status(
            store,
            actor,
            table="credit_transfers",
            label="credit transfer",
            current_row=row,
            allowed_from=("pending",) if approve else ("pending", "approved"),
            target="approved" if approve else "rejected",
            entity="credit_transfer",
            audit_action="transfer.approve" if approve else "transfer.reject",
            extra={"approved_by": actor, "decided_on": day},
        )
        return get_transfer(store, code)


def approve_transfer(store: Store, actor: str, code: str, *, on: str | None = None) -> Payload:
    return _decide_transfer(store, actor, code, approve=True, on=on)


def reject_transfer(store: Store, actor: str, code: str, *, on: str | None = None) -> Payload:
    return _decide_transfer(store, actor, code, approve=False, on=on)


def complete_transfer(store: Store, actor: str, code: str, *, on: str | None = None) -> Payload:
    day = parse_day(on, "completed_on").isoformat() if on else now_utc().date().isoformat()
    with store.transaction():
        row = transfer_row(store, code)
        batch = carbon.batch_row(store, str(row["batch_code"]))
        if day < str(row["transfer_on"]):
            raise ValidationError(
                f"completed_on {day} precedes transfer date {row['transfer_on']}",
                code="completed_before_transfer",
            )
        totals = carbon.batch_totals(store, int(batch["id"]))
        # This transfer's own reservation is released by completing,
        # so headroom excludes it; anything else reserved still binds.
        headroom = (
            int(batch["quantity_tco2e"])
            - totals["transferred"]
            - totals["retired"]
            - (totals["reserved"] - int(row["quantity_tco2e"]))
        )
        if row["status"] == "approved" and int(row["quantity_tco2e"]) > headroom:
            raise ConflictError(
                f"credit batch {row['batch_code']} has {headroom} tCO2e"
                f" available; cannot complete {row['quantity_tco2e']}",
                code="insufficient_credits",
            )
        entity.set_status(
            store,
            actor,
            table="credit_transfers",
            label="credit transfer",
            current_row=row,
            allowed_from=("approved",),
            target="completed",
            entity="credit_transfer",
            audit_action="transfer.complete",
            extra={"completed_on": day},
        )
        carbon.refresh_batch_status(store, actor, batch)
        return get_transfer(store, code)


def record_retirement(
    store: Store,
    actor: str,
    *,
    code: str,
    batch_code: str,
    quantity_tco2e: int,
    beneficiary: str,
    purpose: str,
    retired_on: str,
    certificate_ref: str = "",
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    require_positive(quantity_tco2e, "quantity_tco2e")
    beneficiary = validate.require_name(beneficiary, "beneficiary")
    purpose = validate.require_choice(purpose, PURPOSES, "purpose")
    certificate_ref = validate.optional_text(certificate_ref, "certificate_ref", max_len=160)
    note = validate.optional_text(note, "note")
    with store.transaction():
        batch = _movable_batch(store, batch_code, quantity_tco2e)
        day = _movement_day(retired_on, "retired_on", batch)
        created = entity.create_row(
            store,
            actor,
            table="credit_retirements",
            label="credit retirement",
            values={
                "code": code,
                "batch_id": batch["id"],
                "quantity_tco2e": quantity_tco2e,
                "beneficiary": beneficiary,
                "purpose": purpose,
                "retired_on": day,
                "certificate_ref": certificate_ref,
                "status": "recorded",
                "recorded_by": actor,
                "note": note,
            },
            audit_action="retire.record",
            entity="credit_retirement",
            detail=f"{quantity_tco2e} tCO2e from {batch_code} for {beneficiary} ({purpose})",
            lookup=retirement_row,
            spec=_RETIREMENT_SPEC,
        )
        carbon.refresh_batch_status(store, actor, batch)
        return created


def cancel_retirement(store: Store, actor: str, code: str, *, on: str | None = None) -> Payload:
    """Cancel a recorded retirement; credits return to the batch."""
    day = parse_day(on, "cancelled_on").isoformat() if on else now_utc().date().isoformat()
    with store.transaction():
        row = retirement_row(store, code)
        entity.require_second_person(
            row["recorded_by"],
            actor,
            f"credit retirement {code} was recorded by {actor};" " a second person must cancel it",
        )
        if day < str(row["retired_on"]):
            raise ValidationError(
                f"cancelled_on {day} precedes retirement date {row['retired_on']}",
                code="cancelled_before_retirement",
            )
        batch = carbon.batch_row(store, str(row["batch_code"]))
        entity.set_status(
            store,
            actor,
            table="credit_retirements",
            label="credit retirement",
            current_row=row,
            allowed_from=("recorded",),
            target="cancelled",
            entity="credit_retirement",
            audit_action="retire.cancel",
            extra={"cancelled_by": actor, "cancelled_on": day},
        )
        carbon.refresh_batch_status(store, actor, batch)
        return get_retirement(store, code)
