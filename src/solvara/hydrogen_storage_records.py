"""Hydrogen storage vessels and inventory movements.

Split from ``hydrogen_storage`` at the head seam: register constants, spec and read helpers
live here; mutations stay in ``hydrogen_storage``, which
import surface.
"""

from solvara import entity, validate
from solvara.entity_lifecycle import update_row
from solvara.errors import ConflictError
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.units import format_milliunits, ratio_bp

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
    "recorded_by",
    "cancelled_by",
    "cancelled_on",
    "status",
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
    update_row(store, "hydrogen_storage", storage["id"], {"inventory_kg_milli": updated})
    return updated


def require_in_service(storage: Row, action: str) -> None:
    if storage["status"] != "in_service":
        raise ConflictError(
            f"hydrogen storage {storage['code']} is {storage['status']};" f" it cannot {action}",
            code="storage_not_in_service",
        )
