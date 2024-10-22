"""CSP receivers and molten-salt thermal storage units.

A receiver is rated in thermal watts and may never be rated above
its plant's thermal capacity, nor for a temperature below the
plant's hot loop temperature: the register refuses a receiver that
could not physically serve the loop it is bolted to. A storage
unit carries its thermal capacity and live stored watt-hours, its
charge and discharge rates, and — for molten salt — the hot and
cold tank mass capacities. Stored energy only ever moves through
executed thermal dispatches (``csp_dispatch``), which adjust it in
the same transaction as the dispatch row, so the stored figure can
never drift from the dispatch history or leave the
[0, capacity] band; nothing here clamps an out-of-band move into
range, it refuses it whole.

Receivers and storage units move draft -> active, with maintenance
and retirement. Retirement is refused while a dispatch naming the
unit is still open, and a storage unit may only retire drained:
stored heat is inventory, and retiring it would strand the energy
off the books.
"""

from __future__ import annotations

from collections.abc import Callable

from solvara import csp, entity, errors, sqlident, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.units import format_kwh, ratio_bp, require_non_negative, require_positive

RECEIVER_KINDS = ("external", "tubular", "volumetric")
RECEIVER_STATUSES = ("draft", "active", "maintenance", "retired")
STORAGE_MEDIA = (
    "molten_salt",
    "thermal_oil",
    "concrete",
    "phase_change",
    "steam_accumulator",
)
STORAGE_STATUSES = ("draft", "active", "maintenance", "retired")

RECEIVER_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("active", "retired"),
    "active": ("maintenance", "retired"),
    "maintenance": ("active", "retired"),
    "retired": (),
}
STORAGE_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("active", "retired"),
    "active": ("maintenance", "retired"),
    "maintenance": ("active", "retired"),
    "retired": (),
}

_RECEIVER_SELECT = (
    "SELECT csp_receivers.*, csp_plants.code AS plant_code,"
    " csp_plants.status AS plant_status, sites.code AS site_code"
    " FROM csp_receivers"
    " JOIN csp_plants ON csp_plants.id = csp_receivers.plant_id"
    " JOIN sites ON sites.id = csp_plants.site_id"
)
_RECEIVER_SPEC: entity.Spec = (
    "code",
    ("plant", "plant_code"),
    ("site", "site_code"),
    "kind",
    "rated_thermal_w",
    entity.kw_field("rated_thermal_kw", "rated_thermal_w"),
    "max_temp_tenths_c",
    entity.tenths_field("max_temp_c", "max_temp_tenths_c"),
    "efficiency_bp",
    entity.bp_field("efficiency_percent", "efficiency_bp"),
    "status",
    "created_by",
    *entity.SPEC_TAIL,
)
receiver_row = entity.row_lookup(_RECEIVER_SELECT, "csp_receivers", "csp receiver")

_STORAGE_SELECT = (
    "SELECT thermal_storage_units.*, csp_plants.code AS plant_code,"
    " csp_plants.status AS plant_status,"
    " csp_plants.rated_power_w AS plant_rated_power_w,"
    " sites.code AS site_code FROM thermal_storage_units"
    " JOIN csp_plants ON csp_plants.id = thermal_storage_units.plant_id"
    " JOIN sites ON sites.id = csp_plants.site_id"
)
_STORAGE_SPEC: entity.Spec = (
    "code",
    ("plant", "plant_code"),
    ("site", "site_code"),
    "medium",
    "capacity_thermal_wh",
    entity.kwh_field("capacity_thermal_kwh", "capacity_thermal_wh"),
    "stored_thermal_wh",
    entity.kwh_field("stored_thermal_kwh", "stored_thermal_wh"),
    "charge_rate_w",
    entity.kw_field("charge_rate_kw", "charge_rate_w"),
    "discharge_rate_w",
    entity.kw_field("discharge_rate_kw", "discharge_rate_w"),
    "hot_tank_capacity_kg",
    "cold_tank_capacity_kg",
    "status",
    "created_by",
    *entity.SPEC_TAIL,
)
storage_row = entity.row_lookup(_STORAGE_SELECT, "thermal_storage_units", "thermal storage unit")


require_live_receiver = entity.status_guard(
    receiver_row,
    "csp receiver",
    forbidden={"retired": ("receiver_retired", "is retired")},
)


require_active_receiver = entity.status_guard(
    receiver_row,
    "csp receiver",
    forbidden={"retired": ("receiver_retired", "is retired")},
    required=("active", "receiver_not_active", "; charging needs an active receiver"),
)


require_live_storage = entity.status_guard(
    storage_row,
    "thermal storage unit",
    forbidden={"retired": ("storage_retired", "is retired")},
)


require_active_storage = entity.status_guard(
    storage_row,
    "thermal storage unit",
    forbidden={"retired": ("storage_retired", "is retired")},
    required=("active", "storage_not_active", "; dispatch needs an active unit"),
)


def present_receiver(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _RECEIVER_SPEC)
    totals = entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COUNT(*) FROM thermal_dispatches"
            "   WHERE receiver_id = ? AND status IN ('draft','approved'))"
            "   AS open_dispatches,"
            " (SELECT COALESCE(SUM(thermal_wh), 0) FROM thermal_dispatches"
            "   WHERE receiver_id = ? AND status = 'executed'"
            "   AND mode = 'charge') AS charged_wh",
            (row["id"],) * 2,
        )
    )
    presented["open_dispatches"] = int(totals["open_dispatches"])
    presented["charged_thermal_wh"] = int(totals["charged_wh"])
    presented["charged_thermal_kwh"] = format_kwh(int(totals["charged_wh"]))
    return presented


get_receiver = entity.derived_presenter(receiver_row, present_receiver)

list_receivers = entity.presenting_lister(
    "list_receivers",
    _RECEIVER_SELECT,
    _RECEIVER_SPEC,
    "csp_receivers.code",
    (
        ("plant_code", "csp_plants.code", validate.optional_code),
        ("site_code", "sites.code", validate.optional_code),
        (
            "status",
            "csp_receivers.status",
            validate.choice_filter(RECEIVER_STATUSES, "status"),
        ),
        ("kind", "csp_receivers.kind", validate.choice_filter(RECEIVER_KINDS, "kind")),
    ),
    get_receiver,
)


def add_receiver(
    store: Store,
    actor: str,
    *,
    code: str,
    plant_code: str,
    kind: str,
    rated_thermal_w: int,
    max_temp_tenths_c: int,
    efficiency_bp: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    kind = validate.require_choice(kind, RECEIVER_KINDS, "kind")
    require_positive(rated_thermal_w, "rated_thermal")
    if not 0 <= max_temp_tenths_c <= 12000:
        raise errors.ValidationError(
            "max temperature must be between 0 and 1200 C", code="temp_out_of_range"
        )
    if not 1 <= efficiency_bp <= 10000:
        raise errors.ValidationError(
            "efficiency must be between 0% and 100%", code="efficiency_out_of_range"
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        plant = csp.require_live_plant(store, plant_code)
        if rated_thermal_w > int(plant["thermal_capacity_w"]):
            raise errors.ConflictError(
                f"receiver rating {rated_thermal_w} W exceeds plant"
                f" {plant_code} thermal capacity"
                f" {plant['thermal_capacity_w']} W",
                code="receiver_above_plant_thermal",
            )
        if max_temp_tenths_c < int(plant["hot_temp_tenths_c"]):
            raise errors.ConflictError(
                f"receiver max temperature is below plant {plant_code}" " hot loop temperature",
                code="receiver_below_hot_loop",
            )
        return entity.create_row(
            store,
            actor,
            table="csp_receivers",
            label="csp receiver",
            values={
                "code": code,
                "plant_id": plant["id"],
                "kind": kind,
                "rated_thermal_w": rated_thermal_w,
                "max_temp_tenths_c": max_temp_tenths_c,
                "efficiency_bp": efficiency_bp,
                "status": "draft",
                "created_by": actor,
                "note": note,
            },
            audit_action="cspreceiver.add",
            entity="csp_receiver",
            detail=f"{kind} receiver at {plant_code}",
            present_row=lambda s, c: get_receiver(s, c),
        )


def _retire_guard(
    store: Store, code: str, target: str, *, table: str, label: str, error: str
) -> Callable[[Row], None]:
    """Guard shared by receivers/storage: no open dispatch on retire."""

    def guard(row: Row) -> None:
        if target == "active" and row["plant_status"] == "decommissioned":
            raise errors.ConflictError(
                f"csp plant {row['plant_code']} is decommissioned",
                code="plant_retired",
            )
        if target == "retired":
            found = store.fetch_one(
                sqlident.first_child_code_sql(
                    "thermal_dispatches",
                    table,
                    ("draft", "approved"),
                    allowed_fk=("receiver_id", "storage_id"),
                ),
                (row["id"], "draft", "approved"),
            )
            if found is not None:
                raise errors.ConflictError(
                    f"{label} {code} still has open thermal dispatch" f" {found['code']}",
                    code=error,
                )

    return guard


def _set_receiver_status_guard(store: Store, code: str, target: str) -> Callable[[Row], None]:
    return _retire_guard(
        store,
        code,
        target,
        table="receiver_id",
        label="csp receiver",
        error="receiver_dispatch_open",
    )


set_receiver_status = entity.status_setter(
    RECEIVER_STATUSES,
    table="csp_receivers",
    label="csp receiver",
    lookup=receiver_row,
    transitions=RECEIVER_TRANSITIONS,
    audit_action="cspreceiver.status",
    entity="csp_receiver",
    get_one=get_receiver,
    guard_factory=_set_receiver_status_guard,
)


def present_storage(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _STORAGE_SPEC)
    totals = entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COUNT(*) FROM thermal_dispatches"
            "   WHERE storage_id = ? AND status IN ('draft','approved'))"
            "   AS open_dispatches,"
            " (SELECT COALESCE(SUM(thermal_wh), 0) FROM thermal_dispatches"
            "   WHERE storage_id = ? AND status = 'executed'"
            "   AND mode = 'charge') AS charged_wh,"
            " (SELECT COALESCE(SUM(thermal_wh), 0) FROM thermal_dispatches"
            "   WHERE storage_id = ? AND status = 'executed'"
            "   AND mode = 'discharge') AS discharged_wh,"
            " (SELECT COALESCE(SUM(electric_wh), 0) FROM thermal_dispatches"
            "   WHERE storage_id = ? AND status = 'executed'"
            "   AND mode = 'discharge') AS electric_wh",
            (row["id"],) * 4,
        )
    )
    capacity = int(row["capacity_thermal_wh"])
    stored = int(row["stored_thermal_wh"])
    presented["fill_bp"] = ratio_bp(stored, capacity)
    presented["headroom_wh"] = capacity - stored
    presented["headroom_kwh"] = format_kwh(capacity - stored)
    presented["full_hours_at_discharge_rate"] = stored // int(row["discharge_rate_w"])
    presented["hours_at_plant_rating"] = stored // int(row["plant_rated_power_w"])
    presented["open_dispatches"] = int(totals["open_dispatches"])
    presented["charged_thermal_wh"] = int(totals["charged_wh"])
    presented["discharged_thermal_wh"] = int(totals["discharged_wh"])
    presented["discharged_electric_wh"] = int(totals["electric_wh"])
    return presented


get_storage = entity.derived_presenter(storage_row, present_storage)

list_storage = entity.presenting_lister(
    "list_storage",
    _STORAGE_SELECT,
    _STORAGE_SPEC,
    "thermal_storage_units.code",
    (
        ("plant_code", "csp_plants.code", validate.optional_code),
        ("site_code", "sites.code", validate.optional_code),
        (
            "status",
            "thermal_storage_units.status",
            validate.choice_filter(STORAGE_STATUSES, "status"),
        ),
        (
            "medium",
            "thermal_storage_units.medium",
            validate.choice_filter(STORAGE_MEDIA, "medium"),
        ),
    ),
    get_storage,
)


def add_storage(
    store: Store,
    actor: str,
    *,
    code: str,
    plant_code: str,
    medium: str,
    capacity_thermal_wh: int,
    charge_rate_w: int,
    discharge_rate_w: int,
    hot_tank_capacity_kg: int = 0,
    cold_tank_capacity_kg: int = 0,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    medium = validate.require_choice(medium, STORAGE_MEDIA, "medium")
    require_positive(capacity_thermal_wh, "capacity_thermal")
    require_positive(charge_rate_w, "charge_rate")
    require_positive(discharge_rate_w, "discharge_rate")
    require_non_negative(hot_tank_capacity_kg, "hot_tank_capacity")
    require_non_negative(cold_tank_capacity_kg, "cold_tank_capacity")
    if medium == "molten_salt" and (hot_tank_capacity_kg == 0 or cold_tank_capacity_kg == 0):
        raise errors.ValidationError(
            "molten-salt storage records both hot and cold tank" " capacities in kilograms",
            code="salt_tanks_required",
        )
    if medium != "molten_salt" and (hot_tank_capacity_kg or cold_tank_capacity_kg):
        raise errors.ValidationError(
            f"{medium} storage has no salt tanks; tank capacities must be 0",
            code="salt_tanks_not_applicable",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        plant = csp.require_live_plant(store, plant_code)
        if charge_rate_w > int(plant["thermal_capacity_w"]):
            raise errors.ConflictError(
                f"charge rate {charge_rate_w} W exceeds plant {plant_code}"
                f" thermal capacity {plant['thermal_capacity_w']} W",
                code="charge_rate_above_plant_thermal",
            )
        return entity.create_row(
            store,
            actor,
            table="thermal_storage_units",
            label="thermal storage unit",
            values={
                "code": code,
                "plant_id": plant["id"],
                "medium": medium,
                "capacity_thermal_wh": capacity_thermal_wh,
                "stored_thermal_wh": 0,
                "charge_rate_w": charge_rate_w,
                "discharge_rate_w": discharge_rate_w,
                "hot_tank_capacity_kg": hot_tank_capacity_kg,
                "cold_tank_capacity_kg": cold_tank_capacity_kg,
                "status": "draft",
                "created_by": actor,
                "note": note,
            },
            audit_action="thermalstorage.add",
            entity="thermal_storage_unit",
            detail=f"{medium} storage at {plant_code}",
            present_row=lambda s, c: get_storage(s, c),
        )


def _set_storage_status_guard(store: Store, code: str, target: str) -> Callable[[Row], None]:
    base = _retire_guard(
        store,
        code,
        target,
        table="storage_id",
        label="thermal storage unit",
        error="storage_dispatch_open",
    )

    def guard(row: Row) -> None:
        base(row)
        if target == "retired" and int(row["stored_thermal_wh"]) > 0:
            raise errors.ConflictError(
                f"thermal storage unit {code} still holds"
                f" {format_kwh(int(row['stored_thermal_wh']))} kWh;"
                " discharge it before retiring",
                code="storage_not_drained",
            )

    return guard


set_storage_status = entity.status_setter(
    STORAGE_STATUSES,
    table="thermal_storage_units",
    label="thermal storage unit",
    lookup=storage_row,
    transitions=STORAGE_TRANSITIONS,
    audit_action="thermalstorage.status",
    entity="thermal_storage_unit",
    get_one=get_storage,
    guard_factory=_set_storage_status_guard,
)
