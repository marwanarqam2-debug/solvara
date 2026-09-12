"""Product storage tanks and their fill/draw movements.

Split from ``ef_storage`` at the head seam: register constants, spec and read helpers
live here; mutations stay in ``ef_storage``, which
import surface.
"""

from __future__ import annotations

from solvara import ef_plants, entity, errors, validate
from solvara.entity_lifecycle import PLANNED_ACTIVE_LIFECYCLE
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.units import ratio_bp, require_non_negative, require_positive

TANK_KINDS = ("refrigerated", "pressurised", "cryogenic", "ambient")
TANK_STATUSES = entity.PLANNED_STATUSES
TANK_TRANSITIONS = PLANNED_ACTIVE_LIFECYCLE
MOVE_KINDS = ("fill", "draw")
MOVE_STATUSES = entity.RECORDED_VERIFIED_STATUSES
MOVE_TRANSITIONS = entity.RECORDED_VERIFIED_LIFECYCLE
# Shipment states that promise tonnes against tank availability.
PROMISED_SHIPMENT_STATUSES = ("planned", "loading")

_TANK_SELECT = (
    "SELECT ef_tanks.*, ef_plants.code AS plant_code,"
    " ef_plants.product AS product, sites.code AS site_code FROM ef_tanks"
    " JOIN ef_plants ON ef_plants.id = ef_tanks.plant_id"
    " JOIN sites ON sites.id = ef_plants.site_id"
)
_TANK_SPEC: entity.Spec = (
    "code",
    ("plant", "plant_code"),
    ("site", "site_code"),
    "product",
    "name",
    "kind",
    "capacity_tonnes",
    "heel_tonnes",
    "inventory_tonnes",
    "status",
    "created_by",
    *entity.SPEC_TAIL,
)
tank_row = entity.row_lookup(_TANK_SELECT, "ef_tanks", "storage tank")

require_active_tank = entity.status_guard(
    tank_row,
    "storage tank",
    forbidden={"retired": ("tank_retired", "is retired")},
    required=("active", "tank_not_active", "; inventory moves need an active tank"),
)

_MOVE_SELECT = (
    "SELECT ef_tank_moves.*, ef_tanks.code AS tank_code,"
    " ef_plants.code AS plant_code FROM ef_tank_moves"
    " JOIN ef_tanks ON ef_tanks.id = ef_tank_moves.tank_id"
    " JOIN ef_plants ON ef_plants.id = ef_tanks.plant_id"
)
_MOVE_SPEC: entity.Spec = (
    "code",
    ("tank", "tank_code"),
    ("plant", "plant_code"),
    "kind",
    "quantity_tonnes",
    "occurred_on",
    "status",
    "verified_by",
    "verified_on",
    "created_by",
    *entity.SPEC_TAIL,
)
move_row = entity.row_lookup(_MOVE_SELECT, "ef_tank_moves", "tank movement")


def promised_tonnes(store: Store, tank_id: int) -> int:
    """Tonnes promised to planned or loading shipments from a tank."""
    row = entity.require_written(
        store.fetch_one(
            "SELECT COALESCE(SUM(quantity_tonnes), 0) AS tonnes"
            " FROM ef_shipments WHERE tank_id = ? AND status IN"
            " ('planned','loading')",
            (tank_id,),
        )
    )
    return int(row["tonnes"])


def available_tonnes(row: Row) -> int:
    """Inventory above the heel; negative while below the heel."""
    return int(row["inventory_tonnes"]) - int(row["heel_tonnes"])


def present_tank(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _TANK_SPEC)
    totals = entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COUNT(*) FROM ef_tank_moves WHERE tank_id = ?"
            "   AND status = 'recorded') AS recorded_moves,"
            " (SELECT COALESCE(SUM(quantity_tonnes), 0) FROM ef_tank_moves"
            "   WHERE tank_id = ? AND status = 'verified'"
            "   AND kind = 'fill') AS filled_tonnes,"
            " (SELECT COALESCE(SUM(quantity_tonnes), 0) FROM ef_tank_moves"
            "   WHERE tank_id = ? AND status = 'verified'"
            "   AND kind = 'draw') AS drawn_tonnes",
            (row["id"],) * 3,
        )
    )
    presented.update(entity.int_totals(totals, "recorded_moves", "filled_tonnes", "drawn_tonnes"))
    inventory = int(row["inventory_tonnes"])
    presented["fill_bp"] = ratio_bp(inventory, int(row["capacity_tonnes"]))
    presented["available_tonnes"] = available_tonnes(row)
    presented["below_heel"] = inventory < int(row["heel_tonnes"])
    presented["headroom_tonnes"] = int(row["capacity_tonnes"]) - inventory
    presented["promised_tonnes"] = promised_tonnes(store, int(row["id"]))
    presented["unpromised_tonnes"] = presented["available_tonnes"] - presented["promised_tonnes"]
    return presented


get_tank = entity.derived_presenter(tank_row, present_tank)
list_tanks = entity.presenting_lister(
    "list_tanks",
    _TANK_SELECT,
    _TANK_SPEC,
    "ef_plants.code, ef_tanks.code",
    (
        ("plant_code", "ef_plants.code", validate.optional_code),
        ("kind", "ef_tanks.kind", validate.choice_filter(TANK_KINDS, "kind")),
        ("status", "ef_tanks.status", validate.choice_filter(TANK_STATUSES, "status")),
    ),
    get_tank,
)


def add_tank(
    store: Store,
    actor: str,
    *,
    code: str,
    plant_code: str,
    name: str,
    kind: str,
    capacity_tonnes: int,
    heel_tonnes: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    name = validate.require_name(name)
    kind = validate.require_choice(kind, TANK_KINDS, "kind")
    require_positive(capacity_tonnes, "capacity_tonnes")
    require_non_negative(heel_tonnes, "heel_tonnes")
    if heel_tonnes >= capacity_tonnes:
        raise errors.ValidationError(
            f"heel {heel_tonnes} t must be below capacity {capacity_tonnes} t",
            code="heel_not_below_capacity",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        plant = ef_plants.plant_row(store, plant_code)
        if plant["status"] == "retired":
            raise errors.ConflictError(
                f"e-fuel plant {plant_code} is retired", code="plant_retired"
            )
        return entity.create_row(
            store,
            actor,
            table="ef_tanks",
            label="storage tank",
            values={
                "code": code,
                "plant_id": plant["id"],
                "name": name,
                "kind": kind,
                "capacity_tonnes": capacity_tonnes,
                "heel_tonnes": heel_tonnes,
                "inventory_tonnes": 0,
                "status": "planned",
                "created_by": actor,
                "note": note,
            },
            audit_action="eftank.add",
            entity="ef_tank",
            detail=f"{kind} tank {name} at {plant_code}",
            present_row=lambda s, c: get_tank(s, c),
        )
