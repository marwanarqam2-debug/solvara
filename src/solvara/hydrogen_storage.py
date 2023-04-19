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

from __future__ import annotations

from solvara import entity, validate
from solvara.errors import ConflictError, ValidationError
from solvara.render import Payload
from solvara.sites import require_open_site
from solvara.store import Row, Store
from solvara.timeutil import now_utc, parse_day
from solvara.units import format_milliunits, ratio_bp, require_positive

STORAGE_TYPES = ("compressed", "liquid", "metal_hydride")
STORAGE_STATUSES = ("in_service", "inspection", "out_of_service")
DIRECTIONS = ("in", "out")
MOVEMENT_STATUSES = ("recorded", "cancelled")

STORAGE_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "in_service": ("inspection", "out_of_service"),
    "inspection": ("in_service", "out_of_service"),
    "out_of_service": ("inspection",),
}

_STORAGE_SELECT = (
    "SELECT hydrogen_storage.*, sites.code AS site_code FROM hydrogen_storage"
    " JOIN sites ON sites.id = hydrogen_storage.site_id"
)
_STORAGE_SPEC: entity.Spec = (
    "code",
    ("site", "site_code"),
    "storage_type",
    "capacity_kg_milli",
    entity.milli_field("capacity_kg", "capacity_kg_milli"),
    "inventory_kg_milli",
    entity.milli_field("inventory_kg", "inventory_kg_milli"),
    "pressure_bar_milli",
    entity.milli_field("pressure_bar", "pressure_bar_milli"),
    "status",
    "created_by",
    *entity.SPEC_TAIL,
)
storage_row = entity.row_lookup(_STORAGE_SELECT, "hydrogen_storage", "hydrogen storage")

_MOVEMENT_SELECT = (
    "SELECT storage_movements.*, hydrogen_storage.code AS storage_code,"
    " sites.code AS site_code FROM storage_movements"
    " JOIN hydrogen_storage ON hydrogen_storage.id = storage_movements.storage_id"
    " JOIN sites ON sites.id = hydrogen_storage.site_id"
)
_MOVEMENT_SPEC: entity.Spec = (
    "code",
    ("storage", "storage_code"),
    ("site", "site_code"),
    "direction",
    "quantity_kg_milli",
    entity.milli_field("quantity_kg", "quantity_kg_milli"),
    "reference",
    "movement_on",
    "status",
    "recorded_by",
    "cancelled_by",
    "cancelled_on",
    *entity.SPEC_TAIL,
)
movement_row = entity.row_lookup(_MOVEMENT_SELECT, "storage_movements", "storage movement")
get_movement = entity.presenter(movement_row, _MOVEMENT_SPEC)


def present_storage(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _STORAGE_SPEC)
    capacity = int(row["capacity_kg_milli"])
    inventory = int(row["inventory_kg_milli"])
    headroom = capacity - inventory
    presented["headroom_kg_milli"] = headroom
    presented["headroom_kg"] = format_milliunits(headroom)
    presented["fill_bp"] = ratio_bp(inventory, capacity)
    totals = store.fetch_one(
        "SELECT"
        " COALESCE(SUM(CASE WHEN direction = 'in' AND status = 'recorded'"
        "   THEN quantity_kg_milli ELSE 0 END), 0) AS moved_in,"
        " COALESCE(SUM(CASE WHEN direction = 'out' AND status = 'recorded'"
        "   THEN quantity_kg_milli ELSE 0 END), 0) AS moved_out,"
        " COUNT(*) AS movements,"
        " MAX(CASE WHEN direction = 'in' AND status = 'recorded'"
        "   THEN movement_on END) AS last_in_on,"
        " MAX(CASE WHEN status = 'recorded' THEN movement_on END)"
        "   AS last_movement_on"
        " FROM storage_movements WHERE storage_id = ?",
        (row["id"],),
    )
    totals = entity.require_written(totals)
    presented["moved_in_kg_milli"] = int(totals["moved_in"])
    presented["moved_out_kg_milli"] = int(totals["moved_out"])
    presented["movement_count"] = int(totals["movements"])
    presented["last_in_on"] = totals["last_in_on"]
    presented["last_movement_on"] = totals["last_movement_on"]
    latest = store.fetch_one(
        "SELECT code, test_on, purity_bp, result FROM quality_tests"
        " WHERE storage_id = ? ORDER BY test_on DESC, code DESC LIMIT 1",
        (row["id"],),
    )
    presented["latest_quality_test"] = latest["code"] if latest else None
    presented["latest_quality_on"] = latest["test_on"] if latest else None
    presented["latest_purity_bp"] = int(latest["purity_bp"]) if latest else None
    presented["latest_quality_result"] = latest["result"] if latest else None
    return presented


def get_storage(store: Store, code: str) -> Payload:
    return present_storage(store, storage_row(store, code))


list_storage = entity.presenting_lister(
    "list_storage",
    _STORAGE_SELECT,
    _STORAGE_SPEC,
    "hydrogen_storage.code",
    (
        ("site_code", "sites.code", validate.optional_code),
        (
            "status",
            "hydrogen_storage.status",
            validate.choice_filter(STORAGE_STATUSES, "status"),
        ),
        (
            "storage_type",
            "hydrogen_storage.storage_type",
            validate.choice_filter(STORAGE_TYPES, "storage_type"),
        ),
    ),
    get_storage,
)


list_movements = entity.lister(
    "list_movements",
    _MOVEMENT_SELECT,
    _MOVEMENT_SPEC,
    "storage_movements.movement_on, storage_movements.code",
    (
        ("storage_code", "hydrogen_storage.code", validate.optional_code),
        ("site_code", "sites.code", validate.optional_code),
        (
            "direction",
            "storage_movements.direction",
            validate.choice_filter(DIRECTIONS, "direction"),
        ),
        (
            "status",
            "storage_movements.status",
            validate.choice_filter(MOVEMENT_STATUSES, "status"),
        ),
    ),
)


def adjust_inventory(store: Store, storage: Row, delta_kg_milli: int, verb: str) -> int:
    """Move one vessel's inventory by ``delta`` under bounds guards.

    The single inventory write shared by movements, movement
    cancellations and offtake deliveries; runs inside the caller's
    transaction and returns the new inventory.
    """
    inventory = int(storage["inventory_kg_milli"])
    capacity = int(storage["capacity_kg_milli"])
    updated = inventory + delta_kg_milli
    if updated < 0:
        raise ConflictError(
            f"hydrogen storage {storage['code']} holds"
            f" {format_milliunits(inventory)} kg; cannot {verb}"
            f" {format_milliunits(-delta_kg_milli)} kg",
            code="insufficient_inventory",
        )
    if updated > capacity:
        raise ConflictError(
            f"hydrogen storage {storage['code']} has"
            f" {format_milliunits(capacity - inventory)} kg headroom;"
            f" cannot {verb} {format_milliunits(delta_kg_milli)} kg",
            code="storage_capacity_exceeded",
        )
    entity.update_row(store, "hydrogen_storage", storage["id"], {"inventory_kg_milli": updated})
    return updated


def require_in_service(storage: Row, action: str) -> None:
    if storage["status"] != "in_service":
        raise ConflictError(
            f"hydrogen storage {storage['code']} is {storage['status']};" f" it cannot {action}",
            code="storage_not_in_service",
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
        site = require_open_site(store, site_code)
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


def set_storage_status(store: Store, actor: str, code: str, status: str) -> Payload:
    target = validate.require_choice(status, STORAGE_STATUSES, "status")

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

    return entity.lifecycle_status(
        store,
        actor,
        table="hydrogen_storage",
        label="hydrogen storage",
        lookup=storage_row,
        code=code,
        target=target,
        transitions=STORAGE_TRANSITIONS,
        audit_action="h2storage.status",
        entity="hydrogen_storage",
        present_row=lambda s, c, _row: get_storage(s, c),
        guard=guard,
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
    day = parse_day(on, "cancelled_on").isoformat() if on else now_utc().date().isoformat()
    with store.transaction():
        row = movement_row(store, code)
        entity.require_second_person(
            row["recorded_by"],
            actor,
            f"storage movement {code} was recorded by {actor};" " a second person must cancel it",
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
        entity.set_status(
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
