"""Hydrogen storage vessels and inventory movements.

A storage vessel (compressed gas, liquid or metal-hydride) sits at a
site with a capacity, a design pressure and a live inventory that
movements and offtake deliveries adjust atomically in the same
transaction as the ledger row, so inventory can never drift from
the movement history or leave the [0, capacity] band. Vessels move
in_service -> inspection -> in_service, or out_of_service once
drained; only in-service vessels accept movements or deliveries.

Cancelling a movement (second person) reverses its inventory effect
under the same bounds guards, so a cancellation that would overfill
or overdraw the vessel is refused rather than forced.
"""

from __future__ import annotations  # noqa: I001

from collections.abc import Callable

from solvara import entity, sites, validate
from solvara.entity_lifecycle import set_status
from solvara.errors import ConflictError, ValidationError
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day
from solvara.units import format_milliunits, require_positive

from solvara.hydrogen_storage_records import (
    STORAGE_TYPES as STORAGE_TYPES,
    STORAGE_STATUSES as STORAGE_STATUSES,
    DIRECTIONS as DIRECTIONS,
    MOVEMENT_STATUSES as MOVEMENT_STATUSES,
    STORAGE_TRANSITIONS as STORAGE_TRANSITIONS,
    _STORAGE_SELECT as _STORAGE_SELECT,
    _STORAGE_SPEC as _STORAGE_SPEC,
    storage_row as storage_row,
    _MOVEMENT_SELECT as _MOVEMENT_SELECT,
    _MOVEMENT_SPEC as _MOVEMENT_SPEC,
    movement_row as movement_row,
    get_movement as get_movement,
    present_storage as present_storage,
    get_storage as get_storage,
    list_storage as list_storage,
    list_movements as list_movements,
    adjust_inventory as adjust_inventory,
    require_in_service as require_in_service,
)


def add_storage(
    store: Store,
    actor: str,
    *,
    code: str,
    site_code: str,
    storage_type: str,
    capacity_kg_milli: int,
    pressure_bar_milli: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    storage_type = validate.require_choice(storage_type, STORAGE_TYPES, "storage_type")
    require_positive(capacity_kg_milli, "capacity_kg")
    require_positive(pressure_bar_milli, "pressure_bar")
    note = validate.optional_text(note, "note")
    with store.transaction():
        site = sites.require_open_site(store, site_code)
        return entity.create_row(
            store,
            actor,
            table="hydrogen_storage",
            label="hydrogen storage",
            values={
                "code": code,
                "site_id": site["id"],
                "storage_type": storage_type,
                "capacity_kg_milli": capacity_kg_milli,
                "inventory_kg_milli": 0,
                "pressure_bar_milli": pressure_bar_milli,
                "status": "in_service",
                "created_by": actor,
                "note": note,
            },
            audit_action="h2storage.add",
            entity="hydrogen_storage",
            detail=(f"{storage_type} {format_milliunits(capacity_kg_milli)} kg" f" at {site_code}"),
            present_row=lambda s, c: get_storage(s, c),
        )


def _set_storage_status_guard(store: Store, code: str, target: str) -> Callable[[Row], None]:
    def guard(row: Row) -> None:
        if target == "out_of_service" and int(row["inventory_kg_milli"]) > 0:
            raise ConflictError(
                f"hydrogen storage {code} still holds"
                f" {format_milliunits(int(row['inventory_kg_milli']))} kg;"
                " drain it before taking it out of service",
                code="storage_not_empty",
            )
        if target == "out_of_service":
            scheduled = store.fetch_one(
                "SELECT code FROM offtake_deliveries WHERE storage_id = ?"
                " AND status = 'scheduled' ORDER BY code LIMIT 1",
                (row["id"],),
            )
            if scheduled is not None:
                raise ConflictError(
                    f"hydrogen storage {code} has scheduled delivery"
                    f" {scheduled['code']}; cancel it first",
                    code="scheduled_delivery_open",
                )

    return guard


set_storage_status = entity.status_setter(
    STORAGE_STATUSES,
    table="hydrogen_storage",
    label="hydrogen storage",
    lookup=storage_row,
    transitions=STORAGE_TRANSITIONS,
    audit_action="h2storage.status",
    entity="hydrogen_storage",
    get_one=get_storage,
    guard_factory=_set_storage_status_guard,
)


def add_movement(
    store: Store,
    actor: str,
    *,
    code: str,
    storage_code: str,
    direction: str,
    quantity_kg_milli: int,
    movement_on: str,
    reference: str = "",
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    direction = validate.require_choice(direction, DIRECTIONS, "direction")
    require_positive(quantity_kg_milli, "quantity_kg")
    day = parse_day(movement_on, "movement_on")
    reference = validate.optional_text(reference, "reference", max_len=160)
    note = validate.optional_text(note, "note")
    with store.transaction():
        storage = storage_row(store, storage_code)
        require_in_service(storage, "record movements")
        delta = quantity_kg_milli if direction == "in" else -quantity_kg_milli
        adjust_inventory(store, storage, delta, "receive" if direction == "in" else "release")
        return entity.create_row(
            store,
            actor,
            table="storage_movements",
            label="storage movement",
            values={
                "code": code,
                "storage_id": storage["id"],
                "direction": direction,
                "quantity_kg_milli": quantity_kg_milli,
                "reference": reference,
                "movement_on": day.isoformat(),
                "status": "recorded",
                "recorded_by": actor,
                "note": note,
            },
            audit_action="h2storage.movement_add",
            entity="storage_movement",
            detail=(
                f"{direction} {format_milliunits(quantity_kg_milli)} kg"
                f" {storage_code} {reference}".rstrip()
            ),
            lookup=movement_row,
            spec=_MOVEMENT_SPEC,
        )


def cancel_movement(store: Store, actor: str, code: str, *, on: str | None = None) -> Payload:
    """Cancel a recorded movement (second person); inventory reverses."""
    day = day_or_today(on, "cancelled_on")
    with store.transaction():
        row = movement_row(store, code)
        entity.second_person(
            row, "recorded_by", actor, "storage movement", code, "recorded", "cancel it"
        )
        if day < str(row["movement_on"]):
            raise ValidationError(
                f"cancelled_on {day} precedes movement date {row['movement_on']}",
                code="cancelled_before_movement",
            )
        storage = storage_row(store, str(row["storage_code"]))
        # Reversal is allowed even while the vessel is in inspection:
        # it corrects the ledger, it is not a new physical movement.
        if row["status"] == "recorded":
            quantity = int(row["quantity_kg_milli"])
            delta = -quantity if row["direction"] == "in" else quantity
            adjust_inventory(store, storage, delta, "reverse")
        set_status(
            store,
            actor,
            table="storage_movements",
            label="storage movement",
            current_row=row,
            allowed_from=("recorded",),
            target="cancelled",
            entity="storage_movement",
            audit_action="h2storage.movement_cancel",
            extra={"cancelled_by": actor, "cancelled_on": day},
        )
        return get_movement(store, code)


def transfer_storage(
    store: Store,
    actor: str,
    *,
    code: str,
    from_code: str,
    to_code: str,
    quantity_kg_milli: int,
    movement_on: str,
    reference: str = "",
) -> Payload:
    """Move hydrogen between two vessels as a paired out/in movement.

    Both legs and both inventory updates land in one transaction, so
    a transfer that would overdraw the source or overfill the
    destination leaves both vessels untouched. Leg codes derive from
    the transfer code (``CODE-OUT`` / ``CODE-IN``) and cross-reference
    each other, keeping the movement ledger self-explaining.
    """
    code = validate.require_code(code)
    require_positive(quantity_kg_milli, "quantity_kg")
    day = parse_day(movement_on, "movement_on")
    reference = validate.optional_text(reference, "reference", max_len=160)
    if from_code == to_code:
        raise ValidationError("transfer source and destination must differ", code="same_storage")
    with store.transaction():
        source = storage_row(store, from_code)
        destination = storage_row(store, to_code)
        require_in_service(source, "transfer hydrogen out")
        require_in_service(destination, "receive transferred hydrogen")
        adjust_inventory(store, source, -quantity_kg_milli, "transfer out")
        adjust_inventory(store, destination, quantity_kg_milli, "receive")
        legs: dict[str, Payload] = {}
        for suffix, vessel, direction, other in (
            ("OUT", source, "out", to_code),
            ("IN", destination, "in", from_code),
        ):
            legs[direction] = entity.create_row(
                store,
                actor,
                table="storage_movements",
                label="storage movement",
                values={
                    "code": f"{code}-{suffix}",
                    "storage_id": vessel["id"],
                    "direction": direction,
                    "quantity_kg_milli": quantity_kg_milli,
                    "reference": reference or f"transfer {code} with {other}",
                    "movement_on": day.isoformat(),
                    "status": "recorded",
                    "recorded_by": actor,
                    "note": f"transfer {code}",
                },
                audit_action="h2storage.transfer",
                entity="storage_movement",
                detail=(
                    f"{direction} {format_milliunits(quantity_kg_milli)} kg"
                    f" {from_code}->{to_code}"
                ),
                lookup=movement_row,
                spec=_MOVEMENT_SPEC,
            )
        return {
            "code": code,
            "from_storage": from_code,
            "to_storage": to_code,
            "quantity_kg_milli": quantity_kg_milli,
            "quantity_kg": format_milliunits(quantity_kg_milli),
            "movement_on": day.isoformat(),
            "out_movement": legs["out"]["code"],
            "in_movement": legs["in"]["code"],
            "from_inventory_kg_milli": get_storage(store, from_code)["inventory_kg_milli"],
            "to_inventory_kg_milli": get_storage(store, to_code)["inventory_kg_milli"],
        }
