"""Chain-of-custody transfers between site, carrier and recycler.

A transfer is prepared against the batch's assigned contract with a
dispatched mass no greater than the batch input, dispatched (the
batch goes in_transit in the same transaction), then received by a
second person who records the received mass. A received mass that
differs from dispatched by more than the tolerance is refused
unless the receiver explicitly accepts the discrepancy, which is
recorded on the transfer; the batch then sits at_recycler. A
rejected receipt quarantines the batch instead of silently returning
it to stock. Only one transfer per batch may be open at a time, so
custody is a chain, never a fork.
"""

from __future__ import annotations

from solvara import entity, errors, recycling, validate
from solvara.recycling import batch_input_grams
from solvara.recycling_batches import batch_row, get_batch
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import now_utc, parse_day
from solvara.units import format_kg, ratio_bp, require_positive

CUSTODY_STATUSES = ("prepared", "dispatched", "received", "rejected", "cancelled")
CUSTODY_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "prepared": ("dispatched", "cancelled"),
    "dispatched": ("received", "rejected"),
    "received": (),
    "rejected": (),
    "cancelled": (),
}
# Weighbridge tolerance between dispatch and receipt, in bp of the
# dispatched mass. Beyond it, receipt needs explicit acceptance.
DISCREPANCY_TOLERANCE_BP = 200

_CUSTODY_SELECT = (
    "SELECT custody_transfers.*, eol_batches.code AS batch_code,"
    " sites.code AS site_code,"
    " recycling_contracts.code AS contract_code,"
    " recycling_contracts.recycler AS recycler"
    " FROM custody_transfers"
    " JOIN eol_batches ON eol_batches.id = custody_transfers.batch_id"
    " JOIN sites ON sites.id = eol_batches.site_id"
    " JOIN recycling_contracts"
    "   ON recycling_contracts.id = custody_transfers.contract_id"
)
_CUSTODY_SPEC: entity.Spec = (
    "code",
    ("batch", "batch_code"),
    ("site", "site_code"),
    ("contract", "contract_code"),
    "recycler",
    "from_party",
    "to_party",
    "dispatched_on",
    "received_on",
    "dispatched_mass_grams",
    entity.kg_field("dispatched_mass_kg", "dispatched_mass_grams"),
    "received_mass_grams",
    entity.kg_field("received_mass_kg", "received_mass_grams", optional=True),
    "vehicle_ref",
    "seal_ref",
    entity.bool_field("discrepancy_accepted"),
    "status",
    "created_by",
    "confirmed_by",
    *entity.SPEC_TAIL,
)
custody_row = entity.row_lookup(_CUSTODY_SELECT, "custody_transfers", "custody transfer")


def present_custody(_store: Store, row: Row) -> Payload:
    presented = entity.present(row, _CUSTODY_SPEC)
    received = row["received_mass_grams"]
    dispatched = int(row["dispatched_mass_grams"])
    presented["discrepancy_grams"] = int(received) - dispatched if received is not None else None
    presented["discrepancy_bp"] = (
        ratio_bp(int(received) - dispatched, dispatched) if received is not None else None
    )
    presented["within_tolerance"] = (
        abs(int(presented["discrepancy_bp"])) <= DISCREPANCY_TOLERANCE_BP
        if presented["discrepancy_bp"] is not None
        else None
    )
    presented["transit_days"] = (
        (parse_day(str(row["received_on"])) - parse_day(str(row["dispatched_on"]))).days
        if row["received_on"] and row["dispatched_on"]
        else None
    )
    return presented


get_custody = entity.derived_presenter(custody_row, present_custody)

list_custody = entity.presenting_lister(
    "list_custody",
    _CUSTODY_SELECT,
    _CUSTODY_SPEC,
    "custody_transfers.code",
    (
        ("batch_code", "eol_batches.code", validate.optional_code),
        ("site_code", "sites.code", validate.optional_code),
        ("contract_code", "recycling_contracts.code", validate.optional_code),
        (
            "status",
            "custody_transfers.status",
            validate.choice_filter(CUSTODY_STATUSES, "status"),
        ),
    ),
    get_custody,
)


def add_custody(
    store: Store,
    actor: str,
    *,
    code: str,
    batch_code: str,
    from_party: str,
    to_party: str,
    dispatched_mass_grams: int,
    contract_code: str | None = None,
    vehicle_ref: str = "",
    seal_ref: str = "",
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    from_party = validate.require_name(from_party, "from_party", max_len=120)
    to_party = validate.require_name(to_party, "to_party", max_len=120)
    if from_party == to_party:
        raise errors.ValidationError(
            "custody must move between different parties",
            code="custody_same_party",
        )
    require_positive(dispatched_mass_grams, "dispatched_mass_kg")
    vehicle_ref = validate.optional_text(vehicle_ref, "vehicle_ref", max_len=80)
    seal_ref = validate.optional_text(seal_ref, "seal_ref", max_len=80)
    note = validate.optional_text(note, "note")
    with store.transaction():
        batch = batch_row(store, batch_code)
        if batch["status"] not in ("collected", "stored", "quarantined"):
            raise errors.ConflictError(
                f"eol batch {batch_code} is {batch['status']}; custody"
                " starts from collected, stored or quarantined",
                code="batch_not_dispatchable",
            )
        if batch["contract_id"] is None:
            raise errors.ConflictError(
                f"eol batch {batch_code} has no recycler contract assigned",
                code="contract_required",
            )
        assigned = str(batch["contract_code"])
        if contract_code is not None and contract_code != assigned:
            raise errors.ConflictError(
                f"eol batch {batch_code} is assigned to contract {assigned},"
                f" not {contract_code}",
                code="contract_mismatch",
            )
        if dispatched_mass_grams > batch_input_grams(batch):
            raise errors.ValidationError(
                f"dispatched mass {format_kg(dispatched_mass_grams)} kg"
                f" exceeds batch {batch_code} input"
                f" {format_kg(batch_input_grams(batch))} kg",
                code="dispatched_exceeds_input",
            )
        open_transfer = store.fetch_one(
            "SELECT code FROM custody_transfers WHERE batch_id = ?"
            " AND status IN ('prepared','dispatched') ORDER BY code LIMIT 1",
            (batch["id"],),
        )
        if open_transfer is not None:
            raise errors.ConflictError(
                f"eol batch {batch_code} already has open custody"
                f" transfer {open_transfer['code']}",
                code="custody_already_open",
            )
        return entity.create_row(
            store,
            actor,
            table="custody_transfers",
            label="custody transfer",
            values={
                "code": code,
                "batch_id": batch["id"],
                "contract_id": batch["contract_id"],
                "from_party": from_party,
                "to_party": to_party,
                "dispatched_mass_grams": dispatched_mass_grams,
                "vehicle_ref": vehicle_ref,
                "seal_ref": seal_ref,
                "status": "prepared",
                "created_by": actor,
                "note": note,
            },
            audit_action="custody.add",
            entity="custody_transfer",
            detail=(
                f"{format_kg(dispatched_mass_grams)} kg of {batch_code}"
                f" {from_party} -> {to_party}"
            ),
            present_row=lambda s, c: get_custody(s, c),
        )


def _move_batch(store: Store, actor: str, batch: Row, target: str, detail: str) -> None:
    entity.update_row(store, "eol_batches", batch["id"], {"status": target})
    store.audit(actor, "eolbatch.status", "eol_batch", str(batch["code"]), detail)


def set_custody_status(
    store: Store,
    actor: str,
    code: str,
    status: str,
    *,
    on: str | None = None,
    received_mass_grams: int | None = None,
    accept_discrepancy: bool = False,
) -> Payload:
    """prepared -> dispatched -> received/rejected, or cancelled.

    Dispatch and receipt move the batch in the same transaction.
    Receipt is second-person, needs the received mass, and refuses
    an out-of-tolerance discrepancy unless explicitly accepted.
    """
    target = validate.require_choice(status, CUSTODY_STATUSES, "status")
    day = parse_day(on, "on").isoformat() if on else now_utc().date().isoformat()
    if received_mass_grams is not None:
        require_positive(received_mass_grams, "received_mass_kg")
    with store.transaction():
        row = custody_row(store, code)
        entity.check_transition(
            "custody transfer", code, str(row["status"]), target, CUSTODY_TRANSITIONS
        )
        batch = batch_row(store, str(row["batch_code"]))
        extra: dict[str, object] = {}
        if target == "dispatched":
            if batch["status"] not in ("collected", "stored", "quarantined"):
                raise errors.ConflictError(
                    f"eol batch {batch['code']} is {batch['status']};"
                    " it cannot be dispatched now",
                    code="batch_not_dispatchable",
                )
            if day < str(batch["retired_on"]):
                raise errors.ValidationError(
                    f"dispatch on {day} precedes retirement {batch['retired_on']}",
                    code="dispatched_before_retirement",
                )
            recycling.require_active_contract(store, str(row["contract_code"]), day)
            extra = {"dispatched_on": day}
        elif target in ("received", "rejected"):
            entity.require_second_person(
                row["created_by"],
                actor,
                f"custody transfer {code} was prepared by {actor};"
                f" a second person must mark it {target}",
            )
            if day < str(row["dispatched_on"]):
                raise errors.ValidationError(
                    f"{target} on {day} precedes dispatch {row['dispatched_on']}",
                    code="received_before_dispatch",
                )
            if target == "received":
                if received_mass_grams is None:
                    raise errors.ValidationError(
                        "receiving custody needs the received mass",
                        code="received_mass_required",
                    )
                dispatched = int(row["dispatched_mass_grams"])
                discrepancy_bp = ratio_bp(received_mass_grams - dispatched, dispatched) or 0
                if abs(discrepancy_bp) > DISCREPANCY_TOLERANCE_BP and not accept_discrepancy:
                    raise errors.ConflictError(
                        f"received {format_kg(received_mass_grams)} kg against"
                        f" dispatched {format_kg(dispatched)} kg"
                        f" ({discrepancy_bp} bp) exceeds the"
                        f" {DISCREPANCY_TOLERANCE_BP} bp tolerance; accept"
                        " the discrepancy explicitly or reject the load",
                        code="mass_discrepancy",
                    )
                extra = {
                    "received_on": day,
                    "received_mass_grams": received_mass_grams,
                    "confirmed_by": actor,
                    "discrepancy_accepted": int(
                        accept_discrepancy and abs(discrepancy_bp) > DISCREPANCY_TOLERANCE_BP
                    ),
                }
        entity.apply_status_change(
            store,
            actor,
            table="custody_transfers",
            label="custody transfer",
            row=row,
            target=target,
            transitions=CUSTODY_TRANSITIONS,
            audit_action="custody.status",
            entity="custody_transfer",
            extra=extra,
        )
        if target == "dispatched":
            _move_batch(store, actor, batch, "in_transit", f"dispatched via {code}")
        elif target == "received":
            _move_batch(store, actor, batch, "at_recycler", f"received via {code}")
        elif target == "rejected":
            _move_batch(store, actor, batch, "quarantined", f"receipt rejected via {code}")
        result = get_custody(store, code)
        result["batch_status"] = get_batch(store, str(row["batch_code"]))["status"]
        return result
