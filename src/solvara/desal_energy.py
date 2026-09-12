"""Energy coupling, daily production and water offtake.

An energy link contracts power and a daily energy cap no larger
than a day at that power. A production day records feed, permeate
and brine with total and renewable energy; recovery, specific
energy and renewable share derive in presentation, permeate is
refused past train or plant capacity and energy past the link cap,
and confirmation is second-person. Offtake contracts and
deliveries live in desal_offtake.
"""

from __future__ import annotations  # noqa: I001


from solvara import entity, errors, validate
from solvara.desal_plants import (
    require_active_plant,
)
from solvara.desal_trains import require_active_train
from solvara.entity_setters import ConfirmedDecision, confirmed_status_setter
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import parse_day
from solvara.units import half_up_div, ratio_bp, require_non_negative, require_positive

from solvara.desal_energy_records import (
    LINK_SOURCES as LINK_SOURCES,
    PRODUCTION_STATUSES as PRODUCTION_STATUSES,
    PRODUCTION_TRANSITIONS as PRODUCTION_TRANSITIONS,
    _LINK_SELECT as _LINK_SELECT,
    _LINK_SPEC as _LINK_SPEC,
    link_row as link_row,
    require_active_link as require_active_link,
    present_link as present_link,
    get_link as get_link,
    list_links as list_links,
    add_link as add_link,
    _link_guard as _link_guard,
    set_link_status as set_link_status,
)


_PROD_SELECT = (
    "SELECT des_production.*, des_plants.code AS plant_code,"
    " des_plants.recovery_target_bp AS recovery_target_bp,"
    " des_plants.sec_target_milli_kwh_m3 AS sec_target_milli_kwh_m3,"
    " des_trains.code AS train_code,"
    " des_energy_links.code AS energy_link_code FROM des_production"
    " JOIN des_plants ON des_plants.id = des_production.plant_id"
    " LEFT JOIN des_trains ON des_trains.id = des_production.train_id"
    " LEFT JOIN des_energy_links"
    " ON des_energy_links.id = des_production.energy_link_id"
)
_PROD_SPEC: entity.Spec = (
    "code",
    ("plant", "plant_code"),
    ("train", "train_code"),
    ("energy_link", "energy_link_code"),
    "period_on",
    "feed_milli_m3",
    entity.milli_field("feed_m3", "feed_milli_m3"),
    "permeate_milli_m3",
    entity.milli_field("permeate_m3", "permeate_milli_m3"),
    "brine_milli_m3",
    entity.milli_field("brine_m3", "brine_milli_m3"),
    "energy_wh",
    entity.kwh_field("energy_kwh", "energy_wh"),
    "renewable_wh",
    entity.kwh_field("renewable_kwh", "renewable_wh"),
    "status",
    "created_by",
    "confirmed_by",
    "confirmed_on",
    *entity.SPEC_TAIL,
)
production_row = entity.row_lookup(_PROD_SELECT, "des_production", "production record")


def present_production(_store: Store, row: Row) -> Payload:
    presented = entity.present(row, _PROD_SPEC)
    recovery = ratio_bp(int(row["permeate_milli_m3"]), int(row["feed_milli_m3"]))
    presented["recovery_bp"] = recovery
    presented["recovery_target_bp"] = int(row["recovery_target_bp"])
    presented["recovery_vs_target_bp"] = (
        None if recovery is None else recovery - int(row["recovery_target_bp"])
    )
    sec = half_up_div(int(row["energy_wh"]) * 1000, int(row["permeate_milli_m3"]))
    presented["sec_milli_kwh_m3"] = sec
    presented["sec_target_milli_kwh_m3"] = int(row["sec_target_milli_kwh_m3"])
    presented["sec_over_target"] = sec > int(row["sec_target_milli_kwh_m3"])
    presented["renewable_share_bp"] = ratio_bp(int(row["renewable_wh"]), int(row["energy_wh"]))
    presented["unaccounted_milli_m3"] = (
        int(row["feed_milli_m3"]) - int(row["permeate_milli_m3"]) - int(row["brine_milli_m3"])
    )
    return presented


get_production = entity.derived_presenter(production_row, present_production)
list_production = entity.presenting_lister(
    "list_production",
    _PROD_SELECT,
    _PROD_SPEC,
    "des_production.period_on, des_production.code",
    (
        ("plant_code", "des_plants.code", validate.optional_code),
        ("train_code", "des_trains.code", validate.optional_code),
        (
            "status",
            "des_production.status",
            validate.choice_filter(PRODUCTION_STATUSES, "status"),
        ),
    ),
    get_production,
)


def add_production(
    store: Store,
    actor: str,
    *,
    code: str,
    plant_code: str,
    train_code: str | None = None,
    energy_link_code: str | None = None,
    period_on: str,
    feed_milli_m3: int,
    permeate_milli_m3: int,
    brine_milli_m3: int,
    energy_wh: int,
    renewable_wh: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    day = parse_day(period_on, "period_on").isoformat()
    require_positive(feed_milli_m3, "feed")
    require_positive(permeate_milli_m3, "permeate")
    require_non_negative(brine_milli_m3, "brine")
    require_non_negative(energy_wh, "energy")
    require_non_negative(renewable_wh, "renewable")
    if permeate_milli_m3 + brine_milli_m3 > feed_milli_m3:
        raise errors.ValidationError(
            "permeate plus brine exceeds feed; water is not created",
            code="production_mass_balance",
        )
    if renewable_wh > energy_wh:
        raise errors.ValidationError(
            "renewable energy exceeds total energy",
            code="renewable_exceeds_energy",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        plant = require_active_plant(store, plant_code)
        capacity = int(plant["design_capacity_m3_day"])
        train_id: object = None
        if train_code is not None:
            train = require_active_train(store, train_code)
            if int(train["plant_id"]) != int(plant["id"]):
                raise errors.ConflictError(
                    f"train {train_code} belongs to plant"
                    f" {train['plant_code']}, not {plant_code}",
                    code="train_plant_mismatch",
                )
            capacity = int(train["capacity_m3_day"])
            train_id = train["id"]
        if permeate_milli_m3 > capacity * 1000:
            raise errors.ValidationError(
                f"permeate {permeate_milli_m3} milli-m3 exceeds daily"
                f" capacity {capacity * 1000} milli-m3",
                code="permeate_exceeds_capacity",
            )
        link_id: object = None
        if energy_link_code is not None:
            link = require_active_link(store, energy_link_code)
            if int(link["plant_id"]) != int(plant["id"]):
                raise errors.ConflictError(
                    f"energy link {energy_link_code} belongs to plant"
                    f" {link['plant_code']}, not {plant_code}",
                    code="link_plant_mismatch",
                )
            if energy_wh > int(link["max_daily_energy_wh"]):
                raise errors.ValidationError(
                    f"energy {energy_wh} Wh exceeds link"
                    f" {energy_link_code} daily cap"
                    f" {link['max_daily_energy_wh']} Wh",
                    code="energy_exceeds_link",
                )
            link_id = link["id"]
        existing = store.fetch_one(
            "SELECT code FROM des_production WHERE period_on = ?"
            " AND ((train_id IS NULL AND ? IS NULL AND plant_id = ?)"
            " OR train_id = ?)",
            (day, train_id, plant["id"], train_id),
        )
        if existing is not None:
            raise errors.ConflictError(
                f"production record {existing['code']} already covers"
                f" {day} for this plant/train",
                code="production_exists",
            )
        return entity.create_row(
            store,
            actor,
            table="des_production",
            label="production record",
            values={
                "code": code,
                "plant_id": plant["id"],
                "train_id": train_id,
                "energy_link_id": link_id,
                "period_on": day,
                "feed_milli_m3": feed_milli_m3,
                "permeate_milli_m3": permeate_milli_m3,
                "brine_milli_m3": brine_milli_m3,
                "energy_wh": energy_wh,
                "renewable_wh": renewable_wh,
                "status": "draft",
                "created_by": actor,
                "confirmed_by": None,
                "confirmed_on": None,
                "note": note,
            },
            audit_action="desprod.add",
            entity="des_production",
            detail=f"{permeate_milli_m3} milli-m3 on {plant_code} at {day}",
            present_row=lambda s, c: get_production(s, c),
        )


_PRODUCTION_DECISION = ConfirmedDecision(
    audit_action="desprod.status",
    entity="des_production",
    label="production record",
    period_column="period_on",
    period_label="period_on",
    table="des_production",
    transitions=PRODUCTION_TRANSITIONS,
)


set_production_status = confirmed_status_setter(
    PRODUCTION_STATUSES,
    lookup=production_row,
    present_row=get_production,
    decision=_PRODUCTION_DECISION,
)
