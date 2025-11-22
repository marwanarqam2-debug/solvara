"""Solar thermal district day records: the daily heat balance.

One row closes one date for one operating plant: irradiation on
the collector plane, solar heat harvested, backup heat fired,
heat delivered to the network, and the seasonal store level at
both ends of the day, with the supply/return temperatures the
network actually ran. The balance must close -- delivered plus
closing storage may not exceed solar plus backup plus opening
storage, and the residual losses may not exceed thirty percent
of everything that came in, so a day cannot quietly lose a
third of its heat off the books. Solar heat is ceiling-checked
against the live field: aperture times irradiation times peak
efficiency is the most the field could have harvested, and
against rated power over a full day. Backup and delivered heat
are likewise capped by backup capacity and peak demand over a
day, storage levels by the store itself, and supply temperature
may not run more than 10 C above design. The solar fraction is
derived, never typed. One live record per plant per day;
verification is second-person.
"""

from __future__ import annotations

from solvara import entity, errors, validate
from solvara import sdt_plants as plants
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day
from solvara.units import ratio_bp, require_non_negative

DAY_STATUSES = ("recorded", "verified", "void")
DAY_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "recorded": ("verified", "void"),
    "verified": (),
    "void": (),
}
MAX_LOSS_BP = 3000
SUPPLY_TOLERANCE_TENTHS = 100

_SELECT = (
    "SELECT sdt_days.*, sdt_plants.code AS plant_code,"
    " sdt_plants.status AS plant_status,"
    " sdt_plants.target_solar_fraction_bp AS plant_target_bp,"
    " sites.code AS site_code FROM sdt_days"
    " JOIN sdt_plants ON sdt_plants.id = sdt_days.plant_id"
    " JOIN sites ON sites.id = sdt_plants.site_id"
)
_SPEC: entity.Spec = (
    "code",
    ("plant", "plant_code"),
    ("site", "site_code"),
    "recorded_on",
    "irradiation_wh_m2",
    "solar_heat_wh",
    entity.kwh_field("solar_heat_kwh", "solar_heat_wh"),
    "backup_heat_wh",
    entity.kwh_field("backup_heat_kwh", "backup_heat_wh"),
    "delivered_wh",
    entity.kwh_field("delivered_kwh", "delivered_wh"),
    "storage_start_wh",
    entity.kwh_field("storage_start_kwh", "storage_start_wh"),
    "storage_end_wh",
    entity.kwh_field("storage_end_kwh", "storage_end_wh"),
    "supply_tenths_c",
    entity.tenths_field("supply_c", "supply_tenths_c"),
    "return_tenths_c",
    entity.tenths_field("return_c", "return_tenths_c"),
    "status",
    "created_by",
    "verified_by",
    "verified_on",
    *entity.SPEC_TAIL,
)
day_row = entity.row_lookup(_SELECT, "sdt_days", "solar thermal day record", "sdt_day_not_found")


def present_day(_store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    solar_wh = int(row["solar_heat_wh"])
    backup_wh = int(row["backup_heat_wh"])
    losses_wh = (
        solar_wh
        + backup_wh
        + int(row["storage_start_wh"])
        - int(row["delivered_wh"])
        - int(row["storage_end_wh"])
    )
    presented["losses_wh"] = losses_wh
    presented["loss_bp"] = ratio_bp(
        losses_wh, solar_wh + backup_wh + int(row["storage_start_wh"])
    )
    presented["solar_fraction_bp"] = ratio_bp(solar_wh, solar_wh + backup_wh)
    presented["storage_delta_wh"] = int(row["storage_end_wh"]) - int(row["storage_start_wh"])
    presented["plant_status"] = row["plant_status"]
    presented["plant_target_solar_fraction_bp"] = int(row["plant_target_bp"])
    return presented


get_day = entity.derived_presenter(day_row, present_day)
list_days = entity.presenting_lister(
    "list_days",
    _SELECT,
    _SPEC,
    "sdt_days.recorded_on, sdt_days.code",
    (
        ("plant_code", "sdt_plants.code", validate.optional_code),
        ("status", "sdt_days.status", validate.choice_filter(DAY_STATUSES, "status")),
    ),
    get_day,
)


def _field_ceiling_wh(store: Store, plant_id: object, irradiation_wh_m2: int) -> int:
    """Most heat the live field could harvest under this irradiation."""
    row = entity.require_written(
        store.fetch_one(
            "SELECT COALESCE(SUM(aperture_milli_m2 * efficiency_bp), 0)"
            " AS weighted FROM sdt_collectors WHERE plant_id = ?"
            " AND status NOT IN ('void','retired')",
            (plant_id,),
        )
    )
    return irradiation_wh_m2 * int(row["weighted"]) // 10_000_000


def add_day(
    store: Store,
    actor: str,
    *,
    code: str,
    plant_code: str,
    recorded_on: str,
    irradiation_wh_m2: int,
    solar_heat_wh: int,
    backup_heat_wh: int,
    delivered_wh: int,
    storage_start_wh: int,
    storage_end_wh: int,
    supply_tenths_c: int,
    return_tenths_c: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    for value, field in (
        (irradiation_wh_m2, "irradiation"),
        (solar_heat_wh, "solar_heat"),
        (backup_heat_wh, "backup_heat"),
        (delivered_wh, "delivered"),
        (storage_start_wh, "storage_start"),
        (storage_end_wh, "storage_end"),
    ):
        require_non_negative(value, field)
    if not 0 <= supply_tenths_c <= 1200 or not 0 <= return_tenths_c <= 900:
        raise errors.ValidationError(
            "supply/return temperatures out of range", code="sdt_day_temp_out_of_range"
        )
    if supply_tenths_c <= return_tenths_c:
        raise errors.ValidationError(
            "supply temperature must sit above return temperature",
            code="sdt_day_supply_not_above_return",
        )
    recorded = parse_day(recorded_on, "recorded_on").isoformat()
    losses_wh = solar_heat_wh + backup_heat_wh + storage_start_wh - delivered_wh - storage_end_wh
    if losses_wh < 0:
        raise errors.ValidationError(
            "delivered heat plus closing storage exceeds solar plus"
            " backup plus opening storage; the balance cannot close",
            code="sdt_day_balance_negative_loss",
        )
    input_wh = solar_heat_wh + backup_heat_wh + storage_start_wh
    if input_wh and losses_wh * 10_000 > input_wh * MAX_LOSS_BP:
        raise errors.ValidationError(
            "day losses exceed thirty percent of heat in",
            code="sdt_day_losses_too_high",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        plant = plants.require_open_plant(store, plant_code)
        if plant["status"] != "operating":
            raise errors.ConflictError(
                f"solar thermal district plant {plant_code} is"
                f" {plant['status']}; day records need an operating plant",
                code="sdt_plant_not_operating",
            )
        if recorded < str(plant["starts_on"]):
            raise errors.ValidationError(
                f"recorded_on {recorded} precedes plant starts_on {plant['starts_on']}",
                code="sdt_day_before_plant_start",
            )
        clash = store.fetch_one(
            "SELECT code FROM sdt_days WHERE plant_id = ?"
            " AND recorded_on = ? AND status <> 'void'"
            " ORDER BY code LIMIT 1",
            (plant["id"], recorded),
        )
        if clash is not None:
            raise errors.ConflictError(
                f"day record {clash['code']} already covers {plant_code} on {recorded}",
                code="sdt_day_duplicate",
            )
        capacity_wh = int(plant["storage_capacity_wh"])
        if storage_start_wh > capacity_wh or storage_end_wh > capacity_wh:
            raise errors.ConflictError(
                f"storage level exceeds the {capacity_wh}Wh store at {plant_code}",
                code="sdt_day_storage_above_capacity",
            )
        ceiling_wh = _field_ceiling_wh(store, plant["id"], irradiation_wh_m2)
        if solar_heat_wh > ceiling_wh:
            raise errors.ConflictError(
                f"solar heat {solar_heat_wh}Wh exceeds the live field"
                f" ceiling {ceiling_wh}Wh under {irradiation_wh_m2}"
                " Wh/m2 irradiation",
                code="sdt_day_solar_above_field_ceiling",
            )
        totals = plants.field_totals(store, plant["id"])
        if solar_heat_wh > int(totals["collector_rated_w"]) * 24:
            raise errors.ConflictError(
                "solar heat exceeds collector rating over a full day",
                code="sdt_day_solar_above_rating",
            )
        if backup_heat_wh > int(plant["backup_capacity_w"]) * 24:
            raise errors.ConflictError(
                "backup heat exceeds backup capacity over a full day",
                code="sdt_day_backup_above_capacity",
            )
        if delivered_wh > int(plant["peak_demand_w"]) * 24:
            raise errors.ConflictError(
                "delivered heat exceeds peak demand over a full day",
                code="sdt_day_delivered_above_peak",
            )
        if supply_tenths_c > int(plant["design_supply_tenths_c"]) + SUPPLY_TOLERANCE_TENTHS:
            raise errors.ConflictError(
                "supply temperature runs more than 10 C above design",
                code="sdt_day_supply_above_design",
            )
        return entity.create_row(
            store,
            actor,
            table="sdt_days",
            label="solar thermal day record",
            values={
                "code": code,
                "plant_id": plant["id"],
                "recorded_on": recorded,
                "irradiation_wh_m2": irradiation_wh_m2,
                "solar_heat_wh": solar_heat_wh,
                "backup_heat_wh": backup_heat_wh,
                "delivered_wh": delivered_wh,
                "storage_start_wh": storage_start_wh,
                "storage_end_wh": storage_end_wh,
                "supply_tenths_c": supply_tenths_c,
                "return_tenths_c": return_tenths_c,
                "status": "recorded",
                "verified_by": None,
                "verified_on": None,
                "created_by": actor,
                "note": note,
            },
            audit_action="sdtday.add",
            entity="sdt_day",
            detail=f"{recorded} solar {solar_heat_wh}Wh delivered {delivered_wh}Wh",
            present_row=lambda s, c: get_day(s, c),
        )


def set_day_status(
    store: Store, actor: str, code: str, status: str, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, DAY_STATUSES, "status")
    day = day_or_today(on, "verified_on")
    with store.transaction():
        row = day_row(store, code)
        entity.check_transition(
            "solar thermal day record", code, str(row["status"]), target, DAY_TRANSITIONS
        )
        extra: dict[str, object] = {}
        if target == "verified":
            entity.second_person(
                row,
                "created_by",
                actor,
                "solar thermal day record",
                code,
                "recorded",
                "verify it",
            )
            if day < str(row["recorded_on"]):
                raise errors.ValidationError(
                    f"verified_on {day} precedes recorded_on {row['recorded_on']}",
                    code="sdt_day_verified_before_recorded",
                )
            extra = {"verified_by": actor, "verified_on": day}
        entity.apply_status_change(
            store,
            actor,
            table="sdt_days",
            label="solar thermal day record",
            row=row,
            target=target,
            transitions=DAY_TRANSITIONS,
            audit_action="sdtday.status",
            entity="sdt_day",
            extra=extra,
        )
        return get_day(store, code)
