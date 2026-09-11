"""Heat-transfer fluid inventory: stocks and verified movements.

Split from ``csp_fluid`` at the head seam: register constants, spec and read helpers
live here; mutations stay in ``csp_fluid``, which
import surface.
"""

from __future__ import annotations

from solvara import entity, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.units import format_cents, ratio_bp

FLUID_KINDS = ("nitrate_salt", "synthetic_oil", "silicone_oil", "steam_water")
STOCK_STATUSES = entity.DRAFT_ACTIVE_STATUSES
MOVEMENT_KINDS = ("receipt", "issue", "return", "loss")
MOVEMENT_STATUSES = entity.RECORDED_VERIFIED_STATUSES
# Signed inventory effect of each movement kind, applied at verify.
MOVEMENT_SIGNS = {"receipt": 1, "return": 1, "issue": -1, "loss": -1}

STOCK_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("active", "retired"),
    "active": ("suspended", "retired"),
    "suspended": ("active", "retired"),
    "retired": (),
}
MOVEMENT_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "recorded": ("verified", "void"),
    "verified": (),
    "void": (),
}

_STOCK_SELECT = (
    "SELECT csp_fluid_stocks.*, csp_plants.code AS plant_code,"
    " csp_plants.status AS plant_status, sites.code AS site_code"
    " FROM csp_fluid_stocks"
    " JOIN csp_plants ON csp_plants.id = csp_fluid_stocks.plant_id"
    " JOIN sites ON sites.id = csp_plants.site_id"
)
_STOCK_SPEC: entity.Spec = (
    "code",
    ("plant", "plant_code"),
    ("site", "site_code"),
    "fluid_kind",
    "capacity_kg",
    "inventory_kg",
    "min_level_kg",
    "unit_cost_cents_per_kg",
    entity.cents_field("unit_cost_usd_per_kg", "unit_cost_cents_per_kg"),
    "status",
    "created_by",
    *entity.SPEC_TAIL,
)
stock_row = entity.row_lookup(_STOCK_SELECT, "csp_fluid_stocks", "csp fluid stock")

_MOVEMENT_SELECT = (
    "SELECT csp_fluid_movements.*, csp_fluid_stocks.code AS stock_code,"
    " csp_fluid_stocks.fluid_kind AS fluid_kind,"
    " csp_fluid_stocks.unit_cost_cents_per_kg AS unit_cost_cents_per_kg,"
    " csp_plants.code AS plant_code, sites.code AS site_code"
    " FROM csp_fluid_movements"
    " JOIN csp_fluid_stocks"
    " ON csp_fluid_stocks.id = csp_fluid_movements.stock_id"
    " JOIN csp_plants ON csp_plants.id = csp_fluid_stocks.plant_id"
    " JOIN sites ON sites.id = csp_plants.site_id"
)
_MOVEMENT_SPEC: entity.Spec = (
    "code",
    ("stock", "stock_code"),
    ("plant", "plant_code"),
    ("site", "site_code"),
    "fluid_kind",
    "kind",
    "quantity_kg",
    "occurred_on",
    "status",
    "created_by",
    "verified_by",
    "verified_on",
    *entity.SPEC_TAIL,
)
movement_row = entity.row_lookup(_MOVEMENT_SELECT, "csp_fluid_movements", "csp fluid movement")


def signed_kg(kind: str, quantity_kg: int) -> int:
    """Inventory effect of a movement kind, in signed kilograms."""
    return MOVEMENT_SIGNS[kind] * quantity_kg


require_active_stock = entity.status_guard(
    stock_row,
    "csp fluid stock",
    forbidden={"retired": ("stock_retired", "is retired")},
    required=("active", "stock_not_active", "; movements need an active stock"),
)


def present_stock(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _STOCK_SPEC)
    totals = entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COUNT(*) FROM csp_fluid_movements"
            "   WHERE stock_id = ? AND status = 'recorded')"
            "   AS recorded_movements,"
            " (SELECT COUNT(*) FROM csp_fluid_movements"
            "   WHERE stock_id = ? AND status = 'verified')"
            "   AS verified_movements,"
            " (SELECT COALESCE(SUM(quantity_kg), 0)"
            "   FROM csp_fluid_movements WHERE stock_id = ?"
            "   AND status = 'verified' AND kind = 'loss') AS lost_kg",
            (row["id"],) * 3,
        )
    )
    inventory = int(row["inventory_kg"])
    value_cents = inventory * int(row["unit_cost_cents_per_kg"])
    presented["fill_bp"] = ratio_bp(inventory, int(row["capacity_kg"]))
    presented["headroom_kg"] = int(row["capacity_kg"]) - inventory
    presented["below_min_level"] = inventory < int(row["min_level_kg"])
    presented["inventory_value_cents"] = value_cents
    presented["inventory_value_usd"] = format_cents(value_cents)
    presented["recorded_movements"] = int(totals["recorded_movements"])
    presented["verified_movements"] = int(totals["verified_movements"])
    presented["lost_kg"] = int(totals["lost_kg"])
    return presented


get_stock = entity.derived_presenter(stock_row, present_stock)

list_stocks = entity.presenting_lister(
    "list_stocks",
    _STOCK_SELECT,
    _STOCK_SPEC,
    "csp_fluid_stocks.code",
    (
        ("plant_code", "csp_plants.code", validate.optional_code),
        ("site_code", "sites.code", validate.optional_code),
        (
            "status",
            "csp_fluid_stocks.status",
            validate.choice_filter(STOCK_STATUSES, "status"),
        ),
        (
            "fluid_kind",
            "csp_fluid_stocks.fluid_kind",
            validate.choice_filter(FLUID_KINDS, "fluid_kind"),
        ),
    ),
    get_stock,
)
