"""Green ammonia and e-fuel plants and their synthesis loops.

Split from ``ef_plants`` at the head seam: register constants, spec and read helpers
live here; mutations stay in ``ef_plants``, which
import surface.
"""

from __future__ import annotations

from solvara import entity, validate
from solvara.entity_lifecycle import (
    DRAFT_ACTIVE_LIFECYCLE,
    PLANNED_ACTIVE_LIFECYCLE,
)
from solvara.render import Payload
from solvara.store import Row, Store

PRODUCTS = ("green_ammonia", "e_methanol", "e_methane", "e_kerosene")
ROUTES = ("haber_bosch", "methanol_synthesis", "methanation", "fischer_tropsch")
PRODUCT_ROUTE = {
    "green_ammonia": "haber_bosch",
    "e_methanol": "methanol_synthesis",
    "e_methane": "methanation",
    "e_kerosene": "fischer_tropsch",
}
# Lower heating value, tenths of MJ per kg, for carbon intensity.
ENERGY_CONTENT_TENTHS_MJ_PER_KG = {
    "green_ammonia": 186,
    "e_methanol": 199,
    "e_methane": 500,
    "e_kerosene": 430,
}
PLANT_STATUSES = entity.DRAFT_ACTIVE_STATUSES
PLANT_TRANSITIONS = DRAFT_ACTIVE_LIFECYCLE
LOOP_KINDS = (
    "synthesis",
    "air_separation",
    "refrigeration",
    "compression",
    "purification",
    "cracking",
)
LOOP_STATUSES = entity.PLANNED_STATUSES
LOOP_TRANSITIONS = PLANNED_ACTIVE_LIFECYCLE

_PLANT_SELECT = (
    "SELECT ef_plants.*, sites.code AS site_code FROM ef_plants"
    " JOIN sites ON sites.id = ef_plants.site_id"
)
_PLANT_SPEC: entity.Spec = (
    "code",
    ("site", "site_code"),
    "name",
    "product",
    "route",
    "capacity_tonnes_per_day",
    "design_specific_energy_kwh_per_tonne",
    "carbon_limit_tenths_g_per_mj",
    entity.tenths_field("carbon_limit_g_per_mj", "carbon_limit_tenths_g_per_mj"),
    "status",
    "opened_on",
    "created_by",
    *entity.SPEC_TAIL,
)
plant_row = entity.row_lookup(_PLANT_SELECT, "ef_plants", "e-fuel plant")

_LOOP_SELECT = (
    "SELECT ef_loops.*, ef_plants.code AS plant_code,"
    " ef_plants.status AS plant_status, ef_plants.product AS product,"
    " sites.code AS site_code FROM ef_loops"
    " JOIN ef_plants ON ef_plants.id = ef_loops.plant_id"
    " JOIN sites ON sites.id = ef_plants.site_id"
)
_LOOP_SPEC: entity.Spec = (
    "code",
    ("plant", "plant_code"),
    ("site", "site_code"),
    "product",
    "name",
    "kind",
    "sequence",
    "capacity_tonnes_per_day",
    "design_pressure_tenths_bar",
    entity.tenths_field("design_pressure_bar", "design_pressure_tenths_bar"),
    "design_temp_c",
    "status",
    "created_by",
    *entity.SPEC_TAIL,
)
loop_row = entity.row_lookup(_LOOP_SELECT, "ef_loops", "synthesis loop")

require_active_plant = entity.status_guard(
    plant_row,
    "e-fuel plant",
    forbidden={"retired": ("plant_retired", "is retired")},
    required=("active", "plant_not_active", "; production needs an active plant"),
)
require_live_loop = entity.status_guard(
    loop_row,
    "synthesis loop",
    forbidden={"retired": ("loop_retired", "is retired")},
)


def present_plant(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _PLANT_SPEC)
    totals = entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COUNT(*) FROM ef_loops WHERE plant_id = ?"
            "   AND status != 'retired') AS loops,"
            " (SELECT COUNT(*) FROM ef_loops WHERE plant_id = ?"
            "   AND status = 'active') AS active_loops,"
            " (SELECT COUNT(*) FROM ef_tanks WHERE plant_id = ?"
            "   AND status != 'retired') AS tanks,"
            " (SELECT COALESCE(SUM(inventory_tonnes), 0) FROM ef_tanks"
            "   WHERE plant_id = ? AND status != 'retired')"
            "   AS inventory_tonnes,"
            " (SELECT COUNT(*) FROM ef_contracts WHERE plant_id = ?"
            "   AND status = 'active') AS active_contracts,"
            " (SELECT COUNT(*) FROM ef_shipments"
            "   JOIN ef_contracts ON ef_contracts.id = ef_shipments.contract_id"
            "   WHERE ef_contracts.plant_id = ? AND ef_shipments.status IN"
            "   ('planned','loading','loaded','in_transit'))"
            "   AS open_shipments,"
            " (SELECT COALESCE(SUM(production_tonnes), 0)"
            "   FROM ef_intensity_records WHERE plant_id = ?"
            "   AND status = 'verified') AS verified_production_tonnes,"
            " (SELECT COUNT(*) FROM ef_safety_cases WHERE plant_id = ?"
            "   AND status = 'active') AS active_safety_cases",
            (row["id"],) * 8,
        )
    )
    presented.update(
        entity.int_totals(
            totals,
            "loops",
            "active_loops",
            "tanks",
            "inventory_tonnes",
            "active_contracts",
            "open_shipments",
            "verified_production_tonnes",
            "active_safety_cases",
        )
    )
    presented["capacity_tonnes_per_year"] = int(row["capacity_tonnes_per_day"]) * 365
    return presented


get_plant = entity.derived_presenter(plant_row, present_plant)
list_plants = entity.presenting_lister(
    "list_plants",
    _PLANT_SELECT,
    _PLANT_SPEC,
    "ef_plants.code",
    (
        ("site_code", "sites.code", validate.optional_code),
        ("status", "ef_plants.status", validate.choice_filter(PLANT_STATUSES, "status")),
        ("product", "ef_plants.product", validate.choice_filter(PRODUCTS, "product")),
    ),
    get_plant,
)
