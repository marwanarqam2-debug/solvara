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

from __future__ import annotations  # noqa: I001

from solvara import carbon, entity, validate
from solvara.entity_lifecycle import (
    second_person,
    set_status,
)
from solvara.errors import ConflictError, ValidationError
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today
from solvara.units import require_positive

from solvara.carbon_ops_records import (
    TRANSFER_STATUSES as TRANSFER_STATUSES,
    RETIREMENT_STATUSES as RETIREMENT_STATUSES,
    PURPOSES as PURPOSES,
    _MOVEMENT_JOINS as _MOVEMENT_JOINS,
    _MOVEMENT_TABLES as _MOVEMENT_TABLES,
    _movement_select as _movement_select,
    _SPEC_HEAD as _SPEC_HEAD,
    _TRANSFER_SPEC as _TRANSFER_SPEC,
    transfer_row as transfer_row,
    get_transfer as get_transfer,
    _RETIREMENT_SPEC as _RETIREMENT_SPEC,
    retirement_row as retirement_row,
    get_retirement as get_retirement,
    _MOVEMENT_FILTERS as _MOVEMENT_FILTERS,
    list_transfers as list_transfers,
    list_retirements as list_retirements,
    _headroom as _headroom,
    _require_headroom as _require_headroom,
    _movable_batch as _movable_batch,
    _movement_day as _movement_day,
)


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


def _set_transfer_status(
    store: Store,
    actor: str,
    row: Row,
    *,
    allowed_from: tuple[str, ...],
    target: str,
    audit_action: str,
    extra: dict[str, object],
) -> None:
    set_status(
        store,
        actor,
        table="credit_transfers",
        label="credit transfer",
        current_row=row,
        allowed_from=allowed_from,
        target=target,
        entity="credit_transfer",
        audit_action=audit_action,
        extra=extra,
    )


def _decide_transfer(
    store: Store, actor: str, code: str, *, approve: bool, on: str | None
) -> Payload:
    day = day_or_today(on, "decided_on")
    with store.transaction():
        row = transfer_row(store, code)
        second_person(row, "requested_by", actor, "credit transfer", code, "requested", "decide it")
        if approve:
            # Reserving here is what makes completion safe: approved
            # quantities are subtracted from every later headroom.
            batch = carbon.batch_row(store, str(row["batch_code"]))
            _require_headroom(store, batch, int(row["quantity_tco2e"]), "approve")
        _set_transfer_status(
            store,
            actor,
            row,
            allowed_from=("pending",) if approve else ("pending", "approved"),
            target="approved" if approve else "rejected",
            audit_action="transfer.approve" if approve else "transfer.reject",
            extra={"approved_by": actor, "decided_on": day},
        )
        return get_transfer(store, code)


def approve_transfer(store: Store, actor: str, code: str, *, on: str | None = None) -> Payload:
    return _decide_transfer(store, actor, code, approve=True, on=on)


def reject_transfer(store: Store, actor: str, code: str, *, on: str | None = None) -> Payload:
    return _decide_transfer(store, actor, code, approve=False, on=on)


def complete_transfer(store: Store, actor: str, code: str, *, on: str | None = None) -> Payload:
    day = day_or_today(on, "completed_on")
    with store.transaction():
        row = transfer_row(store, code)
        batch = carbon.batch_row(store, str(row["batch_code"]))
        if day < str(row["transfer_on"]):
            raise ValidationError(
                f"completed_on {day} precedes transfer date {row['transfer_on']}",
                code="completed_before_transfer",
            )
        # This transfer's own reservation is released by completing,
        # so headroom excludes it; anything else reserved still binds.
        headroom = _headroom(store, batch, release_reserved=int(row["quantity_tco2e"]))
        if row["status"] == "approved" and int(row["quantity_tco2e"]) > headroom:
            raise ConflictError(
                f"credit batch {row['batch_code']} has {headroom} tCO2e"
                f" available; cannot complete {row['quantity_tco2e']}",
                code="insufficient_credits",
            )
        _set_transfer_status(
            store,
            actor,
            row,
            allowed_from=("approved",),
            target="completed",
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
    beneficiary: str,
    batch_code: str,
    quantity_tco2e: int,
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
    day = day_or_today(on, "cancelled_on")
    with store.transaction():
        row = retirement_row(store, code)
        second_person(row, "recorded_by", actor, "credit retirement", code, "recorded", "cancel it")
        if day < str(row["retired_on"]):
            raise ValidationError(
                f"cancelled_on {day} precedes retirement date {row['retired_on']}",
                code="cancelled_before_retirement",
            )
        batch = carbon.batch_row(store, str(row["batch_code"]))
        set_status(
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
