"""Green ammonia and e-fuel plants and their synthesis loops.

A plant makes one product by one synthesis route — green ammonia by
Haber-Bosch, e-methanol by methanol synthesis, e-methane by
methanation, e-kerosene by Fischer-Tropsch — and the route must
match the product, so a register entry can never promise ammonia
from a methanation train. The plant carries its nameplate tonnes
per day, the design specific energy (kWh per tonne) intensity
reporting judges it against, and the carbon-intensity limit
(tenths of a gram CO2e per MJ) its offtake must respect. It
registers draft, opens active, and may suspend and retire;
retirement is refused while a contract is active, a shipment is
open or a loop is still running, so live obligations are never
orphaned by closing their plant.

Loops are the ordered process trains on a plant — synthesis, air
separation, refrigeration, compression, purification, cracking.
Each live loop holds a unique sequence position on its plant and
may not promise more tonnes per day than the plant nameplate.
"""

from __future__ import annotations

from collections.abc import Callable

from solvara import entity, errors, sites, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today
from solvara.units import require_positive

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
PLANT_STATUSES = ("draft", "active", "suspended", "retired")
PLANT_TRANSITIONS = entity.DRAFT_ACTIVE_LIFECYCLE
LOOP_KINDS = (
    "synthesis",
    "air_separation",
    "refrigeration",
    "compression",
    "purification",
    "cracking",
)
LOOP_STATUSES = ("planned", "active", "maintenance", "retired")
LOOP_TRANSITIONS = entity.PLANNED_ACTIVE_LIFECYCLE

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


def add_plant(
    store: Store,
    actor: str,
    *,
    code: str,
    site_code: str,
    name: str,
    product: str,
    route: str,
    capacity_tonnes_per_day: int,
    design_specific_energy_kwh_per_tonne: int,
    carbon_limit_tenths_g_per_mj: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    name = validate.require_name(name)
    product = validate.require_choice(product, PRODUCTS, "product")
    route = validate.require_choice(route, ROUTES, "route")
    if PRODUCT_ROUTE[product] != route:
        raise errors.ValidationError(
            f"{product} is made by {PRODUCT_ROUTE[product]}, not {route}",
            code="route_product_mismatch",
        )
    require_positive(capacity_tonnes_per_day, "capacity_tonnes_per_day")
    require_positive(design_specific_energy_kwh_per_tonne, "design_specific_energy_kwh_per_tonne")
    require_positive(carbon_limit_tenths_g_per_mj, "carbon_limit_g_per_mj")
    note = validate.optional_text(note, "note")
    with store.transaction():
        site = sites.require_open_site(store, site_code)
        return entity.create_row(
            store,
            actor,
            table="ef_plants",
            label="e-fuel plant",
            values={
                "code": code,
                "site_id": site["id"],
                "name": name,
                "product": product,
                "route": route,
                "capacity_tonnes_per_day": capacity_tonnes_per_day,
                "design_specific_energy_kwh_per_tonne": (design_specific_energy_kwh_per_tonne),
                "carbon_limit_tenths_g_per_mj": carbon_limit_tenths_g_per_mj,
                "status": "draft",
                "opened_on": None,
                "created_by": actor,
                "note": note,
            },
            audit_action="efplant.add",
            entity="ef_plant",
            detail=f"{product} plant {name} at {site_code}",
            present_row=lambda s, c: get_plant(s, c),
        )


def _plant_status_guard(store: Store, code: str, target: str) -> Callable[[Row], None]:
    def guard(row: Row) -> None:
        if target != "retired":
            return
        for sql, label, error in (
            (
                "SELECT code FROM ef_contracts WHERE plant_id = ?"
                " AND status = 'active' ORDER BY code LIMIT 1",
                "active offtake contract",
                "plant_contracts_active",
            ),
            (
                "SELECT ef_shipments.code AS code FROM ef_shipments"
                " JOIN ef_contracts"
                " ON ef_contracts.id = ef_shipments.contract_id"
                " WHERE ef_contracts.plant_id = ? AND ef_shipments.status IN"
                " ('planned','loading','loaded','in_transit')"
                " ORDER BY ef_shipments.code LIMIT 1",
                "open shipment",
                "plant_shipments_open",
            ),
            (
                "SELECT code FROM ef_loops WHERE plant_id = ?"
                " AND status = 'active' ORDER BY code LIMIT 1",
                "active synthesis loop",
                "plant_loops_active",
            ),
        ):
            found = store.fetch_one(sql, (row["id"],))
            if found is not None:
                raise errors.ConflictError(
                    f"e-fuel plant {code} still has {label} {found['code']}",
                    code=error,
                )

    return guard


def set_plant_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    """draft -> active (stamps opened_on) / suspended / retired."""
    target = validate.require_choice(status, PLANT_STATUSES, "status")
    day = day_or_today(on)
    with store.transaction():
        row = plant_row(store, code)
        entity.check_transition("e-fuel plant", code, str(row["status"]), target, PLANT_TRANSITIONS)
        _plant_status_guard(store, code, target)(row)
        extra: dict[str, object] = {}
        if target == "active" and row["opened_on"] is None:
            extra = {"opened_on": day}
        entity.apply_status_change(
            store,
            actor,
            table="ef_plants",
            label="e-fuel plant",
            row=row,
            target=target,
            transitions=PLANT_TRANSITIONS,
            audit_action="efplant.status",
            entity="ef_plant",
            extra=extra,
        )
        return get_plant(store, code)


def present_loop(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _LOOP_SPEC)
    totals = entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COUNT(*) FROM ef_catalysts WHERE loop_id = ?"
            "   AND status != 'removed') AS catalysts,"
            " (SELECT COUNT(*) FROM ef_catalysts WHERE loop_id = ?"
            "   AND status = 'active') AS active_catalysts,"
            " (SELECT COUNT(*) FROM ef_catalysts WHERE loop_id = ?"
            "   AND status = 'degraded') AS degraded_catalysts",
            (row["id"],) * 3,
        )
    )
    presented.update(
        entity.int_totals(totals, "catalysts", "active_catalysts", "degraded_catalysts")
    )
    return presented


get_loop = entity.derived_presenter(loop_row, present_loop)
list_loops = entity.presenting_lister(
    "list_loops",
    _LOOP_SELECT,
    _LOOP_SPEC,
    "ef_plants.code, ef_loops.sequence, ef_loops.code",
    (
        ("plant_code", "ef_plants.code", validate.optional_code),
        ("kind", "ef_loops.kind", validate.choice_filter(LOOP_KINDS, "kind")),
        ("status", "ef_loops.status", validate.choice_filter(LOOP_STATUSES, "status")),
    ),
    get_loop,
)


def add_loop(
    store: Store,
    actor: str,
    *,
    code: str,
    plant_code: str,
    name: str,
    kind: str,
    sequence: int,
    capacity_tonnes_per_day: int,
    design_pressure_tenths_bar: int,
    design_temp_c: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    name = validate.require_name(name)
    kind = validate.require_choice(kind, LOOP_KINDS, "kind")
    require_positive(sequence, "sequence")
    require_positive(capacity_tonnes_per_day, "capacity_tonnes_per_day")
    require_positive(design_pressure_tenths_bar, "design_pressure_bar")
    if not -100 <= design_temp_c <= 600:
        raise errors.ValidationError(
            f"design_temp_c must be -100..600: {design_temp_c}",
            code="design_temp_out_of_range",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        plant = plant_row(store, plant_code)
        if plant["status"] == "retired":
            raise errors.ConflictError(
                f"e-fuel plant {plant_code} is retired", code="plant_retired"
            )
        if capacity_tonnes_per_day > int(plant["capacity_tonnes_per_day"]):
            raise errors.ValidationError(
                f"loop capacity {capacity_tonnes_per_day} t/day exceeds plant"
                f" nameplate {plant['capacity_tonnes_per_day']} t/day",
                code="loop_over_capacity",
            )
        clash = store.fetch_one(
            "SELECT code FROM ef_loops WHERE plant_id = ? AND sequence = ?"
            " AND status != 'retired'",
            (plant["id"], sequence),
        )
        if clash is not None:
            raise errors.ConflictError(
                f"sequence {sequence} on plant {plant_code} already belongs"
                f" to loop {clash['code']}",
                code="loop_sequence_duplicate",
            )
        return entity.create_row(
            store,
            actor,
            table="ef_loops",
            label="synthesis loop",
            values={
                "code": code,
                "plant_id": plant["id"],
                "name": name,
                "kind": kind,
                "sequence": sequence,
                "capacity_tonnes_per_day": capacity_tonnes_per_day,
                "design_pressure_tenths_bar": design_pressure_tenths_bar,
                "design_temp_c": design_temp_c,
                "status": "planned",
                "created_by": actor,
                "note": note,
            },
            audit_action="efloop.add",
            entity="ef_loop",
            detail=f"{kind} loop {name} on {plant_code} at {sequence}",
            present_row=lambda s, c: get_loop(s, c),
        )


def _loop_status_guard(store: Store, code: str, target: str) -> Callable[[Row], None]:
    def guard(row: Row) -> None:
        if target == "active" and row["plant_status"] != "active":
            raise errors.ConflictError(
                f"e-fuel plant {row['plant_code']} is {row['plant_status']};"
                " loops run only on an active plant",
                code="plant_not_active",
            )
        if target == "retired":
            live = store.fetch_one(
                "SELECT code FROM ef_catalysts WHERE loop_id = ?"
                " AND status IN ('installed','active','degraded')"
                " ORDER BY code LIMIT 1",
                (row["id"],),
            )
            if live is not None:
                raise errors.ConflictError(
                    f"synthesis loop {code} still has live catalyst" f" {live['code']}",
                    code="loop_catalysts_live",
                )

    return guard


set_loop_status = entity.status_setter(
    LOOP_STATUSES,
    table="ef_loops",
    label="synthesis loop",
    lookup=loop_row,
    transitions=LOOP_TRANSITIONS,
    audit_action="efloop.status",
    entity="ef_loop",
    get_one=get_loop,
    guard_factory=_loop_status_guard,
)
